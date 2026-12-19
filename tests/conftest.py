import gzip
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from vibe import chips, fundamentals, market

PAGES = Path(__file__).parent / "fixtures" / "mops"
# ponytail: fixtures/1101.TW.csv is a real TWSE daily series used under the code 1101 only;
# its prices are not 1101's. Expected numbers in the tests come from this file, not the market.


def random_bars(n=300, seed=7, start="2025-01-01") -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    c = (100 * np.cumprod(1 + rng.normal(0.0005, 0.02, n))).round(2)
    o = (c * (1 + rng.normal(0, 0.005, n))).round(2)
    return pd.DataFrame(
        {
            "open": o,
            "high": np.maximum(o, c),
            "low": np.minimum(o, c),
            "close": c,
            "volume": 1000.0,
        },
        index=pd.bdate_range(start, periods=n),
    )


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Keep every test away from the real cache, config and research folder."""
    monkeypatch.setenv("VIBE_CACHE", str(tmp_path / "cache"))
    monkeypatch.setenv("VIBE_CONFIG", str(tmp_path / "config"))
    monkeypatch.delenv("VIBE_WORKSPACE", raising=False)
    monkeypatch.setattr("vibe.workspace.DEFAULT", tmp_path / "research")
    # No network: every test gets a fresh FakeMarket (set market.source.bars and so on to give
    # it data); no stock has fundamentals unless a test asks for the `mops` fixture.
    monkeypatch.setattr(market, "source", FakeMarket())
    monkeypatch.setattr(fundamentals, "_get", _no_network)
    return tmp_path


class FakeMarket:
    """The tests' MarketData (vibe.market): no bars, no reports, no flows until a test sets
    the method it needs."""

    def bars(self, symbol, start, end):
        raise AssertionError(f"this test gave no bars: {symbol}")

    def monthly(self, symbol, offline=False):
        raise fundamentals.FundRefused("測試中不提供基本面")

    quarterly = monthly

    def institutional(self, symbol, start, end):
        raise chips.ChipsUnavailable("測試中不連線")


def _no_network(url, body=None):
    raise AssertionError(f"tests never fetch: {url}")


@pytest.fixture
def mops(monkeypatch):
    """Fundamentals from saved pages (tests/fixtures/mops/*.html.gz, named as the cache names
    them: revenue <mkt>_<roc>_<m>_<f>.html, quarters q_<mkt>_<roc>_<q>.html); any other page
    is absent. Returns the list of URLs asked for (a quarter's with its query)."""
    asked = []

    def get(url, body=None):
        if body:
            q = dict(x.split("=") for x in body.split("&"))
            asked.append(f"{url}?{body}")
            f = PAGES / f"q_{q['TYPEK']}_{q['year']}_{int(q['season'])}.html.gz"
            return gzip.decompress(f.read_bytes()) if f.exists() else b""
        asked.append(url)
        mkt, name = url.split("/")[-2], url.split("/")[-1].removeprefix("t21sc03_")
        f = PAGES / f"{mkt}_{name}.gz"
        return gzip.decompress(f.read_bytes()) if f.exists() else b""

    market.source.monthly = market.Live().monthly  # the real parsing, on the saved pages
    market.source.quarterly = market.Live().quarterly
    monkeypatch.setattr(fundamentals, "_get", get)
    monkeypatch.setattr(fundamentals, "GAP", 0.0)
    return asked


# Helpers only the tests use (moved from the package in 1.0.0) ----------------------------------


def view_at(p: dict, t: int) -> dict:
    """What the page shows at replay position t (mirrors app.js)."""
    return {
        "events": [(e["code"], e["date"], e["confirmed_on"]) for e in p["events"] if e["ci"] <= t],
        "states": p["states"][: t + 1],
        "ranges": [
            {
                "kind": r["kind"],
                "start_i": r["start_i"],
                "end_i": r["end_i"] if r["closed_i"] is not None and r["closed_i"] <= t else None,
                "top": r["top"] if r["top_i"] is not None and r["top_i"] <= t else None,
                "bottom": r["bottom"] if r["bottom_i"] is not None and r["bottom_i"] <= t else None,
                "invalid": r["invalid"]
                if r["invalid_i"] is not None and r["invalid_i"] <= t
                else None,
            }
            for r in p["ranges"]
            if r["start_i"] <= t
        ],
        "premise_exits": [x["reason"] for x in p.get("premise_exits", []) if x["i"] <= t],
        "review": [(x["code"], x["class"]) for x in p.get("review", []) if x["asof_i"] <= t],
        "profile": p["profiles"][t],
    }


def list_reviews(ws, symbol=None) -> list[dict]:
    q, args = "SELECT * FROM reviews", ()
    if symbol:
        q, args = q + " WHERE symbol = ?", (symbol,)
    from contextlib import closing

    from vibe.store import connect

    with closing(connect(ws)) as con:
        rows = con.execute(q + " ORDER BY asof, id", args).fetchall()
    return [dict(r) | {"items": __import__("json").loads(r["items"])} for r in rows]
