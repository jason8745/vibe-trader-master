"""The dashboard: replay payload, server rules and the seen-date / blind-session flow."""

import json
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from conftest import view_at
from synthetic import cycle

from vibe import __version__, chips, data, machine, store, viewer
from vibe.patterns.wyckoff import HOLD, QUOTES, WYCKOFF
from vibe.viewer import payload as P

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = Path(__file__).parent / "fixtures" / "2330.TW.csv"
APP = (ROOT / "src" / "vibe" / "viewer" / "app.js").read_text(encoding="utf-8")


@pytest.fixture
def offline(monkeypatch):
    full = pd.read_csv(FIXTURE, index_col="date", parse_dates=["date"])

    def no_chips(*a, **k):
        raise chips.ChipsUnavailable("測試中不連線")

    monkeypatch.setattr(data, "load_bars", lambda s, a, b: full.loc[a:b])
    monkeypatch.setattr(chips, "institutional", no_chips)
    return full


def build(ws, bars):
    return P._build(ws, "2330.TW", bars, machine.run(bars, WYCKOFF, "2330.TW"))


@pytest.mark.slow
def test_replay_shows_only_what_was_known_at_t(tmp_path, offline):
    """The page filters one payload by t; that must equal labelling data[:t+1] (events, ranges,
    states, the volume profile and followup facts)."""
    full = build(tmp_path, offline)
    rng = np.random.default_rng(9)
    for t in sorted(
        {*rng.choice(np.arange(100, len(offline)), 25, replace=False), 1074, 1075, 1076, 1084}
    ):
        part = build(tmp_path, offline.iloc[: t + 1])
        assert view_at(full, int(t)) == view_at(part, int(t)), t


@pytest.mark.slow
def test_replay_on_the_synthetic_cycle_every_fifth_bar(tmp_path):
    bars, _ = cycle()
    full = P._build(tmp_path, "SYN", bars, machine.run(bars, WYCKOFF, "SYN"))
    for t in range(80, len(bars), 5):
        b = bars.iloc[: t + 1]
        assert view_at(full, t) == view_at(
            P._build(tmp_path, "SYN", b, machine.run(b, WYCKOFF, "SYN")), t
        ), t


def test_range_edges_appear_only_once_confirmed(tmp_path, offline):
    p = build(tmp_path, offline)
    i = p["dates"].index
    acc = next(r for r in p["ranges"] if r["kind"] == "accumulation")
    assert p["dates"][acc["top_i"]] == "2019-06-04"  # AR dated 06-03, confirmed 06-04
    assert view_at(p, i("2019-06-03"))["ranges"][1]["top"] is None
    assert view_at(p, i("2019-06-04"))["ranges"][1]["top"] == acc["top"]


def test_cards_quote_the_video_verbatim():
    doc = (ROOT / "docs" / "patterns" / "wyckoff.md").read_text(encoding="utf-8")
    assert set(QUOTES) == {e.code for e in WYCKOFF.events}
    for code, (at, quote) in QUOTES.items():
        assert f"- 概念：{quote}\n" in doc, code
        assert at in doc, code


def test_springpoc_card_has_its_own_profile_before_the_break(tmp_path, offline):
    from vibe import factors as F

    p = build(tmp_path, offline)
    e = next(e for e in p["events"] if e["code"] == "SpringPOC")
    (since,) = [
        r["start_i"]
        for r in p["ranges"]
        if r["start_i"] <= e["i"] <= (r["end_i"] or len(p["dates"]))
    ]
    edges, vol = F.profile_at(offline, since, e["i"])
    assert e["profile"]["rows"] == [round(float(x)) for x in vol]
    assert e["profile"]["caption"].startswith("POC ")


@pytest.fixture
def served(tmp_path, offline):
    ws = tmp_path / "ws"
    (ws / ".vibe").mkdir(parents=True)
    viewer._stock.cache_clear()
    srv = viewer.make_server(ws, 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield ws, srv.server_address[1]
    srv.shutdown()


def call(
    port, path, body=None, host=None, origin=None, ctype="application/json", xvibe=True, site=None
):
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", data=None if body is None else json.dumps(body).encode()
    )
    req.add_header("Host", host or f"127.0.0.1:{port}")
    if xvibe:
        req.add_header("X-Vibe", "1")
    if site:
        req.add_header("Sec-Fetch-Site", site)
    if body is not None:
        req.add_header("Content-Type", ctype)
    if origin:
        req.add_header("Origin", origin)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read() or b"null") if "json" in r.headers.get(
                "Content-Type", ""
            ) else r.read()
    except urllib.error.HTTPError as e:
        return e.code, None


Q = "/api/stock?symbol=2330.TW&start=2015-01-01&end=2025-10-31"
PERIOD = {"symbol": "2330.TW", "start": "2015-01-01", "end": "2025-10-31"}


def labelled(ws, symbol, start, end):
    """The view after label for this stock: the Wyckoff overlay is sent (0.4.4)."""
    viewer.write_view(ws, symbol, start, end)
    viewer.set_wyckoff(ws, symbol, True)


