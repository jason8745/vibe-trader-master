"""Local strategies (docs/spec.md section 16.3): versions, snapshots, hashes, trials, scoring."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from vibe import formula as Fm
from vibe import market, phase
from vibe import repository as Repo
from vibe import strategies as S

FIX = Path(__file__).parent / "fixtures"
END = "2026-11-27"


def fixture(symbol):
    return pd.read_csv(FIX / f"{symbol}.csv", index_col="date", parse_dates=["date"])


SEEN: list[str] = []  # the end date of every load


@pytest.fixture
def ws(tmp_path, monkeypatch):
    SEEN.clear()

    def load(symbol, start, end):
        SEEN.append(end)
        return fixture(symbol).loc[start:end]

    monkeypatch.setattr(market.source, "bars", load)
    return tmp_path


SPEC = {
    "name": "量增上漲",
    "kind": "signal",
    "source": "口述",
    "intent": "漲幅 > 5% 且量大於前 5 日均量 1.5 倍（暫定）→ 看漲",
    "rules": [
        {
            "name": "量增長紅",
            "direction": "up",
            "when": "$close / Ref($close, 1) - 1 > 0.05 AND $volume > 1.5 * Ref(Mean($volume, 5), 1)",
        }
    ],
}


@pytest.mark.parametrize("symbol", ["1101.TW", "2330.TW"])
def test_the_ma_phase_starter_is_the_phase_layer_bar_for_bar(ws, symbol):
    doc = S.apply_starter(ws, "ma-phase")
    b = fixture(symbol)
    assert S.phase_states(doc, b) == phase.run(b)


def test_versions_are_only_ever_added(ws):
    v1 = S.save(ws, "vol-up", SPEC, "第一版")
    assert v1["version"] == 1 and (ws / "strategies" / "vol-up" / "v1.json").exists()
    v2 = S.save(ws, "vol-up", SPEC | {"intent": "改寫說明"}, "只改說明")
    assert v2["version"] == 2 and Repo.load(ws, "vol-up", 1)["intent"] == SPEC["intent"]
    with pytest.raises(FileExistsError):
        Repo._write_once(ws / "strategies" / "vol-up" / "v1.json", {})
    with pytest.raises(S.StrategyError, match="note"):
        S.save(ws, "vol-up", SPEC, " ")
    stored = json.loads((ws / "strategies" / "vol-up" / "v1.json").read_text("utf-8"))
    assert "results" not in stored and set(stored) >= {"snapshot", "rules_hash", "indicators"}


@pytest.mark.parametrize(
    "change, msg",
    [
        ({"kind": "trade"}, "kind"),
        ({"rules": [{"name": "x", "direction": "sideways", "when": "$close > 1"}]}, "direction"),
        ({"rules": [{"name": "x", "direction": "up", "when": "Rank($close)"}]}, "不支援"),
        ({"rules": [{"name": "x", "direction": "up", "when": "Ref($close, -1) > 0"}]}, "非負整數"),
        ({"rules": [{"name": "w", "when": {"component": "elliott"}}]}, "wyckoff"),
        ({"source": ""}, "source"),
    ],
)
def test_bad_strategies_are_refused_before_anything_is_written(ws, change, msg):
    with pytest.raises((S.StrategyError, Fm.FormulaError), match=msg):
        S.save(ws, "bad", SPEC | change, "試試")
    assert not Repo.versions(ws, "bad")


def test_the_hash_ignores_names_and_follows_the_expanded_formula(ws):
    a = S.save(ws, "a", SPEC, "一")
    renamed = SPEC | {"rules": [SPEC["rules"][0] | {"name": "另一個名字"}]}
    assert S.save(ws, "b", renamed, "二")["rules_hash"] == a["rules_hash"]
    S.add_indicator(ws, "VOL5", "Ref(Mean($volume, 5), 1)", "口述", "前 5 日均量")
    by_name = SPEC | {
        "rules": [
            SPEC["rules"][0]
            | {"when": "$close / Ref($close, 1) - 1 > 0.05 AND $volume > 1.5 * VOL5"}
        ]
    }
    assert S.save(ws, "c", by_name, "三")["rules_hash"] == a["rules_hash"]
    tighter = SPEC | {
        "rules": [SPEC["rules"][0] | {"when": SPEC["rules"][0]["when"].replace("0.05", "0.07")}]
    }
    assert S.save(ws, "d", tighter, "四")["rules_hash"] != a["rules_hash"]


def test_indicator_versions_are_pinned_and_snapshotted(ws):
    assert S.add_indicator(ws, "KD9_K", "EMA(RSV9, 3)", "口述", "較快的 K") == ("KD9_K@v2", True)
    assert S.add_indicator(ws, "KD9_K", "EMA( RSV9,3 )") == ("KD9_K@v2", False)  # the same formula
    old = S.save(
        ws,
        "kd",
        SPEC | {"rules": [{"name": "超賣", "direction": "up", "when": "KD9_K@v1 < 0.2"}]},
        "固定 v1",
    )
    new = S.save(
        ws,
        "kd",
        SPEC | {"rules": [{"name": "超賣", "direction": "up", "when": "KD9_K < 0.2"}]},
        "最新",
    )
    assert old["indicators"] == {"KD9_K@v1": "KD9_K@v1"} and new["indicators"] == {
        "KD9_K": "KD9_K@v2"
    }
    assert "EMA(" in old["snapshot"]["超賣"] and ", 5)" in old["snapshot"]["超賣"]
    assert ", 3)" in new["snapshot"]["超賣"]
    S.add_indicator(ws, "KD9_K", "EMA(RSV9, 7)", "口述", "更慢")  # v3 changes no saved version
    assert Repo.load(ws, "kd", 2)["snapshot"] == new["snapshot"]
    with pytest.raises(Fm.FormulaError, match="不能是"):
        S.add_indicator(ws, "Mean", "$close")


def test_a_signal_is_a_false_to_true_day_only():
    assert S.signal_days(pd.Series([np.nan, np.nan, 1, 1, 0, 1])).tolist() == [5]
    # a NaN mid-way: the recovery is no crossing; the next False → True is
    assert S.signal_days(pd.Series([0, 1, np.nan, 1, 1, 0, 1])).tolist() == [1, 6]


def test_in_sample_loads_nothing_after_its_last_day_and_trials_count_hashes_per_stock(ws):
    S.save(ws, "vol-up", SPEC, "第一版")
    r = S.test(ws, "vol-up", 1, "1101.TW", END)
    assert SEEN == ["2024-11-26"] and r["oos_start"] == "2024-11-27"
    assert (r["start"], r["end"], r["symbol"]) == ("2015-01-01", "2024-11-26", "1101.TW")
    assert (r["trials"], r["trials_total"]) == (1, 1)
    # 0.7.0: one trial per stock looked at
    assert S.test(ws, "vol-up", 1, "2330.TW", END)["trials"] == 2
    S.save(ws, "vol-up", SPEC | {"intent": "同規則"}, "改說明")
    assert S.test(ws, "vol-up", 2, "1101.TW", END)["trials"] == 2  # same hash, same stock
    S.apply_starter(ws, "gap")
    assert S.test(ws, "gap", 1, "1101.TW", END)["trials_total"] == 3
    lines = (ws / "strategies" / "vol-up" / "results.jsonl").read_text("utf-8").splitlines()
    assert len(lines) == 3 and all("snapshot" in json.loads(x) for x in lines)


def test_garbage_after_the_cut_leaves_the_in_sample_result_unchanged(ws, monkeypatch):
    S.save(ws, "vol-up", SPEC, "第一版")
    a = S.test(ws, "vol-up", 1, "1101.TW", END)["result"]
    full = fixture("1101.TW")
    late = full.index >= "2024-11-27"
    full.loc[late, ["open", "high", "low", "close"]] *= 3.0
    monkeypatch.setattr(market.source, "bars", lambda s, a_, b_: full.loc[a_:b_])
    assert S.test(ws, "vol-up", 1, "1101.TW", END)["result"] == a


def test_finalize_once_per_version_and_stock(ws):
    S.apply_starter(ws, "ma-cross")
    with pytest.raises(S.StrategyError, match="尚未"):
        S.finalize(ws, "ma-cross", 1, "1101.TW", END)
    S.test(ws, "ma-cross", 1, "1101.TW", END)
    out = S.finalize(ws, "ma-cross", 1, "1101.TW", END)
    assert out["sample"] == "out" and out["notes"] == []
    with pytest.raises(S.StrategyError, match="只能檢視一次"):
        S.finalize(ws, "ma-cross", 1, "1101.TW", END)
    S.apply_starter(ws, "gap")
    S.test(ws, "gap", 1, "1101.TW", END)
    assert S.finalize(ws, "gap", 1, "1101.TW", END)["notes"] == [
        "樣本外已於〈ma-cross〉v1 定稿時檢視"
    ]


def test_the_wyckoff_component_signals_on_confirmed_on(ws):
    from vibe import machine
    from vibe.patterns.wyckoff import WYCKOFF

    S.apply_starter(ws, "wyckoff")
    b = fixture("1101.TW").loc[:"2024-11-26"]
    doc = Repo.load(ws, "wyckoff")
    sigs = {label: days for label, _, days in S._signals(doc, b, "1101.TW")}
    lab = machine.run(b, WYCKOFF, "1101.TW")
    pos = {d.date().isoformat(): i for i, d in enumerate(b.index)}
    sow = sorted(pos[e.confirmed_on] for e in lab.events if e.code == "SOW")
    assert sigs["威科夫事件・SOW"].tolist() == sow and "威科夫事件・AR" not in sigs


def test_markers_count_bars_and_are_never_a_trial(ws):
    marker = {
        "name": "觀察",
        "kind": "marker",
        "source": "口述",
        "intent": "漲幅 > 5%",
        "rules": [
            {"name": "漲幅 > 5%", "when": "$close / Ref($close, 1) - 1 > 0.05", "style": "point"}
        ],
    }
    S.save(ws, "marks", marker, "第一版")
    r = S.test(ws, "marks", 1, "1101.TW", END)
    m = r["result"]["markers"][0]
    assert m["rule"] == "漲幅 > 5%" and m["bars"] > 0 and m["count"] <= m["bars"]
    assert "trials" not in r and Repo.trials(ws) == 0
    with pytest.raises(S.StrategyError, match="不評分"):
        S.finalize(ws, "marks", 1, "1101.TW", END)


@pytest.mark.slow
def test_every_starter_saves_runs_and_passes_the_truncation_check(ws):
    for key in S.STARTERS:
        S.apply_starter(ws, key)
        r = S.test(ws, key, 1, "1101.TW", END)
        assert r["result"], key
    assert Repo.trials(ws) == len(S.STARTERS)


def test_every_indicator_and_starter_is_documented():
    from vibe.indicators import BUILTIN

    doc = (Path(__file__).resolve().parents[1] / "docs" / "strategies.md").read_text("utf-8")
    for name in [*BUILTIN, *S.STARTERS]:
        assert f"| `{name}` |" in doc, name


def test_finalize_refuses_an_out_of_sample_already_seen_in_sample(ws):
    S.apply_starter(ws, "gap")
    S.test(ws, "gap", 1, "1101.TW", END)  # in-sample to 2024-11-26
    with pytest.raises(S.StrategyError, match="重疊"):
        S.finalize(ws, "gap", 1, "1101.TW", "2026-06-30")  # its out-of-sample starts 2024-06-30
    S.apply_starter(ws, "rsi")
    S.test(ws, "rsi", 1, "1101.TW", "2026-06-30")
    out = S.finalize(ws, "rsi", 1, "1101.TW", "2026-06-30")
    assert out["notes"] == ["樣本外的一部分已在〈gap〉v1 的樣本內測試（至 2024-11-26）中看過"]


def test_signal_results_can_be_split_by_a_phase_strategy_version(ws):
    S.apply_starter(ws, "gap")
    S.apply_starter(ws, "donchian-phase")
    plain = S.test(ws, "gap", 1, "1101.TW", END)["result"]
    by = S.test(ws, "gap", 1, "1101.TW", END, split=("donchian-phase", 1))["result"]
    assert (
        plain["split"].startswith("均線階段")
        and by["split"] == "〈donchian-phase〉v1（唐奇安 20 日）"
    )
    a, b = plain["signals"][0], by["signals"][0]
    assert (a["n"], a["hits"], a["base_rate"]) == (b["n"], b["hits"], b["base_rate"])
    assert a["by_phase"] != b["by_phase"]  # same events, split differently
    with pytest.raises(S.StrategyError, match="只能用階段類"):
        S.test(ws, "gap", 1, "1101.TW", END, split=("gap", 1))


def test_the_splitting_phase_strategy_is_checked_by_truncation_too(ws, monkeypatch):
    S.apply_starter(ws, "gap")
    S.apply_starter(ws, "donchian-phase")
    checked = []
    real = Fm.check
    monkeypatch.setattr(
        Fm, "check", lambda nodes, b, start=0: checked.append(set(nodes)) or real(nodes, b, start)
    )
    S.test(ws, "gap", 1, "1101.TW", END, split=("donchian-phase", 1))
    assert {"up", "down", "exit.up", "exit.down"} in checked
    leak = Fm.Node("op", "Ref", (Fm.Node("field", "$close"), Fm.Node("num", -1.0)))
    monkeypatch.setattr(S, "_nodes", lambda doc: {"up": leak} if doc["kind"] == "phase" else {})
    with pytest.raises(Fm.FormulaError, match="截斷檢查失敗"):
        S.test(ws, "gap", 1, "1101.TW", END, split=("donchian-phase", 1))


def test_a_marker_colour_must_be_a_plain_hex_code(ws):
    """The colour is drawn into the page: anything but #RRGGBB is refused before it is saved."""
    rule = {"name": "漲幅", "when": "$close > Ref($close, 1)"}
    spec = {"name": "觀察", "kind": "marker", "source": "口述", "intent": "標記", "rules": [rule]}
    for bad in ('red"></i><img src=x onerror=alert(1)>', "#12345", "url(x)"):
        with pytest.raises(S.StrategyError, match="color"):
            S.save(ws, "m", spec | {"rules": [rule | {"color": bad}]}, "壞色碼")
    assert (
        S.save(ws, "m", spec | {"rules": [rule | {"color": "#1a2B3c"}]}, "好色碼")["version"] == 1
    )


