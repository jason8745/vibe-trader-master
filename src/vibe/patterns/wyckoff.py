"""Wyckoff pattern: docs/patterns/wyckoff.md sections 3 and 4, one EventDef per event.

Condition names are the parameter keys (params["SC.vol_ratio20"] = 2.5 overrides a threshold);
concept_ref points at the event in wyckoff.md. Detectors return the condition values; the
machine compares them with the thresholds.
"""

from dataclasses import replace

import numpy as np

from vibe.factors import lvn_at, poc_at
from vibe.machine import Condition, Ctx, Detection, EventDef, Exit, Pattern

DOWN, ACC, UP, DIST = "下跌中", "吸籌區間", "拉升中", "派發區間"
REF = "docs/patterns/wyckoff.md §4 "


def C(name, expr, op, th, required, event, alt=None, when=None):
    return Condition(name, expr, op, th, required, REF + event, alt, when)


BC_LOW = ("BC.variant", "bearish_low")  # 0.2.0 PR C: an experiment option, off by default


def _bear(x: Ctx, t):
    return float(x.c[t] < x.o[t])


def _bull(x: Ctx, t):
    return float(x.c[t] > x.o[t])


def _in_atr(x: Ctx, price, level, t):
    return abs(price - level) / x.f["atr20"][t]


# Accumulation ---------------------------------------------------------------------------


def ps(x: Ctx, t):
    if t < 6:
        return None
    ret = x.c[t - 5 : t + 1] / x.c[t - 6 : t] - 1  # returns of t-5 .. t
    return Detection(
        t,
        {
            "state": 1.0,
            "vol_ratio20": x.f["vol_ratio20"][t],
            "drop_vs_prev5": -ret[-1] - (-ret[:-1].mean()),
        },
    )


def sc(x: Ctx, t):
    f = x.f
    return Detection(
        t,
        {
            "state": 1.0,
            "vol_max60": f["vol_max60"][t],
            "bearish": _bear(x, t),
            "vol_ratio20": f["vol_ratio20"][t],
            "body": f["body"][t],
            "new_low60": f["new_low60"][t],
        },
    )


def _reaction(x: Ctx, t, after: str, code: str, sign: int):
    """AR: the extreme within N bars after SC/BC so far, once price has come back 1 ATR from it.
    It must leave a range at least 1 ATR high on the right side of the climax (provisional)."""
    s, n = x.at(after), x.th(code, "bars_after", 15)
    # Peak and pullback both within N bars (the range is abandoned on bar N otherwise).
    if s is None or t <= s + 1 or t > s + n:
        return None
    w = slice(s + 1, t + 1)
    seg = x.h[w] if sign > 0 else -x.l[w]
    p = s + 1 + int(np.argmax(seg))
    if p >= t:
        return None
    atr = x.f["atr20"][p]
    if sign > 0:  # accumulation: AR high above the SC low
        back, height = x.h[p] - x.l[t], x.h[p] - x.l[s]
    else:  # distribution: AR low below the BC high
        back, height = x.h[t] - x.l[p], x.h[s] - x.l[p]
    return Detection(
        p,
        {
            "bars_after": float(p - s),
            "pullback_atr": back / atr,
            "range_positive": float(height > 0),
            "height_atr": height / atr,
        },
    )


def ar(x: Ctx, t):
    return _reaction(x, t, "SC", "AR", +1)


def st(x: Ctx, t):
    a, s = x.at("AR"), x.at("SC")
    if a is None or t <= a:
        return None
    return Detection(
        t,
        {
            "after_ar": 1.0,
            "low_near_sc_atr": _in_atr(x, x.l[t], x.l[s], t),
            "vol_vs_sc": x.v[t] / x.v[s],
        },
    )


def _break_back(x: Ctx, t, level, side, after: str):
    """(break bar, back_inside) when bar t closes back inside after a break that began after
    the event `after`; None otherwise."""
    a = x.at(after)
    if a is None or level is None:
        return None
    k = x.back_inside(level, side)[t]
    if np.isnan(k) or t - int(k) <= a:
        return None
    return t - int(k), k


