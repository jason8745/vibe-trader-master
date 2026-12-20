"""MCP tools: results and the mark flow."""

import asyncio
import datetime as dt
import os
import re
import sys
from pathlib import Path

import pandas as pd
import pytest
from conftest import list_reviews
from mcp import Client, StdioServerParameters

from vibe import data, market, mcp_server, store, workspace
from vibe import experiment as X
from vibe import repository as Repo

FIXTURE = Path(__file__).parent / "fixtures" / "2330.TW.csv"
TOOLS = [
    "add_indicator",
    "add_mark",
    "add_review",
    "annotate",
    "apply_strategy",
    "backtest",
    "compare",
    "describe",
    "diagnose",
    "finalize_strategy",
    "fit_stretch",
    "get_research_guide",
    "label",
    "list_comparisons",
    "list_factors",
    "list_marks",
    "list_review_items",
    "list_strategies",
    "open_workspace",
    "remove_mark",
    "resolve_marks",
    "resolve_review_items",
    "review_image",
    "review_points",
    "save_strategy",
    "search_stock",
    "show",
    "start_review",
]


@pytest.fixture
def ws(isolated, monkeypatch):
    full = pd.read_csv(FIXTURE, index_col="date", parse_dates=["date"])
    thin = full.assign(volume=full.volume / 1e4)

    def load(symbol, start, end):
        return (thin if symbol == "THIN.TW" else full).loc[start:end]

    monkeypatch.setattr(market.source, "bars", load)
    workspace.open_workspace(str(isolated / "research"))
    return workspace.path()


def test_tools_over_stdio(isolated):
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "vibe.cli", "mcp"], env=dict(os.environ)
    )

    async def go():
        async with Client(params) as client:
            return {t.name: t.description for t in (await client.list_tools()).tools}

    tools = asyncio.run(go())
    assert sorted(tools) == TOOLS
    assert not any("盲測" in d or "blind" in d.lower() for d in tools.values())


def test_label_reports_events_and_ranges(ws):
    out = mcp_server.label("2330.TW", "2015-01-01", "2025-10-31")
    assert "2330.TW（台積電） 適用性：適用" in out  # the applicability text (no separate tool)
    assert "Spring 彈簧" in out.split("事件共 ")[1].splitlines()[0]  # counted in the summary
    assert "下表列最近 10 個，全部見 dashboard。" in out  # 1.0.0: summarized, not every event
    assert len([x for x in out.splitlines() if x.startswith("| 20")]) <= 20  # events + ranges
    assert "目前位於拉升中" in out and "籌碼資料暫時無法取得（原因：測試中不連線）" in out
    assert "階段（最近 " in out


def test_applicability_and_the_factor_catalog(ws):
    assert "check_applicability" not in TOOLS  # 1.0.0: label reports applicability
    assert "### Spring" not in mcp_server.list_factors()  # the pattern only on request
    catalog = mcp_server.list_factors(wyckoff=True)
    assert "| `SpringPOC.lvn` |" in catalog and "| `SC.vol_max60` | vol_max60 | 是 | ★ |" in catalog
    assert "### Spring 彈簧（影片 12:16、14:59、15:18、32:00）" in catalog
    assert "2019" not in catalog


def test_label_refuses_where_the_pattern_does_not_apply(ws):
    out = mcp_server.label("THIN.TW", "2015-01-01", "2025-10-31")
    assert "適用性：不適用（成交金額不足）" in out and out.endswith("不適用：不標記事件。")
    assert "| 日期 |" not in out