def test_a_marker_needs_no_intent_and_missing_fields_say_what_is_needed(ws):
    marker = {
        "name": "觀察",
        "kind": "marker",
        "source": "口述",
        "rules": [{"name": "漲", "when": "$close > $open"}],
    }
    assert S.save(ws, "m", marker, "不寫意圖")["version"] == 1
    with pytest.raises(S.StrategyError, match="缺少意圖（intent：概念原句"):
        S.save(ws, "s", SPEC | {"intent": ""}, "沒有意圖")


def test_markers_count_over_the_whole_period_without_the_answer_key(ws, monkeypatch):
    """A marker is never scored: no leg is computed, the whole period is loaded, the truncation
    check still runs, and the tool and the page count with the same function."""
    from vibe import answer
    from vibe.viewer import payload as P

    def no_legs(*a, **k):
        raise AssertionError("a marker must not touch the answer key")

    checked = []
    real = Fm.check
    monkeypatch.setattr(answer, "legs", no_legs)
    monkeypatch.setattr(Fm, "check", lambda n, b, start=0: checked.append(1) or real(n, b, start))
    cross = "Weekly(Mean($close,5) > Mean($close,20) AND Ref(Mean($close,5),1) <= Ref(Mean($close,20),1))"
    spec = {
        "name": "週線",
        "kind": "marker",
        "source": "口述",
        "rules": [{"name": "週 K 交叉", "when": cross}],
    }
    S.save(ws, "wk", spec, "一")
    row = S.test(ws, "wk", 1, "1101.TW", END)
    assert SEEN == [END] and (row["start"], row["end"], row["sample"]) == (
        "2015-01-01",
        END,
        "marker",
    )
    assert checked and Repo.trials(ws) == 0
    (m,) = row["result"]["markers"]
    (page,) = P._markers(ws, ["wk"], fixture("1101.TW").loc["2015-01-01":END], "1101.TW")
    assert m["style"] == page["style"] == "point" and m["count"] == page["count"] == len(
        page["points"]
    )


