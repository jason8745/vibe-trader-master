"""Each factor against values worked out by hand on tiny bars, plus causality and warm-up."""

import math

import numpy as np
import pandas as pd
import pytest
from conftest import random_bars

from vibe import factors as F


def bars(o, h, l, c, v=None):  # noqa: E741
    n = len(c)
    return pd.DataFrame(
        {
            "open": o,
            "high": h,
            "low": l,
            "close": c,
            "volume": v if v is not None else [1000.0] * n,
        },
        index=pd.bdate_range("2025-01-01", periods=n),
        dtype=float,
    )


def flat(n, close=100.0, volume=100.0):
    """n identical bars: open = close = 100, high 101, low 99."""
    return bars([close] * n, [close + 1] * n, [close - 1] * n, [close] * n, [volume] * n)


def test_candle_shape():
    # O=10 H=14 L=8 C=12: range 6, body 2, upper shadow 2, lower shadow 2, close 4 above low.
    b = bars([10, 12], [14, 12], [8, 12], [12, 12])
    assert F.klen(b).iloc[0] == pytest.approx(6 / 12)
    assert F.body(b).iloc[0] == pytest.approx(2 / 6)
    assert F.kup(b).iloc[0] == pytest.approx(2 / 6)
    assert F.klow(b).iloc[0] == pytest.approx(2 / 6)
    assert F.close_pos(b).iloc[0] == pytest.approx(4 / 6)
    # A bar with no range has no shape.
    for f in (F.body, F.kup, F.klow, F.close_pos):
        assert math.isnan(f(b).iloc[1])


def test_vol_ratio20_excludes_today():
    b = flat(22)
    b.iloc[20, b.columns.get_loc("volume")] = 300.0
    r = F.vol_ratio20(b)
    assert r.iloc[:20].isna().all()
    assert r.iloc[20] == pytest.approx(3.0)  # 300 / mean of twenty 100s
    assert r.iloc[21] == pytest.approx(100 / ((19 * 100 + 300) / 20))  # 100 / 110


def test_vol_max60_includes_today_and_ties():
    b = flat(61)
    v = F.vol_max60(b)
    assert v.iloc[:59].isna().all() and v.iloc[59] == 1.0  # equal to the max counts
    b.iloc[30, b.columns.get_loc("volume")] = 500.0
    v = F.vol_max60(b)
    assert v.iloc[59] == 0.0 and v.iloc[60] == 0.0


def test_vol_vs_is_nan_before_the_reference():
    b = flat(5)
    b["volume"] = [100.0, 300.0, 100.0, 50.0, 100.0]
    v = F.vol_vs(b, ref=b.index[1])
    assert math.isnan(v.iloc[0])
    assert list(v.iloc[1:]) == pytest.approx([1.0, 1 / 3, 1 / 6, 1 / 3])


def test_atr20_uses_the_previous_close():
    b = flat(21)  # every true range is 2 ...
    b.iloc[20, [b.columns.get_loc(k) for k in ("open", "high", "low", "close")]] = [
        104,
        106,
        103,
        105,
    ]  # ... except the last: max(3, |106-100|, |103-100|) = 6
    a = F.atr20(b)
    assert a.iloc[:20].isna().all()
    assert a.iloc[20] == pytest.approx((19 * 2 + 6) / 20)


def test_ma60_slope_on_a_straight_line():
    c = [100.0 + t for t in range(80)]
    b = bars(c, [x + 1 for x in c], [x - 1 for x in c], c)
    s = F.ma60_slope(b)
    assert s.iloc[:79].isna().all()
    # MA60 at t is 100 + t - 29.5; at t=79 it is 149.5, at t=59 it is 129.5.
    assert s.iloc[79] == pytest.approx((149.5 - 129.5) / (20 * 129.5))


