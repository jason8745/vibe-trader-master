"""backtest (0.5.0 part B): the engine by hand, the refusals, and 1101 end to end."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from vibe import backtest as B
from vibe import market
from vibe import repository as Repo
from vibe import strategies as S

FIX = Path(__file__).parent / "fixtures"
END = "2026-11-27"


def real():
    return pd.read_csv(FIX / "1101.TW.csv", index_col="date", parse_dates=["date"])


def bars(o, h=None, lo=None, c=None):
    o = [float(x) for x in o]
    return pd.DataFrame(
        {"open": o, "high": h or o, "low": lo or o, "close": c or o, "volume": [1.0] * len(o)},
        index=pd.bdate_range("2024-01-01", periods=len(o)),
    )


def script(plan):
    """decide from a {t: (target, reason)} plan."""
    return lambda t, st: plan.get(t)


@pytest.fixture
def ws(tmp_path, monkeypatch):
    b = real()
    monkeypatch.setattr(market.source, "bars", lambda sym, a, z: b[(b.index >= a) & (b.index <= z)])
    return tmp_path / "ws"


BREAKOUT = {
    "name": "突破",
    "kind": "signal",
    "source": "口述",
    "intent": "收盤突破前 20 日高點；跌破 20 日均線出場。暫定。",
    "rules": [{"name": "突破", "direction": "up", "when": "$close > Ref(Max($high, 20), 1)"}],
    "exit": [{"name": "跌破均線", "when": "$close < Mean($close, 20)"}, {"stop_pct": 8}],
}
STAGED = BREAKOUT | {
    "position": [
        {"name": "試單", "when": "$close > Ref(Max($high, 20), 1)", "weight": 0.5},
        {"name": "加碼", "gain_pct": 10, "weight": 1},
    ]
}


# Fees ------------------------------------------------------------------------------------------


def test_fees_floor_to_the_dollar_with_a_20_dollar_minimum_and_the_etf_tax():
    f = B.fees_for("1101.TW")
    assert f.commission(5_000) == 20  # 7.125 → 7, below the minimum
    assert f.commission(100_000) == 142  # 142.5 floored
    assert f.tax(100_000) == 300
    assert B.fees_for("0050.TW").tax(100_000) == 100  # ETF: 0.1%
    assert B.fees_for("0050.TW").commission(100_000) == 142


def test_one_round_trip_by_hand():
    # decide buy on bar 0's close, fill at bar 1's open 100; sell decided on bar 2, filled at 110
    led = B.simulate(
        bars([100, 100, 105, 110]), script({0: (1.0, "進"), 2: (0.0, "出")}), B.STOCK_FEES
    )
    n = 9985  # floor(1e6 / 100) less what the commission needs
    assert n * 100 + B.STOCK_FEES.commission(n * 100) <= 1_000_000 < (n + 1) * 100 + 1424
    buy, sell = led["trades"][0]["steps"]
    assert (buy["shares"], buy["price"], buy["commission"]) == (n, 100.0, 1422.0)
    gross = n * 110
    assert (sell["commission"], sell["tax"]) == (int(gross * 0.001425), int(gross * 0.003))
    cash = 1_000_000 - n * 100 - 1422 + gross - sell["commission"] - sell["tax"]
    assert led["equity"][-1] == pytest.approx(cash)
    assert led["trades"][0]["pnl"] == pytest.approx(cash - 1_000_000)


# Locked limits ---------------------------------------------------------------------------------


def test_a_buy_waits_while_the_open_is_locked_limit_up():
    # bar 1 and 2 open locked +10% (open == high == low); bar 3 trades normally
    b = bars([100, 110, 121, 125], h=[100, 110, 121, 130], lo=[100, 110, 121, 120])
    led = B.simulate(b, script({0: (1.0, "進")}), B.STOCK_FEES)
    defer, buy = led["trades"][0]["steps"]
    assert defer["kind"] == "defer" and defer["days"] == 2 and "漲停" in defer["text"]
    assert defer["outcome"] == "順延 2 日後成交"
    assert (buy["date"], buy["price"], buy["deferred_days"]) == (led["dates"][3], 125.0, 2)


def test_a_sell_waits_while_the_open_is_locked_limit_down():
    b = bars([100, 100, 90, 85], h=[100, 100, 90, 88], lo=[100, 100, 90, 80])
    led = B.simulate(b, script({0: (1.0, "進"), 1: (0.0, "出")}), B.STOCK_FEES)
    steps = led["trades"][0]["steps"]
    assert [s["kind"] for s in steps] == ["buy", "defer", "sell"]
    assert "跌停" in steps[1]["text"] and steps[1]["days"] == 1
    assert steps[2]["price"] == 85.0 and steps[2]["reason"] == "出"


def test_a_deferred_order_follows_the_latest_target_and_can_be_cancelled():
    # holding; an exit is deferred on bar 2 (locked down), then the target returns to 100%
    b = bars([100, 100, 90, 91, 92], h=[100, 100, 90, 95, 95], lo=[100, 100, 90, 88, 88])
    led = B.simulate(b, script({0: (1.0, "進"), 1: (0.0, "出"), 2: (1.0, "回補")}), B.STOCK_FEES)
    (trade,) = led["trades"]
    assert trade.get("open") and [s["kind"] for s in trade["steps"]] == ["buy", "defer"]
    assert trade["steps"][1]["outcome"].startswith("取消")


def test_a_locked_open_without_an_order_or_on_the_other_side_fills():
    b = bars([100, 100, 110, 112], h=[100, 100, 110, 115], lo=[100, 100, 110, 108])
    led = B.simulate(b, script({0: (1.0, "進"), 1: (0.0, "出")}), B.STOCK_FEES)
    assert [s["kind"] for s in led["trades"][0]["steps"]] == [
        "buy",
        "sell",
    ]  # locked up: sells fill


# Look-ahead ------------------------------------------------------------------------------------


@pytest.mark.parametrize("spec,mode", [(BREAKOUT, "full"), (STAGED, "staged")])
def test_bars_after_t_never_change_the_equity_or_trades_up_to_t(tmp_path, spec, mode):
    b = real()
    doc = S.save(tmp_path, "s", spec | {"exit": [*spec["exit"], {"trail_pct": 12}]}, "v1")
    full = B.simulate(b, B.decider(doc, b, "1101.TW", mode), B.STOCK_FEES)
    for t in (800, 1500, 2300):
        later = b.copy()
        later.iloc[t + 1 :, :4] *= np.linspace(0.6, 1.8, len(b) - t - 1)[:, None]
        cut = B.simulate(later, B.decider(doc, later, "1101.TW", mode), B.STOCK_FEES)
        assert cut["equity"][: t + 1] == full["equity"][: t + 1]
        day = b.index[t].date().isoformat()

        def upto(led, day=day):
            return [
                (s["date"], s["kind"], s.get("shares"), s.get("reason"))
                for x in led["trades"]
                for s in x["steps"]
                if s["date"] <= day
            ]

        assert upto(cut) == upto(full) and upto(full)


# Exits and positions ---------------------------------------------------------------------------


def test_trail_starts_on_the_signal_day_and_adds_do_not_reset_it(tmp_path):
    # signal on bar 2 (close 120 is the trail peak, though the fill is at 100 on bar 3);
    # the gain add on bar 4 does not reset the peak; bar 5 closes 15% under 120 → out at bar 6
    c = [100, 100, 120, 112, 113, 102, 101, 101]  # bar 0 warms Ref($close, 1) up
    b = bars(
        [100, 100, 100, 100, 112, 105, 101, 101], h=[x + 1 for x in c], lo=[x - 1 for x in c], c=c
    )
    doc = S.save(
        tmp_path,
        "t",
        {
            "name": "t",
            "kind": "signal",
            "source": "口述",
            "intent": "x",
            "rules": [
                {"name": "進", "direction": "up", "when": "$close > 110 AND Ref($close, 1) < 110"}
            ],
            "exit": [{"trail_pct": 15}],
            "position": [
                {"name": "試單", "when": "$close > 110 AND Ref($close, 1) < 110", "weight": 0.5},
                {"name": "加碼", "gain_pct": 10, "weight": 1},
            ],
        },
        "v1",
    )
    led = B.simulate(b, B.decider(doc, b, "X", "staged"), B.STOCK_FEES)
    steps = led["trades"][0]["steps"]
    assert [(s["kind"], s["reason"]) for s in steps] == [
        ("buy", "試單"),
        ("buy", "加碼"),
        ("sell", "移動停利 15%"),
    ]
    assert steps[1]["date"] == led["dates"][4] and steps[1]["target"] == 1.0  # +12% over 100
    assert steps[2]["date"] == led["dates"][6]  # 102 ≤ 120 × 0.85 on bar 5


def test_stop_formula_and_reductions_carry_their_reason(tmp_path):
    c = [99, 99, 100, 100, 91, 91]
    b = bars([99, 99, 100, 100, 95, 91], c=c, h=[101] * 6, lo=[90] * 6)
    spec = {
        "name": "s",
        "kind": "signal",
        "source": "口述",
        "intent": "x",
        "rules": [
            {"name": "進", "direction": "up", "when": "$close >= 100 AND Ref($close, 1) < 100"}
        ],
        "exit": [{"stop_pct": 8}, {"name": "從不", "when": "$close < 0"}],
    }
    doc = S.save(tmp_path, "s", spec, "v1")
    led = B.simulate(b, B.decider(doc, b, "X", "full"), B.STOCK_FEES)
    assert [s["reason"] for s in led["trades"][0]["steps"]] == ["進", "停損 8%"]


def test_full_mode_ignores_adjustments_in_a_position_and_staged_uses_weights(tmp_path):
    b = real()
    doc = S.save(tmp_path, "s", STAGED, "v1")
    full = B.simulate(b, B.decider(doc, b, "X", "full"), B.STOCK_FEES)
    staged = B.simulate(b, B.decider(doc, b, "X", "staged"), B.STOCK_FEES)
    fsteps = [s for x in full["trades"] for s in x["steps"] if s["kind"] != "defer"]
    ssteps = [s for x in staged["trades"] for s in x["steps"] if s["kind"] != "defer"]
    assert {s["target"] for s in fsteps} == {0.0, 1.0}
    assert {s["target"] for s in ssteps} == {0.0, 0.5, 1.0}
    assert all(s["reason"] in ("試單", "跌破均線", "停損 8%") for s in fsteps)
    adds = [x for x in staged["trades"] if sum(s["reason"] == "加碼" for s in x["steps"]) > 1]
    assert not adds  # a gain add fires once per round trip


def test_mae_and_mfe_by_hand():
    b = bars([100, 100, 104, 108], h=[100, 103, 112, 109], lo=[100, 95, 101, 107])
    led = B.simulate(b, script({0: (1.0, "進"), 2: (0.0, "出")}), B.STOCK_FEES)
    x = led["trades"][0]  # entry bar 1 at 100, exit bar 3: low 95, high 112
    assert (x["mae"], x["mfe"]) == (pytest.approx(-0.05), pytest.approx(0.12))


# The tool's flow -------------------------------------------------------------------------------


def test_refusals(ws):
    S.save(ws, "noexit", {k: v for k, v in BREAKOUT.items() if k != "exit"}, "v1")
    with pytest.raises(B.BacktestError, match="沒有出場規則"):
        S.backtest(ws, "noexit", 1, "1101.TW", END, "full", "in")
    S.save(
        ws,
        "mk",
        {
            "name": "m",
            "kind": "marker",
            "source": "口述",
            "rules": [{"name": "a", "when": "$close > 1"}],
        },
        "v1",
    )
    with pytest.raises(B.BacktestError, match="標記類"):
        S.backtest(ws, "mk", 1, "1101.TW", END, "full", "in")
    S.save(ws, "brk", BREAKOUT, "v1")
    with pytest.raises(B.BacktestError, match="position"):
        S.backtest(ws, "brk", 1, "1101.TW", END, "staged", "in")
    with pytest.raises(B.BacktestError, match="尚未在 1101.TW 上定稿"):
        S.backtest(ws, "brk", 1, "1101.TW", END, "full", "out")
    S.test(ws, "brk", 1, "1101.TW", END)
    S.finalize(ws, "brk", 1, "1101.TW", END)
    row, _ = S.backtest(ws, "brk", 1, "1101.TW", END, "full", "out")
    assert row["start"] == "2024-11-27" and row["period"] == "out"
    with pytest.raises(B.BacktestError, match="只能看一次"):
        S.backtest(ws, "brk", 1, "1101.TW", END, "full", "out")


@pytest.mark.parametrize(
    "bad",
    [
        {"exit": [{"stop_pct": 0}]},
        {"exit": [{"stop_pct": 100}]},
        {"exit": [{"trail_pct": -1}]},
        {"exit": [{"stop_pct": 5, "trail_pct": 5}]},
        {"exit": [{"stop_pct": 5}, {"stop_pct": 6}]},
        {"exit": []},
        {"position": [{"name": "a", "when": "$close > 1", "weight": 1.5}]},
        {"position": [{"name": "a", "gain_pct": 10, "when": "$close > 1", "weight": 1}]},
        {"position": [{"name": f"p{i}", "when": "$close > 1", "weight": 1} for i in range(5)]},
    ],
)
def test_bad_exit_and_position_rules_are_refused(tmp_path, bad):
    with pytest.raises(S.StrategyError):
        S.save(tmp_path, "x", BREAKOUT | bad, "v1")


def test_exit_and_position_change_the_rules_hash_and_old_hashes_stay(tmp_path):
    plain = {k: v for k, v in BREAKOUT.items() if k != "exit"}
    a = S.save(tmp_path, "a", plain, "v1")["rules_hash"]
    exp, _ = S._snapshot(tmp_path, plain)
    assert a == S.rules_hash("signal", plain["rules"], exp)  # unchanged without exit/position
    b = S.save(tmp_path, "b", BREAKOUT, "v1")["rules_hash"]
    c = S.save(tmp_path, "c", BREAKOUT | {"exit": [BREAKOUT["exit"][0], {"stop_pct": 9}]}, "v1")
    assert len({a, b, c["rules_hash"]}) == 3


def test_every_run_counts_a_trial_by_hash_mode_and_period(ws):
    S.save(ws, "s", STAGED, "v1")
    r1, _ = S.backtest(ws, "s", 1, "1101.TW", END, "full", "in")
    r2, _ = S.backtest(ws, "s", 1, "1101.TW", END, "full", "in")
    r3, _ = S.backtest(ws, "s", 1, "1101.TW", END, "staged", "in")
    assert (r1["trials"], r2["trials"], r3["trials"]) == (1, 1, 2)
    assert "full" in r3["result"] and "full" not in r1["result"]
    assert r3["result"]["full"]["strategy"] == r1["result"]["strategy"]  # the same comparison
    assert r3["result"]["strategy"] != r1["result"]["strategy"]


def test_trading_starts_once_every_formula_has_warmed_up(ws):
    S.save(ws, "s", BREAKOUT, "v1")
    row, curve = S.backtest(ws, "s", 1, "1101.TW", END, "full", "in")
    b = real()
    assert row["skipped"] == 20  # Ref(Max($high, 20), 1): 20 bars of NaN
    assert row["first_tradable"] == curve["dates"][0] == b.index[20].date().isoformat()
    assert row["result"]["bh"]["ret"] == pytest.approx(curve["bh"][-1] / B.CASH - 1)


def test_the_1101_in_sample_run_reports_what_the_spec_asks(ws):
    S.save(ws, "s", STAGED, "v1")
    row, curve = S.backtest(ws, "s", 1, "1101.TW", END, "staged", "in")
    r = row["result"]
    assert row["end"] == "2024-11-26" and r["dividends"] == "不含股利"  # nothing after in-sample
    for k in (
        "ret",
        "annualized",
        "mdd",
        "mdd_peak",
        "mdd_trough",
        "volatility",
        "sharpe",
        "calmar",
    ):
        assert k in r["strategy"] and k in r["bh"]
    t = r["trades"]
    assert t["count"] > 10 and 0 <= t["win_rate"] <= 1 and t["mae_median"] < 0
    assert {g["name"] for g in r["regimes"]} <= {"上漲段", "下跌段", "未判定"}
    assert sum(g["bars"] for g in r["regimes"]) == len(curve["dates"])
    assert all("strategy_median" in g and "legs" in g for g in r["regimes"])
    c = r["concentration"]
    assert 0 <= c["largest"] < len(r["trade_list"]) and c["others_n"] == len(r["trade_list"]) - 1
    assert len(curve["equity"]) == len(curve["bh"]) == len(curve["dd"]) == len(curve["dates"])


def test_the_tool_writes_the_text_the_tab_and_the_dashboard_data(ws, isolated, monkeypatch):
    from vibe import mcp_server as M
    from vibe import viewer, workspace
    from vibe.viewer import payload as P

    workspace.open_workspace(str(ws))
    monkeypatch.setattr(viewer, "ensure_running", lambda w, p: 0)
    M.show("1101.TW", end=END)
    M.save_strategy("ma-x", S.STARTERS["ma-cross"], "v1")  # a signal strategy with no exit
    assert M.backtest("ma-x").startswith("錯誤：這個訊號類策略沒有出場規則")
    M.save_strategy("brk", STAGED, "v1")
    text = M.backtest("brk", mode="staged")
    for want in (
        "標籤：樣本內｜不含股利",
        "| 總報酬 |",
        "MAE ≤ −15%",
        "集中度：",
        "全進全出對照",
        "試驗次數：",
    ):
        assert want in text, want
    assert "依答案鍵的漲跌段" in text and "複利 " not in text.split("依答案鍵")[1].split("\n\n")[0]
    v = viewer.read_view(ws)
    assert v["tab"] == "backtest" and v["fresh"] == ["strategy"]
    bt = P.backtest_payload(viewer.read_backtest(ws, "1101.TW"))
    assert bt["badges"] == ["樣本內", "不含股利"] and bt["full"].startswith("全進全出對照")
    assert sum(x["big"] for x in bt["trades"]) == 1
    assert len(bt["equity"]) == len(bt["dates"]) == len(bt["dd"])


def test_each_position_rule_fires_once_per_round_trip_1101_2023_11_22(ws):
    """The breakout recurring on 2023-12-14 while at 100% must not cut the position back to
    試單's 50%: every position rule fires at most once per round trip."""
    S.save(ws, "s", STAGED, "v1")
    row, _ = S.backtest(ws, "s", 1, "1101.TW", END, "staged", "in")
    (x,) = [t for t in row["result"]["trade_list"] if t["entry"] == "2023-11-22"]
    assert [(s["date"], s["kind"], s["reason"]) for s in x["steps"]] == [
        ("2023-11-22", "buy", "試單"),
        ("2023-11-30", "buy", "加碼"),
        ("2023-12-26", "sell", "跌破均線"),
    ]
    for t in row["result"]["trade_list"]:
        names = [s["reason"] for s in t["steps"] if s["kind"] != "defer" and s["target"] > 0]
        assert len(names) == len(set(names))  # no rule twice in one round trip


