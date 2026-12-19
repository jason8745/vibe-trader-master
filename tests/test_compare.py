"""compare (0.7.0): one idea across stocks, the computed summary, trials, and read-only clicks."""

import json
from pathlib import Path

import pandas as pd
import pytest

from vibe import backtest as B
from vibe import compare as C
from vibe import market, viewer
from vibe import repository as Repo
from vibe import strategies as S
from vibe.viewer import payload as P

FIX = Path(__file__).parent / "fixtures"
END = "2026-11-27"
STOCKS = ["1101.TW", "2330.TW", "2368.TW"]


def fixture(sym):
    f = FIX / f"{sym}.csv"
    return pd.read_csv(
        f if f.exists() else FIX / "1101.TW.csv", index_col="date", parse_dates=["date"]
    )


@pytest.fixture
def ws(tmp_path, monkeypatch):
    cache = {}

    def load(sym, a, z):
        b = cache.setdefault(sym, fixture(sym))
        return b[(b.index >= a) & (b.index <= z)]

    monkeypatch.setattr(market.source, "bars", load)
    return tmp_path / "ws"


TWO = {
    "name": "突破與量",
    "kind": "signal",
    "source": "口述",
    "intent": "基準突破；加量能過濾。暫定。",
    "rules": [
        {"name": "基準突破", "direction": "up", "when": "$close > Ref(Max($high, 20), 1)"},
        {
            "name": "帶量突破",
            "direction": "up",
            "when": "$close > Ref(Max($high, 20), 1) AND $volume > 1.5 * Ref(Mean($volume, 20), 1)",
        },
    ],
    "exit": [{"name": "跌破均線", "when": "$close < Mean($close, 20)"}],
}


def lines(ws):
    return sum(len(Repo.results(ws, s["slug"])) for s in Repo.list_strategies(ws))


def test_a_screen_runs_each_stock_on_the_single_stock_path_and_counts_per_stock(ws):
    S.save(ws, "two", TWO, "v1")
    rec = C.run(ws, "two", 0, STOCKS, "screen", "full", END)
    assert [r["symbol"] for r in rec["rows"]] == STOCKS and rec["mode"] is None
    for r in rec["rows"]:
        single = Repo.latest(ws, "two", 1, r["symbol"], "in")["result"]["signals"]
        assert [x["n"] for x in r["rules"]] == [x["n"] for x in single]  # the same numbers
        assert r["total"]["disclosed"] == (r["total"]["n"] >= 10)
    shown = [r for r in rec["rows"] if r["total"]["disclosed"]]
    k = sum(r["total"]["edge"] > 0 for r in shown)
    gone = len(STOCKS) - len(shown)
    want = f"差距為正：{k}／{len(shown)}" + (
        f"（排除 {gone} 檔：次數未滿 10 次、無資料或拒絕）" if gone else ""
    )
    assert rec["summary"] == [want]
    assert rec["trials_added"] == 3 and rec["trials"] == {"two": 3}  # one per stock
    again = C.run(ws, "two", 1, STOCKS, "screen", "full", END)
    assert again["trials_added"] == 0 and again["summary"] == rec["summary"]
    assert Repo.trials(ws, "two") == 3


def test_against_rule_compares_each_other_rule_with_the_base_on_disclosed_stocks(ws):
    S.save(ws, "two", TWO, "v1")
    rec = C.run(ws, "two", 0, STOCKS, "screen", "full", END, against_rule="基準突破")
    both = []
    for r in rec["rows"]:
        a, b = r["rules"][1], r["rules"][0]
        if a["disclosed"] and b["disclosed"]:
            both.append(a["edge"] > b["edge"])
    line = rec["summary"][1]
    assert line.startswith(f"帶量突破 高於 基準突破：{sum(both)}／{len(both)}")
    assert rec["trials_added"] == 3  # nothing beyond the screen itself
    with pytest.raises(C.CompareError, match="擇一"):
        C.run(
            ws,
            "two",
            0,
            STOCKS,
            "screen",
            "full",
            END,
            against={"name": "two"},
            against_rule="基準突破",
        )
    with pytest.raises(C.CompareError, match="只用於 screen"):
        C.run(ws, "two", 0, STOCKS, "backtest", "full", END, against_rule="基準突破")
    with pytest.raises(C.CompareError, match="沒有名為"):
        C.run(ws, "two", 0, STOCKS, "screen", "full", END, against_rule="無此規則")


