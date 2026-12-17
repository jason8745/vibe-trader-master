"""Institutional net buying and margin balances from FinMind, cached per stock.

Chips only validate ranges (docs/patterns/wyckoff.md section 6); they never enter event
conditions. There is no second source: when FinMind fails, callers report why and leave the
validation out, never filling with zeros. Values are in lots (張, 1,000 shares) and aligned by
data date: a range sums the values of its own trading days only.
"""

import datetime as dt
import json
import os
import urllib.error
import urllib.parse
import urllib.request

import pandas as pd

from vibe.data import TAIPEI, _parse_date, cache_dir

API = "https://api.finmindtrade.com/api/v4/data"
INSTITUTIONAL = "TaiwanStockInstitutionalInvestorsBuySell"
MARGIN = "TaiwanStockMarginPurchaseShortSale"
GROUPS = {  # FinMind investor name -> our group
    "Foreign_Investor": "foreign",
    "Foreign_Dealer_Self": "foreign",
    "Investment_Trust": "trust",
    "Dealer_self": "dealer",
    "Dealer_Hedging": "dealer",
}
INST_COLUMNS = ("foreign", "trust", "dealer", "total")  # net buy, lots
MARGIN_COLUMNS = ("margin_balance", "short_balance")  # lots, as FinMind reports them


class ChipsUnavailable(Exception):
    """FinMind failed; the message is the reason shown to the user."""


def _fetch(dataset: str, code: str, start: dt.date, end: dt.date) -> list[dict]:
    q = urllib.parse.urlencode(
        {"dataset": dataset, "data_id": code, "start_date": start, "end_date": end}
    )
    req = urllib.request.Request(f"{API}?{q}")
    if token := os.environ.get("FINMIND_TOKEN"):
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            body = json.load(r)
    except urllib.error.HTTPError as e:  # before OSError: HTTPError is one
        if e.code == 402:
            raise ChipsUnavailable("超過 FinMind 額度") from e
        raise ChipsUnavailable(f"FinMind 回應錯誤：HTTP {e.code}") from e
    except (OSError, ValueError) as e:
        raise ChipsUnavailable(f"FinMind 連線失敗：{e}") from e
    if body.get("status") != 200:
        raise ChipsUnavailable(f"FinMind 回應錯誤：{body.get('msg', '未知')}")
    return body.get("data", [])


def _shape(dataset: str, rows: list[dict]) -> pd.DataFrame:
    if dataset == INSTITUTIONAL:
        if not rows:
            return pd.DataFrame(columns=INST_COLUMNS, index=pd.DatetimeIndex([], name="date"))
        df = pd.DataFrame(rows)
        unknown = sorted(set(df["name"]) - set(GROUPS))
        if unknown:  # dropping them would silently count them as zero
            raise ChipsUnavailable(f"FinMind 回傳未知的法人名稱：{', '.join(unknown)}")
        df["group"] = df["name"].map(GROUPS)
        df["net"] = (df["buy"] - df["sell"]) / 1000
        # A reported day lists every group FinMind has; an absent group traded nothing that day.
        out = df.pivot_table("net", "date", "group", aggfunc="sum", fill_value=0.0)
        out = out.reindex(columns=INST_COLUMNS[:-1], fill_value=0.0)
        out["total"] = out.sum(axis=1)
    else:
        if not rows:
            return pd.DataFrame(columns=MARGIN_COLUMNS, index=pd.DatetimeIndex([], name="date"))
        df = pd.DataFrame(rows).set_index("date")
        out = df[["MarginPurchaseTodayBalance", "ShortSaleTodayBalance"]]
        out.columns = list(MARGIN_COLUMNS)
    out.index = pd.DatetimeIndex(pd.to_datetime(out.index), name="date")
    return out.astype(float).sort_index()


def _load(dataset: str, symbol: str, start: str, end: str) -> pd.DataFrame:
    s, e = _parse_date(start), _parse_date(end)
    code = symbol.strip().upper().split(".")[0]
    path = cache_dir() / "chips" / f"{dataset}_{code}_{s}_{e}.csv"
    if path.exists():
        return pd.read_csv(path, index_col="date", parse_dates=["date"])
    out = _shape(dataset, _fetch(dataset, code, s, e))
    if e < dt.datetime.now(TAIPEI).date():  # today's figures may still be published later
        path.parent.mkdir(parents=True, exist_ok=True)
        out.to_csv(path)
    return out


def institutional(symbol: str, start: str, end: str) -> pd.DataFrame:
    """Daily net buy of foreign investors, investment trusts and dealers, and their total (lots)."""
    return _load(INSTITUTIONAL, symbol, start, end)


def margin(symbol: str, start: str, end: str) -> pd.DataFrame:
    """Daily margin purchase and short sale balances (lots)."""
    return _load(MARGIN, symbol, start, end)


MIN_COVERAGE = 0.8  # provisional


def range_flow(
    inst: pd.DataFrame, bars: pd.DataFrame, start: str, end: str | None, asof: str
) -> dict:
    """Institutional net buy over the range's trading days from start to min(end, asof), in lots
    and as a share of the volume on the same days. Only days with chip data count, on both
    sides of the ratio; below MIN_COVERAGE the ratio is missing, with the reason.

    asof is required: a range is only summed up to the day the caller stands on (an experiment's
    confirmed_on, a replay's t). end=None means the range has not ended."""
    stop = asof if end is None else min(end, asof)
    days = bars.loc[start:stop].index
    if not len(days):
        raise ValueError(f"截至 {asof} 區間尚未開始（起日 {start}）。")
    net = inst.reindex(days)["total"]
    have = net.notna()
    vol_lots = bars.loc[days, "volume"][have].sum() / 1000
    total = net.sum(min_count=1)  # no chip data at all is NaN, never 0
    coverage = float(have.mean()) if len(days) else float("nan")
    out = {
        "net_lots": float(total),
        "net_ratio": float(total / vol_lots) if vol_lots else float("nan"),
        "days": len(days),
        "missing_days": int((~have).sum()),
        "coverage": coverage,
        "in_progress": end is None or asof < end,
        "reason": None,
    }
    if not coverage >= MIN_COVERAGE:
        out["net_ratio"] = float("nan")
        out["reason"] = f"籌碼資料覆蓋不足（{coverage:.0%}）"
    return out