def test_blind_testing_and_the_seen_record_are_gone(served):
    ws, port = served
    labelled(ws, **PERIOD)
    code, full = call(port, Q)
    assert (
        code == 200 and full["events"] and "blind_profiles" not in full and "seen_until" not in full
    )
    for path in ("/api/gate", "/api/blind/bars", "/api/seen"):
        assert call(port, path.replace("/api/gate", Q.replace("/api/stock", "/api/gate")))[0] == 404
    for path in ("/api/blind/start", "/api/blind/reveal"):
        assert call(port, path, PERIOD)[0] == 404
    m = {
        "symbol": "2330.TW",
        "date": "2019-06-04",
        "kind": "is",
        "label": "ST",
        "quote": "量縮回測",
        "session_id": 1,
        "asof": "2019-06-05",
    }
    code, mark = call(port, "/api/marks", m)  # old blind fields are ignored
    assert code == 200 and mark["source"] == "dashboard"


def test_server_refuses_foreign_pages(served):
    _, port = served
    assert call(port, "/api/info", host="evil.example")[0] == 403
    mark = {
        "symbol": "2330.TW",
        "date": "2019-06-06",
        "kind": "action",
        "label": "buy",
        "quote": "",
    }
    assert call(port, "/api/marks", mark, origin="http://evil.example")[0] == 403
    assert call(port, "/api/marks", mark, ctype="text/plain")[0] == 403
    assert call(port, "/favicon.ico")[0] == 204
    # A foreign page's plain GET (an <img>, a link) carries the right Host but cannot add headers.
    assert call(port, Q, xvibe=False)[0] == 403
    assert call(port, Q, site="cross-site")[0] == 403
    assert call(port, "/")[0] == 200 and call(port, "/", xvibe=False)[0] == 200


def test_dashboard_marks(served):
    _, port = served
    code, g = call(
        port,
        "/api/marks",
        {"symbol": "2330.TW", "date": "2019-06-06", "kind": "action", "label": "buy", "quote": ""},
    )
    assert code == 200 and g["source"] == "dashboard" and g["quote"] == "（未填原話）"
    assert (
        call(
            port,
            "/api/marks",
            {
                "symbol": "2330.TW",
                "date": "2019-06-06",
                "kind": "maybe",
                "label": "x",
                "quote": "q",
            },
        )[0]
        == 400
    )


def test_the_page_has_no_blind_mode():
    html = (ROOT / "src" / "vibe" / "viewer" / "index.html").read_text(encoding="utf-8")
    for gone in ("blind", "/api/gate", "/api/seen", "reveal", "startBlind"):
        assert gone not in APP, gone
    assert "盲測" not in html and "盲測" not in APP


def test_page_formats_no_judgement_numbers():
    """Sentences and numbers come from the payload; the page only labels its own axes."""
    assert APP.count(".toFixed(") == APP.count("ponytail: axis labels") == 2
    assert not re.search(r"\b(hit_rate|base_rate|p_value)\b", APP)


def test_open_dashboard_returns_the_url(isolated, monkeypatch):
    from vibe import mcp_server, workspace

    workspace.open_workspace(str(isolated / "research"))
    monkeypatch.setattr(viewer, "ensure_running", lambda ws, port: 8799)
    monkeypatch.setattr(mcp_server.webbrowser, "open", lambda url: True)
    out = mcp_server.show("2330.tw", "2015-01-01", "2025-10-31", open=True)
    assert out.startswith("dashboard：http://127.0.0.1:8799/") and "\n已在預設瀏覽器開啟。\n" in out
    view = viewer.read_view(workspace.path())
    assert (view["symbol"], view["start"], view["end"]) == ("2330.TW", "2015-01-01", "2025-10-31")


def test_replay_profile_runs_from_the_range_start_to_the_bar_before_t(tmp_path, offline):
    from vibe import factors as F

    p = build(tmp_path, offline)
    acc = next(r for r in p["ranges"] if r["kind"] == "accumulation")
    for t in range(acc["start_i"] + 2, acc["closed_i"]):  # open until JAC is confirmed
        _, vol = F.profile_at(offline, acc["start_i"], t)
        assert p["profiles"][t]["rows"] == [round(float(x)) for x in vol], t
    assert acc["closed_i"] == acc["end_i"] + HOLD
    assert p["profiles"][acc["closed_i"]] is None  # markup from JAC's confirmation: no profile


def test_premise_exits_reach_the_page_and_replay_only_once_held(tmp_path, offline):
    plain = P.stock_payload(tmp_path, "2330.TW", "2015-01-01", "2025-10-31")
    assert plain["premise_exits"] == [] and plain["params"] == {}
    p = P.stock_payload(tmp_path, "2330.TW", "2015-01-01", "2025-10-31", {"premise.days": 10})
    bars = data.load_bars("2330.TW", "2015-01-01", "2025-10-31")
    lab = machine.run(bars, WYCKOFF, "2330.TW", {"premise.days": 10})
    assert [(p["dates"][x["i"]], x["reason"]) for x in p["premise_exits"]] == [
        (x["date"], x["reason"]) for x in lab.premise_exits
    ]
    first = p["premise_exits"][0]
    assert view_at(p, first["i"] - 1)["premise_exits"] == []
    assert view_at(p, first["i"])["premise_exits"] == [first["reason"]]
    assert p["states"][first["i"] + 1] == first["to"]  # the new state starts on the next bar