def test_strategy_tools_report_totals_and_drive_the_dashboard(ws, monkeypatch):
    from vibe import strategies as S
    from vibe import viewer

    monkeypatch.setattr(viewer, "ensure_running", lambda ws, port: 8799)
    assert mcp_server.apply_strategy("gap").startswith("錯誤：請先說要看哪一檔")
    mcp_server.show("2330.TW")
    assert "gap：跳空缺口（訊號類）" in mcp_server.list_strategies()
    out = mcp_server.apply_strategy("gap")
    assert "〈gap〉v1（跳空缺口）・2330.TW" in out and "已試 1 次；研究資料夾累計 1 次" in out
    stop = X.day_before(X.oos_start(dt.date.today().isoformat()))
    assert set(re.findall(r"\d{4}-\d{2}-\d{2}", out)) <= {
        "2015-01-01",
        stop,
    }  # no event or leg date
    assert "可信度：" in out and "分列依據：均線階段" in out
    view = viewer.read_view(ws)
    assert view["strategy"] == {"slug": "gap", "version": 1} and view["phase"] is None
    assert mcp_server.apply_strategy("donchian-phase").count("逐日精確率") == 2
    assert viewer.read_view(ws)["phase"] == {"slug": "donchian-phase", "version": 1}
    assert "分列依據：〈donchian-phase〉v1（唐奇安 20 日）" in mcp_server.apply_strategy("gap")
    spec = S.STARTERS["gap"] | {"rules": S.STARTERS["gap"]["rules"][:1]}
    assert "已試 2 次" in mcp_server.save_strategy("gap", spec, "只留向上跳空")
    fin = mcp_server.finalize_strategy("gap", 2)
    assert "樣本外（" in fin and "可信度：" in fin
    assert "只能檢視一次" in mcp_server.finalize_strategy("gap", 2)
    marker = {
        "name": "觀察",
        "kind": "marker",
        "source": "口述",
        "intent": "漲幅 > 5%",
        "rules": [
            {"name": f"漲幅 > {k}%", "when": f"$close / Ref($close, 1) - 1 > 0.0{k}"}
            for k in range(1, 8)
        ],
    }
    assert "最多同時顯示 6 組" in mcp_server.save_strategy("marks", marker, "七組")
    m6 = marker | {"rules": marker["rules"][:6]}
    assert "標記（不評分、不計入試驗；全期" in mcp_server.save_strategy("marks", m6, "六組")
    assert viewer.read_view(ws)["markers"] == ["marks"]
    assert viewer.read_view(ws)["strategy"] == {
        "slug": "gap",
        "version": 2,
    }  # markers sit beside it
    assert mcp_server.add_indicator("GAP_UP", "$low / Ref($high, 1) - 1") == (
        "已新增指標 GAP_UP@v1。規則存檔時會固定使用當時的版本。"
    )
    assert not (ws / ".vibe" / "activity.jsonl").exists()  # 0.6.0: no activity log


def test_mark_flow(ws):
    out = mcp_server.add_mark("2330.TW", "2019-06-06", "is", "Spring", "這裡是彈簧")
    assert out == "已寫入標記（待討論）：\n- #1 2330.TW 2019-06-06 是 Spring（對話）「這裡是彈簧」"
    assert mcp_server.add_mark("2330.TW", "2019-06-06", "is", "SOS", "x").startswith(
        "標記未寫入：事件代碼 'SOS' 不存在"
    )
    assert "#1" in mcp_server.list_marks(status="pending")
    assert mcp_server.list_marks(status="later") == "status 須為 pending 或 discussed。"
    done = mcp_server.resolve_marks([1], "維持原定義")
    assert done.endswith("處理結果：維持原定義")
    assert mcp_server.list_marks(status="pending") == "沒有符合條件的標記。"
    assert mcp_server.resolve_marks([9], "維持原定義") == "未處理：查無標記：9。"
    assert (
        mcp_server.remove_mark(1) == "已刪除標記 #1。"
        and mcp_server.remove_mark(1) == "查無標記 #1。"
    )


def test_tools_need_the_research_folder(isolated):
    for out in (
        mcp_server.label("2330.TW", "2015-01-01", "2025-10-31"),
        mcp_server.list_marks(),
        mcp_server.apply_strategy("gap"),
    ):
        assert out.startswith("研究資料夾尚未開啟")


def test_premise_exits_are_listed_only_when_turned_on_and_reach_the_dashboard_url(ws, monkeypatch):
    off = mcp_server.label("2330.TW", "2015-01-01", "2025-10-31")
    on = mcp_server.label("2330.TW", "2015-01-01", "2025-10-31", {"premise.days": 10})
    assert "前提失效" not in off
    assert "前提失效（未經派發／吸籌事件即轉換階段；不是事件，不計入命中率）" in on
    assert "- 2018-08-15：下跌中 → 拉升中（前提失效（未經吸籌事件））" in on

    from vibe import viewer

    monkeypatch.setattr(viewer, "ensure_running", lambda ws, port: port)
    monkeypatch.setattr(mcp_server.webbrowser, "open", lambda url: True)
    mcp_server.show("2330.TW", params={"premise.days": 10, "premise.atr": 1}, open=True)
    assert viewer.read_view(ws)["params"] == {"premise.days": 10, "premise.atr": 1}
    assert "錯誤" in mcp_server.label("2330.TW", "2015-01-01", "2025-10-31", {"premise.dayz": 1})


