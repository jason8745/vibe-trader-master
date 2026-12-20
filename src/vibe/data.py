"""Market data: daily bars from yfinance with a local cache, and the Taiwan stock list."""

import datetime as dt
import json
import os
from functools import cache
from pathlib import Path

import pandas as pd

TAIPEI = dt.timezone(dt.timedelta(hours=8))
STOCKS_JSON = Path(__file__).with_name("taiwan_stocks.json")
BAR_COLUMNS = ("open", "high", "low", "close", "volume")


class DataError(Exception):
    pass


def cache_dir() -> Path:
    return Path(os.environ.get("VIBE_CACHE", Path.home() / ".cache" / "vibe-trader-master"))


def _parse_date(s: str) -> dt.date:
    try:
        return dt.date.fromisoformat(s)
    except ValueError as e:
        raise DataError(f"日期須為 YYYY-MM-DD 格式，收到 {s!r}。") from e


def _download(symbol: str, start: dt.date, end: dt.date) -> pd.DataFrame:
    import yfinance as yf

    raw = yf.Ticker(symbol).history(
        start=start.isoformat(),
        end=(end + dt.timedelta(days=1)).isoformat(),
        auto_adjust=False,
    )
    if raw.empty:
        raise DataError(f"{symbol} 在 {start} 至 {end} 之間沒有資料。")
    bars = pd.DataFrame(
        {
            "open": raw["Open"],
            "high": raw["High"],
            "low": raw["Low"],
            "close": raw["Close"],
            "volume": raw["Volume"],
        }
    )
    bars.index = pd.DatetimeIndex(raw.index.tz_localize(None).normalize(), name="date")
    return bars.astype(float)


def load_bars(symbol: str, start: str, end: str) -> pd.DataFrame:
    """Daily bars, split-adjusted but not dividend-adjusted.

    Ranges that end before today (Taipei) are cached; a range touching today may still change.
    A range inside a cached one is read from it, so narrowing the period never downloads again.
    A bar missing its open, high, low or close (an incomplete bar from the source) is dropped:
    one NaN close would break every rolling value and the page's JSON. A range with such a bar
    is never cached, and one cached that way (before 0.4.0) is fetched again, so the bar is
    filled once the source has it.
    """
    s, e = _parse_date(start), _parse_date(end)
    if s > e:
        raise DataError(f"起日 {start} 晚於迄日 {end}。")
    path = cache_dir() / "ohlcv" / f"{symbol.upper()}_{s}_{e}.csv"
    if path.exists() and (cached := _read(path)) is not None:
        return cached
    for f in path.parent.glob(f"{symbol.upper()}_*_*.csv"):  # a cached range that covers it
        a, b = f.stem.removeprefix(f"{symbol.upper()}_").split("_")
        if a <= str(s) and str(e) <= b and (cached := _read(f)) is not None:
            return cached.loc[str(s) : str(e)]
    bars = _download(symbol, s, e).rename_axis("date")
    if e < dt.datetime.now(TAIPEI).date() and len(_complete(bars)) == len(bars):
        path.parent.mkdir(parents=True, exist_ok=True)
        bars.to_csv(path)
    return _complete(bars)


def _read(path: Path) -> pd.DataFrame | None:
    """A cached range, or None when it holds an incomplete bar (cached before 0.4.0)."""
    cached = pd.read_csv(path, index_col="date", parse_dates=["date"])[list(BAR_COLUMNS)]
    return cached if len(_complete(cached)) == len(cached) else None


def _complete(bars: pd.DataFrame) -> pd.DataFrame:
    return bars.dropna(subset=["open", "high", "low", "close"])


@cache
def stock_list() -> list[dict]:
    return json.loads(STOCKS_JSON.read_text(encoding="utf-8"))


@cache
def _names() -> dict[str, str]:
    return {s["symbol"]: s["name"] for s in stock_list()}


def stock_name(symbol: str) -> str | None:
    """Chinese name of a listed Taiwan stock or ETF, or None for symbols outside the list."""
    return _names().get(symbol.strip().upper())


def resolve_symbol(code: str) -> str:
    """A bare code gets its market suffix from the stock list ("2308" → "2308.TW", an OTC code →
    ".TWO"); a code with a suffix is kept as written."""
    c = code.strip().upper()
    if "." in c:
        return c
    hit = next((s["symbol"] for s in stock_list() if s["code"] == c), None)
    if hit is None:
        raise DataError(f"查無代號 {c}；請以 search_stock 查詢股票名稱或代號。")
    return hit


def search_stock(query: str, limit: int = 10) -> list[dict]:
    q = query.strip().upper().removesuffix(".TWO").removesuffix(".TW")
    if not q:
        return []
    stocks = stock_list()
    ranked = (
        [s for s in stocks if s["code"] == q]
        + [s for s in stocks if s["code"].startswith(q) and s["code"] != q]
        + [s for s in stocks if q in s["name"].upper() and not s["code"].startswith(q)]
    )
    return ranked[:limit]