def test_the_review_layer_shows_beside_the_labels_from_its_review_point(tmp_path, offline):
    sess = store.start_review_session(
        tmp_path, "2330.TW", "2019-07-31", "2019-07-31", {}, ["2019-07-31"], "m-1", "1"
    )
    items = [
        {
            "class": "已驗證（單根條件）",
            "code": "SC",
            "action": "補上",
            "band": ["2019-05-28", "2019-05-30"],
            "anchor": "2019-05-28",
            "confirmed_on": "2019-05-30",
        },
        {
            "class": "衝突：依結構否決條件成立的程式事件",
            "code": "AR",
            "action": "否決",
            "band": ["2019-06-03", "2019-06-05"],
        },
    ]
    store.add_review(tmp_path, sess["id"], "2019-07-31", "吸籌區間", "中", True, items, "h")
    p = P.stock_payload(tmp_path, "2330.TW", "2015-01-01", "2025-10-31")
    plain = P.stock_payload(tmp_path / "other", "2330.TW", "2015-01-01", "2025-10-31")
    assert p["events"] == plain["events"]  # the program's labels are untouched
    i = p["dates"].index("2019-07-31")
    assert view_at(p, i - 1)["review"] == []
    assert view_at(p, i)["review"] == [("SC", items[0]["class"]), ("AR", items[1]["class"])]
    (verified,) = [x for x in p["review"] if x["anchor_i"] is not None]
    assert p["dates"][verified["anchor_i"]] == "2019-05-28"


def test_the_view_endpoint_follows_show_and_keeps_the_page_rules(served):
    ws, port = served
    assert call(port, "/api/view") == (200, {"version": __version__})  # no view yet
    viewer.write_view(ws, "2330.TW", "2015-01-01", "2025-10-31", {"premise.days": 10}, ["review"])
    code, v = call(port, "/api/view")
    assert code == 200 and v["symbol"] == "2330.TW" and v["layers"] == ["review"]
    assert call(port, "/api/view", xvibe=False)[0] == 403
    assert call(port, "/api/view", site="cross-site")[0] == 403
    assert call(port, "/api/view", origin="http://evil.example")[0] == 403
    assert call(port, "/api/view", host="evil.example")[0] == 403


def test_params_reach_the_payload_whole(served, monkeypatch):
    ws, port = served
    fix = pd.read_csv(
        Path(__file__).parent / "fixtures" / "1101.TW.csv", index_col="date", parse_dates=["date"]
    )
    monkeypatch.setattr(data, "load_bars", lambda s, a, b: fix.loc[a:b])
    labelled(ws, "1101.TW", "2015-01-01", "2026-11-27")
    q = "/api/stock?symbol=1101.TW&start=2015-01-01&end=2026-11-27"
    bc = lambda p: [e["date"] for e in p["events"] if e["code"] == "BC"]  # noqa: E731
    _, plain = call(port, q)
    _, var = call(port, q + "&params=" + urllib.parse.quote('{"BC.variant": "bearish_low"}'))
    assert "2026-08-28" not in bc(plain) and "2026-08-28" in bc(var)
    assert "option_labels" not in var and "applicability" not in var  # no header tags (0.3.4)
    code, _ = call(port, q + "&params=" + urllib.parse.quote('{"BC.variant": "x"}'))
    assert code == 400  # an unknown value is refused, not dropped


def test_option_labels_name_every_kind_of_param():
    assert P.option_labels({}) == ["預設定義"]
    assert P.option_labels({"premise.days": 10, "premise.atr": 1, "SC.vol_ratio20": 2.5}) == [
        "拋售高潮 vol_ratio20：2.5",
        "前提失效距均線：1 個 ATR",
        "前提失效：10 日",
    ]


def test_a_dashboard_of_another_version_is_not_reused(served, monkeypatch):
    from vibe import mcp_server

    ws, port = served
    assert viewer.ensure_running(ws, port) == port and viewer.other_version(port) is None
    info = viewer._info  # the running server stands in for a 0.2.0 one, which sent no version
    monkeypatch.setattr(viewer, "_info", lambda p: {"workspace": str(ws)} if p == port else info(p))
    new = viewer.ensure_running(ws, port)
    assert new != port and viewer.other_version(port) == "0.3.0 或更早" and viewer._serves(new, ws)
    monkeypatch.setattr(mcp_server, "VIEWER_PORT", port)
    assert mcp_server._dashboard(new) == (
        f"dashboard：http://127.0.0.1:{new}/\n"
        f"port {port} 已有 vibe 0.3.0 或更早 的 dashboard（本 session 為 {__version__}），"
        f"已改用 port {new}。若不再需要另一個版本，請關閉該 Claude Code session。"
    )
    assert mcp_server._dashboard(port) == f"dashboard：http://127.0.0.1:{port}/"


def test_the_page_says_what_to_do_before_any_stock_is_shown():
    html = (ROOT / "src" / "vibe" / "viewer" / "index.html").read_text(encoding="utf-8")
    home = re.search(r'<section id="v-home"[^>]*>(.*?)</section>', html, re.S)
    assert "hidden" not in home.group(0).split(">")[0]  # visible even if the script never runs
    text = home.group(1)
    assert "尚未選擇股票。" in text and "請在 Claude Code 中說，例如「看 2308」。" in text