def test_a_review_session_moves_only_after_add_review_and_never_jumps(ws):
    from vibe import review as R

    out = mcp_server.review_points("2330.TW", "2025-01-01", "2025-10-31")
    assert "審查圖共 13 張" in out and "59,400 token" in out
    out = mcp_server.start_review("2330.TW", "2025-01-01", "2025-10-31")
    sid = int(out.split("#")[1].split("：")[0])
    sess = store.get_review_session(ws, sid)
    first, second = sess["points"][0], sess["points"][1]
    a = mcp_server.review_image(sid)
    b = mcp_server.review_image(sid)
    assert a[0].data == b[0].data and "時點 1／" in a[1]  # no add_review yet: the same point
    with pytest.raises(ValueError, match="只能寫入目前時點"):
        store.add_review(ws, sid, second, "下跌中", "低", True, [], "x")
    done = mcp_server.add_review(sid, "拉升中", "中", True, [])
    assert f"已記錄 {first} 的審查" in done and "下一張已就緒" in done
    c = mcp_server.review_image(sid)
    assert c[0].data != a[0].data and "時點 2／" in c[1]
    (row,) = list_reviews(ws, "2330.TW")
    assert (row["asof"], row["model"], row["prompt_version"]) == (
        first,
        R.reviewer_model(),
        R.PROMPT_VERSION,
    )
    assert row["image_hash"] == R.image_hash(a[0].data)
    bad = [
        [{"band": [2, -1], "code": "SC", "action": "補上"}],
        [{"band": [9, 3], "code": "SC", "action": "補上"}],
        [{"band": [3, 1], "code": "BC", "action": "否決"}],
        [{"band": [3, 1], "code": "XX", "action": "補上"}],
        [{"band": [3, 1], "code": "SC", "action": "刪除"}],
    ]
    for adj in bad:
        msg = mcp_server.add_review(sid, "拉升中", "中", False, adj)
        assert msg.startswith("上一則被拒：") and msg.endswith("，請重寫"), msg
        assert not re.search(r"\d{4}-\d{2}-\d{2}", msg) and "2330" not in msg, msg
    msg = mcp_server.add_review(sid, "盤整", "中", False, [])
    assert msg.startswith("上一則被拒：") and not re.search(r"\d{4}-\d{2}-\d{2}", msg)
    assert store.get_review_session(ws, sid)["pos"] == 1  # a refused answer does not advance


def test_a_review_needs_a_fixed_reviewer_model(ws, monkeypatch):
    from vibe import review as R

    monkeypatch.setattr(R, "reviewer_model", lambda: None)
    out = mcp_server.start_review("2330.TW", "2025-01-01", "2025-10-31")
    assert out.startswith("錯誤") and "model" in out


def test_reasons_with_numbers_are_refused_twice_then_the_chart_is_not_adopted(ws):
    from vibe import review as R

    out = mcp_server.start_review("2330.TW", "2025-01-01", "2025-10-31")
    sid = int(out.split("#")[1].split("：")[0])
    first = store.get_review_session(ws, sid)["points"][0]
    adj = [{"band": [3, 1], "code": "AR", "action": "補上", "reason": "量能放大到均量的一倍半"}]
    for left in (2, 1):
        msg = mcp_server.add_review(sid, "拉升中", "中", False, adj)
        assert msg.startswith("上一則被拒：理由中出現數字（一倍）") and f"還可重寫 {left} 次" in msg
        assert store.get_review_session(ws, sid)["pos"] == 0
    msg = mcp_server.add_review(sid, "拉升中", "中", False, adj)
    assert "不採納" in msg and "下一張已就緒" in msg
    (row,) = list_reviews(ws, "2330.TW")
    assert row["asof"] == first and row["phase"] == "未採納"
    assert row["items"][0]["class"] == R.UNVERIFIABLE
    ok = [{"band": [3, 1], "code": "AR", "action": "補上", "reason": "回落後明顯回升"}]
    assert "已記錄" in mcp_server.add_review(sid, "拉升中", "中", False, ok)  # the counter restarts