def spring(x: Ctx, t):
    bb = _break_back(x, t, x.range.bottom, "below", "ST")
    if bb is None:
        return None
    i, k = bb
    return Detection(
        i,
        {
            "after_st": 1.0,
            "low_below_bottom": x.l[i] - x.range.bottom,
            "back_inside": k,
            "klow": x.f["klow"][i],
            "vol_ratio20": x.f["vol_ratio20"][i],
        },
    )


def _poc(x: Ctx, i):
    """POC of the current range from its first bar to i−1 (cached: each bar is asked 4 times)."""
    key = ("poc", x.since, i)
    if key not in x.cache:
        x.cache[key] = poc_at(x.b, x.since, i)
    return x.cache[key]


def spring_poc(x: Ctx, t):
    """Bar t is the first close back at or above the POC after a break below it that began on
    bar i (low under the POC, previous close at or above it), at most N bars before."""
    a = x.at("ST")
    if a is None:
        return None
    n = int(x.th("SpringPOC", "back_inside", 3))
    for i in range(max(a + 1, x.since + 1, t - n), t + 1):  # the earliest break first
        p = _poc(x, i)
        if not (x.l[i] < p and x.c[i - 1] >= p and x.c[t] >= p and (x.c[i:t] < p).all()):
            continue
        return Detection(
            i,
            {
                "after_st": 1.0,
                "low_below_poc": x.l[i] - p,
                "back_inside": float(t - i),
                "vol_ratio20": x.f["vol_ratio20"][i],
                "lvn": lvn_at(x.b, x.since, i, x.l[i]),
            },
        )
    return None


# Markup ---------------------------------------------------------------------------------


HOLD = 2  # JAC.hold, SOW.hold: closes after the breakout that must stay outside (video 29:22)


def _held(code: str, breakout, side: int):
    """JAC and SOW (video 29:22–33:00, 後續 2～3 日守住): the breakout bar s = t − hold must
    qualify, and the hold closes after it must stay beyond the line (side +1 above the top, −1
    below the bottom). Confirmed on bar t, the (hold+1)-th bar; dated on the breakout bar."""

    def detect(x: Ctx, t):
        hold = int(x.th(code, "hold", HOLD))
        s = t - hold
        if s < x.since:  # the breakout must fall in this state episode
            return None
        det = breakout(x, s)
        if det is None:
            return None
        line = x.range.top if side > 0 else x.range.bottom
        det.values["hold"] = float((side * (x.c[s + 1 : t + 1] - line) > 0).sum())
        return det

    return detect


def _jac(x: Ctx, t):
    top = x.range.top
    if top is None:
        return None
    return Detection(
        t,
        {
            "state": 1.0,
            "close_above_top": x.c[t] - top,
            "vol_ratio20": x.f["vol_ratio20"][t],
            "body": x.f["body"][t],
        },
    )


jac = _held("JAC", _jac, +1)


def bu(x: Ctx, t):
    j, top = x.at("JAC"), x.last_range.top if x.last_range else None
    if j is None or top is None or t <= j:
        return None
    return Detection(
        t,
        {
            "bars_after": float(t - j),
            "low_near_top_atr": _in_atr(x, x.l[t], top, t),
            "close_vs_top": x.c[t] - top,
            "vol_ratio20": x.f["vol_ratio20"][t],
            "body": x.f["body"][t],
        },
    )


def lockup(x: Ctx, t):
    s = t - 4
    if s < x.since or s < 1:
        return None
    ups = float((x.c[s : t + 1] > x.c[s - 1 : t]).sum())
    return Detection(
        s,
        {
            "state": 1.0,
            "up_closes": ups,
            "mean_vol_ratio20": float(np.mean(x.f["vol_ratio20"][s : t + 1])),
        },
        end=t,
    )


# Distribution ---------------------------------------------------------------------------


def psy(x: Ctx, t):
    return Detection(t, {"state": 1.0, "kup": x.f["kup"][t], "vol_ratio20": x.f["vol_ratio20"][t]})


