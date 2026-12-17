"""Backtest (0.5.0, part B): simulated trading of a strategy, long-only, Taiwan costs.

Ported from llm-agent-trader's engine and metrics (no dependency on that package). A decision on
bar t's close fills at bar t+1's open, in whole shares, from 1,000,000 cash. No dividends: every
output says 不含股利. A fill bar that opens locked at the limit (open == high == low and
|open / previous close - 1| >= 9.5%) defers a buy (limit up) or a sell (limit down) to the next
bar until it can fill; a deferred order follows the latest target and is cancelled when the
target returns to the position held. Regimes are the answer key's legs, the one trend definition
of the whole product. Formulas stay stateless: stops, trailing stops and gain-based adds live
here, in the engine.
"""

import datetime as dt
import math
import statistics
from dataclasses import dataclass

import numpy as np

from vibe import answer, phase
from vibe import fundamentals as F

# 2 (0.6.0): position rules act by their reduce flag (reduce lowers while holding, any other
# only raises). Records without "engine" are 1; the rules hash and trial counts ignore it.
ENGINE = 2
OLD_ENGINE = "舊規則語意（0.6.0 前），分批模式結果可能不同"
CASH = 1_000_000
# A position rule moves the weight held only by more than this: whole shares and fees leave a
# filled 100% target a little under 1.0, which is the same position.
SAME = 0.01
LIMIT = 0.095
_EPS = 1e-9  # floor() against float noise such as 1422.9999999998 for 1423
DAYS_PER_YEAR = 365.25
TRADING_DAYS = 252
NO_DIVIDEND = "不含股利"
MAE_BAD = -0.15  # the user's goal: entries that do not drop 15% first


@dataclass(frozen=True)
class Fees:
    commission_rate: float = 0.001425
    min_commission: float = 20
    sell_tax_rate: float = 0.003

    def commission(self, gross: float) -> float:
        return float(max(math.floor(gross * self.commission_rate + _EPS), self.min_commission))

    def tax(self, gross: float) -> float:
        return float(math.floor(gross * self.sell_tax_rate + _EPS))


STOCK_FEES = Fees()
ETF_FEES = Fees(sell_tax_rate=0.001)


def fees_for(symbol: str) -> Fees:
    return ETF_FEES if symbol.upper().startswith("00") else STOCK_FEES


def _affordable(cash: float, price: float, fees: Fees) -> int:
    n = math.floor(cash / price + _EPS)
    while n > 0 and n * price + fees.commission(n * price) > cash:
        n -= 1
    return max(n, 0)


def locked(o: float, h: float, lo: float, prev: float) -> str | None:
    """'up' or 'down' when the bar opens locked at the limit, else None."""
    if not (o == h == lo) or not math.isfinite(prev) or prev <= 0:
        return None
    move = o / prev - 1
    return "up" if move >= LIMIT - _EPS else "down" if move <= -LIMIT + _EPS else None