def test_mae_and_mfe_are_relative_to_the_first_fill_and_adds_do_not_deepen_them():
    # first fill 100 on bar 1, add at 120 on bar 2, low 96 on bar 3, exit bar 4
    b = bars([100, 100, 120, 110, 115], h=[100, 101, 125, 112, 116], lo=[100, 99, 118, 96, 114])
    led = B.simulate(b, script({0: (0.5, "試單"), 1: (1.0, "加碼"), 3: (0.0, "出")}), B.STOCK_FEES)
    x = led["trades"][0]
    assert [s["kind"] for s in x["steps"]] == ["buy", "buy", "sell"]
    assert (x["mae"], x["mfe"]) == (pytest.approx(-0.04), pytest.approx(0.25))  # vs 100, not ~110


# Reduce rules (0.6.0) --------------------------------------------------------------------------


def reducing(w_in=1, w_red=0.5):
    return {
        "name": "減碼",
        "kind": "signal",
        "source": "口述",
        "intent": "x",
        "rules": [
            {"name": "進", "direction": "up", "when": "$close >= 110 AND Ref($close, 1) < 110"}
        ],
        "exit": [{"name": "從不", "when": "$close < 0"}],
        "position": [
            {"name": "進", "when": "$close >= 110 AND Ref($close, 1) < 110", "weight": w_in},
            {
                "name": "減",
                "when": "$close <= 95 AND Ref($close, 1) > 95",
                "weight": w_red,
                "reduce": True,
            },
        ],
    }


