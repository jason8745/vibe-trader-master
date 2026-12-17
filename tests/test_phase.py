from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from vibe import phase
from vibe.phase import DOWN, NONE, UP

FIX = Path(__file__).parent / "fixtures"


def frame(close):
    c = np.asarray(close, float)
    idx = pd.bdate_range("2020-01-01", periods=len(c))
    return pd.DataFrame({"open": c, "high": c, "low": c, "close": c, "volume": 1.0}, index=idx)


def test_a_hand_counted_rise_flat_and_fall():
    """60 flat bars at 100, then +1 a bar. On bar 60 (close 101) ma20 = 100.05, ma60 ≈ 100.017
    and ma20 is 0.05 above 5 bars earlier, so up_ok holds from bar 60; the third in a row is bar
    62. Then three closes at 80: under ma20 at once, but ma20 still rises, so no down_ok; the
    third close under ma20 makes it 未判定."""
    rise = [100.0] * 60 + [100.0 + k for k in range(1, 21)]  # bars 60..79: 101..120
    st = phase.run(frame(rise))
    assert set(st[:62]) == {NONE} and st[62:] == [UP] * 18
    fall = rise + [80.0] * 3
    st = phase.run(frame(fall))
    assert st[80:] == [UP, UP, NONE]  # three closes under ma20; ma20 still above ma60
    assert phase.run(frame(fall), {"phase.exit": 2})[80:] == [UP, NONE, NONE]
    assert phase.run(frame(rise), {"phase.confirm": 5})[60:66] == [NONE] * 4 + [UP, UP]


def test_a_steady_fall_is_down_and_a_flat_tape_never_decides():
    st = phase.run(frame([200.0 - k for k in range(120)]))
    assert DOWN in st and UP not in st and st[-1] == DOWN
    assert set(phase.run(frame([50.0] * 200))) == {NONE}


def bars(symbol):
    return pd.read_csv(FIX / f"{symbol}.csv", index_col="date", parse_dates=["date"])


@pytest.mark.parametrize("symbol", ["1101.TW", "2330.TW", "2368.TW"])
def test_truncation_invariance(symbol):
    """Adding or changing bars after t never changes the phase of bar t."""
    b = bars(symbol)
    full = phase.run(b)
    rng = np.random.default_rng(0)
    for cut in sorted(rng.choice(np.arange(80, len(b)), 40, replace=False)):
        assert phase.run(b.iloc[:cut]) == full[:cut], cut
        later = b.copy()
        later.iloc[cut:, :4] *= 3.0  # a different future
        assert phase.run(later)[:cut] == full[:cut], cut


def test_1101_has_no_down_bar_in_the_2026_05_rise():
    b = bars("1101.TW")
    st = pd.Series(phase.run(b), index=b.index)
    assert DOWN not in set(st["2026-05-12":"2026-05-29"])
