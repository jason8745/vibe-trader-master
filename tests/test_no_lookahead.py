"""No lookahead (docs/spec.md, 無前視原則): labelling data[:t] and the full data must agree on
every event confirmed on or before t: date, condition values, states, range levels, trigger_id.
Only a span's growing end may differ.
"""

import json
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from synthetic import Tape, cycle

from vibe import machine
from vibe.patterns.wyckoff import WYCKOFF

FIXTURE = Path(__file__).parent / "fixtures" / "2330.TW.csv"


def real():
    return pd.read_csv(FIXTURE, index_col="date", parse_dates=["date"])


def frozen(e):
    d = asdict(e)
    d.pop("end")
    return json.dumps(d, ensure_ascii=False, default=str)


def per_bar_states(lab, index):
    s = pd.Series(None, index=index, dtype=object)
    for span in lab.spans:
        s.loc[span.start : span.end] = span.state
    return list(s)


def assert_prefix_stable(bars, full, cut, params=None):
    part_bars = bars.iloc[:cut]
    part = machine.run(part_bars, WYCKOFF, "X", params)
    last = part_bars.index[-1].date().isoformat()
    old = [e for e in full.events if e.confirmed_on <= last]
    assert sorted(map(frozen, part.events)) == sorted(map(frozen, old)), last
    by_id = {e.id: e for e in full.events}
    for e in part.events:
        if e.end is not None:  # a span grows until a window fails
            assert e.end == min(by_id[e.id].end, last), (e.code, last)
    assert per_bar_states(part, part_bars.index) == per_bar_states(full, bars.index)[:cut], last
    assert part.known == full.known[:cut], last  # levels as known at each close
    assert part.premise_exits == [p for p in full.premise_exits if p["date"] <= last], last
    opened = [f for f in full.ranges if f.start <= last]
    assert [(r.kind, r.start) for r in part.ranges] == [(f.kind, f.start) for f in opened], last
    for r, f in zip(part.ranges, opened, strict=True):
        for k in ("top", "bottom", "top_from", "bottom_from", "end", "invalid"):
            if getattr(r, k) is not None:
                assert getattr(r, k) == getattr(f, k), (k, last)


@pytest.mark.slow
def test_synthetic_cycle_every_bar():
    bars, _ = cycle()
    full = machine.run(bars, WYCKOFF, "X")
    for cut in range(1, len(bars) + 1):
        assert_prefix_stable(bars, full, cut)


@pytest.mark.slow
def test_two_synthetic_cycles_every_bar():
    tape = Tape()
    cycle(t=tape)
    bars, _ = cycle(t=tape)
    full = machine.run(bars, WYCKOFF, "X")
    for cut in range(150, len(bars) + 1):
        assert_prefix_stable(bars, full, cut)


@pytest.mark.slow
def test_real_2330_fifty_cuts():
    bars = real()
    full = machine.run(bars, WYCKOFF, "X")
    assert len(full.events) > 20
    rng = np.random.default_rng(2330)
    for cut in sorted(rng.choice(np.arange(100, len(bars)), 50, replace=False)):
        assert_prefix_stable(bars, full, int(cut))


@pytest.mark.parametrize("k", [0.5, 3.0])
def test_labels_do_not_depend_on_price_or_volume_scale(k):
    """Every threshold is a ratio within one window, so split adjustment (a constant factor on
    all earlier bars) cannot change a label."""
    bars = real()
    scaled = bars.copy()
    scaled[["open", "high", "low", "close"]] *= k
    scaled["volume"] /= k
    a, b = machine.run(bars, WYCKOFF, "X"), machine.run(scaled, WYCKOFF, "X")
    assert [(e.code, e.date, e.confirmed_on, e.confidence) for e in a.events] == [
        (e.code, e.date, e.confirmed_on, e.confidence) for e in b.events
    ]


