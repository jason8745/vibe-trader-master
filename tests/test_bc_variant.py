"""BC.variant = bearish_low (0.2.0 PR C): BC holds by its original group (bullish, close_pos < 0.8,
vol_max60) or by a bearish group (bearish, close_pos < 0.3, vol_ratio20 >= 2); off by default."""

from pathlib import Path

import pandas as pd
import pytest
from test_no_lookahead import assert_prefix_stable, fuzz

from vibe import machine
from vibe.patterns.wyckoff import DOWN, WYCKOFF

FIX = Path(__file__).parent / "fixtures"
V = {"BC.variant": "bearish_low"}


def bars(symbol):
    return pd.read_csv(FIX / f"{symbol}.csv", index_col="date", parse_dates=["date"])


def bcs(b, params=None):
    return [(e.date, e.alt) for e in machine.run(b, WYCKOFF, "X", params).events if e.code == "BC"]


def test_1101_on_2026_07_01_is_a_bc_only_with_the_variant():
    # With JAC and SOW held 2 closes (0.3.3), 1101 is still 拉升中 on 2026-07-01 only when the
    # premise exit ends the 2026-05 distribution range.
    b, p10 = bars("1101.TW"), {"premise.days": 10}
    assert "2026-07-01" not in [d for d, _ in bcs(b, p10)]
    assert ("2026-07-01", "陰線低收") in bcs(b, V | p10)
    lab = machine.run(b, WYCKOFF, "X", V | p10)
    (e,) = [e for e in lab.events if e.code == "BC" and e.date == "2026-07-01"]
    by = {c["name"]: c for c in e.conditions}
    assert not by["vol_max60"]["passed"]  # the original group fails here
    assert all(by[n]["passed"] for n in ("bearish", "close_pos_low", "vol_ratio20_low"))
    assert by["vol_ratio20_low"]["value"] == pytest.approx(2.40, abs=0.01)


def test_the_default_is_unchanged_and_lists_no_variant_condition():
    b = bars("2368.TW")
    lab = machine.run(b, WYCKOFF, "X")
    for e in lab.events:
        if e.code == "BC":
            assert e.alt == "原定義"
            assert {c["name"] for c in e.conditions}.isdisjoint(
                {"bearish", "close_pos_low", "vol_ratio20_low"}
            )


def test_original_bcs_still_hold_under_the_variant():
    """The variant never blocks the original group. A later original BC can still disappear when
    an earlier variant BC has already moved the state on (2368: 2021-12-24 after 2021-09-23)."""
    b = bars("2368.TW")
    default, variant = bcs(b), bcs(b, V)
    assert [d for d, a in variant if a == "原定義"] == [
        "2016-07-15",
        "2016-09-26",
        "2022-09-23",
        "2026-03-12",
        "2026-10-06",
    ]
    kept = {d for d, _ in default} & {d for d, _ in variant}
    assert kept == {"2016-07-15", "2016-09-26", "2026-03-12", "2026-10-06"}
    conds = [
        {"name": "state", "required": True, "alt": None, "passed": True},
        {"name": "vol_max60", "required": True, "alt": "原定義", "passed": True},
        {"name": "bullish", "required": True, "alt": "原定義", "passed": True},
        {"name": "close_pos", "required": True, "alt": "原定義", "passed": True},
        {"name": "bearish", "required": True, "alt": "陰線低收", "passed": False},
    ]
    assert machine.holds(conds) == (True, "原定義")
    conds[0]["passed"] = False  # the ungrouped state condition always binds
    assert machine.holds(conds) == (False, None)


def test_an_unknown_variant_is_refused():
    with pytest.raises(ValueError, match="BC.variant 只能是 bearish_low"):
        machine.check_params(WYCKOFF, {"BC.variant": "bearish"})


@pytest.mark.slow
@pytest.mark.parametrize("seed", [0, 5])
def test_the_variant_is_truncation_invariant(seed):
    b = fuzz(seed=seed)
    full = machine.run(b, WYCKOFF, "X", V)
    for cut in range(80, len(b) + 1):
        assert_prefix_stable(b, full, cut, V)


@pytest.mark.slow
def test_the_variant_is_truncation_invariant_on_1101():
    b = bars("1101.TW")
    full = machine.run(b, WYCKOFF, "X", V)
    for cut in range(len(b) - 200, len(b) + 1, 4):
        assert_prefix_stable(b, full, cut, V)


def test_confidence_counts_only_the_group_that_held():
    b = bars("2368.TW")
    plain = {e.date: e.confidence for e in machine.run(b, WYCKOFF, "X").events if e.code == "BC"}
    var = {
        e.date: (e.confidence, e.alt)
        for e in machine.run(b, WYCKOFF, "X", V).events
        if e.code == "BC"
    }
    for d, conf in plain.items():
        if d in var:
            assert var[d] == (conf, "原定義"), d
    for d, (conf, alt) in var.items():
        if (
            alt == "陰線低收"
        ):  # state, new_high60, vol_ratio20 and the three bearish ones: six counted
            assert conf in {round(k / 6, 4) for k in range(7)}, (d, conf)


def test_confidence_without_a_holding_group_takes_the_best_one_and_ties_go_first():
    base = [{"alt": None, "passed": True}]
    a = [{"alt": "原定義", "passed": p} for p in (True, False, False)]
    b = [{"alt": "陰線低收", "passed": p} for p in (True, True, False)]
    assert machine.confidence(base + a + b) == 0.75  # 陰線低收: 3 of 4
    tie = [{"alt": "陰線低收", "passed": p} for p in (True, False, False)]
    assert machine.confidence(base + a + tie) == 0.5  # tie: 原定義, 2 of 4
    assert machine.confidence(base + a + b, held="原定義") == 0.5


def test_1101_has_no_sow_in_2026_05_once_breakdowns_must_hold():
    """2026-05-15 closed 1 below a narrow distribution range and was back inside the next bar."""
    lab = machine.run(bars("1101.TW"), WYCKOFF, "X", V | {"premise.days": 10})
    assert not [e for e in lab.events if e.code == "SOW" and e.date.startswith("2026-05")]
    may = [
        k.state
        for k, d in zip(lab.known, bars("1101.TW").index, strict=True)
        if d.month == 5 and d.year == 2026
    ]
    assert DOWN not in may
