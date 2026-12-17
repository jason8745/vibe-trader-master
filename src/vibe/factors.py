"""Single-stock time-series factors and their catalog (docs/patterns/wyckoff.md section 2).

Every factor is causal: the value on bar t uses bars up to t only. Ratios over a zero range
(H == L, zero volume) are NaN, and NaN propagates. Factors that need a level or a date from the
state machine take it as keyword arguments, listed in Factor.params.
"""

from dataclasses import dataclass
from typing import Callable

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class Factor:
    id: str
    theme: str
    columns: tuple[str, ...]
    warmup: int  # bars before the first value that can be non-NaN
    doc: str
    fn: Callable[..., pd.Series]
    params: tuple[str, ...] = ()  # supplied by the state machine
    source: str = ""


def _div(a, b) -> pd.Series:
    return a / b.where(b != 0)


def _range(b):
    return b.high - b.low


def vol_ratio20(b):
    return _div(b.volume, b.volume.shift(1).rolling(20).mean())


def vol_max60(b):
    top = b.volume.rolling(60).max()
    return (b.volume >= top).astype(float).where(top.notna())


def vol_vs(b, ref):
    """Volume relative to the volume on date `ref`; NaN before `ref`."""
    v = b.volume / b.volume.loc[ref]
    return v.where(b.index >= pd.Timestamp(ref))


def klen(b):
    return _div(_range(b), b.close)


def body(b):
    return _div((b.close - b.open).abs(), _range(b))


def kup(b):
    return _div(b.high - np.maximum(b.open, b.close), _range(b))


def klow(b):
    return _div(np.minimum(b.open, b.close) - b.low, _range(b))


def close_pos(b):
    return _div(b.close - b.low, _range(b))


def atr20(b):
    prev = b.close.shift(1)
    tr = pd.concat([_range(b), (b.high - prev).abs(), (b.low - prev).abs()], axis=1).max(axis=1)
    return tr.where(prev.notna()).rolling(20).mean()


def ma60_slope(b):
    """Average daily relative change of the 60-day moving average over the last 20 bars."""
    ma = b.close.rolling(60).mean()
    return _div(ma - ma.shift(20), 20 * ma.shift(20))


def new_low60(b):
    prev = b.low.shift(1).rolling(60).min()
    return (b.low < prev).astype(float).where(prev.notna())


def new_high60(b):
    prev = b.high.shift(1).rolling(60).max()
    return (b.high > prev).astype(float).where(prev.notna())


def rsv(b, top, bottom):
    return (b.close - bottom) / (top - bottom) if top != bottom else b.close * np.nan


def cord20(b):
    """qlib CORD20: correlation of close ratio and log volume ratio over 20 bars."""
    return (
        (b.close / b.close.shift(1)).rolling(20).corr(np.log(_div(b.volume, b.volume.shift(1)) + 1))
    )


def updown_vol20(b):
    chg = b.close.diff()
    up = b.volume.where(chg > 0, 0.0).where(chg.notna())
    down = b.volume.where(chg < 0, 0.0).where(chg.notna())
    return _div(
        up.rolling(20).sum() - down.rolling(20).sum(), b.volume.where(chg.notna()).rolling(20).sum()
    )


def back_inside(b, level, side="below"):
    """On the bar whose close is back inside the range after a break: trading days since the bar
    that first broke `level`, which counts as 0 (a same-bar reclaim is 0). NaN elsewhere.

    side="below": a break is low < level, inside is close >= level (Spring).
    side="above": a break is high > level, inside is close <= level (UTAD).
    """
    if side == "below":
        broke, out = b.low.to_numpy() < level, b.close.to_numpy() < level
    else:
        broke, out = b.high.to_numpy() > level, b.close.to_numpy() > level
    res, run = np.full(len(b), np.nan), 0  # run: consecutive closes outside before this bar
    for t in range(len(b)):
        if out[t]:
            run += 1
            continue
        if run or broke[t]:
            res[t] = run
        run = 0
    return pd.Series(res, index=b.index)


