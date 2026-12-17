"""Experiments (docs/spec.md sections 6, 7 and 16.2): hit rate against the stock's base rate, a
one-sided binomial test, and the applicability check.

Since 0.4.0 the answer key is the hindsight 20% legs (vibe.answer), computed only on the data the
sample may see: callers load nothing after the in-sample's last day (or the study's end). An event with a direction hits when more than 10 of the 20 bars after its
confirmed_on sit on a leg of that direction; a window that is short or touches an unconfirmed
bar is not scored. The base rate is the same rule on every scoreable day of the stock.
"""

import math

import pandas as pd

from vibe import answer, machine, phase
from vibe import factors as F

WINDOW = answer.WINDOW
MIN_EVENTS = 10
PHASES = (phase.UP, phase.DOWN, phase.NONE)  # the split: the phase layer on the signal day


def binom_sf(k: int, n: int, p: float) -> float:
    """P(X >= k) for X ~ Binomial(n, p), exact (one-sided p-value)."""
    if k <= 0:
        return 1.0
    if p <= 0:
        return 0.0
    if p >= 1:
        return 1.0
    logs = [
        math.lgamma(n + 1)
        - math.lgamma(i + 1)
        - math.lgamma(n - i + 1)
        + i * math.log(p)
        + (n - i) * math.log1p(-p)
        for i in range(k, n + 1)
    ]
    top = max(logs)
    return min(1.0, math.exp(top) * sum(math.exp(x - top) for x in logs))


# Applicability (docs/spec.md section 7) ------------------------------------------------------

MIN_TURNOVER = 5e7  # NT$, median of the 20-day average turnover
MIN_CORR = 0.3  # volume vs (H−L)/C
MIN_BARS = 250


def complete_ranges(lab: machine.Labels) -> list:
    """Ranges with both edges and a secondary test (SC→AR→ST or BC→AR→ST) never invalidated."""
    return [
        r
        for r in lab.ranges
        if not r.invalid
        and r.top is not None
        and r.bottom is not None
        and any(
            e.code in ("ST", "ST_D") and r.start <= e.date and (r.end is None or e.date <= r.end)
            for e in lab.events
        )
    ]


def applicability(bars: pd.DataFrame, lab: machine.Labels) -> dict:
    turnover = float((bars.close * bars.volume).rolling(20).mean().median())
    corr = float(bars.volume.corr(F.klen(bars)))
    complete = complete_ranges(lab)
    checks = {
        "turnover": (turnover, MIN_TURNOVER, turnover >= MIN_TURNOVER),
        "corr": (corr, MIN_CORR, corr >= MIN_CORR),
        "bars": (len(bars), MIN_BARS, len(bars) >= MIN_BARS),
    }
    if not all(ok for _, _, ok in checks.values()):
        verdict = "不適用"
    elif complete:
        verdict = "適用"
    else:
        verdict = "勉強"
    return {
        "verdict": verdict,
        "turnover_median_20d": turnover,
        "volume_range_corr": corr,
        "bars": len(bars),
        "complete_ranges": len(complete),
        "failed": [k for k, (_, _, ok) in checks.items() if not ok],
    }


# The sample split -------------------------------------------------------------------------------

OOS_YEARS = 2


def oos_start(end: str) -> str:
    """The out-of-sample period is the last two calendar years up to `end`."""
    import datetime as dt

    e = dt.date.fromisoformat(end)
    try:
        return e.replace(year=e.year - OOS_YEARS).isoformat()
    except ValueError:  # 29 February
        return e.replace(year=e.year - OOS_YEARS, day=28).isoformat()


def day_before(date: str) -> str:
    import datetime as dt

    return (dt.date.fromisoformat(date) - dt.timedelta(days=1)).isoformat()
