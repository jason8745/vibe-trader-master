import datetime as dt
import math
import os

import pandas as pd
import pytest

from vibe import chips, data

ROWS = [  # two days of FinMind rows, shares
    {"date": "2025-01-02", "name": "Foreign_Investor", "buy": 5000, "sell": 2000},
    {"date": "2025-01-02", "name": "Foreign_Dealer_Self", "buy": 1000, "sell": 0},
    {"date": "2025-01-02", "name": "Investment_Trust", "buy": 0, "sell": 3000},
    {"date": "2025-01-02", "name": "Dealer_self", "buy": 2000, "sell": 1000},
    {"date": "2025-01-02", "name": "Dealer_Hedging", "buy": 0, "sell": 500},
    {"date": "2025-01-03", "name": "Foreign_Investor", "buy": 0, "sell": 7000},
    {"date": "2025-01-03", "name": "Investment_Trust", "buy": 4000, "sell": 0},
]


def test_institutional_rows_become_net_lots_per_group():
    df = chips._shape(chips.INSTITUTIONAL, ROWS)
    d1, d2 = df.loc["2025-01-02"], df.loc["2025-01-03"]
    assert (d1.foreign, d1.trust, d1.dealer) == (4.0, -3.0, 0.5)  # (3000+1000), -3000, 1000-500
    assert d1.total == 1.5
    assert (d2.foreign, d2.trust, d2.dealer, d2.total) == (-7.0, 4.0, 0.0, -3.0)


def test_margin_balances_are_kept_in_lots():
    rows = [
        {"date": "2025-10-31", "MarginPurchaseTodayBalance": 16887, "ShortSaleTodayBalance": 360},
    ]
    df = chips._shape(chips.MARGIN, rows)
    assert list(df.columns) == list(chips.MARGIN_COLUMNS)
    assert tuple(df.iloc[0]) == (16887.0, 360.0)


def bars(dates, volume):
    idx = pd.DatetimeIndex(pd.to_datetime(dates), name="date")
    return pd.DataFrame({"close": 1.0, "volume": volume}, index=idx)


DAYS = ["2025-01-01", "2025-01-02", "2025-01-03", "2025-01-06", "2025-01-07"]


def inst_of(values, days=DAYS):
    return pd.DataFrame({"total": values}, index=pd.to_datetime(days))


def test_range_flow_sums_only_the_range_days():
    inst, b = inst_of([100.0, 10.0, 20.0, 30.0, 1000.0]), bars(DAYS, 20000.0)
    f = chips.range_flow(inst, b, "2025-01-02", "2025-01-06", asof="2025-01-31")
    assert f["net_lots"] == 60.0  # 10 + 20 + 30; not the day before or after
    assert f["net_ratio"] == pytest.approx(60 / 60)  # three days of 20 lots each
    assert (f["days"], f["missing_days"], f["coverage"]) == (3, 0, 1.0)
    assert f["in_progress"] is False and f["reason"] is None


def test_range_flow_stops_at_asof():
    inst, b = inst_of([100.0, 10.0, 20.0, 30.0, 1000.0]), bars(DAYS, 20000.0)
    mid = chips.range_flow(inst, b, "2025-01-02", "2025-01-06", asof="2025-01-03")
    assert (mid["net_lots"], mid["days"], mid["in_progress"]) == (30.0, 2, True)
    late = chips.range_flow(inst, b, "2025-01-02", "2025-01-06", asof="2025-01-07")
    assert (late["net_lots"], late["days"], late["in_progress"]) == (60.0, 3, False)
    open_ = chips.range_flow(inst, b, "2025-01-02", None, asof="2025-01-06")
    assert (open_["net_lots"], open_["in_progress"]) == (60.0, True)
    on_end = chips.range_flow(inst, b, "2025-01-02", "2025-01-06", asof="2025-01-06")
    assert (on_end["net_lots"], on_end["in_progress"]) == (60.0, False)
    with pytest.raises(TypeError):
        chips.range_flow(inst, b, "2025-01-02", "2025-01-06")  # asof has no default
    with pytest.raises(ValueError, match="區間尚未開始"):
        chips.range_flow(inst, b, "2025-01-02", "2025-01-06", asof="2025-01-01")


