"""1.0.0 PR A: guardrails found by the design review, each pinned before its fix."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from vibe import backtest as B
from vibe import describe as D
from vibe import market
from vibe import repository as Repo
from vibe import strategies as S

FIX = Path(__file__).parent / "fixtures"


def real():
    return pd.read_csv(FIX / "1101.TW.csv", index_col="date", parse_dates=["date"])


@pytest.fixture
def ws(tmp_path, monkeypatch):
    b = real()
    monkeypatch.setattr(market.source, "bars", lambda sym, a, z: b[(b.index >= a) & (b.index <= z)])
    return tmp_path / "ws"


SPEC = {
    "name": "突破",
    "kind": "signal",
    "source": "口述",
    "intent": "x",
    "rules": [{"name": "突破", "direction": "up", "when": "$close > Ref(Max($high, 20), 1)"}],
    "exit": [{"name": "跌破均線", "when": "$close < Mean($close, 20)"}],
}


def bars(c, o=None):
    o = [float(x) for x in (o or c)]
    c = [float(x) for x in c]
    return pd.DataFrame(
        {"open": o, "high": np.maximum(o, c), "low": np.minimum(o, c), "close": c, "volume": 1.0},
        index=pd.bdate_range("2024-01-01", periods=len(c)),
    )


# A1 ---------------------------------------------------------------------------------------------


def test_a_backtest_that_saw_the_new_out_of_sample_blocks_finalize(ws):
    S.save(ws, "s", SPEC, "v1")
    S.backtest(ws, "s", 1, "1101.TW", "2026-11-27", "full", "in")  # data to 2024-11-26
    S.test(ws, "s", 1, "1101.TW", "2022-06-01")
    with pytest.raises(S.StrategyError, match="重疊"):
        S.finalize(ws, "s", 1, "1101.TW", "2024-06-01")


def test_another_strategys_backtest_is_noted_at_finalize(ws):
    S.save(ws, "a", SPEC, "v1")
    S.save(ws, "b", SPEC | {"name": "另一個"}, "v1")
    S.backtest(ws, "a", 1, "1101.TW", "2026-11-27", "full", "in")
    S.test(ws, "b", 1, "1101.TW", "2022-06-01")
    out = S.finalize(ws, "b", 1, "1101.TW", "2024-06-01")
    assert any("〈a〉v1 的樣本內回測" in n for n in out["notes"])


# A2 ---------------------------------------------------------------------------------------------


def test_the_out_of_sample_backtest_trades_the_finalized_window_whatever_end_is_passed(ws):
    S.save(ws, "s", SPEC, "v1")
    S.test(ws, "s", 1, "1101.TW", "2024-06-01")
    fin = S.finalize(ws, "s", 1, "1101.TW", "2024-06-01")
    row, _ = S.backtest(ws, "s", 1, "1101.TW", "2026-11-27", "full", "out")
    assert row["oos_start"] == fin["oos_start"] == "2022-06-01"
    assert row["start"] >= "2022-06-01" and row["end"] <= "2024-06-01"


# A3, A4 -----------------------------------------------------------------------------------------


def staged(position, tmp_path):
    spec = SPEC | {
        "rules": [{"name": "進", "direction": "up", "when": "$close > 1000"}],
        "exit": [{"name": "從不", "when": "$close < 0"}],
        "position": position,
    }
    return S.save(tmp_path, f"p{len(list(tmp_path.glob('*')))}", spec, "v1")


def test_a_reduce_rule_never_buys_after_the_price_fell(tmp_path):
    doc = staged(
        [
            {"name": "進", "when": "$close >= 110 AND Ref($close, 1) < 110", "weight": 0.8},
            {
                "name": "減",
                "when": "$close <= 40 AND Ref($close, 1) > 40",
                "weight": 0.6,
                "reduce": True,
            },
        ],
        tmp_path,
    )
    b = bars([100, 100, 110, 110, 80, 40, 40, 40])
    led = B.simulate(b, B.decider(doc, b, "X", "staged"), B.STOCK_FEES)
    kinds = [(s["kind"], s["reason"]) for x in led["trades"] for s in x["steps"]]
    assert kinds == [("buy", "進")]  # at 40 the position is below 60% already: nothing to cut


def test_a_raise_rule_never_sells_after_the_price_rose(tmp_path):
    doc = staged(
        [
            {"name": "進", "when": "$close >= 110 AND Ref($close, 1) < 110", "weight": 0.5},
            {"name": "加", "when": "$close >= 300 AND Ref($close, 1) < 300", "weight": 0.6},
        ],
        tmp_path,
    )
    b = bars([100, 100, 110, 110, 200, 300, 300, 300])
    led = B.simulate(b, B.decider(doc, b, "X", "staged"), B.STOCK_FEES)
    kinds = [(s["kind"], s["reason"]) for x in led["trades"] for s in x["steps"]]
    assert kinds == [("buy", "進")]  # at 300 the position is above 60%: nothing to add


def test_an_unaffordable_add_while_holding_resets_the_target_to_what_is_held():
    """Holding 90% of a 300,000 stock (3 shares), an add to 100% buys nothing: the next
    decision must see the 90% held, not the 100% never filled."""
    seen = {}

    def decide(t, st):
        seen[t] = st["target"]
        return {1: (0.9, "進"), 3: (1.0, "加")}.get(t)

    b = bars([300_000.0] * 7)
    led = B.simulate(b, decide, B.STOCK_FEES)
    assert [s["reason"] for s in led["trades"][0]["steps"]] == ["進"]
    assert seen[3] == 0.9 and seen[5] == 0.9  # the add filled nothing: back to what is held


# A5 ---------------------------------------------------------------------------------------------


def test_a_finalize_counts_as_a_trial(ws):
    S.save(ws, "s", SPEC, "v1")
    S.test(ws, "s", 1, "1101.TW", "2026-11-27")
    before = Repo.trials(ws, "s")
    out = S.finalize(ws, "s", 1, "1101.TW", "2026-11-27")
    assert out["trials"] == before + 1 == Repo.trials(ws, "s")


# A7 ---------------------------------------------------------------------------------------------


def test_the_daily_volume_ratio_is_none_after_zero_volume_days():
    b = bars([100.0] * 30)
    b.iloc[:21, b.columns.get_loc("volume")] = 0.0
    rows = D.daily(b, 21, 25)
    assert all(r["vol_ratio"] is None or np.isfinite(r["vol_ratio"]) for r in rows)
    assert rows[0]["vol_ratio"] is None


# A6 ---------------------------------------------------------------------------------------------


def test_a_range_reaching_the_out_of_sample_says_it_is_recorded_as_viewed(ws, isolated):
    import datetime as dt

    from vibe import experiment as X

    oos = X.oos_start(dt.date.today().isoformat())
    S.save(ws, "s", SPEC, "v1")
    later = S.diagnose(ws, "s", 1, "1101.TW", "2024-10-01", "2025-01-15")
    assert later["oos_note"] == f"此區間含樣本外（自 {oos}），已記為檢視過。"
    earlier = S.diagnose(ws, "s", 1, "1101.TW", "2023-01-02", "2023-03-31")
    assert earlier["oos_note"] is None
    assert Repo.record_view(ws, "1101.TW", "2020-01-01", "2020-02-01", "describe") is None