def test_a_weekly_rule_held_two_weeks_in_a_row_counts_twice():
    days = pd.bdate_range("2025-01-06", "2025-03-28")
    c = np.full(len(days), 100.0)
    c[(days >= "2025-02-03") & (days <= "2025-02-14")] = 120.0  # two weeks close high
    b = pd.DataFrame({"open": c, "high": c, "low": c, "close": c, "volume": 1.0}, index=days)
    m = S.marker_stats(Fm.parse("Weekly($close > 110)"), b, "point")
    assert [days[i].date().isoformat() for i in m["points"]] == ["2025-02-10", "2025-02-17"]
    assert m["count"] == 2 and m["bars"] == 10  # one stretch of ten bars, two weeks
    band = S.marker_stats(Fm.parse("Weekly($close > 110)"), b, "band")
    assert band["count"] == 1 and band["runs"] == [
        [int(days.get_loc("2025-02-10")), int(days.get_loc("2025-02-21"))]
    ]


def test_diagnose_lists_conditions_and_states_only_and_records_the_stretch(ws, monkeypatch):
    from vibe import answer

    def no_legs(*a, **k):
        raise AssertionError("diagnose must not touch the answer key")

    S.apply_starter(ws, "ma-phase")
    monkeypatch.setattr(answer, "legs", no_legs)
    r = S.diagnose(ws, "ma-phase", 1, "1101.TW", "2026-01-02", "2026-02-27")
    assert r["dates"][0] == "2026-01-02" and len(r["states"]) == len(r["dates"])
    up = next(x for x in r["rules"] if x["rule"] == "up")
    assert [c["formula"] for c in up["conditions"]][0] == "($close > Mean($close, 60))"
    assert len(up["conditions"]) == 4 and all(
        len(c["held"]) == len(r["dates"]) for c in up["conditions"]
    )
    assert "leg" not in json.dumps(r) and "hit" not in json.dumps(r)
    assert Repo.viewed_in(ws, "1101.TW", "2015-01-01", END) == [("2026-01-02", "2026-02-27")]
    with pytest.raises(S.StrategyError, match="最多"):
        S.diagnose(ws, "ma-phase", 1, "1101.TW", "2025-01-02", "2026-02-27")


