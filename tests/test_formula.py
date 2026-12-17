"""The formula engine (docs/spec.md section 16.3): whitelist, look-back only, truncation check."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from vibe import formula as Fm

FIX = Path(__file__).parent / "fixtures"


def bars_of(close, start="2024-01-01"):
    c = np.asarray(close, float)
    idx = pd.bdate_range(start, periods=len(c))
    return pd.DataFrame(
        {"open": c, "high": c + 1, "low": c - 1, "close": c, "volume": 1000.0 + np.arange(len(c))},
        index=idx,
    )


def run(src, b, ind=None):
    return Fm.evaluate(Fm.parse(src, ind), b)


def real():
    return pd.read_csv(FIX / "2330.TW.csv", index_col="date", parse_dates=["date"]).iloc[:700]


# Whitelist ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "src, msg",
    [
        ("Ref($close, -1)", "非負整數"),  # a negative shift reads the future
        ("Mean($close, 2.5)", "正整數"),
        ("Mean($close, $volume)", "正整數"),
        ("Rank($close)", "不支援的運算子"),  # whole-series statistics are not on the list
        ("Quantile($close, 20)", "不支援的運算子"),
        ("Zscore($close, 20)", "不支援的運算子"),
        ("__import__", "未知的名稱"),
        ("$adj", "未知的欄位"),
        ("Mean($close)", "需要 2 個參數"),
        ("$close >", "不完整"),
        ("$close < $open < $high", "多餘的內容"),
        ("Weekly(Monthly($close))", "不能巢狀"),
        ("$close; 1", "無法解析"),
    ],
)
def test_anything_off_the_whitelist_is_refused(src, msg):
    with pytest.raises(Fm.FormulaError, match=msg):
        Fm.parse(src)


def test_arithmetic_comparison_and_logic_by_hand():
    b = bars_of([10, 12, 9, 15])
    assert run("$close / Ref($close, 1) - 1", b).round(4).tolist()[1:] == [0.2, -0.25, 0.6667]
    assert run("$close > Ref($close, 1)", b).tolist()[1:] == [1.0, 0.0, 1.0]
    assert np.isnan(run("$close > Ref($close, 1)", b).iloc[0])  # the warm-up is not judged
    x = run("$close > 9 AND NOT ($close > 12)", b).tolist()
    assert x == [1.0, 1.0, 0.0, 0.0]
    assert run("If($close > 10, 1, -1)", b).tolist() == [-1.0, 1.0, -1.0, 1.0]
    assert run("-$close + 2 * 3", b).tolist() == [-4.0, -6.0, -3.0, -9.0]


def test_division_by_zero_and_log_of_non_positive_are_nan():
    b = bars_of([0, 1, 2])
    assert np.isnan(run("1 / $close", b).iloc[0]) and run("1 / $close", b).iloc[1] == 1.0
    assert np.isnan(run("Log($close)", b).iloc[0]) and run("Log($close)", b).iloc[1] == 0.0
    assert np.isnan(run("Log(-$close)", b).iloc[2])


def test_rolling_operators_by_hand():
    b = bars_of([1, 2, 3, 4, 10])
    assert run("Mean($close, 3)", b).tolist()[2:] == [2.0, 3.0, pytest.approx(17 / 3)]
    assert run("Sum($close, 2)", b).tolist()[1:] == [3.0, 5.0, 7.0, 14.0]
    assert run("Max($close, 2)", b).tolist()[1:] == [2.0, 3.0, 4.0, 10.0]
    assert run("Delta($close, 2)", b).tolist()[2:] == [2.0, 2.0, 7.0]
    assert run("Std($close, 3)", b).iloc[2] == pytest.approx(1.0)  # sample (ddof=1)
    assert run("Ref($close, 0)", b).tolist() == [1.0, 2.0, 3.0, 4.0, 10.0]


def test_tsrank_counts_ties_and_the_day_itself():
    b = bars_of([5, 3, 5, 1, 5])
    # windows of 3 ending on bars 2..4: [5,3,5] → 3/3; [3,5,1] → 1/3; [5,1,5] → 3/3
    assert run("TsRank($close, 3)", b).tolist()[2:] == [1.0, pytest.approx(1 / 3), 1.0]


def test_ema_by_hand_and_its_warm_up():
    b = bars_of([np.nan, 2, 4, 6, np.nan, 10])
    b.loc[b.index[0], "close"] = np.nan
    e = run("EMA($close, 2)", b).tolist()  # α = 2/3; first value on the 2nd non-NaN input
    assert np.isnan(e[0]) and np.isnan(e[1]) and e[2] == 3.0  # mean of 2 and 4
    assert e[3] == pytest.approx(2 / 3 * 6 + 1 / 3 * 3)  # 5
    assert np.isnan(e[4])  # a NaN input gives NaN, the state stays 5
    assert e[5] == pytest.approx(2 / 3 * 10 + 1 / 3 * 5)
    c = bars_of(np.arange(1.0, 41.0))
    nested = run("EMA(EMA($close, 3), 4)", c)
    assert nested.isna().sum() == (3 - 1) + (4 - 1)  # warm-ups add up


def test_weekly_uses_only_the_last_completed_week():
    """A cross on Friday's weekly close shows from the next Monday, never during its own week."""
    days = pd.bdate_range("2024-01-01", "2024-03-29")  # Mondays to Fridays, ISO weeks
    c = np.full(len(days), 100.0)
    c[days >= "2024-03-01"] = 130.0  # the week of Feb 26 – Mar 1 closes high on Friday Mar 1
    b = pd.DataFrame({"open": c, "high": c, "low": c, "close": c, "volume": 1.0}, index=days)
    w = run("Weekly($close > Ref($close, 1))", b)
    assert w.loc["2024-03-01"] == 0.0  # Friday itself: still last week's value
    assert w.loc["2024-03-04"] == 1.0  # Monday: the completed week crossed
    assert w.loc["2024-03-08"] == 1.0 and w.loc["2024-03-11"] == 0.0
    m = run("Monthly($close)", b)
    assert np.isnan(m.loc["2024-01-31"]) and m.loc["2024-02-01"] == 100.0
    assert m.loc["2024-03-29"] == 100.0  # March is in progress: February's close