def fuzz(n=700, seed=0):
    """A random walk with regime switches, wide wicks and frequent volume spikes, so most
    events fire many times and a cut lands next to each of them."""
    rng = np.random.default_rng(seed)
    drift = np.repeat(rng.choice([-0.004, 0.004], n // 50 + 1), 50)[:n]
    c = 100 * np.cumprod(1 + drift + rng.normal(0, 0.02, n))
    o = c * (1 + rng.normal(0, 0.012, n))
    h = np.maximum(o, c) * (1 + rng.exponential(0.008, n))
    lo = np.minimum(o, c) * (1 - rng.exponential(0.008, n))
    v = 1000 * rng.lognormal(0, 0.5, n) * np.where(rng.random(n) < 0.08, 4, 1)
    idx = pd.bdate_range("2020-01-01", periods=n)
    return pd.DataFrame({"open": o, "high": h, "low": lo, "close": c, "volume": v}, index=idx)


@pytest.mark.slow
# Seed 9 replaced 3 in 0.3.3: with JAC and SOW held, seed 3 finds fewer than 8 event kinds.
@pytest.mark.parametrize("seed", [0, 5, 7, 9])
def test_random_series_every_bar(seed):
    bars = fuzz(seed=seed)
    full = machine.run(bars, WYCKOFF, "X")
    assert len({e.code for e in full.events}) >= 8, {e.code for e in full.events}
    for cut in range(80, len(bars) + 1):
        assert_prefix_stable(bars, full, cut)


def test_ar_is_the_first_peak_confirmed_by_a_pullback_not_the_highest_of_15():
    t = Tape()
    for i in range(100):
        t.step(-0.6, 1000 - i)
    o = t.last
    sc = t.bar(o, o + 0.2, o - 6.5, o - 6.0, 4000)
    for _ in range(3):
        t.step(+1.5, 1200)
    first_peak = len(t.rows) - 1
    pullback = t.step(-2.0, 900)  # more than 1 ATR below the first peak
    t.step(-1.0, 900)
    for _ in range(5):
        t.step(+1.8, 900)  # a higher high, still within 15 bars of SC
    for _ in range(10):
        t.step(-0.3, 900)
    bars = t.frame()
    lab = machine.run(bars, WYCKOFF, "X")
    ar = next(e for e in lab.events if e.code == "AR")
    d = bars.index
    assert (ar.date, ar.confirmed_on) == (
        d[first_peak].date().isoformat(),
        d[pullback].date().isoformat(),
    )
    assert max(bars.high.iloc[sc + 1 : sc + 16]) > bars.high.iloc[first_peak]
    for cut in range(sc, len(bars) + 1):
        assert_prefix_stable(bars, lab, cut)


@pytest.mark.slow
@pytest.mark.parametrize("breakdown", [True, False])
def test_invalidated_ranges_every_bar(breakdown):
    from synthetic import false_accumulation

    bars, _ = false_accumulation(breakdown)
    full = machine.run(bars, WYCKOFF, "X")
    assert full.ranges[0].invalid
    for cut in range(80, len(bars) + 1):
        assert_prefix_stable(bars, full, cut)


PREMISE = {"premise.days": 10}


@pytest.mark.slow
@pytest.mark.parametrize("seed", [0, 3, 5, 7])
def test_premise_exits_every_bar(seed):
    bars = fuzz(seed=seed)
    full = machine.run(bars, WYCKOFF, "X", PREMISE)
    assert full.premise_exits, "the fuzz series should break a premise at least once"
    for cut in range(80, len(bars) + 1):
        assert_prefix_stable(bars, full, cut, PREMISE)


@pytest.mark.slow
def test_premise_exits_on_2330_fifty_cuts():
    bars = real().loc["2015-01-01":"2025-10-31"]
    full = machine.run(bars, WYCKOFF, "X", PREMISE)
    assert len(full.premise_exits) >= 5
    for cut in np.linspace(300, len(bars), 50).astype(int):
        assert_prefix_stable(bars, full, int(cut), PREMISE)
