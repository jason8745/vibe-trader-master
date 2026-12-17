"""Experiments: hit definitions, base rate, binomial test, sample split and finalize."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from vibe import chips, data, machine, phase
from vibe import experiment as X
from vibe.machine import EventHit, Known, Labels
from vibe.patterns.wyckoff import ACC, WYCKOFF

FIXTURE = Path(__file__).parent / "fixtures" / "2330.TW.csv"
W = X.WINDOW


# Hit definitions (docs/patterns/wyckoff.md section 5) ------------------------------------------


U, D, N = phase.UP, phase.DOWN, phase.NONE
UP, DN = "up", "down"  # answer-key legs


def test_binomial_tail_by_hand():
    assert X.binom_sf(8, 10, 0.5) == pytest.approx((45 + 10 + 1) / 1024)
    assert X.binom_sf(0, 10, 0.3) == 1.0
    assert X.binom_sf(3, 3, 0.2) == pytest.approx(0.008)
    assert X.binom_sf(1, 5, 0.0) == 0.0


# The window starts after confirmed_on; the base rate stays in one state ------------------------


def frame(n, close):
    c = np.asarray(close, float)
    idx = pd.bdate_range("2024-01-01", periods=n)
    return pd.DataFrame(
        {"open": c, "high": c + 0.5, "low": c - 0.5, "close": c, "volume": 1.0}, index=idx
    )


def one_event(bars, code, date_i, confirmed_i, states, top=None):
    d = [x.date().isoformat() for x in bars.index]
    e = EventHit("X", d[date_i], code, ACC, ACC, None, [], 1.0, confirmed_on=d[confirmed_i])
    known = [Known(s, top, 1.0, None, None) for s in states]
    return Labels([e], [], [], known)


# Studies on the 2330 fixture ------------------------------------------------------------------


@pytest.fixture
def fixture_data(monkeypatch):
    full = pd.read_csv(FIXTURE, index_col="date", parse_dates=["date"])
    seen = []

    def load(symbol, start, end):
        seen.append(end)
        return state["bars"].loc[start:end]

    state = {"bars": full, "seen": seen}

    def no_chips(*a, **k):
        raise chips.ChipsUnavailable("測試中不連線")

    monkeypatch.setattr(data, "load_bars", load)
    monkeypatch.setattr(chips, "institutional", no_chips)
    return state


ARGS = dict(
    hypothesis="以預設門檻檢驗威科夫事件。",
    params={},
    universe=["2330.TW"],
    start="2015-01-01",
    end="2025-10-31",
)


def test_applicability_numbers(fixture_data):
    bars = fixture_data["bars"].loc["2015-01-01":"2023-10-30"]
    lab = machine.run(bars, WYCKOFF, "2330.TW")
    a = X.applicability(bars, lab)
    assert a["verdict"] == "適用" and a["failed"] == [] and a["complete_ranges"] >= 1
    assert a["turnover_median_20d"] == pytest.approx(
        float((bars.close * bars.volume).rolling(20).mean().median())
    )
    thin = bars.assign(volume=bars.volume / 1e4)  # NT$ 0.9 million a day
    t = X.applicability(thin, lab)
    assert t["verdict"] == "不適用" and t["failed"] == ["turnover"]
    short = X.applicability(bars.iloc[:200], machine.run(bars.iloc[:200], WYCKOFF, "x"))
    assert "bars" in short["failed"]