def steps(tmp_path, closes, mode, **kw):
    doc = S.save(tmp_path, f"r{len(list(tmp_path.glob('*')))}", reducing(**kw), "v1")
    b = bars(closes)
    led = B.simulate(b, B.decider(doc, b, "X", mode), B.STOCK_FEES)
    return [(s["date"], s["target"], s["reason"]) for x in led["trades"] for s in x["steps"]], led


def test_a_reduce_rule_firing_while_flat_opens_nothing(tmp_path):
    got, _ = steps(tmp_path, [100, 100, 94, 94, 94], "staged")
    assert got == []


def test_a_raising_rule_never_lowers_a_larger_position(tmp_path):
    spec = reducing()
    spec["position"] = [
        {"name": "加碼", "when": "$close >= 110 AND Ref($close, 1) < 110", "weight": 1},
        {"name": "試單", "when": "$close >= 120 AND Ref($close, 1) < 120", "weight": 0.5},
    ]
    doc = S.save(tmp_path, "up", spec, "v1")
    b = bars([100, 100, 111, 111, 121, 121, 121])
    led = B.simulate(b, B.decider(doc, b, "X", "staged"), B.STOCK_FEES)
    assert [(s["target"], s["reason"]) for s in led["trades"][0]["steps"]] == [(1.0, "加碼")]
    with pytest.raises(S.StrategyError, match="reduce"):
        spec["position"][1]["weight"] = 0
        S.save(tmp_path, "up", spec, "v2")