# Look-back only --------------------------------------------------------------------------------

EACH = [
    "Ref($close, 3)",
    "Mean($close, 5)",
    "Std($close, 5)",
    "Sum($volume, 5)",
    "Max($high, 5)",
    "Min($low, 5)",
    "Delta($close, 5)",
    "Corr($close, $volume, 10)",
    "TsRank($close, 20)",
    "EMA($close, 12)",
    "Abs(Delta($close, 1))",
    "Log($volume)",
    "If($close > Mean($close, 5), $high, $low)",
    "$close / Ref($close, 1) - 1 > 0.01 AND NOT ($volume < Mean($volume, 5))",
    "Weekly(Mean($close, 5) > Mean($close, 10))",
    "Monthly(Std($close, 3))",
]


@pytest.mark.parametrize("src", EACH)
def test_changing_the_future_never_changes_the_past(src):
    b = real()
    full = run(src, b).to_numpy()
    for t in (100, 333, 512, 650):  # 333, 512: mid-week cuts
        later = b.copy()
        later.iloc[t + 1 :, :4] *= 1.7
        later.iloc[t + 1 :, 4] *= 0.3
        got = run(src, later).to_numpy()[: t + 1]
        assert np.array_equal(got, full[: t + 1], equal_nan=True), (src, t)
        cut = run(src, b.iloc[: t + 1]).to_numpy()
        assert np.array_equal(cut, full[: t + 1], equal_nan=True), (src, t)


def test_the_check_passes_on_lookback_formulas_and_names_the_failure():
    b = real()
    rules = {k: Fm.parse(k) for k in EACH}
    Fm.check(rules, b, start=60)
    leak = Fm.Node("op", "Ref", (Fm.Node("field", "$close"), Fm.Node("num", -1.0)))  # built by hand
    with pytest.raises(Fm.FormulaError, match="截斷檢查失敗：規則「偷看」"):
        Fm.check({"偷看": leak}, b, start=60)


# Custom indicators -----------------------------------------------------------------------------


def test_indicators_expand_by_name_and_hash_by_their_expansion():
    ind = Fm.resolve({"MID": "Mean($close, 20)", "UP_BAND": "MID + 2 * Std($close, 20)"})
    a = Fm.parse("$close > UP_BAND", ind)
    b = Fm.parse("$close > Mean($close, 20) + 2 * Std($close, 20)")
    assert a.text() == b.text()  # a renamed indicator is the same trial
    renamed = Fm.resolve({"M20": "Mean($close, 20)", "BAND": "M20 + 2 * Std($close, 20)"})
    assert Fm.parse("$close > BAND", renamed).text() == a.text()


@pytest.mark.parametrize(
    "defs, msg",
    [
        ({"A": "B + 1", "B": "A * 2"}, "循環引用"),
        ({"A": "A + 1"}, "循環引用"),
        ({"Mean": "$close"}, "不能是"),
        ({"close": "$open"}, "不能是"),
        ({"AND": "$open"}, "不能是"),
    ],
)
def test_bad_indicator_names_and_cycles_are_refused(defs, msg):
    with pytest.raises(Fm.FormulaError, match=msg):
        Fm.resolve(defs)