def profile_at(b, s: int, t: int, buckets: int = 20):
    """Volume profile of bars s..t−1 (positions): `buckets` equal price buckets between their
    lowest low and highest high, each bar's volume spread over the buckets in proportion to how
    much of its [low, high] each bucket covers (all of it into one bucket when high == low).
    An approximation from daily bars, not traded-at-price volume. Returns (edges, volumes), or
    None when there are no bars or no price range."""
    w = b.iloc[s:t]
    if not len(w):
        return None
    lo, hi = w.low.min(), w.high.max()
    if hi <= lo:
        return None
    edges = lo + (hi - lo) * np.arange(buckets + 1) / buckets
    L, H, V = (w[k].to_numpy(float)[:, None] for k in ("low", "high", "volume"))
    span = H - L
    cover = np.clip(np.minimum(H, edges[1:]) - np.maximum(L, edges[:-1]), 0, None)
    share = np.divide(cover, span, out=np.zeros_like(cover), where=span > 0)
    flat = (span[:, 0] == 0).nonzero()[0]
    k = np.minimum(((L[flat, 0] - lo) / (hi - lo) * buckets).astype(int), buckets - 1)
    share[flat, k] = 1.0
    return edges, (share * V).sum(axis=0)


def poc_at(b, s: int, t: int, buckets: int = 20) -> float:
    """Point of control of bars s..t−1: the midpoint of the bucket with the most volume."""
    prof = profile_at(b, s, t, buckets)
    if prof is None:
        return np.nan
    edges, vol = prof
    k = int(np.argmax(vol))
    return (edges[k] + edges[k + 1]) / 2


def lvn_at(b, s: int, t: int, price: float, buckets: int = 20) -> float:
    """Volume in the bucket holding `price` (profile of bars s..t−1) over the mean bucket
    volume; 0 outside the profile's price range, where nothing has traded."""
    prof = profile_at(b, s, t, buckets)
    if prof is None:
        return np.nan
    edges, vol = prof
    if not edges[0] <= price <= edges[-1]:
        return 0.0
    k = min(int(np.searchsorted(edges, price, side="right")) - 1, buckets - 1)
    return float(vol[k] / vol.mean())


def poc(b, start, buckets=20):
    """poc_at for every bar after `start`; NaN on and before it."""
    s = b.index.get_loc(pd.Timestamp(start))
    res = [poc_at(b, s, t, buckets) if t > s else np.nan for t in range(len(b))]
    return pd.Series(res, index=b.index)


def lvn(b, start, buckets=20):
    """lvn_at of each bar's low, profile from `start` to the bar before; NaN on and before it."""
    s = b.index.get_loc(pd.Timestamp(start))
    lows = b.low.to_numpy(float)
    res = [lvn_at(b, s, t, lows[t], buckets) if t > s else np.nan for t in range(len(b))]
    return pd.Series(res, index=b.index)