def test_the_page_header_shows_the_plugin_version(served):
    _, port = served
    plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert call(port, "/api/info")[1]["version"] == plugin["version"] == __version__
    html = (ROOT / "src" / "vibe" / "viewer" / "index.html").read_text(encoding="utf-8")
    assert '<h1>vibe</h1><span class="ver" id="ver"' in html
    assert "$('#ver').textContent = 'v' + info.version" in APP


def test_the_band_and_status_follow_the_phase_layer(tmp_path, offline):
    from vibe import phase

    p = build(tmp_path, offline)
    ph = phase.run(offline)
    assert p["states"] == [P.PHASE_LAYER[s] for s in ph]
    assert set(p["states"]) <= {"up", "down", "none"}  # no 吸籌 or 派發 colour
    i = p["states"].index("none")
    assert p["status"][i].endswith("未判定方向") and "第" not in p["status"][i]
    j = p["states"].index("up")
    assert p["status"][j].endswith("位於拉升階段，第 1 個交易日")
    lab = machine.run(offline, WYCKOFF, "2330.TW")
    by = {e.id: e for e in lab.events}
    pos = {d.date().isoformat(): k for k, d in enumerate(offline.index)}
    direction = {e.code: e.direction for e in WYCKOFF.events}
    for e in p["events"]:  # the card: 看漲／看跌 and the phase on the confirmation bar
        assert e["dir"] == direction[e["code"]]
        assert e["phase_at"] == ph[pos[by[e["id"]].confirmed_on]]


def test_phase_params_and_the_ranges_layer_are_accepted():
    assert machine.check_params(WYCKOFF, {"phase.confirm": 5, "phase.exit": 2})
    assert P.option_labels({"phase.confirm": 5}) == ["階段確認：連續 5 根"]
    assert "ranges" in viewer.LAYERS and "ranges" not in viewer.DEFAULT_LAYERS
    assert "layer('ranges') && r.start_i <= t" in APP  # range boxes only with the layer
    assert "toggle('noprof', !layer('ranges'))" in APP  # so is the volume profile panel
    assert "if (!tgt || !tgt.p || !layer('ranges')) return" in APP  # and its POC line


def test_an_old_view_keeps_only_the_layers_that_still_exist(tmp_path):
    ws = tmp_path / "ws"
    viewer.view_path(ws).parent.mkdir(parents=True)
    viewer.view_path(ws).write_text(
        json.dumps({"symbol": "2330.TW", "layers": ["profile", "chips"], "rev": 1})
    )
    assert viewer.read_view(ws)["layers"] == ["chips"]  # 0.3.2 wrote "profile"


def test_a_tab_left_open_across_an_upgrade_reloads_itself():
    """0.3.4: the page polls /api/view, which names the server's version; a different version
    than the one it loaded with means the script in memory is stale."""
    assert "if (loadedVersion && v.version !== loadedVersion) return location.reload()" in APP
    assert "loadedVersion = info.version" in APP  # taken when the page loads, not from a poll
    html = (ROOT / "src" / "vibe" / "viewer" / "index.html").read_text(encoding="utf-8")
    for gone in ("app-pill", "適用性依據", 'id="opts"', "status-row"):
        assert gone not in html and gone not in APP, gone
    assert 'id="pending"' in html


def test_no_four_phase_names_are_left_in_the_page():
    """0.3.4: the steps are 拉升 and 下跌 in two equal columns; an event card names its direction
    (看漲／看跌), not a 吸籌 or 派發 phase. Event names themselves (派發後上衝回落) stay."""
    css = (ROOT / "src" / "vibe" / "viewer" / "app.css").read_text(encoding="utf-8")
    assert (
        "repeat(4," not in css and ".steps { display: grid; grid-template-columns: repeat(2," in css
    )
    assert "'吸籌'" not in APP and "'派發'" not in APP and "威科夫：" not in APP
    assert "const DIRN = { up: '看漲事件', down: '看跌事件' }" in APP