def test_new_low_and_high_compare_with_the_previous_60():
    b = flat(62)
    b.iloc[60, b.columns.get_loc("low")] = 98.0
    b.iloc[61, b.columns.get_loc("high")] = 101.0  # equal to the previous max is not new
    lo, hi = F.new_low60(b), F.new_high60(b)
    assert lo.iloc[:60].isna().all()
    assert (lo.iloc[60], lo.iloc[61]) == (1.0, 0.0)
    assert hi.iloc[61] == 0.0


def test_rsv_against_a_range():
    b = flat(1)
    assert F.rsv(b, top=110, bottom=90).iloc[0] == pytest.approx(0.5)
    assert math.isnan(F.rsv(b, top=90, bottom=90).iloc[0])


def test_cord20_is_one_when_volume_follows_price():
    rng = np.random.default_rng(1)
    r = 1 + rng.normal(0, 0.02, 21)  # close ratios
    c = 100 * np.cumprod(r)
    v = 1000 * np.cumprod(np.exp(r) - 1)  # log(v_t / v_{t-1} + 1) == r_t exactly
    b = bars(c, c * 1.01, c * 0.99, c, v)
    assert F.cord20(b).iloc[20] == pytest.approx(1.0)
    assert F.cord20(b).iloc[:20].isna().all()


def test_updown_vol20():
    c = [100.0] + [101.0, 100.0] * 10  # ten up days, ten down days
    v = [1.0] + [300.0, 100.0] * 10
    b = bars(c, [x + 1 for x in c], [x - 1 for x in c], c, v)
    assert F.updown_vol20(b).iloc[20] == pytest.approx((3000 - 1000) / 4000)
    assert F.updown_vol20(b).iloc[:20].isna().all()


def test_back_inside_counts_days_after_the_break_bar():
    #            inside  same-bar  inside  out  out  back  inside
    low = [100, 95, 100, 94, 95, 96, 101]
    close = [102, 101, 102, 97, 98, 100, 102]
    b = bars(close, [x + 1 for x in close], low, close)
    s = F.back_inside(b, level=99, side="below")
    assert math.isnan(s.iloc[0])
    assert s.iloc[1] == 0  # long lower shadow, closed back inside the same day
    assert math.isnan(s.iloc[2])
    assert s.iloc[3:5].isna().all()  # still outside
    assert s.iloc[5] == 2  # broke on bar 3, back two trading days later
    assert math.isnan(s.iloc[6])


def test_back_inside_above_mirrors_below():
    high = [100, 105, 100, 106, 104]
    close = [99, 99, 99, 103, 100]
    b = bars(close, high, [x - 1 for x in close], close)
    s = F.back_inside(b, level=101, side="above")
    assert s.iloc[1] == 0 and math.isnan(s.iloc[3]) and s.iloc[4] == 1


def profile_bars():
    # 20 buckets of 1 between 90 and 110 (bar 0 spans them all).
    return bars(
        [100, 95.5, 100, 104.5, 96],
        [110, 96, 100, 105, 97.5],
        [90, 95, 100, 104, 95.5],
        [100, 95.5, 100, 104.5, 96],
        [2000, 900, 50, 5000, 200],
    )


def test_poc_spreads_each_bar_over_its_range_and_uses_bars_before_today():
    p = F.poc(profile_bars(), start=profile_bars().index[0])
    assert math.isnan(p.iloc[0])
    assert p.iloc[1] == 90.5  # bar 0 alone: 100 in every bucket; a tie takes the lowest
    assert p.iloc[2] == 95.5  # + bar 1, all 900 inside [95, 96]: bucket 5 has 1000
    assert p.iloc[3] == 95.5  # + flat bar 2 (50 into [100, 101]); bar 3's 5000 not yet
    assert p.iloc[4] == 104.5  # + bar 3: bucket 14 has 5100