def test_a_backtest_comparison_reports_against_buy_and_hold_and_stores_each_run(ws):
    S.save(ws, "two", TWO, "v1")
    rec = C.run(ws, "two", 0, STOCKS, "backtest", "full", END)
    ok = rec["rows"]
    assert rec["summary"] == [
        f"總報酬高於買進持有：{sum(r['ret'] > r['bh_ret'] for r in ok)}／3",
        f"最大回撤小於買進持有：{sum(r['mdd'] > r['bh_mdd'] for r in ok)}／3",
    ]
    for r in ok:
        row = Repo.latest_backtest(ws, "two", 1, r["symbol"], "full", "in")
        curve = row["curve"]
        assert row["engine"] == B.ENGINE and row["result"]["strategy"]["ret"] == r["ret"]
        assert curve["dates"][0] == row["first_tradable"]
    assert rec["trials_added"] == 3
    assert C.run(ws, "two", 0, STOCKS, "backtest", "full", END)["trials_added"] == 0
    with pytest.raises(B.BacktestError, match="position"):  # refused before any stock runs
        C.run(ws, "two", 0, STOCKS, "backtest", "staged", END)


def test_against_a_second_strategy_on_the_same_rows(ws):
    S.save(ws, "two", TWO, "v1")
    base = TWO | {"rules": TWO["rules"][:1]}
    S.save(ws, "base", base, "v1")
    rec = C.run(
        ws, "two", 0, STOCKS, "backtest", "full", END, against={"name": "base", "version": 1}
    )
    other = {r["symbol"]: r for r in rec["against"]["rows"]}
    k = sum(r["ret"] > other[r["symbol"]]["ret"] for r in rec["rows"])
    assert rec["summary"][2] == f"總報酬高於 〈base〉v1：{k}／3"
    assert rec["trials"] == {"two": 3, "base": 3} and rec["trials_added"] == 6


def test_an_etf_or_a_financial_company_is_a_refused_row_not_a_failed_run(ws, mops):
    spec = TWO | {"rules": [{"name": "營收", "direction": "up", "when": "$rev_yoy > 0"}]}
    S.save(ws, "rev", spec, "v1")
    rec = C.run(ws, "rev", 0, ["0050", "2881.TW", "1101"], "screen", "full", END)
    by = {r["symbol"]: r for r in rec["rows"]}
    assert "ETF" in by["0050.TW"]["refused"] and "金融保險業" in by["2881.TW"]["refused"]
    assert "refused" not in by["1101.TW"]
    assert "排除" in rec["summary"][0]


def test_the_out_of_sample_stays_once_per_version_and_stock_through_compare(ws):
    doc = S.save(ws, "two", TWO, "v1")
    base = {
        "version": 1,
        "rules_hash": doc["rules_hash"],
        "symbol": "1101.TW",
        "oos_start": "2024-11-27",
    }
    Repo.append_result(ws, "two", base | {"sample": "out", "end": END})
    Repo.append_result(ws, "two", base | {"sample": "backtest", "mode": "full", "period": "out"})
    C.run(ws, "two", 0, STOCKS, "backtest", "full", END)
    C.run(ws, "two", 0, STOCKS, "screen", "full", END)
    assert all(r.get("period", "in") == "in" for r in Repo.results(ws, "two")[2:])  # in-sample only
    with pytest.raises(B.BacktestError, match="樣本外只能看一次"):
        S.backtest(ws, "two", 1, "1101.TW", END, "full", "out")
    with pytest.raises(S.StrategyError, match="樣本外只能檢視一次"):
        S.finalize(ws, "two", 1, "1101.TW", END)


def test_a_row_click_only_reads_and_shows_the_stored_backtest(ws):
    S.save(ws, "two", TWO, "v1")
    rec = C.run(ws, "two", 0, STOCKS, "backtest", "full", END)
    viewer.set_compare(ws, rec["file"])
    before, n = Repo.trials(ws), lines(ws)
    got = viewer.open_compare_row(ws, "2330.TW")
    assert got == {"symbol": "2330.TW", "tab": "backtest"}
    assert (Repo.trials(ws), lines(ws)) == (before, n)  # nothing ran
    view = viewer.read_view(ws)
    assert view["symbol"] == "2330.TW" and view["strategy"] == {"slug": "two", "version": 1}
    assert view["tab"] == "backtest"
    shown = viewer.read_backtest(ws, "2330.TW")
    assert shown["result"]["strategy"]["ret"] == rec["rows"][1]["ret"]
    with pytest.raises(ValueError, match="不在這張比較中"):
        viewer.open_compare_row(ws, "2317.TW")