def simulate(bars, decide, fees: Fees, start: int = 0, first=None) -> dict:
    """decide(t, state) → (target weight 0..1, reason) or None, on bar t's close. state:
    shares, avg_cost, close, target (the latest target weight) and trip: the round trip's notes (a fresh dict while flat, kept
    only when the decision opens a trip), with peak = the highest close since the entry
    decision bar; adds never reset it, going flat clears it. Bars before start are warm-up: nothing fills there. first: an order
    at bar start's open."""
    o, h, lo, c = (bars[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    dates = [d.date().isoformat() for d in bars.index]
    n = len(c)
    cash, shares, cost = float(CASH), 0, 0.0  # cost: of the shares held, commissions included
    pending, last, held = first, (first[0] if first else 0.0), 0.0  # held: last filled target
    defer = None  # the open deferral step of the pending order
    trip = {"peak": -math.inf} if first else None
    trades, trade, waiting, deferrals = [], None, [], []
    eq, inpos = [], []

    def note(step):
        (trade["steps"] if trade else waiting).append(step)

    for t in range(start, n):
        if pending is not None:
            target, reason, *rest = pending
            only = rest[0] if rest else None  # a position rule's order: {"side", "undo"}
            if target == held and only is None:  # back to the position held: nothing to do
                if defer:
                    defer["outcome"] = "取消（目標回到現有部位）"
                pending = defer = None
            else:
                at_open = cash + shares * o[t]
                want = math.floor(target * at_open / o[t] + _EPS) if target else 0
                if want > shares:
                    want = shares + min(want - shares, _affordable(cash, o[t], fees))
                side = "buy" if want > shares else "sell" if want < shares else None
                if only is not None and side != only["side"]:
                    # a reduce order only sells and an add only buys: otherwise nothing happens,
                    # the target goes back to what is held and the rule keeps its budget
                    side = None
                    only["undo"]()
                lock = locked(o[t], h[t], lo[t], c[t - 1] if t else math.nan)
                if side and lock == ("up" if side == "buy" else "down"):
                    if defer is None:
                        word = "漲停鎖死，買單順延" if side == "buy" else "跌停鎖死，賣單順延"
                        defer = {
                            "date": dates[t],
                            "kind": "defer",
                            "text": word,
                            "days": 0,
                            "reason": reason,
                            "outcome": "期末仍未成交",
                        }
                        deferrals.append(defer)
                        note(defer)
                    defer["days"] += 1
                elif side:
                    qty = abs(want - shares)
                    gross = qty * o[t]
                    com = fees.commission(gross)
                    tax = fees.tax(gross) if side == "sell" else 0.0
                    if trade is None:
                        trade = {
                            "entry": dates[t],
                            "entry_i": t,
                            "exit": None,
                            "exit_i": None,
                            "pnl": 0.0,
                            "equity_in": at_open,
                            "steps": waiting,
                            "first_price": float(o[t]),  # MAE/MFE: relative to the first fill
                        }
                        waiting = []
                    if side == "buy":
                        cash -= gross + com
                        cost += gross + com  # the commission is in the cost; the sale settles it
                    else:
                        released = cost * qty / shares
                        cash += gross - com - tax
                        cost -= released
                        trade["pnl"] += gross - com - tax - released
                    shares, held = want, target
                    step = {
                        "date": dates[t],
                        "kind": side,
                        "shares": int(qty),
                        "price": float(o[t]),
                        "commission": com,
                        "tax": tax,
                        "target": float(target),
                        "reason": reason,
                    }
                    if defer:
                        defer["outcome"] = f"順延 {defer['days']} 日後成交"
                        step["deferred_days"] = defer["days"]
                    note(step)
                    pending = defer = None
                    if shares == 0:
                        cost, held = 0.0, 0.0
                        trades.append(trade | {"exit": dates[t], "exit_i": t})
                        trade = None
                else:  # nothing affordable, or an order its rule may not place
                    pending = defer = None
                    last = held  # no phantom target: later decisions see what is held
        if not shares and pending is None:
            trip, last = None, held  # flat with nothing pending: a new round trip starts fresh
        if trip is not None:
            trip["peak"] = max(trip["peak"], c[t])
        eq.append(cash + shares * c[t])
        inpos.append(shares > 0)
        if t < n - 1:
            nxt = trip if trip is not None else {}  # flat: notes kept only if this opens a trip
            state = {
                "shares": shares,
                "avg_cost": cost / shares if shares else None,
                "close": c[t],
                "trip": nxt,
                "target": last,  # the latest target weight, an order still pending included
                # the weight actually held at this close (prices move it away from the target)
                "weight": shares * c[t] / (cash + shares * c[t]) if shares else 0.0,
            }
            got = decide(t, state)
            if got is not None and (got[0] != last or len(got) > 2):
                if trip is None and got[0] > 0:
                    trip = nxt | {"peak": c[t]}  # the signal day's close starts the trailing peak
                pending, last = got, got[0]
    if trade is not None:  # still open: marked to the last close, not a closed round trip
        trade["pnl"] += shares * c[-1] - cost
        trades.append(trade | {"open": True})
    for x in trades:
        end = x["exit_i"] if x["exit_i"] is not None else n - 1
        p0 = x["first_price"]  # adds never deepen it: the question is the first entry
        x["mae"] = float(lo[x["entry_i"] : end + 1].min() / p0 - 1)
        x["mfe"] = float(h[x["entry_i"] : end + 1].max() / p0 - 1)
        x["ret"] = x["pnl"] / x["equity_in"]
        x["bars"] = end - x["entry_i"]
        x["entry_i"] -= start
        x["exit_i"] = None if x["exit_i"] is None else x["exit_i"] - start
    return {
        "dates": dates[start:],
        "equity": eq,
        "held": inpos,
        "trades": trades,
        "deferrals": deferrals,
    }


# Metrics (ported from llm-agent-trader's profit.py) -----------------------------------------


def annualize(ret: float, start: str, end: str) -> float | None:
    days = (dt.date.fromisoformat(end) - dt.date.fromisoformat(start)).days
    if days <= 0 or ret <= -1:
        return None
    return (1 + ret) ** (DAYS_PER_YEAR / days) - 1


def daily(eq: list[float]) -> list[float]:
    e = [CASH, *eq]
    return [e[t] / e[t - 1] - 1 for t in range(1, len(e))]


def drawdown_curve(eq: list[float]) -> list[float]:
    peak, out = CASH, []
    for v in eq:
        peak = max(peak, v)
        out.append(v / peak - 1)
    return out


def worst_drawdown(eq: list[float], dates: list[str]) -> dict:
    """The deepest episode; the running peak starts at the cash before the first bar."""
    best = {"depth": 0.0, "peak": None, "trough": None, "recovery": None}
    peak, peak_i, trough_i = CASH, -1, None

    def close(rec_i):
        nonlocal best
        if trough_i is not None and eq[trough_i] / peak - 1 < best["depth"]:
            best = {
                "depth": eq[trough_i] / peak - 1,
                "peak": dates[max(peak_i, 0)],
                "trough": dates[trough_i],
                "recovery": dates[rec_i] if rec_i is not None else None,
            }

    for t, v in enumerate(eq):
        if v >= peak:
            close(t)
            peak, peak_i, trough_i = v, t, None
        elif trough_i is None or v < eq[trough_i]:
            trough_i = t
    close(None)
    return best


def metrics(eq: list[float], dates: list[str]) -> dict:
    ret = eq[-1] / CASH - 1
    ann = annualize(ret, dates[0], dates[-1])
    dd = worst_drawdown(eq, dates)
    r = daily(eq)
    sd = statistics.stdev(r) if len(r) >= 2 else None
    k = math.sqrt(TRADING_DAYS)
    return {
        "ret": ret,
        "annualized": ann,
        "final": eq[-1],
        "mdd": dd["depth"],
        "mdd_peak": dd["peak"],
        "mdd_trough": dd["trough"],
        "mdd_recovery": dd["recovery"],
        "volatility": sd * k if sd is not None else None,
        "sharpe": statistics.fmean(r) / sd * k if sd else None,
        "calmar": ann / abs(dd["depth"]) if dd["depth"] and ann is not None else None,
    }


def trade_stats(led: dict) -> dict:
    """Closed round trips; a position still open at the end is not one (its MAE counts)."""
    closed = [x for x in led["trades"] if not x.get("open")]
    pnl = [x["pnl"] for x in closed]
    wins, losses = [p for p in pnl if p > 0], [p for p in pnl if p < 0]
    n = len(pnl)
    mae = [x["mae"] for x in led["trades"]]
    return {
        "count": n,
        "open": len(led["trades"]) - n,
        "win_rate": len(wins) / n if n else None,
        "payoff": statistics.fmean(wins) / abs(statistics.fmean(losses))
        if wins and losses
        else None,
        "profit_factor": sum(wins) / abs(sum(losses)) if losses else None,
        "best": max((x["ret"] for x in closed), default=None),
        "worst": min((x["ret"] for x in closed), default=None),
        "avg_bars": statistics.fmean(x["bars"] for x in closed) if n else None,
        "exposure": sum(led["held"]) / len(led["held"]),
        "deferrals": len(led["deferrals"]),
        "mae_median": statistics.median(mae) if mae else None,
        "mae_bad": sum(m <= MAE_BAD for m in mae) / len(mae) if mae else None,
    }


def concentration(led: dict) -> dict | None:
    """The largest trade's share of the net result, and the others compounded. Open trades are
    included (marked to the last close)."""
    ts = led["trades"]
    if not ts:
        return None
    k = max(range(len(ts)), key=lambda i: ts[i]["pnl"])
    total = sum(x["pnl"] for x in ts)
    return {
        "largest": k,
        "largest_entry": ts[k]["entry"],
        "largest_ret": ts[k]["ret"],
        "share": ts[k]["pnl"] / total if total > 0 else None,
        "others": math.prod(1 + x["ret"] for i, x in enumerate(ts) if i != k) - 1,
        "others_n": len(ts) - 1,
    }


REGIMES = (("up", "上漲段"), ("down", "下跌段"), ("", "未判定"))


def regimes(close, eq: list[float], bh: list[float], held: list[bool], start: int) -> list[dict]:
    """Per answer-key leg type over the backtest bars: legs, the median per-leg return of the
    strategy and of buy-and-hold, and time in market. A bar's return belongs to its leg; nothing
    is compounded across legs (that reads as thousands of percent and misleads)."""
    leg = answer.legs(close)[start:]
    rs, rb = daily(eq), daily(bh)
    runs: dict[str, list[tuple[int, int]]] = {}
    for a, z in _runs(leg):
        runs.setdefault(leg[a], []).append((a, z))
    out = []
    for key, word in REGIMES:
        rr = runs.get(key)
        if not rr:
            continue
        idx = [t for a, z in rr for t in range(a, z)]
        out.append(
            {
                "kind": key,
                "name": word,
                "legs": len(rr),
                "bars": len(idx),
                "exposure": sum(held[t] for t in idx) / len(idx),
                "strategy_median": statistics.median(_comp(rs, a, z) for a, z in rr),
                "bh_median": statistics.median(_comp(rb, a, z) for a, z in rr),
            }
        )
    return out


def _runs(x) -> list[tuple[int, int]]:
    out, a = [], 0
    for t in range(1, len(x) + 1):
        if t == len(x) or x[t] != x[a]:
            out.append((a, t))
            a = t
    return out


def _comp(r, a, z) -> float:
    return math.prod(1 + v for v in r[a:z]) - 1


# Strategy → decisions -------------------------------------------------------------------------


class BacktestError(ValueError):
    pass


def check(doc: dict, mode: str) -> None:
    """The refusals that need no data."""
    if mode not in ("full", "staged"):
        raise BacktestError("mode 須為 full（全進全出）或 staged（分批進出）。")
    if doc["kind"] == "marker":
        raise BacktestError("標記類規則只畫在圖上，不能回測。")
    if doc["kind"] == "signal" and not doc.get("exit"):
        raise BacktestError(
            "這個訊號類策略沒有出場規則，不能回測：系統不提供預設出場。請先與使用者討論出場"
            "（條件式出場、stop_pct 停損或 trail_pct 移動停利），以 save_strategy 存成新版本後"
            "再回測。"
        )
    if mode == "staged" and not doc.get("position"):
        raise BacktestError("分批進出需要 position 規則：請先與使用者確認最多 4 條的分批計畫。")
    if mode == "staged" and all(x.get("reduce") for x in doc["position"]):
        raise BacktestError(
            "分批進出的 position 規則全是減碼（reduce），沒有規則能建立部位；請加入進場或加碼規則。"
        )


def first_tradable(doc: dict, bars) -> int:
    """The first bar where every formula the strategy uses is non-NaN."""
    from vibe import formula as Fm
    from vibe import strategies as S

    nodes, memo = S._nodes(doc), {}
    ok = np.ones(len(bars), bool)
    for node in nodes.values():
        ok &= ~np.isnan(Fm.evaluate(node, bars, memo).to_numpy(float))
    hit = np.flatnonzero(ok)
    return int(hit[0]) if len(hit) else len(bars) - 1


def decider(doc: dict, bars, symbol: str, mode: str):
    """The decision function for simulate. Every formula array is computed once on the loaded
    bars by the causal formula engine (checked by truncation before a run); decide(t) reads
    index t and the engine's state only."""
    from vibe import formula as Fm
    from vibe import strategies as S

    if doc["kind"] == "phase":
        up = np.array(S.phase_states(doc, bars)) == phase.UP
        return lambda t, st: (1.0, "拉升") if up[t] else (0.0, "離開拉升")
    nodes, memo, n = S._nodes(doc), {}, len(bars)

    def level(key):
        return Fm.evaluate(nodes[key], bars, memo).to_numpy(float) == 1

    def edge(key):
        x = np.zeros(n, bool)
        x[S.signal_days(Fm.evaluate(nodes[key], bars, memo))] = True
        return x

    per = {c: bars[c].to_numpy(float) for c in (F.PERIOD_COL, F.Q_PERIOD_COL) if c in bars}

    def said(key, name, t):
        """A rule on fundamental fields names the reports it used: 「名稱（營收 2025-09）」,
        「名稱（營收 2025-09、財報 2025Q2）」."""
        cols = {Fm.FUND_PERIOD[f] for f in Fm.fund_fields([nodes[key]])} if key in nodes else ()
        used = [
            F.period_label(per[c][t], c)
            for c in (F.PERIOD_COL, F.Q_PERIOD_COL)
            if c in cols and c in per and not np.isnan(per[c][t])
        ]
        return f"{name}（{'、'.join(used)}）" if used else name

    entry = np.full(n, "", dtype=object)
    for name, direction, days in S._signals(doc, bars, symbol):
        if direction == "up":
            for d in days:
                entry[d] = entry[d] or said(name, name, d)
    stop = trail = None
    exits = []
    for x in doc["exit"]:
        if "stop_pct" in x:
            stop = x["stop_pct"]
        elif "trail_pct" in x:
            trail = x["trail_pct"]
        else:  # a condition: holding on the close → out (a level, not an edge)
            exits.append((x["name"], level(f"exit:{x['name']}")))
    pos, gains = [], []
    for x in doc.get("position") or []:
        red = bool(x.get("reduce"))
        if "gain_pct" in x:
            gains.append((x["name"], x["gain_pct"], float(x["weight"]), red))
        else:
            pos.append((x["name"], float(x["weight"]), edge(f"position:{x['name']}"), red))

    opening = [p for p in pos if not p[3]]

    def out_reason(t, st):
        c, cost, trip = st["close"], st["avg_cost"], st["trip"]
        if st["shares"]:
            if stop is not None and c <= cost * (1 - stop / 100):
                return f"停損 {stop:g}%"
            if trail is not None and "peak" in trip and c <= trip["peak"] * (1 - trail / 100):
                return f"移動停利 {trail:g}%"
        for name, x in exits:
            if x[t]:
                return said(f"exit:{name}", name, t)
        return None

    def decide(t, st):
        why = out_reason(t, st)
        holding = st["shares"] > 0
        if why and holding:
            return 0.0, why
        if mode == "staged":  # every position rule fires at most once per round trip
            fired = st["trip"].setdefault("fired", set())

            # The flag alone gives a rule's purpose: a reduce rule only lowers (min, and only while
            # holding), any other only raises (max). A rule that would not move the target does
            # not trade and keeps its budget.
            # Compared with the weight actually held (1.0.0), not the last target: after a fall a
            # reduce rule may already be above the position, after a rise an add below it.
            def move(name, w, red):
                cur = st["weight"]
                if (w >= cur - SAME) if red else (w <= cur + SAME):
                    return None
                fired.add(name)
                return {"side": "sell" if red else "buy", "undo": lambda: fired.discard(name)}

            if holding:
                for name, g, w, red in gains:
                    if name not in fired and st["close"] >= st["avg_cost"] * (1 + g / 100):
                        if (order := move(name, w, red)) is not None:
                            return w, name, order
            for name, w, x, red in pos:
                if (red and not holding) or not x[t] or name in fired or (why and not red):
                    continue
                if (order := move(name, w, red)) is not None:
                    return w, said(f"position:{name}", name, t), order
            return None
        if holding or why:  # full: nothing adds or reduces in a position; no entry on an exit bar
            return None
        if opening:  # reduce rules never open a position; with none but them, the entry rules do
            hit = next((name for name, w, x, red in opening if x[t] and w > 0), None)
            return (1.0, said(f"position:{hit}", hit, t)) if hit else None
        return (1.0, entry[t]) if entry[t] else None

    return decide


def run(doc: dict, bars, symbol: str, mode: str, start: int = 0) -> dict:
    """One mode over bars[start:], with buy-and-hold from bar start's open over the same bars."""
    fees = fees_for(symbol)
    led = simulate(bars, decider(doc, bars, symbol, mode), fees, start)
    bh = simulate(bars, lambda t, s: None, fees, start, first=(1.0, "買進持有"))["equity"]
    d = led["dates"]
    return {
        "mode": mode,
        "start": d[0],
        "end": d[-1],
        "strategy": metrics(led["equity"], d),
        "bh": metrics(bh, d),
        "trades": trade_stats(led),
        "concentration": concentration(led),
        "regimes": regimes(bars.close.to_numpy(float), led["equity"], bh, led["held"], start),
        "trade_list": led["trades"],
        "curve": {
            "dates": d,
            "equity": led["equity"],
            "bh": bh,
            "dd": drawdown_curve(led["equity"]),
            "bh_dd": drawdown_curve(bh),
        },
        "dividends": NO_DIVIDEND,
    }