def test_show_writes_the_view_whole_and_refuses_without_touching_it(ws, monkeypatch):
    from vibe import viewer

    monkeypatch.setattr(viewer, "ensure_running", lambda ws, port: 8799)
    real = data.load_bars

    def load(symbol, start, end):  # a mistyped code has no bars
        if symbol == "2427X.TW":
            raise data.DataError("查無 2427X.TW 的日 K 資料。")
        return real(symbol, start, end)

    monkeypatch.setattr(market.source, "bars", load)
    out = mcp_server.show(
        "1101.tw", params={"BC.variant": "bearish_low"}, layers=["review", "chips"]
    )
    assert out.startswith("dashboard：http://127.0.0.1:8799/")
    assert "威科夫參數：BC 陰線低收變體：開啟" in out and "圖層：審查層、法人籌碼" in out
    assert "程式判定" not in out and "尚未套用策略（畫面只有 K 線）" in out
    view = viewer.read_view(ws)
    assert (view["symbol"], view["params"], view["layers"]) == (
        "1101.TW",
        {"BC.variant": "bearish_low"},
        ["review", "chips"],
    )
    for bad in (
        {"params": {"BC.variant": "bearish"}},
        {"params": {"SC.nope": 1}},
        {"layers": ["blind"]},
        {"start": "2015-1-1"},
        {"symbol": "2427X.TW"},
        {"params": {"phase.confirm": 0}},  # phase params must be positive integers
        {"params": {"phase.confirm": "abc"}},
        {"params": {"phase.exit": -1}},
    ):
        msg = mcp_server.show(**({"symbol": "2330.TW"} | bad))
        assert msg.startswith("錯誤") and "維持原狀" in msg, bad
        assert viewer.read_view(ws) == view  # unchanged: the page keeps what it shows
    mcp_server.show("2330.TW", params={"SC.vol_ratio20": 2.5})  # any accepted key passes whole
    later = viewer.read_view(ws)
    assert later["params"] == {"SC.vol_ratio20": 2.5} and later["rev"] > view["rev"]
    assert later["layers"] == []  # no layer by default


def test_end_to_end_in_a_clean_research_folder(ws, monkeypatch):
    """show("1101") → apply_strategy → save_strategy (a marker with a weekly cross) →
    add_indicator twice: the flow a new user follows (0.4.1)."""
    from vibe import viewer

    monkeypatch.setattr(viewer, "ensure_running", lambda ws, port: 8799)
    out = mcp_server.show("1101")
    assert "已顯示 1101.TW（台泥）" in out and "尚未套用策略（畫面只有 K 線）" in out
    assert "程式判定" not in out and viewer.read_view(ws)["symbol"] == "1101.TW"
    assert "〈gap〉v1（跳空缺口）・1101.TW（台泥）" in mcp_server.apply_strategy("gap")
    marker = {
        "name": "週線標記",
        "kind": "marker",
        "source": "口述",
        "rules": [
            {
                "name": "週 K 黃金交叉",
                "when": "Weekly(Mean($close,5) > Mean($close,20) AND Ref(Mean($close,5),1) <= Ref(Mean($close,20),1))",
            }
        ],
    }
    out = mcp_server.save_strategy("weekly", marker, "週 K 交叉")
    assert "標記（不評分、不計入試驗；全期 2015-01-01 至" in out and "週 K 黃金交叉（點）：" in out
    assert viewer.read_view(ws)["markers"] == ["weekly"]
    first = mcp_server.add_indicator(
        "MACD_H", "EMA($close,12) - EMA($close,26) - EMA(EMA($close,12) - EMA($close,26),9)"
    )
    assert first == "已存在 MACD_H@v1，內容相同，未新增版本。"  # the built-in, spelled out
    slower = "EMA($close,15) - EMA($close,30) - EMA(EMA($close,15) - EMA($close,30),9)"
    assert "這是 MACD_H 的新版本，與內建定義（MACD_H@v1）不同" in mcp_server.add_indicator(
        "MACD_H", slower
    )
    assert mcp_server.add_indicator("MACD_H", slower) == "已存在 MACD_H@v2，內容相同，未新增版本。"
    assert sorted(Repo.indicator_versions(ws)["MACD_H"]) == [1, 2]
    assert mcp_server.show("999999").startswith("錯誤：查無代號 999999；請以 search_stock")


def test_diagnose_and_fit_stretch_tools(ws, monkeypatch):
    from vibe import viewer

    monkeypatch.setattr(viewer, "ensure_running", lambda ws, port: 8799)
    mcp_server.show("2330", start="2015-01-01", end="2025-10-31")
    assert mcp_server.diagnose("2025-01-02", "2025-02-28").startswith("錯誤：目前沒有套用策略")
    mcp_server.apply_strategy("ma-phase")
    d = mcp_server.diagnose("2025-01-02", "2025-02-28")
    assert d.startswith("均線階段 v1・2330.TW（台積電）・2025-01-02 至 2025-02-27")
    assert "狀態：" in d and "規則「up」：" in d and "- ($close > Mean($close, 60))：成立 " in d
    note = "此區間含樣本外（自 "  # 1.0.0: a 2025 range reaches the out-of-sample: one line says so
    assert d.count("樣本外") == 1 and note in d.splitlines()[-1] and "波段" not in d
    f = mcp_server.fit_stretch("2025-04-09", "2025-07-31")
    assert "（上漲段）：比較 16 個初始策略。" in f and "涵蓋這段" in f and "樣本內誤判" in f
    assert f.count("樣本外") == 1 and note in f.splitlines()[-1]