def test_the_strategy_reaches_the_page_as_totals_and_points_only(served, monkeypatch):
    from vibe import strategies as S

    ws, port = served
    fix = pd.read_csv(
        Path(__file__).parent / "fixtures" / "1101.TW.csv", index_col="date", parse_dates=["date"]
    )
    monkeypatch.setattr(data, "load_bars", lambda s, a, b: fix.loc[a:b])
    viewer.write_view(ws, "1101.TW", "2015-01-01", "2026-11-27")
    _, empty = call(port, "/api/stock?symbol=1101.TW&start=2015-01-01&end=2026-11-27")
    assert (
        empty["strategy"]["header"].endswith("尚未套用策略")
        and "可以對 Claude 說" in empty["strategy"]["say"]
    )
    S.apply_starter(ws, "big-candle")
    row = S.test(ws, "big-candle", 1, "1101.TW", "2026-11-27")
    viewer.write_view(
        ws, "1101.TW", "2015-01-01", "2026-11-27", strategy={"slug": "big-candle", "version": 1}
    )
    _, p = call(port, "/api/stock?symbol=1101.TW&start=2015-01-01&end=2026-11-27")
    st = p["strategy"]
    assert st["header"] == "台泥（1101）・大黑 K／大紅 K v1・測試完成"
    # the 策略 tab: the rules as saved, the intent and this strategy's versions (0.5.0)
    doc = S.load(ws, "big-candle", 1)
    assert json.loads(st["rules"]) == {"rules": doc["rules"]} and st["intent"] == doc["intent"]
    assert st["rule_rows"][0] == {
        "group": "進場",
        "name": doc["rules"][0]["name"],
        "tag": {"up": "看漲", "down": "看跌"}[doc["rules"][0]["direction"]],
        "formula": doc["rules"][0]["when"],
    }
    assert st["versions"] == [{"v": 1, "note": doc["note"]}]
    assert {c["label"] for c in st["score"]["cells"]} == {
        "命中",
        "平常",
        "差距（百分點）",
        "訊號次數",
    }
    assert (
        st["score"]["trials"] == "已試 1 次"
        and st["signals"]
        and set(st["signals"][0]) == {"i", "dir", "rule"}
    )
    text = json.dumps(p, ensure_ascii=False)
    assert '"leg' not in text and '"hit"' not in text  # no answer-key leg, no per-event hit
    _, hits = call(port, "/api/strategy/hits")
    days = [r.split("　")[0] for r in hits["rows"]]
    assert hits["rows"] and max(days) < row["oos_start"]  # in-sample only
    assert all(r.endswith(("命中", "未命中")) for r in hits["rows"])


def test_markers_choose_points_or_bands_and_six_at_most(served, monkeypatch):
    from vibe import strategies as S

    ws, port = served
    fix = pd.read_csv(
        Path(__file__).parent / "fixtures" / "1101.TW.csv", index_col="date", parse_dates=["date"]
    )
    monkeypatch.setattr(data, "load_bars", lambda s, a, b: fix.loc[a:b])
    rules = [
        {"name": "漲幅 > 5%", "when": "$close / Ref($close, 1) - 1 > 0.05"},
        {"name": "週 K 斜率 > 0", "when": "Weekly(Mean($close, 10) > Ref(Mean($close, 10), 1))"},
    ]
    spec = {
        "name": "觀察",
        "kind": "marker",
        "source": "口述",
        "intent": "標在圖上",
        "rules": rules,
    }
    S.save(ws, "obs", spec, "兩組")
    viewer.write_view(ws, "1101.TW", "2015-01-01", "2026-11-27", markers=["obs"])
    _, p = call(port, "/api/stock?symbol=1101.TW&start=2015-01-01&end=2026-11-27")
    a, b = p["strategy"]["markers"]
    assert (a["style"], b["style"]) == ("point", "band") and a["points"] and b["runs"]
    assert set(a) == {
        "name",
        "style",
        "color",
        "dir",
        "points",
        "runs",
        "bars",
        "count",
    }  # no score
    S.save(
        ws,
        "many",
        spec | {"rules": [r | {"name": f"{r['name']}{k}"} for k in range(3) for r in rules]},
        "六組",
    )
    with pytest.raises(ValueError, match="最多同時顯示 6 組"):
        viewer.write_view(ws, "1101.TW", "2015-01-01", "2026-11-27", markers=["obs", "many"])


def test_the_page_has_no_action_buttons_outside_the_log_tab():
    """The rail's tabs only navigate (0.5.0); every other button sits in the 紀錄 tab."""
    html = (ROOT / "src" / "vibe" / "viewer" / "index.html").read_text(encoding="utf-8")
    rest = re.sub(r'<nav class="rail".*?</nav>', "", html, flags=re.S)
    assert "<button" in rest and rest.index("<button") > rest.index('id="extra"')
    assert "實驗紀錄" not in html and "t-exp" not in html and "/api/experiments" not in APP


def test_an_empty_start_draws_no_band_and_markers_carry_no_text():
    """Until a phase strategy is applied the page shows candles only; signal and marker points
    have no text on the chart (names on hover, the legend explains them)."""
    assert "const bandOn = !!(P.strategy && P.strategy.band)" in APP
    assert "$('#sub').textContent = SP.band ? P.status[t] : ''" in APP
    assert (
        "text: x.rule" not in APP and "全期 ${m.style === 'band'" in APP and "${m.count} 次" in APP
    )
    assert "subscribeCrosshairMove" in APP


def test_the_split_words_come_from_the_result_not_the_band_on_screen(served, monkeypatch):
    from vibe import strategies as S

    ws, port = served
    fix = pd.read_csv(
        Path(__file__).parent / "fixtures" / "1101.TW.csv", index_col="date", parse_dates=["date"]
    )
    monkeypatch.setattr(data, "load_bars", lambda s, a, b: fix.loc[a:b])
    S.apply_starter(ws, "gap")
    S.apply_starter(ws, "donchian-phase")
    S.test(ws, "gap", 1, "1101.TW", "2026-11-27")  # split by the phase layer
    viewer.write_view(
        ws,
        "1101.TW",
        "2015-01-01",
        "2026-11-27",
        strategy={"slug": "gap", "version": 1},
        phase={"slug": "donchian-phase", "version": 1},  # applied afterwards
    )
    q = "/api/stock?symbol=1101.TW&start=2015-01-01&end=2026-11-27"
    _, p = call(port, q)
    assert p["strategy"]["split"] == "依均線階段分列" and p["strategy"]["band"] == "唐奇安 20 日 v1"
    S.test(ws, "gap", 1, "1101.TW", "2026-11-27", split=("donchian-phase", 1))
    viewer._stock.cache_clear()
    _, p = call(port, q)
    assert p["strategy"]["split"] == "依「唐奇安 20 日 v1」分列"