def test_fit_stretch_compares_starters_without_trials_and_counts_candidates(ws):
    before = Repo.trials(ws)
    r = S.fit_stretch(ws, "1101.TW", "2026-02-23", "2026-06-30", END)
    assert r["direction"] == "up" and r["compared"] == len(S.STARTERS)
    assert len(r["phases"]) == 4 and all(0 <= p["covered"] <= 1 for p in r["phases"])
    assert r["phases"] == sorted(r["phases"], key=lambda x: (-x["covered"], x["false_in_sample"]))
    assert Repo.trials(ws) == before and Repo.candidates(ws) == len(S.STARTERS)
    assert Repo.list_strategies(ws) == []  # none saved
    assert Repo.viewed_in(ws, "1101.TW", "2026-01-01", "2026-12-31") == [
        ("2026-02-23", "2026-06-30")
    ]


def test_a_finalize_over_a_looked_at_stretch_says_so_and_is_never_held(ws):
    S.apply_starter(ws, "gap")
    S.test(ws, "gap", 1, "1101.TW", END)
    S.fit_stretch(ws, "1101.TW", "2026-02-23", "2026-03-31", END)  # inside the out-of-sample
    out = S.finalize(ws, "gap", 1, "1101.TW", END)
    assert out["viewed"] == [["2026-02-23", "2026-03-31"]] and out["candidates"] == len(S.STARTERS)
    assert "樣本外中 2026-02-23 至 2026-03-31 曾在調整時檢視過" in out["notes"]
    ins = S.aggregate(Repo.latest(ws, "gap", 1, "1101.TW", "in")["result"]["signals"])
    assert S.badge(ins, S.aggregate(out["result"]["signals"]), seen=True) == "樣本外（曾檢視）"


