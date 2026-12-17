"""Number formats shared by the tool text and the dashboard (1.0.0): one rule for a missing
value (None or NaN prints —), one place to change a format."""

import math


def _missing(x) -> bool:
    return x is None or (isinstance(x, float) and math.isnan(x))


def pct(x, d: int = 2) -> str:
    """0.1234 → 12.34%."""
    return "—" if _missing(x) else f"{x:.{d}%}"


def num(x, d: int = 2) -> str:
    """A plain number with d decimals."""
    return "—" if _missing(x) else f"{x:.{d}f}"