def bc(x: Ctx, t):
    f = x.f
    return Detection(
        t,
        {
            "state": 1.0,
            "vol_max60": f["vol_max60"][t],
            "bullish": _bull(x, t),
            "close_pos": f["close_pos"][t],
            "new_high60": f["new_high60"][t],
            "vol_ratio20": f["vol_ratio20"][t],
            "bearish": _bear(x, t),
            "close_pos_low": f["close_pos"][t],
            "vol_ratio20_low": f["vol_ratio20"][t],
        },
    )


def ar_d(x: Ctx, t):
    return _reaction(x, t, "BC", "AR_D", -1)


def st_d(x: Ctx, t):
    a, s = x.at("AR_D"), x.at("BC")
    if a is None or t <= a:
        return None
    return Detection(
        t,
        {
            "after_ar": 1.0,
            "high_near_bc_atr": _in_atr(x, x.h[t], x.h[s], t),
            "vol_vs_bc": x.v[t] / x.v[s],
        },
    )


def utad(x: Ctx, t):
    bb = _break_back(x, t, x.range.top, "above", "ST_D")
    if bb is None:
        return None
    i, k = bb
    return Detection(
        i,
        {
            "after_st": 1.0,
            "high_above_top": x.h[i] - x.range.top,
            "back_inside": k,
            "back_bar_bearish_body": float(_bear(x, t) and x.f["body"][t] >= 0.6),
            "vol_ratio20": x.f["vol_ratio20"][i],
        },
    )


# Markdown -------------------------------------------------------------------------------


def _sow(x: Ctx, t):
    bottom = x.range.bottom
    if bottom is None:
        return None
    f = x.f
    return Detection(
        t,
        {
            "state": 1.0,
            "close_below_bottom": x.c[t] - bottom,
            "bearish": _bear(x, t),
            "klow": f["klow"][t],
            "body": f["body"][t],
            "vol_ratio20": f["vol_ratio20"][t],
        },
    )


sow = _held("SOW", _sow, -1)


def lpsy(x: Ctx, t):
    s, bottom = x.at("SOW"), x.last_range.bottom if x.last_range else None
    if s is None or bottom is None or t <= s:
        return None
    return Detection(
        t,
        {
            "bars_after": float(t - s),
            "high_near_bottom_atr": _in_atr(x, x.h[t], bottom, t),
            "close_vs_bottom": x.c[t] - bottom,
            "vol_ratio20": x.f["vol_ratio20"][t],
        },
    )


def initial(x: Ctx, t):
    slope, ma, c = x.f["ma60_slope"][t], x.f["ma60"][t], x.c[t]
    if slope < 0 and c < ma:
        return DOWN
    if slope > 0 and c > ma:
        return UP
    return None