def test_a_weekly_cross_is_one_point_on_the_monday_after_the_friday_close(tmp_path, monkeypatch):
    """Hand-made: the week of 2025-08-04 closes on Friday 08-08 with MA(1) above MA(2) for the
    first time, so the cross shows once, on Monday 08-11, never on the days of its own week."""
    from vibe import strategies as S

    days = pd.bdate_range("2025-06-02", "2025-09-26")
    c = np.where(days < pd.Timestamp("2025-08-04"), 100.0, 120.0)
    c[days < pd.Timestamp("2025-07-07")] = 110.0  # weekly closes fall, then jump in early August
    bars = pd.DataFrame({"open": c, "high": c, "low": c, "close": c, "volume": 1.0}, index=days)
    cross = (
        "Weekly(Mean($close,1) > Mean($close,2) AND Ref(Mean($close,1),1) <= Ref(Mean($close,2),1))"
    )
    spec = {
        "name": "週 K",
        "kind": "marker",
        "source": "口述",
        "rules": [{"name": "週 K 交叉", "when": cross}],
    }
    S.save(tmp_path, "wk", spec, "auto")
    (m,) = P._markers(tmp_path, ["wk"], bars, "1101.TW")
    assert m["style"] == "point" and m["count"] == 1
    assert [days[i].date().isoformat() for i in m["points"]] == ["2025-08-11"]
    assert m["bars"] == 5  # held all week on daily bars, drawn once


def test_annotate_then_show_then_replace(served, monkeypatch):
    """0.4.4: callouts numbered as the reply, no Wyckoff overlay unless asked, a new set clears."""
    from vibe import mcp_server, workspace

    ws, port = served
    workspace.open_workspace(str(ws))
    monkeypatch.setattr(viewer, "ensure_running", lambda ws, port: port)
    mcp_server.show("2330", start="2015-01-01", end="2025-10-31")
    rev = viewer.read_view(ws)["rev"]
    out = mcp_server.annotate(
        [
            {"date": "2025-04-09", "title": "反轉日", "note": "量比 2.40"},
            {"start": "2025-06-02", "end": "2025-06-13", "title": "量縮整理"},
        ]
    )
    assert out.splitlines() == [
        "已標註 2330.TW（台積電） 2 項（取代先前的標註）：",
        "① 2025-04-09　反轉日：量比 2.40",
        "② 2025-06-02 至 2025-06-13　量縮整理",
    ]
    assert viewer.read_view(ws)["rev"] != rev  # the page redraws
    mcp_server.show("2330", start="2015-01-01", end="2025-10-31")
    _, p = call(port, "/api/stock?symbol=2330.TW&start=2015-01-01&end=2025-10-31")
    d = p["dates"]
    one, two = p["notes"]
    assert (one["n"], d[one["i"]], one["j"], one["title"]) == (1, "2025-04-09", None, "反轉日")
    assert (two["n"], d[two["i"]], d[two["j"]]) == (2, "2025-06-02", "2025-06-13")
    assert viewer.read_view(ws)["layers"] == []  # no trading ranges, no 失效 squares
    assert not p["strategy"].get("wyckoff") and p["strategy"]["markers"] == []
    assert len(p["sd20"]) == len(d) == len(p["sd20_p95"])

    out = mcp_server.annotate([{"date": "2025-07-31", "title": "收在高檔"}])
    assert out.splitlines()[1] == "① 2025-07-31　收在高檔"
    _, p = call(port, "/api/stock?symbol=2330.TW&start=2015-01-01&end=2025-10-31")
    assert [a["title"] for a in p["notes"]] == ["收在高檔"]
    mcp_server.annotate([{"date": "2025-08-04", "title": "再一項"}], replace=False)
    assert len(viewer.read_notes(ws, "2330.TW")) == 2
    assert mcp_server.annotate([{"date": "2025-08-02", "title": "週六"}]) == (
        "錯誤：「週六」的 2025-08-02 不是目前顯示期間內的交易日。"
    )
    assert mcp_server.annotate([{"note": "沒有標題"}]).startswith("錯誤：每一項都要有 title")


def test_sd20_reference_line_is_causal(tmp_path, offline):
    p = build(tmp_path, offline)
    t = 1500
    part = build(tmp_path, offline.iloc[: t + 1])
    assert p["sd20_p95"][: t + 1] == part["sd20_p95"] and p["sd20"][: t + 1] == part["sd20"]