def test_the_compare_and_empty_backtest_payloads_and_the_listing(ws):
    S.save(ws, "two", TWO, "v1")
    assert P.no_backtest(None) == {"none": "此股票尚未回測。"}
    rec = C.run(ws, "two", 0, STOCKS[:2], "backtest", "full", END)
    last = rec["rows"][1]
    row = Repo.latest_backtest(ws, "two", 1, last["symbol"], "full", "in")
    viewer.write_backtest(ws, last["symbol"], {"slug": "two", "name": "突破與量"} | row)
    none = P.no_backtest(viewer.latest_backtest_file(ws))["none"]
    assert none.startswith("此股票尚未回測。最近一次回測：") and "突破與量 v1・全進全出" in none
    page = P.compare_payload(C.read(ws, rec["file"]))
    assert page["summary"] == rec["summary"] and page["head"][:3] == ["股票", "總報酬", "買進持有"]
    assert "這次比較新增 2 次" in page["trials"]
    screen = C.run(ws, "two", 0, STOCKS[:2], "screen", "full", END)
    listing = C.listing(ws)
    assert {x["file"] for x in listing} == {rec["file"], screen["file"]}
    assert (
        json.loads((ws / ".vibe" / "compare" / screen["file"]).read_text("utf-8"))["kind"]
        == "screen"
    )


def test_refusals_need_no_data(ws):
    S.save(ws, "two", TWO, "v1")
    for kw, msg in (
        ({"kind": "x"}, "kind"),
        ({"kind": "backtest", "mode": "x"}, "mode"),
        ({"symbols": []}, "請列出"),
        ({"symbols": [f"{i}" for i in range(31)]}, "最多"),
    ):
        args = {"symbols": STOCKS, "kind": "screen", "mode": "full"} | kw
        with pytest.raises(C.CompareError, match=msg):
            C.run(ws, "two", 0, args["symbols"], args["kind"], args["mode"], END)
    S.apply_starter(ws, "ma-phase")
    with pytest.raises(C.CompareError, match="screen 只用於訊號類"):
        C.run(ws, "ma-phase", 0, STOCKS, "screen", "full", END)


def test_after_a_compare_backtest_the_stock_shows_its_stored_run_not_an_empty_tab(ws):
    S.save(ws, "two", TWO, "v1")
    rec = C.run(ws, "two", 0, STOCKS, "backtest", "full", END)
    viewer.write_view(ws, "2368.TW", "2015-01-01", END)  # shown directly, no row click
    assert viewer.read_backtest(ws, "2368.TW") is None
    got = Repo.stored_for(ws, "2368.TW", viewer.read_view(ws).get("strategy"))
    page = P.backtest_payload(got, stored=True)
    assert page and "none" not in page
    assert page["title"].startswith("突破與量 v1・全進全出")
    assert any("取自已存的回測紀錄" in x and "未重跑" in x for x in page["badges"])
    assert got["result"]["strategy"]["ret"] == rec["rows"][2]["ret"]
    srv = viewer.make_server(ws, 0)  # the page's own endpoint says the same
    import threading
    import urllib.request

    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        port = srv.server_address[1]
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/stock?symbol=2368.TW&start=2015-01-01&end={END}",
            headers={"X-Vibe": "1"},
        )
        body = json.loads(urllib.request.urlopen(req, timeout=30).read())
    finally:
        srv.shutdown()
    assert "none" not in body["backtest"] and body["backtest"]["title"].startswith("突破與量 v1")


def test_a_program_error_in_one_stock_raises_instead_of_becoming_a_refused_row(ws, monkeypatch):
    S.save(ws, "two", TWO, "v1")

    def broken(*a, **k):
        raise ValueError("operands could not be broadcast together")  # not a refusal

    monkeypatch.setattr(S, "test", broken)
    with pytest.raises(ValueError, match="broadcast"):
        C.run(ws, "two", 0, STOCKS, "screen", "full", END)


def test_the_tab_never_pairs_one_backtest_with_another_ones_curve(ws):
    """The curve store keeps the latest per version, stock, mode and period; a later backtest
    (or a compare row) with another end overwrites it, so the tab's older record must not take
    the newer curve (review of PR C)."""
    S.save(ws, "two", TWO, "v1")
    r1, c1 = S.backtest(ws, "two", 1, "2330.TW", "2025-06-30", "full", "in")
    viewer.write_backtest(ws, "2330.TW", {"slug": "two", "name": "突破與量"} | r1)
    assert viewer.read_backtest(ws, "2330.TW")["curve"] == c1
    r2, c2 = S.backtest(ws, "two", 1, "2330.TW", END, "full", "in")
    assert c2 != c1
    shown = viewer.read_backtest(ws, "2330.TW")
    pair = (shown["result"], shown["curve"]) if shown else None
    assert pair in (None, (r1["result"], c1), (r2["result"], c2))
    assert Repo.latest_backtest(ws, "two", 1, "2330.TW", "full", "in")["curve"] == c2