def test_profile_overlap_shares():
    b = profile_bars()
    edges, vol = F.profile_at(b, 4, 5)  # bar 4 alone spans [95.5, 97.5]
    assert (edges[0], edges[-1]) == (95.5, 97.5)  # its own range, 20 buckets of 0.1
    assert vol.sum() == pytest.approx(200) and vol == pytest.approx([10.0] * 20)
    edges, vol = F.profile_at(b, 0, 5)
    # bucket 5 = [95, 96]: 100 (bar 0) + 900 (bar 1) + 200 * 0.5 / 2 (bar 4) = 1050
    # bucket 6 = [96, 97]: 100 + 200 * 1 / 2 = 200; bucket 7 = [97, 98]: 100 + 50 = 150
    assert list(vol[5:8]) == pytest.approx([1050, 200, 150])
    assert vol[10] == pytest.approx(150)  # 100 + the flat bar's 50


def test_lvn_is_the_low_bucket_over_the_mean_bucket():
    b = profile_bars()
    # Bars 0-2: total 2950 over 20 buckets, mean 147.5.
    assert F.lvn_at(b, 0, 3, 92.3) == pytest.approx(100 / 147.5)
    assert F.lvn_at(b, 0, 3, 95.2) == pytest.approx(1000 / 147.5)
    assert F.lvn_at(b, 0, 3, 100.3) == pytest.approx(150 / 147.5)  # the flat bar counts
    assert F.lvn_at(b, 0, 3, 110.0) == pytest.approx(100 / 147.5)  # top edge: last bucket
    assert F.lvn_at(b, 0, 3, 80.0) == 0.0  # below the profile: nothing traded there
    assert F.lvn_at(b, 0, 3, 95.0) == pytest.approx(
        1000 / 147.5
    )  # on a grid line: the bucket above
    s = F.lvn(b, start=b.index[0])
    assert math.isnan(s.iloc[0]) and s.iloc[3] == pytest.approx(F.lvn_at(b, 0, 3, 104))


PLAIN = [f for f in F.FACTORS if not f.params]


def noisy():
    b = random_bars(200)
    b["volume"] = np.random.default_rng(3).integers(500, 5000, len(b)).astype(float)
    b["high"] += 0.5
    b["low"] -= 0.5
    return b


@pytest.mark.parametrize("f", PLAIN, ids=lambda f: f.id)
def test_no_lookahead(f):
    b = noisy()
    full = f.fn(b)
    for t in (90, 120, 150):
        pd.testing.assert_series_equal(full.iloc[: t + 1], f.fn(b.iloc[: t + 1]), check_names=False)


@pytest.mark.parametrize("f", PLAIN, ids=lambda f: f.id)
def test_warmup_is_the_first_value(f):
    s = f.fn(noisy())
    assert s.iloc[: f.warmup].isna().all() and s.iloc[f.warmup :].notna().all()


def test_catalog_lists_every_factor():
    text = F.catalog()
    assert len(F.FACTORS) == len(F.BY_ID) >= 15
    for f in F.FACTORS:
        assert f"`{f.id}`" in text and f.doc in text and f.source


@pytest.mark.parametrize(
    "fid,kw",
    [
        ("vol_vs", {"ref": "2025-03-03"}),
        ("rsv", {"top": 110, "bottom": 90}),
        ("back_inside", {"level": 100, "side": "below"}),
        ("back_inside", {"level": 100, "side": "above"}),
        ("poc", {"start": "2025-03-03"}),
        ("lvn", {"start": "2025-03-03"}),
    ],
)
def test_no_lookahead_with_state_machine_params(fid, kw):
    b, fn = noisy(), F.BY_ID[fid].fn
    full = fn(b, **kw)
    for t in (90, 120, 150):
        pd.testing.assert_series_equal(
            full.iloc[: t + 1], fn(b.iloc[: t + 1], **kw), check_names=False
        )


@pytest.mark.parametrize("f", PLAIN, ids=lambda f: f.id)
def test_short_data_is_all_warmup(f):
    s = f.fn(noisy().iloc[:5])
    assert len(s) == 5 and (s.isna().all() or f.warmup < 5)