STATE = "狀態"
EVENTS = (
    EventDef(
        "PS",
        "初步支撐",
        "吸籌",
        (DOWN,),
        (
            C("state", STATE + " = 下跌中", "==", 1.0, True, "PS"),
            C("vol_ratio20", "vol_ratio20", "between", (1.2, 2.0), True, "PS"),
            C("drop_vs_prev5", "當日跌幅 − 前 5 日平均跌幅", "<", 0.0, False, "PS"),
        ),
        ps,
    ),
    EventDef(
        "SC",
        "拋售高潮",
        "吸籌",
        (DOWN,),
        (
            C("state", STATE + " = 下跌中", "==", 1.0, True, "SC"),
            C("vol_max60", "vol_max60", "==", 1.0, True, "SC"),
            C("bearish", "陰線", "==", 1.0, True, "SC"),
            C("vol_ratio20", "vol_ratio20", ">=", 2.0, False, "SC"),
            C("body", "body", ">=", 0.6, False, "SC"),
            C("new_low60", "new_low60", "==", 1.0, False, "SC"),
        ),
        sc,
        to_state=ACC,
        sets_range="bottom",
    ),
    EventDef(
        "AR",
        "自動反彈",
        "吸籌",
        (ACC,),
        (
            C("bars_after", "SC 之後第幾根", "<=", 15, True, "AR 自動反彈"),
            C("pullback_atr", "之後回落幅度 / atr20", ">=", 1.0, True, "AR 自動反彈"),
            C("range_positive", "AR 高點 > SC 低點", "==", 1.0, True, "AR 自動反彈"),
            C("height_atr", "區間高度 / atr20", ">=", 1.0, True, "AR 自動反彈"),
        ),
        ar,
        sets_range="top",
    ),
    EventDef(
        "ST",
        "二次測試",
        "吸籌",
        (ACC,),
        (
            C("after_ar", "AR 之後", "==", 1.0, True, "ST 二次測試"),
            C("low_near_sc_atr", "|低點 − SC 低點| / atr20", "<=", 1.0, True, "ST 二次測試"),
            C("vol_vs_sc", "vol_vs(SC)", "<=", 1 / 3, True, "ST 二次測試"),
        ),
        st,
    ),
    EventDef(
        "Spring",
        "彈簧",
        "吸籌",
        (ACC,),
        (
            C("after_st", "ST 已出現", "==", 1.0, True, "Spring"),
            C("low_below_bottom", "低點 − 區間下緣", "<", 0.0, True, "Spring"),
            C("back_inside", "back_inside", "<=", 3, True, "Spring"),
            C("klow", "klow", ">=", 0.5, False, "Spring"),
            C("vol_ratio20", "vol_ratio20", ">=", 1.5, False, "Spring"),
        ),
        spring,
    ),
    EventDef(
        "SpringPOC",
        "籌碼峰彈簧",
        "吸籌",
        (ACC,),
        (
            C("after_st", "ST 已出現", "==", 1.0, True, "SpringPOC 籌碼峰彈簧"),
            C("low_below_poc", "低點 − poc", "<", 0.0, True, "SpringPOC 籌碼峰彈簧"),
            C(
                "back_inside",
                "跌破 poc 後第幾個交易日收盤回到 poc 之上",
                "<=",
                3,
                True,
                "SpringPOC 籌碼峰彈簧",
            ),
            C("vol_ratio20", "vol_ratio20", "<", 1.0, False, "SpringPOC 籌碼峰彈簧"),
            C("lvn", "lvn", "<", 0.5, False, "SpringPOC 籌碼峰彈簧"),
        ),
        spring_poc,
    ),
    EventDef(
        "JAC",
        "跨越小溪",
        "拉升",
        (ACC,),
        (
            C("state", STATE + " = 吸籌區間", "==", 1.0, True, "JAC"),
            C("close_above_top", "收盤 − 區間上緣", ">", 0.0, True, "JAC"),
            C("vol_ratio20", "vol_ratio20", ">=", 1.5, True, "JAC"),
            C("hold", "突破後守在上緣之上的收盤根數", ">=", HOLD, True, "JAC"),
            C("body", "body", ">=", 0.6, False, "JAC"),
        ),
        jac,
        to_state=UP,
    ),
    EventDef(
        "BU",
        "回踩",
        "拉升",
        (UP,),
        (
            C("bars_after", "JAC 之後第幾根", "<=", 20, True, "BU"),
            C("low_near_top_atr", "|低點 − 原區間上緣| / atr20", "<=", 1.0, True, "BU"),
            C("close_vs_top", "收盤 − 原區間上緣", ">=", 0.0, True, "BU"),
            C("vol_ratio20", "vol_ratio20", "<", 0.8, False, "BU"),
            C("body", "body", "<", 0.4, False, "BU"),
        ),
        bu,
    ),
    EventDef(
        "LockUp",
        "鎖倉拉升",
        "拉升",
        (UP,),
        (
            C("state", STATE + " = 拉升中", "==", 1.0, True, "鎖倉拉升"),
            C("up_closes", "連續 5 根中收漲根數", ">=", 4, True, "鎖倉拉升"),
            C("mean_vol_ratio20", "5 根 vol_ratio20 平均", "<=", 1.0, True, "鎖倉拉升"),
        ),
        lockup,
        repeat="extend",
    ),
    EventDef(
        "PSY",
        "初步供應",
        "派發",
        (UP,),
        (
            C("state", STATE + " = 拉升中", "==", 1.0, True, "PSY"),
            C("kup", "kup", ">=", 0.5, True, "PSY"),
            C("vol_ratio20", "vol_ratio20", ">=", 1.5, True, "PSY"),
        ),
        psy,
    ),
    EventDef(
        "BC",
        "買入高潮",
        "派發",
        (UP,),
        (
            C("state", STATE + " = 拉升中", "==", 1.0, True, "BC"),
            C("vol_max60", "vol_max60", "==", 1.0, True, "BC", "原定義"),
            C("bullish", "陽線", "==", 1.0, True, "BC", "原定義"),
            C("close_pos", "close_pos", "<", 0.8, True, "BC", "原定義"),
            C("bearish", "陰線", "==", 1.0, True, "BC", "陰線低收", BC_LOW),
            C("close_pos_low", "close_pos", "<", 0.3, True, "BC", "陰線低收", BC_LOW),
            C("vol_ratio20_low", "vol_ratio20", ">=", 2.0, True, "BC", "陰線低收", BC_LOW),
            C("new_high60", "new_high60", "==", 1.0, False, "BC"),
            C("vol_ratio20", "vol_ratio20", ">=", 2.0, False, "BC"),
        ),
        bc,
        to_state=DIST,
        sets_range="top",
    ),
    EventDef(
        "AR_D",
        "自動反應",
        "派發",
        (DIST,),
        (
            C("bars_after", "BC 之後第幾根", "<=", 15, True, "AR 自動反應"),
            C("pullback_atr", "之後回升幅度 / atr20", ">=", 1.0, True, "AR 自動反應"),
            C("range_positive", "AR 低點 < BC 高點", "==", 1.0, True, "AR 自動反應"),
            C("height_atr", "區間高度 / atr20", ">=", 1.0, True, "AR 自動反應"),
        ),
        ar_d,
        sets_range="bottom",
    ),
    EventDef(
        "ST_D",
        "二次測試（派發）",
        "派發",
        (DIST,),
        (
            C("after_ar", "AR 之後", "==", 1.0, True, "ST 二次測試（派發）"),
            C(
                "high_near_bc_atr",
                "|高點 − BC 高點| / atr20",
                "<=",
                1.0,
                True,
                "ST 二次測試（派發）",
            ),
            C("vol_vs_bc", "vol_vs(BC)", "<=", 0.5, True, "ST 二次測試（派發）"),
        ),
        st_d,
    ),
    EventDef(
        "UTAD",
        "派發後上衝回落",
        "派發",
        (DIST,),
        (
            C("after_st", "ST 已出現", "==", 1.0, True, "UTAD"),
            C("high_above_top", "高點 − 區間上緣", ">", 0.0, True, "UTAD"),
            C("back_inside", "back_inside", "<=", 2, True, "UTAD"),
            C("back_bar_bearish_body", "收回當日為陰線且 body ≥ 0.6", "==", 1.0, False, "UTAD"),
            C("vol_ratio20", "vol_ratio20", ">=", 1.5, False, "UTAD"),
        ),
        utad,
    ),
    EventDef(
        "SOW",
        "弱勢信號",
        "下跌",
        (DIST,),
        (
            C("state", STATE + " = 派發區間", "==", 1.0, True, "SOW"),
            C("close_below_bottom", "收盤 − 區間下緣", "<", 0.0, True, "SOW"),
            C("bearish", "陰線", "==", 1.0, True, "SOW"),
            C("hold", "跌破後守在下緣之下的收盤根數", ">=", HOLD, True, "SOW"),
            C("klow", "klow", "<", 0.15, False, "SOW"),
            C("body", "body", ">=", 0.6, False, "SOW"),
            C("vol_ratio20", "vol_ratio20", ">=", 1.5, False, "SOW"),
        ),
        sow,
        to_state=DOWN,
    ),
    EventDef(
        "LPSY",
        "最後供應點",
        "下跌",
        (DOWN,),
        (
            C("bars_after", "SOW 之後第幾根", "<=", 20, True, "LPSY"),
            C("high_near_bottom_atr", "|高點 − 原區間下緣| / atr20", "<=", 1.0, True, "LPSY"),
            C("close_vs_bottom", "收盤 − 原區間下緣", "<", 0.0, True, "LPSY"),
            C("vol_ratio20", "vol_ratio20", "<", 0.8, False, "LPSY"),
        ),
        lpsy,
    ),
)