def test_a_reduce_rule_cuts_a_full_position_to_its_weight(tmp_path):
    got, led = steps(tmp_path, [100, 100, 111, 111, 94, 94, 94], "staged")
    d = led["dates"]
    assert got == [(d[3], 1.0, "進"), (d[5], 0.5, "減")]


def test_a_reduce_rule_never_adds_to_a_smaller_position(tmp_path):
    got, led = steps(tmp_path, [100, 100, 111, 111, 94, 94, 94], "staged", w_in=0.3)
    assert got == [(led["dates"][3], 0.3, "進")]  # min(30%, 50%): nothing to do


def test_a_reduce_rule_ignored_while_flat_still_fires_in_the_next_position(tmp_path):
    got, led = steps(tmp_path, [100, 100, 94, 94, 100, 111, 111, 94, 94], "staged")
    d = led["dates"]
    assert got == [(d[6], 1.0, "進"), (d[8], 0.5, "減")]


def test_a_reduce_to_zero_closes_with_its_name_and_full_mode_ignores_reduce(tmp_path):
    got, led = steps(tmp_path, [100, 100, 111, 111, 94, 94, 94], "staged", w_red=0)
    assert got[-1] == (led["dates"][5], 0.0, "減") and led["trades"][0]["exit"] == led["dates"][5]
    full, _ = steps(tmp_path, [100, 100, 111, 111, 94, 94, 94], "full")
    assert [x[2] for x in full] == ["進"]  # in a position full mode adjusts nothing