def test_describe_and_diagnose_a_saved_marker(ws, monkeypatch):
    from vibe import viewer

    monkeypatch.setattr(viewer, "ensure_running", lambda ws, port: 8799)
    mcp_server.show("2330", start="2015-01-01", end="2025-10-31")
    d = mcp_server.describe("2025-04-09", "2025-07-31", ["2025-05-30"])
    assert d.startswith("2330.TW（台積電） 2025-04-09 至 2025-07-31：2 段（依指定日期切段）。")
    # 2025-05-30 was a holiday: a split date falls back to the trading day before it
    assert "| 1 | 2025-04-09 | 2025-05-29 |" in d and "| 2 | 2025-05-29 | 2025-07-31 |" in d
    assert "量比（÷ 起日前 40 根均量）" in d and "第 " in d and "百分位" in d
    assert "事後描述，不是訊號" in d and d.count("樣本外") == 1
    assert d.splitlines()[-1].startswith("此區間含樣本外（自 ")
    assert Repo.viewed_in(ws, "2330.TW", "2015-01-01", "2025-10-31") == [
        ("2025-04-09", "2025-07-31")
    ]
    assert "自動切段" in mcp_server.describe("2025-04-09", "2025-07-31")
    day = mcp_server.describe("2025-07-01", "2025-07-31", daily=True)
    assert "| 2025-07-31 |" in day and "乖離（收盤 ÷ MA20 − 1）" in day
    assert "最多" in mcp_server.describe("2024-01-02", "2025-07-31", daily=True)
    assert Repo.trials(ws) == 0  # read-only

    spec = {
        "name": "爆量",
        "kind": "marker",
        "source": "口述",
        "rules": [
            {"name": "爆量", "when": "$volume > 1.5 * Ref(Mean($volume, 20), 1) AND $close > $open"}
        ],
    }
    mcp_server.save_strategy("big-vol", spec, "量比 1.5 倍且收紅")
    g = mcp_server.diagnose("2025-04-09", "2025-07-31", name="big-vol")
    assert g.startswith("爆量 v1・2330.TW（台積電）") and "規則「爆量」：成立 " in g
    assert "- ($close > $open)：成立 " in g
    assert mcp_server.diagnose("2025-04-09", "2025-07-31", name="nope").startswith(
        "錯誤：研究資料夾沒有策略"
    )


def test_the_compare_tool_writes_the_table_the_summary_and_the_tab(ws):
    from vibe import strategies as S
    from vibe import viewer

    mcp_server.show("2330.TW")
    S.apply_starter(ws, "ma-cross")
    out = mcp_server.compare("ma-cross", ["2330.TW", "THIN.TW"], kind="screen")
    assert out.startswith("比較：〈ma-cross〉v1（") and "訊號命中（screen）・2 檔・樣本內" in out
    assert "摘要（工具計算）：\n- 差距為正：" in out
    assert "試驗次數：本次新增 2 次" in out
    assert viewer.read_view(ws)["tab"] == "compare"
    assert "〈ma-cross〉v1" in mcp_server.list_comparisons()
    assert mcp_server.compare("ma-cross", ["2330.TW"], kind="x").startswith("錯誤：kind")


def test_a_long_first_download_does_not_hold_show(ws, monkeypatch):
    """The first stock of a market downloads about two hundred MOPS pages (minutes). show used
    to wait for all of them without a word; now it answers and the page redraws when done."""
    import threading
    import time

    from vibe import viewer

    gate, calls = threading.Event(), []

    def slow(symbol, offline=False):
        calls.append(symbol)
        gate.wait(5)
        return {}, []

    monkeypatch.setattr(market.source, "monthly", slow)
    monkeypatch.setattr(market.source, "quarterly", lambda s, offline=False: ({}, []))
    monkeypatch.setattr(mcp_server, "PREFETCH_WAIT", 0.2)
    viewer.write_view(ws, "1101.TW", "2025-01-01", "2025-03-01", None, None)
    rev = viewer.read_view(ws)["rev"]
    t0 = time.monotonic()
    (line,) = mcp_server._fund_prefetch("1101.TW")
    (again,) = mcp_server._fund_prefetch("1101.TW")  # still running: no second download
    assert time.monotonic() - t0 < 2 and "下載中" in line and again == line
    gate.set()
    for _ in range(50):
        if viewer.read_view(ws)["rev"] != rev:
            break
        time.sleep(0.05)
    assert viewer.read_view(ws)["rev"] != rev  # the page redraws with the panes
    assert calls == ["1101.TW"]