# trigger_id: the most recent of these. PS, PSY and LockUp are nobody's prerequisite.
PREREQ = {
    "PS": ("SOW",),
    "SC": ("SOW",),
    "AR": ("SC",),
    "ST": ("AR",),
    "Spring": ("ST",),
    "SpringPOC": ("ST",),
    "JAC": ("AR",),
    "BU": ("JAC",),
    "LockUp": ("JAC",),
    "PSY": ("JAC",),
    "BC": ("JAC",),
    "AR_D": ("BC",),
    "ST_D": ("AR_D",),
    "UTAD": ("ST_D",),
    "SOW": ("AR_D",),
    "LPSY": ("SOW",),
}
# The direction each event expects (wyckoff.md section 5): experiments score it against the phase
# layer. AR and AR_D (the reactions) have none and are not scored.
DIRECTION = {
    **dict.fromkeys(("PS", "SC", "ST", "Spring", "SpringPOC", "JAC", "BU", "LockUp"), "up"),
    **dict.fromkeys(("PSY", "BC", "ST_D", "UTAD", "SOW", "LPSY"), "down"),
}
EVENTS = tuple(replace(e, prereq=PREREQ[e.code], direction=DIRECTION.get(e.code)) for e in EVENTS)

# Range invalidation (provisional) -----------------------------------------------------------


