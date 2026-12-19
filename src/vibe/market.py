"""The market-data port (1.0.1): what the service and the dashboard need from outside. They call
market.source, never the fetching modules, so a test (or another data vendor) swaps one object.

Live is the gateway: Yahoo daily bars (vibe.data), MOPS revenue and quarterly reports
(vibe.fundamentals) and FinMind institutional flows (vibe.chips), all cached and limited to the
hosts in plugin.json.
"""

from typing import Protocol

import pandas as pd


class MarketData(Protocol):
    def bars(self, symbol: str, start: str, end: str) -> pd.DataFrame:
        """Daily OHLCV, split-adjusted, not dividend-adjusted."""

    def monthly(self, symbol: str, offline: bool = False) -> tuple[dict, list]:
        """(report month → {rev, prev, last}, the month list); FundRefused when there is none."""

    def quarterly(self, symbol: str, offline: bool = False) -> tuple[dict, list]:
        """(quarter → {gm, opm, eps}, the quarter list); FundRefused when there is none."""

    def institutional(self, symbol: str, start: str, end: str) -> pd.DataFrame:
        """Daily net buy by investor type (lots); ChipsUnavailable when it cannot be had."""


class Live:
    def bars(self, symbol, start, end):
        from vibe import data

        return data.load_bars(symbol, start, end)

    def monthly(self, symbol, offline=False):
        from vibe import fundamentals

        return fundamentals.monthly(symbol, offline)

    def quarterly(self, symbol, offline=False):
        from vibe import fundamentals

        return fundamentals.quarterly(symbol, offline)

    def institutional(self, symbol, start, end):
        from vibe import chips

        return chips.institutional(symbol, start, end)


source: MarketData = Live()
