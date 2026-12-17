"""The answer key (docs/spec.md section 16.2): hindsight 20% legs and the scores against them."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from vibe import answer as A

FIX = Path(__file__).parent / "fixtures"
U, D, X = "up", "down", ""


def test_legs_by_hand_and_the_pivot_bar_belongs_to_the_leg_it_ends():
    """100 → 125 is +25% (low pivot at bar 0 confirmed on bar 2); 125 → 100 is −20% (high pivot
    at bar 2, confirmed on bar 3); 90 → 108 is +20% (low pivot at bar 4); 130 → 104 is −20% (high
    pivot at bar 6). Bar 0 starts the first leg, so it is unscored; bar 7 is the unconfirmed
    tail."""
    c = [100, 110, 125, 100, 90, 108, 130, 104]
    assert list(A.legs(c)) == [X, U, U, D, D, U, U, X]


def test_no_swing_means_nothing_to_score():
    assert set(A.legs([100, 105, 98, 110, 101] * 10)) == {X}


@pytest.mark.parametrize("symbol", ["1101.TW", "2330.TW"])
def test_bars_added_after_the_cut_never_change_a_label_already_known(symbol):
    c = pd.read_csv(FIX / f"{symbol}.csv", index_col="date").close.to_numpy(float)
    full = A.legs(c)
    for cut in range(300, len(c), 97):
        part = A.legs(c[:cut])
        known = part != X
        assert (part[known] == full[:cut][known]).all(), cut
        later = c.copy()
        later[cut:] *= 3.0  # a different future
        assert (A.legs(later)[:cut][known] == part[known]).all(), cut


def test_a_signal_hits_with_more_than_ten_of_twenty_bars_on_its_leg():
    leg = np.array([X] + [U] * 11 + [D] * 9 + [X] * 5, dtype=object)  # bars 1..20 after d=0
    assert A.signal_hit("up", leg, 0) is True  # 11 > 10
    assert A.signal_hit("down", leg, 0) is False
    leg[11] = D  # 10 up bars: not more than 10
    assert A.signal_hit("up", leg, 0) is False
    assert A.signal_hit("up", leg, 1) is None  # bar 21 is unconfirmed
    assert A.signal_hit("up", leg, 10) is None  # the window runs past the data


def test_the_base_rate_is_every_scoreable_day_of_the_stock():
    leg = np.array([U] * 30 + [D] * 30, dtype=object)
    # Days 0..39 have a full window. Day d hits up when bars d+1..d+20 hold more than 10 up bars,
    # i.e. d + 20 - 29 < 10 → d <= 18 (up bars d+1..29: 29 − d of them; need > 10 → d < 19).
    assert A.base_rate("up", leg) == pytest.approx(19 / 40)
    assert A.base_rate("down", leg) == pytest.approx((40 - 19 - 1) / 40)  # d >= 20 (tie at 19)
    assert A.base_rate("up", leg, lo=30) == pytest.approx(0 / 10)


def test_phase_scores_count_legs_and_false_stretches_in_separate_passes():
    leg = np.array([X] + [U] * 9 + [D] * 10 + [U] * 10, dtype=object)
    st = np.array(
        ["未判定"] * 3
        + ["拉升"] * 4
        + ["下跌"] * 2
        + ["未判定"] * 13
        + ["下跌"] * 3
        + ["拉升"] * 5,
        dtype=object,
    )
    s = A.phase_score(st, leg, np.ones(len(leg), bool))
    known = np.asarray(leg) != ""
    for k in ("up", "down"):  # the baseline: calling every scored day that direction
        assert s[k].pop("base") == (np.asarray(leg)[known] == k).mean()
    assert s["up"] == {
        "called": 9,
        "correct": 9,
        "precision": 1.0,
        "legs": 2,
        "reached": 2,
        "false": 0,
    }
    # 下跌 on bars 7..8 (up leg: false) and 22..24 (up leg: false); the down leg 10..19 is never called.
    assert s["down"] == {
        "called": 5,
        "correct": 0,
        "precision": 0.0,
        "legs": 1,
        "reached": 0,
        "false": 2,
    }
    later = np.zeros(len(leg), bool)
    later[20:] = True  # only what starts from bar 20 counts
    s = A.phase_score(st, leg, later)
    assert (s["up"]["legs"], s["down"]["legs"], s["down"]["false"]) == (1, 0, 1)