def _no_reaction(climax: str, ar_code: str):
    def check(x: Ctx, t):
        s = x.at(climax)
        return s is not None and ar_code not in x.fired and t == s + x.th(ar_code, "bars_after", 15)

    return check


def _closes_outside(side: str, window: tuple[str, str], default: int):
    """True on the bar that ends a run of window+1 closes beyond the range: the break was not
    taken back within the Spring (UTAD) window."""

    def check(x: Ctx, t):
        level = x.range.bottom if side == "below" else x.range.top
        k = int(x.th(*window, default)) + 1
        if level is None or t + 1 < k:
            return False
        run = x.c[t - k + 1 : t + 1]
        out = run < level if side == "below" else run > level
        before = t - k < 0 or (x.c[t - k] >= level if side == "below" else x.c[t - k] <= level)
        return bool(out.all() and before)

    return check


def _premise_broken(side: str):
    """The trend the state stands on has reversed: for premise.days bars in a row, all inside
    the current state, the close is on the other side of ma60 and ma60_slope has turned; with
    premise.atr = k, every one of those closes is also at least k atr20 away from ma60. Bars
    from before the state began never count, so a state just entered is not judged by them.
    Off unless premise.days is given (an experiment option; no default yet)."""

    def check(x: Ctx, t):
        n = x.params.get("premise.days")
        if n is None:
            return False
        n = int(n)
        if t - x.since + 1 < n:
            return False
        w = slice(t - n + 1, t + 1)
        c, ma, slope = x.c[w], x.f["ma60"][w], x.f["ma60_slope"][w]
        k = x.params.get("premise.atr")
        if k is not None and not np.all(np.abs(c - ma) >= k * x.f["atr20"][w]):
            return False
        if side == "down":
            return bool(np.all(c < ma) and np.all(slope < 0))
        return bool(np.all(c > ma) and np.all(slope > 0))

    return check


