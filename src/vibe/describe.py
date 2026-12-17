"""Describing a stretch (0.4.4): what the price, volume and volatility did, leg by leg.

Hindsight description, not a signal: the automatic split is a zigzag inside the range (on
closes, swing = max(AUTO_SWING, 3 × the daily-return std of the 60 bars before start), legs of at
least MIN_LEG bars) that is never the answer key and never scores anything. The context numbers are
causal: sd20's percentile and maximum use only the bars before `start`.
"""

import numpy as np
import pandas as pd

from vibe import answer, factors

AUTO_SWING = 0.08  # the floor; a ±10% stock gets 3 × its own daily std
SWING_BARS = 60
MIN_LEG = 3  # bars
BASE_BARS = 40  # the volume base: the 40 bars before start
LIMIT = 0.095  # Taiwan's ±10% limit, after tick rounding


def daily_returns(bars) -> pd.Series:
    return bars.close / bars.close.shift(1) - 1


def sd20(bars) -> pd.Series:
    """Std(daily return, 20), sample (ddof=1), as the formula engine's Std."""
    return daily_returns(bars).rolling(20).std()


def auto_swing(close, a: int) -> float:
    c = np.asarray(close, float)[max(0, a - SWING_BARS - 1) : a]  # 60 returns, up to a-1
    r = c[1:] / c[:-1] - 1
    return max(AUTO_SWING, 3 * float(r.std(ddof=1))) if len(r) > 1 else AUTO_SWING


def merge_short(edges: list[int]) -> list[int]:
    """Until every leg has MIN_LEG bars (or one leg is left), take the shortest: at either end it
    joins its neighbour; inside, both its edges go, so the counter-move joins the legs on both
    sides and the zigzag still alternates."""
    e = list(edges)
    while len(e) > 2:
        k = min(range(len(e) - 1), key=lambda i: e[i + 1] - e[i])
        if e[k + 1] - e[k] >= MIN_LEG:
            break
        if k == 0:
            del e[1]
        elif k == len(e) - 2:
            del e[k]
        else:
            del e[k : k + 2]
    return e


def boundaries(close, a: int, b: int, split_idx: list[int]) -> list[int]:
    """Leg edges in bars: the given splits inside (a, b) as given, else the zigzag's pivots
    inside, short legs merged."""
    if split_idx:
        return sorted({a, b, *(i for i in split_idx if a < i < b)})
    piv = [a + p for p in answer.pivots(close[a : b + 1], auto_swing(close, a))]
    return merge_short(sorted({a, b, *(i for i in piv if a < i < b)}))


def leg_row(bars, a: int, b: int, base: float | None) -> dict:
    """One leg from the close of bar a to the close of bar b: its returns are bars a+1..b."""
    c = bars.close.to_numpy(float)
    r = c[a + 1 : b + 1] / c[a:b] - 1
    n, change = b - a, c[b] / c[a] - 1
    path = c[a : b + 1]
    moves = np.abs(np.diff(path)).sum()
    vol = bars.volume.to_numpy(float)[a + 1 : b + 1].mean()
    return {
        "start": bars.index[a].date().isoformat(),
        "end": bars.index[b].date().isoformat(),
        "days": int(n),
        "change": float(change),
        "per_day": float((1 + change) ** (1 / n) - 1),
        "std": float(r.std(ddof=1)) if n > 1 else None,
        "vol_ratio": float(vol / base) if base else None,
        "efficiency": float(abs(c[b] - c[a]) / moves) if moves else None,
        "limit_up": int((r >= LIMIT).sum()),
        "limit_down": int((r <= -LIMIT).sum()),
        "max_drawdown": float((1 - path / np.maximum.accumulate(path)).max()),
    }


def context(bars, a: int, b: int) -> dict:
    """sd20 on the last bar, and where it sits in the stock's own sd20 before start (causal)."""
    sd = sd20(bars).to_numpy(float)
    past = sd[:a][~np.isnan(sd[:a])]
    now = sd[b]
    if not len(past):
        return {"sd20": None if np.isnan(now) else float(now), "pct": None, "max": None}
    k = int(np.nanargmax(sd[:a]))
    return {
        "sd20": None if np.isnan(now) else float(now),
        "pct": None if np.isnan(now) else float((past <= now).mean()),
        "max": float(sd[k]),
        "max_on": bars.index[k].date().isoformat(),
        "since": bars.index[int(np.flatnonzero(~np.isnan(sd))[0])].date().isoformat(),
    }


def daily(bars, a: int, b: int) -> list[dict]:
    c, h, lo, v = (bars[k].to_numpy(float) for k in ("close", "high", "low", "volume"))
    prev = np.concatenate([[np.nan], c[:-1]])
    ratio = factors.vol_ratio20(bars).to_numpy(float)  # the one 20-day volume ratio
    ma20 = bars.close.rolling(20).mean().to_numpy(float)
    sd = sd20(bars).to_numpy(float)

    def f(x):
        return None if np.isnan(x) else float(x)

    return [
        {
            "date": bars.index[t].date().isoformat(),
            "ret": f(c[t] / prev[t] - 1),
            "range": f((h[t] - lo[t]) / prev[t]),
            "vol_ratio": f(ratio[t]),  # no volume in the 20 days before: none
            "sd20": f(sd[t]),
            "bias20": f(c[t] / ma20[t] - 1),
        }
        for t in range(a, b + 1)
    ]


def describe(bars, a: int, b: int, split_idx: list[int], with_daily: bool = False) -> dict:
    lo = max(0, a - BASE_BARS)
    base = float(bars.volume.to_numpy(float)[lo:a].mean()) if a > lo else None
    edges = boundaries(bars.close.to_numpy(float), a, b, split_idx)
    out = {
        "legs": [leg_row(bars, x, y, base) for x, y in zip(edges, edges[1:], strict=False)],
        "auto": not split_idx,
        "swing": None if split_idx else auto_swing(bars.close.to_numpy(float), a),
        "base_bars": a - lo,
        "context": context(bars, a, b),
    }
    if with_daily:
        out["daily"] = daily(bars, a, b)
    return out
