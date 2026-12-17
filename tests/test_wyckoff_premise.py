"""Premise exits (docs/patterns/wyckoff.md, 前提失效): off by default; with premise.days = N a
trend state ends after N bars in a row, all inside the state, against its ma60 premise."""

import numpy as np
import pandas as pd

from vibe import machine
from vibe.patterns import wyckoff as W

N = 10


def ctx(close, since, params):
    """A Ctx over a flat-volume series; ma60, its slope and atr20 come from the close."""
    c = np.asarray(close, float)
    idx = pd.bdate_range("2020-01-01", periods=len(c))
    b = pd.DataFrame({"open": c, "high": c * 1.01, "low": c * 0.99, "close": c, "volume": 1e6}, idx)
    x = machine.Ctx(b, params)
    x.since = since
    return x


def falling_after(rise=150, fall=60):
    """Up for `rise` bars, then down: close < ma60 and ma60_slope < 0 hold from some bar on."""
    return np.r_[np.linspace(100, 200, rise), np.linspace(200, 120, fall)]


def first_down(x):
    ok = (x.c < x.f["ma60"]) & (x.f["ma60_slope"] < 0)
    return next(t for t in range(len(ok)) if ok[t:].all())


def test_off_by_default_and_on_with_premise_days():
    x = ctx(falling_after(), 80, {})
    up = W._premise_broken("down")
    assert not any(up(x, t) for t in range(len(x.c)))
    x.params = {"premise.days": N}
    assert any(up(x, t) for t in range(len(x.c)))


def test_exactly_n_bars_in_a_row():
    x = ctx(falling_after(), 80, {"premise.days": N})
    t0 = first_down(x)  # first bar of the run that never breaks
    check = W._premise_broken("down")
    assert not check(x, t0 + N - 2)  # N - 1 bars
    assert check(x, t0 + N - 1)  # N bars


def test_bars_before_the_state_began_never_count():
    x = ctx(falling_after(), 0, {"premise.days": N})
    t = first_down(x) + N + 5  # the condition has held for N + 6 bars
    check = W._premise_broken("down")
    x.since = t - N + 1  # state began N bars ago: enough
    assert check(x, t)
    x.since = t - N + 2  # only N - 1 bars inside the state
    assert not check(x, t)


def test_atr_distance_filter():
    x = ctx(falling_after(), 80, {"premise.days": N})
    t = first_down(x) + N - 1
    check = W._premise_broken("down")
    assert check(x, t)
    w = slice(t - N + 1, t + 1)
    gap = (np.abs(x.c[w] - x.f["ma60"][w]) / x.f["atr20"][w]).min()
    x.params = {"premise.days": N, "premise.atr": gap * 0.99}
    assert check(x, t)
    x.params = {"premise.days": N, "premise.atr": gap * 1.01}
    assert not check(x, t)


def test_a_trend_state_ends_outside_any_range_and_is_listed():
    c = falling_after(rise=200, fall=120)
    idx = pd.bdate_range("2020-01-01", periods=len(c))
    v = np.full(len(c), 1e6)
    b = pd.DataFrame({"open": c, "high": c * 1.005, "low": c * 0.995, "close": c, "volume": v}, idx)
    off = machine.run(b, W.WYCKOFF, "X")
    on = machine.run(b, W.WYCKOFF, "X", {"premise.days": N})
    assert off.premise_exits == [] and not off.ranges
    assert [s.state for s in off.spans][-1] == W.UP  # stuck: no climax, no way out
    (p,) = on.premise_exits
    assert (p["from"], p["to"], p["reason"]) == (W.UP, W.DOWN, "前提失效（未經派發事件）")
    # Not an event (counts in no hit rate): the events up to the exit are the same either way.
    before = [(e.code, e.date) for e in on.events if e.confirmed_on <= p["date"]]
    assert before == [(e.code, e.date) for e in off.events if e.confirmed_on <= p["date"]]
    pos = {d.date().isoformat(): i for i, d in enumerate(b.index)}
    t = pos[p["date"]]
    assert on.known[t].state == W.UP and on.known[t + 1].state == W.DOWN  # from the next bar


def test_unknown_premise_key_is_refused_and_the_two_keys_are_known():
    import pytest

    assert machine.check_params(W.WYCKOFF, {"premise.days": 10, "premise.atr": 1})
    with pytest.raises(ValueError, match="premise.days"):
        machine.check_params(W.WYCKOFF, {"premise.dayz": 10})