EXITS = (
    Exit("SC 之後 15 根內 AR 未成立", ACC, DOWN, _no_reaction("SC", "AR")),
    Exit("BC 之後 15 根內 AR 未成立", DIST, UP, _no_reaction("BC", "AR_D")),
    Exit("跌破未收回", ACC, DOWN, _closes_outside("below", ("Spring", "back_inside"), 3)),
    Exit("突破未收回", DIST, UP, _closes_outside("above", ("UTAD", "back_inside"), 2)),
    Exit("前提失效（未經派發事件）", UP, DOWN, _premise_broken("down"), premise=True),
    Exit("前提失效（未經吸籌事件）", DOWN, UP, _premise_broken("up"), premise=True),
)

WYCKOFF = Pattern(
    "wyckoff",
    EVENTS,
    {ACC: "accumulation", DIST: "distribution"},
    initial,
    EXITS,
    ("premise.days", "premise.atr"),
)

# The video quote and time of each event, verbatim from docs/patterns/wyckoff.md section 4
# (tests check they match), for the dashboard's event card.
QUOTES = {
    "PS": ("08:30", "「成交量開始溫和放大，下跌的速度也開始減緩……趨勢並沒有反轉」。"),
    "SC": ("09:01", "「一根實體極長、成交量放出階段性天量的巨型陰線」。"),
    "AR": ("10:04", "「自動反彈的最高點……劃下了一條清晰的紅線，明確指出……區間震盪的阻力上限」。"),
    "ST": (
        "10:56",
        "「價格重新跌回那個低點附近……成交量萎縮得非常厲害，比如只有拋售高潮時的三分之一左右甚至更低」。",
    ),
    "Spring": (
        "12:16、14:59、15:18、32:00",
        "「跌破支撐……成交量放得極大但股價卻無法在低位停留……留下一根長長的下影線」；「通常會在一到三個交易日內迅速返回交易區間」。",
    ),
    "SpringPOC": (
        "32:20",
        "「如果有一天價格向下突破了這個籌碼峰，但成交量卻異常稀疏，並且在幾天內迅速拉回了籌碼峰的上方，這就說明下方的破位根本沒有得到市場籌碼的認可，這就是籌碼雷達為你定位出來的彈簧效應」（32:20–32:36，依影片自動字幕核對）。",
    ),
    "JAC": (
        "16:22、30:50",
        "「以一根或者連續幾根實體極長、成交量極度放大的標誌性陽線，直接暴力突破前期的阻力上限」；「真正的突破成交量要明顯高於過去二十個交易日的平均水平，比如達到一點五倍以上」；「價格在突破後兩到三個交易日內必須能夠持續維持在突破線之上」。",
    ),
    "BU": ("17:33", "「回踩阻力線的過程中……成交量出現了極度的萎縮，K 線實體變得越來越小」。"),
    "LockUp": ("18:47", "「股價每天都漲，但成交量卻表現得非常溫和甚至有些萎縮」。"),
    "PSY": ("21:10", "「上漲的速度明顯放緩，K 線上開始出現較長上影線，成交量顯著放大」。"),
    "BC": (
        "21:33",
        "「成交量會放出令人毛骨悚然的階段性巨量，K 線實體往往是一根極長但收盤價未能收在最高點的陽線」。",
    ),
    "AR_D": (
        "22:55",
        "「股價會出現一輪快速深幅的回落……這個自動反應的低點……標誌著派發區間的支撐下限」。",
    ),
    "ST_D": ("23:05 前後", "「價格漲勢虛弱，成交量嚴重萎縮」。"),
    "UTAD": (
        "23:25",
        "「暴力衝破了之前由買入高潮確立的阻力上限，創出了階段性新高……短短一兩天內……以一根巨大的斷頭大陰線重新跌回了震盪區間的內部」。",
    ),
    "SOW": ("25:32", "「伴隨著巨大的實體陰線毫無抵抗地直接擊穿了冰面……幾乎不帶任何下影線」。"),
    "LPSY": (
        "26:50",
        "「價格會出現一輪極其無力、成交量極度萎縮的微弱反彈，股價會緩緩回抽到剛剛被跌破的冰線支撐位附近」。",
    ),
}
