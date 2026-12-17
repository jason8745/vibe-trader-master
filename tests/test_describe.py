"""describe (0.4.4): legs of a stretch, by hand and on 1101's 2026 run."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from vibe import describe as D

FIX = Path(__file__).parent / "fixtures"
SPLIT = [
    "2026-04-07",
    "2026-04-17",
    "2026-04-27",
    "2026-05-13",
    "2026-05-15",
    "2026-05-28",
    "2026-06-11",
    "2026-06-30",
    "2026-07-06",
    "2026-07-30",
]


def real():
    return pd.read_csv(FIX / "1101.TW.csv", index_col="date", parse_dates=["date"])


def at(bars, day):
    return int(bars.index.get_loc(pd.Timestamp(day)))


def test_one_leg_by_hand():
    c = [100.0, 110.0, 99.0, 108.9]
    b = pd.DataFrame(
        {"open": c, "high": c, "low": c, "close": c, "volume": [1.0, 4.0, 2.0, 6.0]},
        index=pd.bdate_range("2024-01-01", periods=4),
    )
    x = D.leg_row(b, 0, 3, base=2.0)
    assert x["days"] == 3 and x["change"] == pytest.approx(0.089)
    assert x["per_day"] == pytest.approx(1.089 ** (1 / 3) - 1)
    assert x["std"] == pytest.approx(np.std([0.1, -0.1, 0.1], ddof=1))
    assert x["vol_ratio"] == pytest.approx(2.0)  # mean of bars 1..3 = 4, ÷ 2
    assert x["efficiency"] == pytest.approx(8.9 / (10 + 11 + 9.9))
    assert (x["limit_up"], x["limit_down"]) == (2, 1)
    assert x["max_drawdown"] == pytest.approx(0.1)


def test_1101_matches_the_spec_owners_hand_numbers():
    b = real()
    r = D.describe(b, at(b, SPLIT[0]), at(b, SPLIT[-1]), [at(b, d) for d in SPLIT])
    legs = {(x["start"], x["end"]): x for x in r["legs"]}
    assert len(legs) == 9 and r["base_bars"] == 40
    want = {  # change, per day, daily std, efficiency (None: not given)
        ("2026-04-07", "2026-04-17"): (0.441, 0.0468, 0.0442, 0.92),
        ("2026-04-27", "2026-05-13"): (0.382, None, None, 0.87),
        ("2026-05-15", "2026-05-28"): (0.710, 0.0614, None, 0.90),
        ("2026-06-11", "2026-06-30"): (0.296, 0.0218, 0.0735, 0.34),
    }
    for k, (chg, day, sd, eff) in want.items():
        x = legs[k]
        assert round(x["change"], 3) == chg and round(x["efficiency"], 2) == eff
        assert day is None or round(x["per_day"], 4) == day
        assert sd is None or round(x["std"], 4) == sd
    # volume base: the 40 bars before start
    assert round(legs[("2026-06-11", "2026-06-30")]["vol_ratio"], 2) == 4.18
    assert round(legs[("2026-07-06", "2026-07-30")]["change"], 3) == -0.499
    c = r["context"]
    assert round(c["max"], 4) == 0.0577 and c["max_on"] == "2020-04-10"


def test_the_context_uses_only_bars_before_start():
    b = real()
    a, z = at(b, "2026-04-07"), at(b, "2026-07-30")
    before = D.context(b, a, z)
    later = b.copy()
    later.iloc[a:, :4] *= np.linspace(1, 3, len(b) - a)[:, None]  # a wild path from start on
    after = D.context(later, a, z)
    assert (after["max"], after["max_on"], after["since"]) == (
        before["max"],
        before["max_on"],
        before["since"],
    )
    assert after["sd20"] != before["sd20"]  # the last day's own value does move


def test_auto_split_adapts_to_the_stock_and_keeps_legs_of_three_bars():
    b = real()
    a, z = at(b, "2026-04-07"), at(b, "2026-07-30")
    r = D.describe(b, a, z, [])
    assert r["auto"] and r["swing"] > D.AUTO_SWING  # a ±10% stock: 3 × its own daily std
    got = [(x["start"], x["end"]) for x in r["legs"]]
    assert got == [
        ("2026-04-07", "2026-06-01"),
        ("2026-06-01", "2026-06-10"),
        ("2026-06-10", "2026-06-30"),
        ("2026-06-30", "2026-07-30"),
    ]
    assert all(x["days"] >= D.MIN_LEG for x in r["legs"])


def test_short_legs_merge():
    assert D.merge_short([0, 10, 11, 20]) == [0, 20]  # inside: both edges go
    assert D.merge_short([0, 1, 10, 20]) == [0, 10, 20]  # at the start: joins its neighbour
    assert D.merge_short([0, 10, 19, 20]) == [0, 10, 20]
    assert D.merge_short([0, 2]) == [0, 2]  # one leg is left as it is
    assert D.auto_swing(np.full(70, 100.0), 65) == D.AUTO_SWING