def test_wyckoff_overlay_is_drawn_only_after_label(served, monkeypatch):
    """0.4.4: events and ranges reach the page only after label for the stock shown, in this
    process; annotate (replace), another stock and a restart clear it."""
    from vibe import mcp_server, workspace

    ws, port = served
    mcp_server.forget_labels()
    workspace.open_workspace(str(ws))
    monkeypatch.setattr(viewer, "ensure_running", lambda ws, port: port)
    url = "/api/stock?symbol=2330.TW&start=2015-01-01&end=2025-10-31"

    def overlay():
        _, p = call(port, url)
        return bool(p["events"] or p["ranges"] or p["premise_exits"] or any(p["profiles"]))

    def label():
        mcp_server.label("2330.TW", "2015-01-01", "2025-10-31")
        assert viewer.read_view(ws)["wyckoff"]

    mcp_server.show("2330", start="2015-01-01", end="2025-10-31")
    assert not overlay()
    refused = mcp_server.show("2330", start="2015-01-01", end="2025-10-31", layers=["ranges"])
    assert refused.startswith("錯誤：交易區間圖層屬於威科夫標記")
    label()
    assert overlay()
    mcp_server.show("2330", start="2015-01-01", end="2025-10-31", layers=["ranges"])
    assert viewer.read_view(ws)["layers"] == ["ranges"] and overlay()

    mcp_server.annotate([{"date": "2025-04-09", "title": "反轉日"}])  # replace: a new analysis
    assert not overlay() and viewer.read_view(ws)["layers"] == []
    label()
    mcp_server.annotate([{"date": "2025-04-10", "title": "加一項"}], replace=False)
    assert overlay()

    mcp_server.show("1101", start="2015-01-01", end="2025-10-31")  # another stock
    mcp_server.show("2330", start="2015-01-01", end="2025-10-31")
    assert not overlay()
    mcp_server.show("1101", start="2015-01-01", end="2025-10-31")
    mcp_server.label("2330.TW", "2015-01-01", "2025-10-31")  # labelled while 1101 is shown
    assert not viewer.read_view(ws)["wyckoff"]
    # 1.0.0: the overlay lives in view.json, so a label counts for the stock shown only
    refused = mcp_server.show("2330", start="2015-01-01", end="2025-10-31", layers=["ranges"])
    assert refused.startswith("錯誤：交易區間圖層屬於威科夫標記")
    mcp_server.show("2330", start="2015-01-01", end="2025-10-31")
    assert not overlay()
    label()
    assert overlay()
    mcp_server.forget_labels()  # what a new server process does first
    assert not overlay()


def test_another_stock_starts_clean(served, monkeypatch):
    from vibe import mcp_server, workspace

    ws, port = served
    workspace.open_workspace(str(ws))
    monkeypatch.setattr(viewer, "ensure_running", lambda ws, port: port)
    mcp_server.show("2330", start="2015-01-01", end="2025-10-31")
    mcp_server.apply_strategy("ma-phase")
    spec = {
        "name": "爆量",
        "kind": "marker",
        "source": "口述",
        "rules": [{"name": "爆量", "when": "$volume > 2 * Ref(Mean($volume, 20), 1)"}],
    }
    mcp_server.save_strategy("big", spec, "兩倍量")
    mcp_server.annotate([{"date": "2025-04-09", "title": "反轉日"}])
    v = viewer.read_view(ws)
    assert v["strategy"] and v["phase"] and v["markers"] == ["big"]
    mcp_server.show("2330", start="2015-01-01", end="2025-10-31")  # the same stock keeps them
    assert viewer.read_view(ws)["markers"] == ["big"]

    out = mcp_server.show("1101", start="2015-01-01", end="2025-10-31")
    v = viewer.read_view(ws)
    assert (v["strategy"], v["phase"], v["markers"]) == (None, None, [])
    assert "尚未套用策略" in out
    _, p = call(port, "/api/stock?symbol=1101.TW&start=2015-01-01&end=2025-10-31")
    assert p["strategy"]["kind"] is None and p["strategy"]["markers"] == [] and p["notes"] == []
    mcp_server.show("2330", start="2015-01-01", end="2025-10-31")
    assert viewer.read_view(ws)["strategy"] is None  # cleared, not parked
    assert [n["title"] for n in viewer.read_notes(ws, "2330.TW")] == ["反轉日"]  # kept per stock


def test_no_text_is_drawn_on_the_chart():
    """0.4.4: only annotate's numbers are text on the chart; every marker name or state is on
    hover, and each layer has its own shape."""
    body = APP[APP.index("function markers() {") : APP.index("\nconst pointGroups")]
    assert "text" not in body and "tip:" not in body
    assert "setMarkers([...dots, ...ev]" in body  # the only chart markers: no text field
    for tip in ("交易區間失效", "前提失效", "審查：已驗證", "審查：", "使用者標記"):
        assert tip in body
    shapes = re.findall(r"put\([^,]+, '([\w-]+)'", body)
    assert sorted(set(shapes)) == ["cross", "diamond", "diamond-o", "ring", "tri-o"]
    draw = APP[APP.index("function drawOverlay") : APP.index("function notesList")]
    assert draw.count("fillText(") == 1  # the annotation number


# 0.5.0 PR A: four tabs in a left rail; the last tool picks the tab.
PANELS = {
    "chart": ("main-chart", "prof", "tracks", "c-sd", "legend", "detail", "notes"),
    "strategy": ("strat", "score", "hits"),
    "backtest": ("bt",),
    "compare": ("cmp", "cmp-body", "cmp-rows"),
    "log": ("r-play", "r-t", "marks-g", "card"),
}