def test_reduce_rules_are_validated_hashed_and_cannot_stand_alone(tmp_path):
    for bad in ({"weight": 1, "reduce": True}, {"weight": 0.5, "reduce": "yes"}):
        spec = reducing()
        spec["position"][1] |= bad
        with pytest.raises(S.StrategyError):
            S.save(tmp_path, "bad", spec, "v1")
    a = S.save(tmp_path, "h", reducing(), "v1")
    plain = reducing()
    del plain["position"][1]["reduce"]
    b = S.save(tmp_path, "h", plain, "v2")
    assert a["rules_hash"] != b["rules_hash"]
    alone = reducing()
    alone["position"] = alone["position"][1:]
    doc = S.save(tmp_path, "alone", alone, "v1")
    with pytest.raises(B.BacktestError, match="全是減碼"):
        B.check(doc, "staged")
    B.check(doc, "full")  # full mode trades on the entry rules
    b = bars([100, 100, 111, 111, 94, 94, 94])
    led = B.simulate(b, B.decider(doc, b, "X", "full"), B.STOCK_FEES)
    assert [s["reason"] for s in led["trades"][0]["steps"]] == ["進"]


def _as_engine_1(ws, slug):
    """Rewrite the results file as 0.5.0 wrote it: backtest records without "engine"."""
    import json

    f = ws / "strategies" / slug / "results.jsonl"
    rows = [json.loads(x) for x in f.read_text("utf-8").splitlines()]
    f.write_text(
        "".join(
            json.dumps({k: v for k, v in r.items() if k != "engine"}, ensure_ascii=False) + "\n"
            for r in rows
        ),
        "utf-8",
    )


