"""The answer key (0.4.0, docs/spec.md section 16.2): hindsight 20% zigzag legs, and the scores
that compare a strategy with them.

The legs know the future, so they are only ever computed on data cut where the sample ends (the
in-sample: up to its last day; the out-of-sample: up to the study's end) and only ever reported as
totals. They never group events, never condition a base rate, and never reach the dashboard.

A pivot is confirmed once the close has come back SWING from it; a confirmed pivot never moves, so
adding bars after the cut only labels the unconfirmed tail. The pivot bar belongs to the leg it
ends; bars before the first pivot and after the last are "" (not scored).
"""

import numpy as np

SWING = 0.2  # fixed for the research folder: not a params key
WINDOW = 20
NEED = 10  # a signal hits when more than NEED of its WINDOW bars sit on the expected leg
LEG = {"up": "up", "down": "down"}


def pivots(close, swing: float = SWING) -> list[int]:
    """Confirmed zigzag pivots: a high (low) once the close has come back `swing` from it."""
    c = np.asarray(close, float)
    piv, d, hi, lo = [], 0, 0, 0
    for t in range(1, len(c)):
        hi = t if c[t] > c[hi] else hi
        lo = t if c[t] < c[lo] else lo
        if d >= 0 and c[t] <= c[hi] * (1 - swing):
            piv.append(hi)
            d, lo = -1, t
        elif d <= 0 and c[t] >= c[lo] * (1 + swing):
            piv.append(lo)
            d, hi = 1, t
    return piv


def legs(close) -> np.ndarray:
    c = np.asarray(close, float)
    out = np.array([""] * len(c), dtype=object)
    piv = pivots(c)
    for a, z in zip(piv, piv[1:], strict=False):
        out[a + 1 : z + 1] = "up" if c[z] > c[a] else "down"
    return out


def signal_hit(direction: str, leg, d: int) -> bool | None:
    """Whether more than NEED of bars d+1..d+WINDOW sit on the expected leg; None (not scored)
    when the window is short or any bar in it is unconfirmed."""
    w = leg[d + 1 : d + 1 + WINDOW]
    if len(w) < WINDOW or (w == "").any():
        return None
    return int((w == LEG[direction]).sum()) > NEED


def base_rate(direction: str, leg, lo: int = 0) -> float | None:
    """The same rule on every scoreable day lo.. of this stock, unconditioned."""
    scored = [h for d in range(lo, len(leg)) if (h := signal_hit(direction, leg, d)) is not None]
    return sum(scored) / len(scored) if scored else None


def stretches(x, value) -> list[tuple[int, int]]:
    """(start, end) of each run of `value` in x, end exclusive."""
    out, i, n = [], 0, len(x)
    while i < n:
        if x[i] != value:
            i += 1
            continue
        j = i
        while j < n and x[j] == value:
            j += 1
        out.append((i, j))
        i = j
    return out


def phase_score(states, leg, mask, labels=("拉升", "下跌")) -> dict:
    """A phase strategy against the legs, per direction (labels: its 拉升 and 下跌 values).
    Precision: of the days it calls the direction (on a known leg), the share on that leg.
    Legs reached: legs of that direction starting in mask with at least one day called so.
    False stretches: its stretches of the direction starting in mask with more days on the other
    leg than on this one. The two counts are separate passes, so no denominator depends on the
    strategy."""
    st, leg, mask = (
        np.asarray(states, dtype=object),
        np.asarray(leg, dtype=object),
        np.asarray(mask),
    )
    out = {}
    for name, label, other in (("up", labels[0], "down"), ("down", labels[1], "up")):
        called = (st == label) & mask & (leg != "")
        on = called & (leg == name)
        known = mask & (leg != "")
        legs_in = [(i, j) for i, j in stretches(leg, name) if mask[i]]
        false = sum(
            (leg[i:j] == other).sum() > (leg[i:j] == name).sum()
            for i, j in stretches(st, label)
            if mask[i]
        )
        out[name] = {
            "called": int(called.sum()),
            "correct": int(on.sum()),
            "precision": on.sum() / called.sum() if called.sum() else None,
            # the share of all scored days on that leg: what calling every day would give
            "base": (known & (leg == name)).sum() / known.sum() if known.sum() else None,
            "legs": len(legs_in),
            "reached": sum(bool((st[i:j] == label).any()) for i, j in legs_in),
            "false": int(false),
        }
    return out