def test_every_region_sits_in_its_tab():
    html = (ROOT / "src" / "vibe" / "viewer" / "index.html").read_text(encoding="utf-8")
    tabs = re.findall(r'role="tab" id="t-(\w+)" data-tab="\1"', html)
    assert tabs == ["chart", "strategy", "backtest", "compare", "log"] == list(viewer.TABS)
    for tab, ids in PANELS.items():
        body = re.search(rf'data-panel="{tab}".*?(?=<div class="tabpanel"|</section>)', html, re.S)
        for i in ids:
            assert f'id="{i}"' in body.group(0), (tab, i)
    assert "尚未回測。在 CLI 說「跑回測」。" in html
    assert 'id="feed"' not in html and "活動紀錄" not in html  # 0.6.0: removed
    for k in viewer.TABS:  # the address keeps the tab across a reload
        assert f"'{k}'" in APP
    assert "history.replaceState(null, '', '#' + k)" in APP
    assert "v.tab_rev === prev.tab_rev" in APP  # every tool action switches, same tab or not


def test_each_tool_brings_its_tab_forward():
    from vibe import mcp_server as M

    assert M.TABS == {
        "show": "chart",
        "annotate": "chart",
        "label": "chart",
        "describe": "chart",
        "diagnose": "chart",
        "apply_strategy": "strategy",
        "save_strategy": "strategy",
        "finalize_strategy": "strategy",
        "fit_stretch": "strategy",
        "backtest": "backtest",
        "compare": "compare",
        "add_mark": "log",
        "resolve_marks": "log",
    }
    src = (ROOT / "src" / "vibe" / "mcp_server.py").read_text(encoding="utf-8")
    for tool in M.TABS:
        assert f'_tab("{tool}")' in src, tool


def test_tools_write_the_tab_into_the_view(tmp_path, monkeypatch, offline):
    from vibe import mcp_server as M
    from vibe import workspace

    ws = tmp_path / "research"
    workspace.open_workspace(str(ws))
    monkeypatch.setattr(viewer, "ensure_running", lambda w, p: 0)
    monkeypatch.setattr("vibe.data.load_bars", lambda *a, **k: offline)
    viewer.set_tab(ws, "log")  # nothing shown yet: nothing to write
    assert viewer.read_view(ws) == {}
    M.show("2330.TW", end="2024-12-31")
    v1 = viewer.read_view(ws)
    assert v1["tab"] == "chart" and v1["fresh"] == []
    M.show("2330.TW", end="2024-12-31")  # the same tab again still advances: the page switches
    assert viewer.read_view(ws)["tab_rev"] == v1["tab_rev"] + 1
    M.add_mark("2330.TW", offline.index[100].date().isoformat(), "action", "buy", "這裡買")
    assert viewer.read_view(ws)["tab"] == "log" and viewer.read_view(ws)["fresh"] == ["chart"]
    M.show("2330.TW", end="2024-12-31")  # a view write keeps the tab until set_tab
    assert viewer.read_view(ws)["tab"] == "chart"
    with pytest.raises(ValueError):
        viewer.set_tab(ws, "nope")


def test_rule_rows_read_as_name_tag_formula():
    from vibe import strategies as S

    ph = S.STARTERS["ma-phase"] | {"kind": "phase"}
    rows = P.rule_rows(ph)
    assert [r["name"] for r in rows] == ["拉升", "下跌", "離開拉升", "離開下跌"]
    assert rows[0]["tag"] == "連續 3 根" and rows[0]["formula"] == ph["rules"]["up"]
    sig = {
        "kind": "signal",
        "rules": [{"name": "突破", "direction": "up", "when": "$close > 1"}],
        "exit": [{"name": "跌破", "when": "$close < 1"}, {"stop_pct": 8}],
        "position": [{"name": "加碼", "when": "$close > 2", "weight": 0.5}],
    }
    assert [(r["group"], r["name"], r["tag"]) for r in P.rule_rows(sig)] == [
        ("進場", "突破", "看漲"),
        ("出場", "跌破", "出場"),
        ("出場", "停損", "8%"),
        ("部位", "加碼", "權重 50%・每筆交易限觸發一次"),
    ]


def test_the_fundamental_panes_follow_the_taiwan_colors_and_cut_at_the_replay_bar():
    html = (ROOT / "src" / "vibe" / "viewer" / "index.html").read_text(encoding="utf-8")
    body = re.search(r'data-panel="chart".*?(?=<div class="tabpanel")', html, re.S).group(0)
    for i in ("fund", "fund-strip", "c-fund", "c-margin", "fund-tip", "margin-tip"):
        assert f'id="{i}"' in body, i  # in the chart tab
    assert "正為紅、負為綠，與 K 線相同" in html
    assert "x.yoy >= 0 ? up : dn" in APP and "up = css('--up'), dn = css('--down')" in APP
    assert "momS.applyOptions({ color: mu })" in APP  # MoM neutral
    assert "gmS.applyOptions({ color: css('--fg') }); opmS.applyOptions({ color: mu })" in APP
    assert "圓點為可見日" in html
    assert "x.i <= t" in APP and "i <= t ? ['rev', 'q']" in APP  # marks and hover never pass t