def test_missing_days_leave_both_sides_of_the_ratio():
    # 5 days, chips on 4 (80%): the ratio uses those 4 days' volume only.
    inst = inst_of([10.0, 20.0, 30.0, 40.0], days=DAYS[:2] + DAYS[3:])
    b = bars(DAYS, [10000.0, 20000.0, 999000.0, 30000.0, 40000.0])
    f = chips.range_flow(inst, b, DAYS[0], DAYS[-1], asof=DAYS[-1])
    assert (f["net_lots"], f["missing_days"], f["coverage"]) == (100.0, 1, 0.8)
    assert f["net_ratio"] == pytest.approx(100 / 100)  # 10 + 20 + 30 + 40 lots of volume
    # 3 of 5 days (60%): the ratio is withheld, with the reason.
    thin = chips.range_flow(inst_of([10.0, 20.0, 30.0], DAYS[:3]), b, DAYS[0], DAYS[-1], DAYS[-1])
    assert math.isnan(thin["net_ratio"]) and thin["reason"] == "籌碼資料覆蓋不足（60%）"
    assert thin["net_lots"] == 60.0


def test_a_range_with_no_chip_data_is_missing_not_zero():
    f = chips.range_flow(
        inst_of([10.0], DAYS[:1]), bars(DAYS[:2], 1000.0), DAYS[1], DAYS[1], DAYS[1]
    )
    assert math.isnan(f["net_lots"]) and math.isnan(f["net_ratio"]) and f["coverage"] == 0.0


def test_unknown_investor_names_fail_instead_of_counting_as_zero():
    rows = ROWS + [{"date": "2025-01-03", "name": "Mystery_Fund", "buy": 9000, "sell": 0}]
    with pytest.raises(chips.ChipsUnavailable, match="未知的法人名稱：Mystery_Fund"):
        chips._shape(chips.INSTITUTIONAL, rows)


@pytest.fixture
def offline(monkeypatch):
    calls = []

    def fake(dataset, code, start, end):
        calls.append((dataset, code))
        return ROWS

    monkeypatch.setattr(chips, "_fetch", fake)
    return calls


def test_past_ranges_are_cached_and_today_is_not(offline):
    chips.institutional("2330.TW", "2025-01-01", "2025-01-31")
    chips.institutional("2330.TW", "2025-01-01", "2025-01-31")
    assert offline == [(chips.INSTITUTIONAL, "2330")]
    today = dt.datetime.now(data.TAIPEI).date().isoformat()
    chips.institutional("6488.TWO", "2025-01-01", today)
    chips.institutional("6488.TWO", "2025-01-01", today)
    assert offline[1:] == [(chips.INSTITUTIONAL, "6488")] * 2


@pytest.mark.parametrize(
    "error,reason",
    [
        (OSError("timed out"), "FinMind 連線失敗：timed out"),
        (
            chips.urllib.error.HTTPError(chips.API, 402, "Payment Required", {}, None),
            "超過 FinMind 額度",
        ),
        (
            chips.urllib.error.HTTPError(chips.API, 500, "Server Error", {}, None),
            "FinMind 回應錯誤：HTTP 500",
        ),
    ],
)
def test_failures_say_why(monkeypatch, error, reason):
    def boom(*a, **k):
        raise error

    monkeypatch.setattr(chips.urllib.request, "urlopen", boom)
    with pytest.raises(chips.ChipsUnavailable) as e:
        chips.institutional("2330.TW", "2025-01-01", "2025-01-31")
    assert str(e.value) == reason


def test_token_is_sent_only_when_set(monkeypatch):
    seen = []

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, *a):
            return b'{"status": 200, "data": []}'

    def fake(req, timeout):
        seen.append(req.get_header("Authorization"))
        return Resp()

    monkeypatch.setattr(chips.urllib.request, "urlopen", fake)
    monkeypatch.delenv("FINMIND_TOKEN", raising=False)
    chips._fetch(chips.MARGIN, "2330", dt.date(2025, 1, 1), dt.date(2025, 1, 2))
    monkeypatch.setenv("FINMIND_TOKEN", "abc")
    chips._fetch(chips.MARGIN, "2330", dt.date(2025, 1, 1), dt.date(2025, 1, 2))
    assert seen == [None, "Bearer abc"]


@pytest.mark.skipif(not os.environ.get("VIBE_LIVE"), reason="set VIBE_LIVE=1 to hit FinMind")
def test_live_2330():
    inst = chips.institutional("2330.TW", "2025-10-28", "2025-10-31")
    # Foreign_Investor 17,645,555 bought, 25,943,186 sold; Foreign_Dealer_Self 0 / 0.
    assert inst.loc["2025-10-28", "foreign"] == pytest.approx(-8297.631)
    m = chips.margin("2330.TW", "2025-10-30", "2025-10-31")
    assert tuple(m.loc["2025-10-31"]) == (16887.0, 360.0)
    assert not math.isnan(inst.loc["2025-10-28", "total"])