OHLC = ("open", "high", "low", "close")
FACTORS = [
    Factor(
        "vol_ratio20",
        "量能",
        ("volume",),
        20,
        "當日成交量除以前 20 日平均量（不含當日）。",
        vol_ratio20,
        source="qlib158 vma20 的倒數，改為不含當日",
    ),
    Factor(
        "vol_max60",
        "量能",
        ("volume",),
        59,
        "當日量是否為近 60 日（含當日）最大，是為 1、否為 0。",
        vol_max60,
        source="影片「階段性天量」",
    ),
    Factor(
        "vol_vs",
        "量能",
        ("volume",),
        0,
        "當日量除以指定事件當日的量，例如 ST 對 SC。",
        vol_vs,
        ("ref",),
        "影片 11:31",
    ),
    Factor("klen", "K 線", ("high", "low", "close"), 0, "振幅 (H−L)/C。", klen, source="qlib158"),
    Factor(
        "body", "K 線", OHLC, 0, "實體占振幅比例 |C−O|/(H−L)。", body, source="影片「實體飽滿」"
    ),
    Factor(
        "kup",
        "K 線",
        OHLC,
        0,
        "上影線占振幅比例 (H−max(O,C))/(H−L)。",
        kup,
        source="qlib158 kup，改以振幅正規化",
    ),
    Factor(
        "klow",
        "K 線",
        OHLC,
        0,
        "下影線占振幅比例 (min(O,C)−L)/(H−L)。",
        klow,
        source="qlib158 klow，改以振幅正規化",
    ),
    Factor(
        "close_pos",
        "K 線",
        ("high", "low", "close"),
        0,
        "收盤在當日振幅中的位置 (C−L)/(H−L)，1 為收在最高。",
        close_pos,
        source="qlib158 ksft 的同義形式；影片「收盤價過濾器」",
    ),
    Factor(
        "atr20",
        "波動",
        ("high", "low", "close"),
        20,
        "20 日平均真實波幅（簡單平均）。",
        atr20,
        source="常用",
    ),
    Factor(
        "ma60_slope",
        "趨勢",
        ("close",),
        79,
        "60 日均線近 20 日的平均每日變化率，負值代表均線下彎。",
        ma60_slope,
        source="判斷下跌／上漲前提",
    ),
    Factor(
        "new_low60",
        "趨勢",
        ("low",),
        60,
        "當日低點是否低於前 60 日最低點，是為 1。",
        new_low60,
        source="常用",
    ),
    Factor(
        "new_high60",
        "趨勢",
        ("high",),
        60,
        "當日高點是否高於前 60 日最高點，是為 1。",
        new_high60,
        source="常用",
    ),
    Factor(
        "rsv",
        "區間",
        ("close",),
        0,
        "收盤在區間中的位置 (C−下緣)/(上緣−下緣)。",
        rsv,
        ("top", "bottom"),
        "qlib158 rsv20，改用狀態機區間",
    ),
    Factor(
        "cord20",
        "量價",
        ("close", "volume"),
        20,
        "20 日內價格變化與量變化的相關係數；努力與結果是否一致。",
        cord20,
        source="qlib158；L3",
    ),
    Factor(
        "updown_vol20",
        "量價",
        ("close", "volume"),
        20,
        "20 日內上漲日量減下跌日量，除以總量；正值偏吸籌。",
        updown_vol20,
        source="概念取自 qlib158 VSUMD20，但依收盤漲跌分日，與公式指標 VSUMD20 不同；吸籌／派發傾向",
    ),
    Factor(
        "back_inside",
        "區間",
        ("high", "low", "close"),
        0,
        "跌破（或突破）區間邊界後第幾個交易日收盤回到區間內；跌破當根記 0，當根收回為 0、隔日收回為 1。只在收回當日有值。",
        back_inside,
        ("level", "side"),
        "影片 15:18",
    ),
    Factor(
        "poc",
        "區間",
        ("low", "high", "close", "volume"),
        1,
        "區間起點至前一日的成交量分布（20 等分價格格，每根成交量依其高低區間與各格重疊的比例分配；為日 K 近似，非實際分價成交）中，成交量最大格的中點。",
        poc,
        ("start",),
        "影片 32:00",
    ),
    Factor(
        "lvn",
        "區間",
        ("low", "high", "volume"),
        1,
        "當根低點所在價格格的成交量除以各格平均成交量（分布同 poc，自區間起點至前一日）；低點在分布範圍外為 0。",
        lvn,
        ("start",),
        "影片 32:00「成交量卻異常稀疏」",
    ),
]
BY_ID = {f.id: f for f in FACTORS}


def catalog() -> str:
    """The factor catalog as a Markdown table, for list_factors."""
    lines = [
        "| id | 主題 | 說明 | 需要欄位 | 暖機根數 | 由狀態機提供 |",
        "|---|---|---|---|---:|---|",
    ]
    lines += [
        f"| `{f.id}` | {f.theme} | {f.doc} | {', '.join(f.columns)} | {f.warmup} | {', '.join(f.params) or '—'} |"
        for f in FACTORS
    ]
    return "\n".join(lines)