def test_fit_stretch_checks_the_wyckoff_candidate_too(ws, monkeypatch):
    calls = []
    real = S._wyckoff_check
    monkeypatch.setattr(S, "_wyckoff_check", lambda *a: calls.append(a[1]) or real(*a))
    S.fit_stretch(ws, "1101.TW", "2026-02-23", "2026-06-30", END)
    assert calls == ["1101.TW"]


def test_fit_stretch_is_the_same_whatever_the_out_of_sample_prices(ws, monkeypatch):
    """The false stretches come from legs cut at the in-sample's last day: changing the prices
    after it changes neither the false counts nor the ranking of a stretch inside the in-sample."""
    a = S.fit_stretch(ws, "1101.TW", "2023-06-01", "2023-09-29", END)
    full = fixture("1101.TW")
    late = full.index >= "2024-11-27"
    full.loc[late, ["open", "high", "low", "close"]] *= np.linspace(0.3, 3, late.sum())[:, None]
    monkeypatch.setattr(market.source, "bars", lambda s, x, y: full.loc[x:y])
    b = S.fit_stretch(ws, "1101.TW", "2023-06-01", "2023-09-29", END)
    assert a["phases"] == b["phases"] and a["signals"] == b["signals"]


def test_fit_stretch_reports_where_a_phase_already_on_really_began(ws):
    r = S.fit_stretch(ws, "1101.TW", "2026-05-01", "2026-07-03", END)
    b = fixture("1101.TW").loc[:END]
    st = phase.run(b)
    pos = {d.date().isoformat(): i for i, d in enumerate(b.index)}
    ma = next(p for p in r["phases"] if p["key"] == "ma-phase")
    i = pos[ma["first"]]
    assert (
        ma["first"] < "2026-05-01" and st[i] == phase.UP and st[i - 1] != phase.UP
    )  # its true start
    for x in r["signals"]:
        assert x["first"] is None or x["first"] >= "2026-05-01"  # inside the stretch only
        assert all(d < "2026-05-01" for d in x["before"])
    ranks = [(x["first"] is None, not x["before"], x["first"] or "") for x in r["signals"]]
    assert ranks == sorted(ranks)  # inside first, by date; before-only next; none last


def test_under_ten_signals_no_hit_rate_or_edge_is_shown_anywhere():
    """9 signals, 8 hits (88.89%): the rate and the edge are never disclosed, in the tool text,
    the one-line summary or the 策略 tab's score row, in-sample or out."""
    from vibe import mcp_server as M
    from vibe.viewer import payload as P

    rule = {"rule": "a", "direction": "up", "n": 9, "hits": 8, "excluded": 0, "repeated": 0}
    rows = [rule | {"hit_rate": None, "base_rate": 0.7565, "edge": None, "p_value": None}]
    a = S.aggregate(rows)
    assert (a["hit_rate"], a["edge"], a["p_high"], a["p_low"]) == (None, None, None, None)
    for sample in ("樣本內", "樣本外"):
        text = "\n".join(M._signal_text(rows, sample))
        assert "命中 —" in text and "差距 —" in text and "88.89" not in text
    rec = {"result": {"signals": rows}}
    for out in (None, rec | {"viewed": []}):
        cells = [c["big"] for c in P._score(rec, out, 1)["cells"]]
        assert cells[0] == "—" and cells[2] == "—" and cells[3] == "9"
    assert S.badge(a) == "樣本不足" and S.badge(a, a) == "樣本不足"
