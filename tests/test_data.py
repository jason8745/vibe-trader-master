import datetime as dt
import os

import numpy as np
import pandas as pd
import pytest
from conftest import random_bars

from vibe import data


def test_search_by_name_and_code():
    assert data.search_stock("台積電")[0]["symbol"] == "2330.TW"
    assert data.search_stock("2330")[0]["name"] == "台積電"
    assert data.search_stock("2330.TW")[0]["code"] == "2330"
    assert data.search_stock("6488")[0]["symbol"] == "6488.TWO"
    assert data.search_stock("  ") == []


def test_exact_code_ranks_before_prefix_and_name_matches():
    codes = [s["code"] for s in data.search_stock("0050")]
    assert codes[0] == "0050"
    assert all(c.startswith("0050") for c in codes)


def test_stock_list_symbols_match_market():
    stocks = data.stock_list()
    assert len(stocks) > 2000
    for s in stocks:
        assert s["symbol"].endswith(".TW" if s["market"] == "TWSE" else ".TWO"), s


@pytest.fixture
def offline(monkeypatch):
    calls = []

    def fake_download(symbol, start, end):
        calls.append((symbol, start, end))
        return random_bars(n=20)

    monkeypatch.setattr(data, "_download", fake_download)
    return calls


def test_past_ranges_are_cached_exactly(offline):
    first = data.load_bars("2330.TW", "2025-01-01", "2025-02-01")
    second = data.load_bars("2330.TW", "2025-01-01", "2025-02-01")
    assert len(offline) == 1
    assert list(second.columns) == list(data.BAR_COLUMNS)
    pd.testing.assert_frame_equal(first, second, check_freq=False, check_exact=True)


def test_ranges_touching_today_are_not_cached(offline):
    today = dt.datetime.now(data.TAIPEI).date().isoformat()
    data.load_bars("2330.TW", "2025-01-01", today)
    data.load_bars("2330.TW", "2025-01-01", today)
    assert len(offline) == 2


@pytest.mark.parametrize("start,end", [("2025-13-01", "2025-12-31"), ("2025-03-01", "2025-02-01")])
def test_bad_ranges_raise(offline, start, end):
    with pytest.raises(data.DataError):
        data.load_bars("2330.TW", start, end)


@pytest.mark.skipif(not os.environ.get("VIBE_LIVE"), reason="set VIBE_LIVE=1 to hit yfinance")
def test_live_2330():
    bars = data.load_bars("2330.TW", "2025-06-01", "2025-06-30")
    assert list(bars.columns) == list(data.BAR_COLUMNS)
    assert (bars.loc["2025-06-12", "open"], bars.loc["2025-06-12", "close"]) == (1055.0, 1045.0)


def test_an_incomplete_bar_is_dropped_never_cached_and_fetched_again(monkeypatch):
    """The source may send a bar with no close; one NaN close would break every rolling value
    and the page's JSON. It is dropped, the range is not cached, and a range cached with it is
    fetched again, so the bar is filled once the source has it."""
    bars = random_bars(n=20)
    holed = bars.copy()
    holed.iloc[-1, holed.columns.get_loc("close")] = np.nan
    calls = []
    monkeypatch.setattr(data, "_download", lambda *a: calls.append(a) or holed)
    got = data.load_bars("2330.TW", "2025-01-01", "2025-02-01")
    assert len(got) == 19 and got.close.notna().all()
    data.load_bars("2330.TW", "2025-01-01", "2025-02-01")
    assert len(calls) == 2  # not cached while incomplete
    path = data.cache_dir() / "ohlcv" / "2330.TW_2025-01-01_2025-03-01.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    holed.rename_axis("date").to_csv(path)  # cached by an older version, NaN and all
    monkeypatch.setattr(data, "_download", lambda *a: calls.append(a) or bars)
    fixed = data.load_bars("2330.TW", "2025-01-01", "2025-03-01")
    assert len(calls) == 3 and len(fixed) == 20
    assert fixed.close.iloc[-1] == pytest.approx(bars.close.iloc[-1])
    data.load_bars("2330.TW", "2025-01-01", "2025-03-01")
    assert len(calls) == 3  # complete now, so cached


def test_a_bare_code_gets_its_market_suffix():
    assert (
        data.resolve_symbol("1101") == "1101.TW" and data.resolve_symbol(" 2330.tw ") == "2330.TW"
    )
    otc = next(s for s in data.stock_list() if s["symbol"].endswith(".TWO"))
    assert data.resolve_symbol(otc["code"]) == otc["symbol"]
    with pytest.raises(data.DataError, match="search_stock"):
        data.resolve_symbol("9999999")


def test_a_narrower_range_inside_a_cached_one_is_read_from_the_cache(offline, monkeypatch):
    """Changing the period used to download again: the cache was keyed by the exact range."""
    year = random_bars(n=250, start="2024-01-01").rename_axis("date")
    monkeypatch.setattr(data, "_download", lambda *a: offline.append(a) or year)
    data.load_bars("2330.TW", "2024-01-01", "2024-12-31")
    got = data.load_bars("2330.TW", "2024-03-01", "2024-06-30")
    assert len(offline) == 1
    assert got.index[0] >= pd.Timestamp("2024-03-01") and got.index[-1] <= pd.Timestamp(
        "2024-06-30"
    )
    pd.testing.assert_frame_equal(got, year.loc["2024-03-01":"2024-06-30"], check_freq=False)
    data.load_bars("2330.TW", "2023-12-01", "2024-06-30")  # not covered: downloaded
    assert len(offline) == 2