def test_an_old_engine_record_is_never_the_latest_and_a_rerun_adds_no_trial(ws):
    from vibe.viewer import payload as P

    S.save(ws, "s", STAGED, "v1")
    first, curve = S.backtest(ws, "s", 1, "1101.TW", END, "staged", "in")
    assert first["engine"] == B.ENGINE == 2
    _as_engine_1(ws, "s")
    assert Repo.latest_backtest(ws, "s", 1, "1101.TW", "staged", "in") is None
    old = Repo.results(ws, "s")[-1]
    assert (
        B.OLD_ENGINE
        in P.backtest_payload(old | {"curve": curve, "slug": "s", "name": "x"})["badges"]
    )  # labelled
    again, _ = S.backtest(ws, "s", 1, "1101.TW", END, "staged", "in")
    assert again["trials"] == first["trials"]  # same hash, mode and period: no new trial
    assert again["rules_hash"] == first["rules_hash"]
    assert Repo.latest_backtest(ws, "s", 1, "1101.TW", "staged", "in")["engine"] == 2
    assert (
        B.OLD_ENGINE
        not in P.backtest_payload(again | {"curve": curve, "slug": "s", "name": "x"})["badges"]
    )


def test_an_out_of_sample_look_used_under_the_old_engine_stays_used(ws):
    doc = S.save(ws, "s", BREAKOUT, "v1")
    base = {
        "version": 1,
        "rules_hash": doc["rules_hash"],
        "symbol": "1101.TW",
        "oos_start": "2024-11-27",
    }
    Repo.append_result(ws, "s", base | {"sample": "out", "end": END})
    Repo.append_result(
        ws, "s", base | {"sample": "backtest", "mode": "full", "period": "out"}
    )  # engine 1
    with pytest.raises(B.BacktestError, match="樣本外只能看一次"):
        S.backtest(ws, "s", 1, "1101.TW", END, "full", "out")
