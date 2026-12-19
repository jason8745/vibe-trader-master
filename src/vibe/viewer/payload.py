"""Dashboard payloads (design C3). Every number and sentence is formatted here; the page only
filters by the replay position t and draws, so it never recomputes a judgement.

Replay rule (docs/spec.md section 11): at bar t the page shows bars up to t, events with
confirmed_i <= t, range edges from the bar their setting event was confirmed, invalidation from
its confirmation bar, and the volume profile of the range open at t (its first bar to t-1). `view_at` (tests/conftest.py) is that filter in Python, tested against labelling
data[:t+1].
"""

import json
import math

import numpy as np
import pandas as pd

from vibe import chips, data, describe, machine, market, phase, store
from vibe import factors as F
from vibe import repository as Repo
from vibe.backtest import ENGINE, OLD_ENGINE
from vibe.fmt import num, pct
from vibe.patterns.wyckoff import ACC, DIST, DOWN, QUOTES, UP, WYCKOFF

PHASE = {ACC: "acc", UP: "up", DIST: "dist", DOWN: "down", machine.UNDEFINED: "none"}
# The phase layer (vibe.phase) colours the band and writes the status sentence; 未判定 is no
# phase and stays uncoloured.
SD_HISTORY = 250  # bars of sd20 before its 95th percentile is drawn
PHASE_LAYER = {phase.UP: "up", phase.DOWN: "down", phase.NONE: "none"}
EVENT_PHASE = {"吸籌": "acc", "拉升": "up", "派發": "dist", "下跌": "down"}

# How each condition value reads. Names not listed are yes/no flags.
TIMES = {"vol_ratio20", "vol_vs_sc", "vol_vs_bc", "mean_vol_ratio20", "lvn"}
ATR = {
    "low_near_sc_atr",
    "high_near_bc_atr",
    "low_near_top_atr",
    "high_near_bottom_atr",
    "pullback_atr",
    "height_atr",
}
PCT = {"body", "klow", "kup", "close_pos", "drop_vs_prev5"}
DAYS = {"back_inside"}
BARS = {"bars_after", "up_closes"}
PRICE = {
    "low_below_bottom",
    "low_below_poc",
    "close_above_top",
    "close_vs_top",
    "close_below_bottom",
    "close_vs_bottom",
    "high_above_top",
}
# The plain sentence of an event card, by condition (structural flags are left out).
PHRASE = {
    "vol_ratio20": "成交量為前 20 日均量的 {}",
    "mean_vol_ratio20": "5 個交易日平均量比為 {}",
    "vol_max60": "成交量{}近 60 日最大",
    "vol_vs_sc": "成交量為拋售高潮當日的 {}",
    "vol_vs_bc": "成交量為買入高潮當日的 {}",
    "body": "實體占振幅 {}",
    "klow": "下影線占振幅 {}",
    "kup": "上影線占振幅 {}",
    "close_pos": "收盤位於當日振幅的 {}",
    "new_low60": "低點{}創 60 日新低",
    "new_high60": "高點{}創 60 日新高",
    "low_near_sc_atr": "低點與拋售高潮低點相距 {}",
    "high_near_bc_atr": "高點與買入高潮高點相距 {}",
    "low_near_top_atr": "低點與原區間上緣相距 {}",
    "high_near_bottom_atr": "高點與原區間下緣相距 {}",
    "pullback_atr": "其後回落（回升）{}",
    "height_atr": "區間高度為 {}",
    "bars_after": "距前序事件第 {}",
    "up_closes": "5 個交易日中收漲 {}",
    "low_below_bottom": "低點較區間下緣 {}",
    "low_below_poc": "低點較 POC {}",
    "close_above_top": "收盤較區間上緣 {}",
    "close_vs_top": "收盤較原區間上緣 {}",
    "close_below_bottom": "收盤較區間下緣 {}",
    "close_vs_bottom": "收盤較原區間下緣 {}",
    "high_above_top": "高點較區間上緣 {}",
    "lvn": "跌破價位所在價格格的成交量為各格平均的 {}",
    "drop_vs_prev5": "當日跌幅與前 5 日平均跌幅之差為 {}",
    "bearish": "{}為陰線",
    "bullish": "{}為陽線",
    "back_bar_bearish_body": "收回當日{}為實體飽滿的陰線",
}
FLAGS_SKIPPED = {"state", "after_ar", "after_st", "range_positive"}


def _nan(x) -> bool:
    return x is None or (isinstance(x, float) and math.isnan(x))


def value_text(name: str, v) -> str:
    if _nan(v):
        return "—"
    if name in TIMES:
        return f"{v:.2f} 倍"
    if name in ATR:
        return f"{v:.2f} 個 ATR"
    if name in PCT:
        return f"{v:.1%}"
    if name in DAYS:
        return f"{int(v)} 日"
    if name in BARS:
        return f"{int(v)} 根"
    if name in PRICE:
        return f"{v:+.2f}"
    return "是" if v else "否"


def threshold_text(name: str, op: str, th) -> str:
    if op == "between":
        return f"{th[0]}–{th[1]} 倍"
    if op == "==" and name not in BARS:
        return "是" if th else "否"
    sym = {">=": "≥", "<=": "≤", ">": ">", "<": "<", "==": "="}[op]
    return f"{sym} {value_text(name, th)}"


def say(e: machine.EventHit, name: str) -> str:
    parts = []
    for c in e.conditions:
        n, v = c["name"], c["value"]
        if n in FLAGS_SKIPPED or n not in PHRASE or _nan(v):
            continue
        if n in (
            "vol_max60",
            "new_low60",
            "new_high60",
            "bearish",
            "bullish",
            "back_bar_bearish_body",
        ):
            parts.append(PHRASE[n].format("" if v else "未"))
        elif n == "back_inside":
            continue
        else:
            parts.append(PHRASE[n].format(value_text(n, v)))
    k = next((c["value"] for c in e.conditions if c["name"] == "back_inside"), None)
    if k is not None and not _nan(k):
        where = {"UTAD": "跌回區間內", "SpringPOC": "回到 POC 之上"}.get(e.code, "回到區間內")
        parts.append(f"當日收盤即{where}" if k == 0 else f"第 {int(k)} 個交易日收盤{where}")
    return f"此交易日判定為{name}：" + "；".join(parts) + "。"


def _profile(bars, s, t):
    prof = F.profile_at(bars, s, t)
    if prof is None:
        return None
    edges, vol = prof
    k = int(np.argmax(vol))
    total = float(vol.sum())
    mean = float(vol.mean())
    return {
        "lo": float(edges[0]),
        "hi": float(edges[-1]),
        "rows": [round(float(x)) for x in vol],
        "poc": k,
        "thin": [bool(x < mean * 0.5) for x in vol],
        "caption": f"POC {(edges[k] + edges[k + 1]) / 2:.2f}，占區間成交量 {vol[k] / total:.1%}",
        "poc_price": float((edges[k] + edges[k + 1]) / 2),
    }


def stock_payload(
    ws, symbol: str, start: str, end: str, params: dict | None = None, phase_ref=None
) -> dict:
    symbol = symbol.strip().upper()
    bars = market.source.bars(symbol, start, end)
    lab = machine.run(bars, WYCKOFF, symbol, params)
    phases = phase_override(ws, {"phase": phase_ref, "symbol": symbol}, bars) or phase.run(
        bars, params
    )
    return _build(ws, symbol, bars, lab, phases) | {
        "params": params or {},
        "review": review_layer(ws, symbol, bars),
    }


def option_labels(params: dict | None) -> list[str]:
    """Read-only tags for the definitions in use, shown at the top of the page."""
    if not params:
        return ["預設定義"]
    names = {e.code: e.name for e in WYCKOFF.events}
    out = []
    for key, value in sorted(params.items()):
        if key == "BC.variant" and value == "bearish_low":
            out.append("BC 陰線低收變體：開啟")
        elif key == "premise.days":
            out.append(f"前提失效：{value} 日")
        elif key == "premise.atr":
            out.append(f"前提失效距均線：{value} 個 ATR")
        elif key == "phase.confirm":
            out.append(f"階段確認：連續 {value} 根")
        elif key == "phase.exit":
            out.append(f"階段結束：連續 {value} 根收在 20 日均線另一側")
        else:  # a threshold override: event.condition = value
            code, _, cond = key.partition(".")
            out.append(f"{names.get(code, code)} {cond}：{value}")
    return out


def review_layer(ws, symbol: str, bars) -> list[dict]:
    """The review layer next to the program's labels: each item shown from its review point on
    (what the reviewer said at that date); never merged into the program's events."""
    pos = {d.date().isoformat(): i for i, d in enumerate(bars.index)}
    out = []
    for it in store.list_review_items(ws, symbol):
        if it["asof"] not in pos or it["band_end"] not in pos:
            continue
        out.append(
            {
                "asof_i": pos[it["asof"]],
                "band": [pos.get(it["band_start"]), pos[it["band_end"]]],
                "anchor_i": pos.get(it["anchor"]) if it["anchor"] else None,
                "code": it["target"] or it["code"],
                "action": it["action"],
                "class": it["class"],
                "status": it["status"],
            }
        )
    return out


def _build(ws, symbol, bars, lab, phases=None) -> dict:
    dates = [d.date().isoformat() for d in bars.index]
    pos = {d: i for i, d in enumerate(dates)}
    n = len(bars)
    vol = bars.volume.to_numpy(float)
    vavg = bars.volume.shift(1).rolling(20).mean().to_numpy(float)
    sd_s = describe.sd20(bars)
    sd = sd_s.to_numpy(float)
    sd_p95 = sd_s.shift(1).expanding(min_periods=SD_HISTORY).quantile(0.95).to_numpy(float)
    name = data.stock_name(symbol)
    label = f"{name}（{symbol.split('.')[0]}）" if name else symbol
    defs = {e.code: e for e in WYCKOFF.events}

    states = [k.state for k in lab.known]  # Wyckoff: the event cards and the volume profile
    phases = phases or phase.run(bars)
    status, run = [], 0
    for t in range(n):
        run = run + 1 if t and phases[t] == phases[t - 1] else 1
        when = "目前" if t == n - 1 else f"於 {dates[t]} "
        status.append(
            f"{label}{when}未判定方向"
            if phases[t] == phase.NONE
            else f"{label}{when}位於{phases[t]}階段，第 {run} 個交易日"
        )

    # JAC and SOW end a range on their breakout bar but are confirmed hold bars later: until
    # then the range is still open as far as the replay knows.
    closers = {e.date: pos[e.confirmed_on] for e in lab.events if defs[e.code].to_state}
    ranges = []
    for r in lab.ranges:
        s = pos[r.start]
        e = pos[r.end] if r.end else None
        stop = e if e is not None else n - 1
        top_i = next((t for t in range(s, stop + 1) if lab.known[t].top is not None), None)
        bot_i = next((t for t in range(s, stop + 1) if lab.known[t].bottom is not None), None)
        ranges.append(
            {
                "kind": r.kind,
                "start_i": s,
                "end_i": e,
                "closed_i": None if e is None else max(e, closers.get(r.end, e)),
                "top": r.top,
                "top_i": top_i,
                "bottom": r.bottom,
                "bottom_i": bot_i,
                "invalid": r.invalid,
                "invalid_i": e if r.invalid else None,
            }
        )

    events = []
    for e in lab.events:
        ev = defs[e.code]
        i, ci = pos[e.date], pos[e.confirmed_on]
        rows = [
            {
                "label": c["factor"],
                "value": value_text(c["name"], c["value"]),
                "threshold": threshold_text(c["name"], c["op"], c["threshold"]),
                "ok": bool(c["passed"]),
                "required": c["required"],
            }
            for c in e.conditions
        ]
        at, quote = QUOTES[e.code]
        item = {
            "id": e.id,
            "code": e.code,
            "name": ev.name,
            "phase": EVENT_PHASE[ev.phase],
            "dir": ev.direction,  # 看漲／看跌, as experiments score it
            "phase_at": phases[ci],  # the phase layer on the confirmation bar
            "i": i,
            "ci": ci,
            "end_i": pos[e.end] if e.end else None,
            "date": e.date,
            "confirmed_on": e.confirmed_on,
            "confidence": f"{sum(r['ok'] for r in rows)}／{len(rows)} 項條件成立",
            "say": say(e, ev.name),
            "quote": quote,
            "at": at,
            "rows": rows,
            "profile": None,
        }
        if e.code == "SpringPOC":
            since = next(
                r["start_i"]
                for r in ranges
                if r["start_i"] <= i and (r["end_i"] is None or i <= r["end_i"])
            )
            item["profile"] = _profile(bars, since, i) | {
                "caption_head": f"區間 {dates[since]} 至 {dates[i - 1]}（籌碼峰彈簧前一日）"
            }
        events.append(item)

    profiles = []
    for t in range(n):
        r = next(
            (
                r
                for r in ranges
                if r["start_i"] < t
                and (r["closed_i"] is None or t <= r["closed_i"])
                and states[t] in (ACC, DIST)
            ),
            None,
        )
        p = _profile(bars, r["start_i"], t) if r else None
        if p:
            p["caption_head"] = f"區間 {dates[r['start_i']]} 至 {dates[t - 1]}，進行中"
        profiles.append(p)

    inst, inst_reason = None, None
    try:
        frame = market.source.institutional(symbol, dates[0], dates[-1])
        net = frame.reindex(bars.index)["total"]
        inst = [None if _nan(x) else round(float(x), 3) for x in net.cumsum().where(net.notna())]
    except chips.ChipsUnavailable as e:
        inst_reason = f"籌碼資料暫時無法取得（原因：{e}）"

    return {
        "symbol": symbol,
        "label": label,
        "dates": dates,
        "open": bars.open.round(4).tolist(),
        "high": bars.high.round(4).tolist(),
        "low": bars.low.round(4).tolist(),
        "close": bars.close.round(4).tolist(),
        "volume": vol.tolist(),
        "vol15": [None if _nan(x) else float(x) * 1.5 for x in vavg],
        "vol_ratio": [
            None if _nan(x) else round(x, 3) for x in F.vol_ratio20(bars).to_numpy(float)
        ],
        # sd20 in %, and its 95th percentile up to the bar before (causal at every bar)
        "sd20": [None if _nan(x) else round(x * 100, 3) for x in sd],
        "sd20_p95": [None if _nan(x) else round(x * 100, 3) for x in sd_p95],
        "states": [PHASE_LAYER[s] for s in phases],
        "status": status,
        "events": events,
        "ranges": ranges,
        "premise_exits": [
            {"i": dates.index(x["date"]), "reason": x["reason"], "to": PHASE[x["to"]]}
            for x in lab.premise_exits
        ],
        "profiles": profiles,
        "inst": inst,
        "inst_reason": inst_reason,
        "codes": [{"code": e.code, "name": e.name} for e in WYCKOFF.events],
    }


def marks_payload(ws, symbol: str, dates: list[str]) -> dict:
    pos = {d: i for i, d in enumerate(dates)}
    kind = {"is": "標記為事件", "is_not": "標記為誤判", "action": "標記交易意圖"}
    names = {e.code: e.name for e in WYCKOFF.events} | {"buy": "買進", "sell": "賣出"}
    out = []
    for m in store.list_marks(ws, symbol=symbol):
        if m["date"] not in pos:
            continue
        out.append(
            {
                "id": m["id"],
                "i": pos[m["date"]],
                "date": m["date"],
                "kind": m["kind"],
                "label": m["label"],
                "title": f"{kind[m['kind']]}：{names.get(m['label'], m['label'])}",
                "quote": m["quote"],
                "note": m.get("note"),  # 原為盲測: a blind mark kept from 0.2.x
                "pending": m["status"] == "pending",
                "outcome": m["outcome"],
            }
        )
    pending = sum(1 for m in store.list_marks(ws, status="pending"))
    return {"marks": out, "pending": pending}


# The strategy on the page (0.4.0, direction one) -----------------------------------------------
# Signals are drawn as points only. No leg of the answer key is ever sent; scores are totals;
# per-event in-sample hits come from their own endpoint (strategy_hits), out-of-sample ones never.

MARKER_COLORS = ("#7d8bb0", "#b39a6b", "#6f9e98", "#a98199", "#8c9a6a", "#9a8470")  # muted
SAY = (
    "可以對 Claude 說：「試這個＋策略連結」、用一句話描述你的想法，"
    "或說「用均線交叉」「用威科夫」（初始策略共 16 個，說「有哪些策略」即可列出）。"
)


def _score(ins: dict | None, out: dict | None, trials: int) -> dict:
    from vibe import strategies as S

    if ins is None:
        return {"cells": [], "badge": "尚未測試", "tone": "mute", "trials": f"已試 {trials} 次"}
    res = ins["result"]
    if "phase" in res:
        u, d = res["phase"]["up"], res["phase"]["down"]
        cells = [
            {"big": pct(u["precision"], 0), "label": "判為上漲時正確"},
            {"big": pct(d["precision"], 0), "label": "判為下跌時正確"},
            {"big": f"{u['reached']}/{u['legs']}", "label": "上漲段被標到"},
            {"big": f"{d['reached']}/{d['legs']}", "label": "下跌段被標到"},
        ]
        return {
            "cells": cells,
            "badge": "階段類（樣本內）",
            "tone": "mute",
            "trials": f"已試 {trials} 次",
        }
    a = S.aggregate(res["signals"])
    b = S.aggregate(out["result"]["signals"]) if out else None
    shown = b or a
    mark = S.badge(a, b, bool(out and out.get("viewed")))
    edge = shown["edge"]
    cells = [
        {"big": pct(shown["hit_rate"], 0), "label": "命中" + ("（樣本外）" if b else "")},
        {"big": pct(shown["base_rate"], 0), "label": "平常"},
        {"big": "—" if edge is None else f"{edge * 100:+.0f}", "label": "差距（百分點）"},
        {"big": str(shown["n"]), "label": "訊號次數"},
    ]
    tone = {"樣本內有優勢（未定稿）": "ok", "樣本外成立": "ok", "樣本內反向": "warn"}.get(
        mark, "mute"
    )
    luck = S.LUCK_TIP if trials > 1 and mark in ("樣本內有優勢（未定稿）", "樣本內反向") else ""
    return {
        "cells": cells,
        "badge": mark + (f"・{S.LUCK}" if luck else ""),
        "tone": tone,
        "trials": f"已試 {trials} 次",
        "luck": luck,
    }


def _markers(ws, slugs, bars, symbol) -> list[dict]:
    from vibe import strategies as S

    out, k = [], 0
    for slug in slugs:
        doc = Repo.load(ws, slug)
        nodes, b = S._nodes(doc), S.with_fund(bars, symbol, doc, offline=True)
        for r in doc["rules"]:
            st = S.marker_stats(nodes[r["name"]], b, r.get("style", "auto"))
            color = r.get("color", "")
            color = (
                color if S.COLOR.fullmatch(str(color)) else MARKER_COLORS[k % len(MARKER_COLORS)]
            )
            out.append({"name": r["name"], "color": color, "dir": r.get("direction")} | st)
            k += 1
    return out


def notes_payload(items: list[dict], dates: list[str]) -> list[dict]:
    """Numbered as the tool reply numbers them; a note outside the dates shown keeps its number
    and is listed without a place on the chart."""
    pos = {d: i for i, d in enumerate(dates)}
    return [
        {
            "n": n,
            "i": pos.get(x.get("date") or x["start"]),
            "j": pos.get(x["end"]) if "end" in x else None,
            "when": x.get("date") or f"{x['start']} 至 {x['end']}",
            "title": x["title"],
            "note": x.get("note", ""),
        }
        for n, x in enumerate(items, 1)
    ]


def _split_words(result: dict) -> str:
    name = result.get("split_name") or "均線階段"
    return "依均線階段分列" if name == "均線階段" else f"依「{name}」分列"


DIR_WORD = {"up": "看漲", "down": "看跌"}


def _pos_tag(x: dict) -> str:
    if x.get("reduce"):
        to = "出清" if x["weight"] == 0 else f"減碼至 {x['weight']:.0%}"
        return f"{to}（僅持有時，不加碼）・每筆交易限觸發一次"
    return f"權重 {x['weight']:.0%}・每筆交易限觸發一次"


def rule_rows(doc: dict) -> list[dict]:
    """The 策略 tab's readable rules (0.5.0): group, name, direction or weight, formula."""
    r = doc["rules"]
    if doc["kind"] == "phase":
        e = r["exit"]
        return [
            {"group": "進場", "name": "拉升", "tag": f"連續 {r['confirm']} 根", "formula": r["up"]},
            {
                "group": "進場",
                "name": "下跌",
                "tag": f"連續 {r['confirm']} 根",
                "formula": r["down"],
            },
            {
                "group": "出場",
                "name": "離開拉升",
                "tag": f"連續 {e['bars']} 根",
                "formula": e["up"],
            },
            {
                "group": "出場",
                "name": "離開下跌",
                "tag": f"連續 {e['bars']} 根",
                "formula": e["down"],
            },
        ]
    rows = []
    for x in r:
        w = x["when"]
        formula = (
            w
            if isinstance(w, str)
            else f"威科夫事件（參數：{json.dumps(w.get('params') or {}, ensure_ascii=False)}）"
        )
        tag = DIR_WORD.get(x.get("direction"), "依事件" if isinstance(w, dict) else "")
        rows.append(
            {
                "group": "進場" if doc["kind"] == "signal" else "標記",
                "name": x["name"],
                "tag": tag,
                "formula": formula,
            }
        )
    for x in doc.get("exit") or []:
        if "trail_pct" in x:
            rows.append(
                {
                    "group": "出場",
                    "name": "移動停利",
                    "tag": f"{x['trail_pct']:g}%",
                    "formula": "收盤自進場訊號日以來的最高收盤回落達此比例",
                }
            )
        elif "stop_pct" in x:
            rows.append(
                {
                    "group": "出場",
                    "name": "停損",
                    "tag": f"{x['stop_pct']:g}%",
                    "formula": "收盤低於平均成本的跌幅達此比例",
                }
            )
        else:
            rows.append({"group": "出場", "name": x["name"], "tag": "出場", "formula": x["when"]})
    for x in doc.get("position") or []:
        if "gain_pct" in x:
            rows.append(
                {
                    "group": "部位",
                    "name": x["name"],
                    "tag": _pos_tag(x),
                    "formula": f"收盤高於平均成本 {x['gain_pct']:g}% 以上（僅分批進出）",
                }
            )
            continue
        rows.append(
            {
                "group": "部位",
                "name": x["name"],
                "tag": _pos_tag(x),
                "formula": x["when"],
            }
        )
    return rows


def _fin(x):
    return None if x is None or math.isnan(x) else round(float(x), 2)


def fund_payload(symbol: str, dates: list[str]) -> dict | None:
    """The 營收 and 獲利率 panes and the 最新財報 strip (0.6.0), from cached pages only: per group
    (rev, q) each visible report at its visibility bar, and per bar the latest one visible then
    (the replay cuts by it). None when the stock has no fundamentals (an ETF, a financial
    company, none cached); a group without reports is None."""
    from vibe import fundamentals

    got = fundamentals.for_symbol(symbol, pd.DatetimeIndex(dates))
    if got is None:
        return None
    out = {}
    for key, keys, text in (
        ("rev", ("yoy", "mom"), fundamentals.report_text),
        ("q", ("gm", "opm"), fundamentals.qreport_text),
    ):
        if got[key] is None:
            out[key] = None
            continue
        items, at = got[key]
        out[key] = {
            "items": [
                {"i": x["i"], "text": text(x)} | {k: _fin(x[k]) for k in keys} for x in items
            ],
            "at": at,
        }
    return out


def strategy_payload(ws, view: dict, bars, label: str) -> dict:
    """What the page shows for the view's strategy, phase strategy and markers."""
    from vibe import strategies as S

    out = {
        "say": SAY,
        "markers": _markers(ws, view.get("markers") or [], bars, view["symbol"]),
        "band": None,  # an empty start: no phase band until a phase strategy is applied
    }
    if ph := view.get("phase"):
        out["band"] = f"{Repo.load(ws, ph['slug'], ph['version'])['name']} v{ph['version']}"
    ref = view.get("strategy")
    if not ref:
        return out | {"header": f"{label}・尚未套用策略", "kind": None}
    doc = Repo.load(ws, ref["slug"], ref["version"])
    symbol = view["symbol"]
    ins = Repo.latest(ws, ref["slug"], ref["version"], symbol, "in")
    oos = Repo.latest(ws, ref["slug"], ref["version"], symbol, "out")
    state = "已定稿" if oos else "測試完成" if ins else "尚未在這檔測試"
    out |= {
        "header": f"{label}・{doc['name']} v{ref['version']}・{state}",
        "kind": doc["kind"],
        "slug": ref["slug"],
        "version": ref["version"],
        "intent": doc.get("intent", ""),
        "rule_rows": rule_rows(doc),
        "rules": json.dumps(
            {k: doc[k] for k in ("rules", "exit", "position") if k in doc},
            ensure_ascii=False,
            indent=1,
        ),
        "versions": [
            {"v": v, "note": Repo.load(ws, ref["slug"], v).get("note", "")}
            for v in reversed(Repo.versions(ws, ref["slug"]))
        ][:8],
        "score": _score(ins, oos, Repo.trials(ws, ref["slug"])),
        # plain words on the page; the tool reply and the results file keep the parameters
        # from the result itself: the split it was scored with, not the band on screen now
        "split": _split_words(ins["result"]) if ins and "signals" in ins["result"] else None,
        "wyckoff": any(isinstance(r.get("when"), dict) for r in doc["rules"])
        if doc["kind"] == "signal"
        else False,
    }
    if doc["kind"] == "signal":
        pts, b = [], S.with_fund(bars, symbol, doc, offline=True)
        for name, direction, days in S._signals(doc, b, symbol):
            short = name.split("・")[-1]
            pts += [{"i": int(d), "dir": direction, "rule": short} for d in days]
        out["signals"] = sorted(pts, key=lambda x: x["i"])
    return out


def phase_override(ws, view: dict, bars):
    """The phase strategy that draws the band, when one is applied; None: the phase layer."""
    from vibe import strategies as S

    ref = view.get("phase")
    if not ref:
        return None
    doc = Repo.load(ws, ref["slug"], ref["version"])
    return S.phase_states(doc, S.with_fund(bars, view["symbol"], doc, offline=True))


def strategy_hits(ws, view: dict) -> dict:
    """The in-sample per-event hits of the view's signal strategy on its stock, for the collapsed
    list. Never the out-of-sample: those are only totals, and only after finalize."""
    from vibe import experiment as X
    from vibe import strategies as S

    ref = view.get("strategy")
    if not ref or not view.get("symbol"):
        return {"rows": []}
    doc = Repo.load(ws, ref["slug"], ref["version"])
    ins = Repo.latest(ws, ref["slug"], ref["version"], view["symbol"], "in")
    if doc["kind"] != "signal" or ins is None:
        return {"rows": []}
    bars = S._bars(view["symbol"], X.day_before(ins["oos_start"]), doc, offline=True)
    rows = S.in_sample_events(doc, bars, view["symbol"])
    return {
        "rows": [
            f"{bars.index[d].date().isoformat()}　{rule}　{'命中' if hit else '未命中'}"
            for d, rule, hit in rows
        ]
    }


# The 回測 tab (0.5.0): every string is made here; the page only places them.
def backtest_payload(row: dict | None, stored: bool = False) -> dict | None:
    """stored: a record found in the results (a compare row's), not one shown by a tool; the
    page says so and that nothing ran."""
    if not row:
        return None
    r, m, b, t = (
        row["result"],
        row["result"]["strategy"],
        row["result"]["bh"],
        row["result"]["trades"],
    )
    mode = {"full": "全進全出", "staged": "分批進出"}[r["mode"]]
    cells = [
        ("總報酬", pct(m["ret"]), pct(b["ret"])),
        ("年化報酬", pct(m["annualized"]), pct(b["annualized"])),
        ("最大回撤", pct(m["mdd"]), pct(b["mdd"])),
        ("年化波動", pct(m["volatility"]), pct(b["volatility"])),
        ("Sharpe", num(m["sharpe"]), num(b["sharpe"])),
        ("Calmar", num(m["calmar"]), num(b["calmar"])),
        ("交易筆數", f"{t['count']}" + (f"＋未平倉 {t['open']}" if t["open"] else ""), "1"),
        ("勝率", pct(t["win_rate"]), "—"),
        ("賺賠比", num(t["payoff"]), "—"),
        ("獲利因子", num(t["profit_factor"]), "—"),
        ("在場時間", pct(t["exposure"]), "100.00%"),
        ("MAE 中位數（相對首次進場）", pct(t["mae_median"]), "—"),
    ]
    c = r["concentration"]
    insight = None
    if c:
        share = (
            f"占全部交易淨損益的 {pct(c['share'])}"
            if c["share"] is not None
            else "全部交易淨損益不為正"
        )
        insight = (
            f"最大一筆（{c['largest_entry']} 進場）報酬 {pct(c['largest_ret'])}，{share}；"
            f"其餘 {c['others_n']} 筆複利 {pct(c['others'])}。"
        )
    trades = []
    for k, x in enumerate(r["trade_list"]):
        steps = []
        for s in x["steps"]:
            if s["kind"] == "defer":
                steps.append(
                    f"{s['date']} {s['text']}（{s['reason']}）：{s['days']} 日，{s['outcome']}"
                )
            else:
                side = "買進" if s["kind"] == "buy" else "賣出"
                tail = f"，順延 {s['deferred_days']} 日" if s.get("deferred_days") else ""
                steps.append(
                    f"{s['date']} {side} {s['shares']:,} 股 @ {s['price']:g}（目標 {s['target']:.0%}，{s['reason']}{tail}）"
                )
        trades.append(
            {
                "cells": [
                    x["entry"],
                    "未平倉" if x.get("open") else x["exit"],
                    pct(x["ret"]),
                    str(x["bars"]),
                    pct(x["mae"]),
                    pct(x["mfe"]),
                ],
                "up": x["ret"] > 0,
                "big": c is not None and k == c["largest"],
                "steps": steps,
            }
        )
    cv = row["curve"]
    return {
        "title": f"{row['name']} v{row['version']}・{mode}・{r['start']} 至 {r['end']}",
        "badges": ["樣本內" if row["period"] == "in" else "樣本外", r["dividends"]]
        + ([] if row.get("engine", 1) == ENGINE else [OLD_ENGINE])
        + ([f"取自已存的回測紀錄（{row['at'][:10]}），未重跑"] if stored else []),
        "warm": f"指標暖機：第一個可交易日 {row['first_tradable']}，比資料期間起日 {row['start']} 晚 {row['skipped']} 個交易日。"
        if row["skipped"]
        else None,
        "cells": [{"k": k, "s": s, "b": bb} for k, s, bb in cells],
        "insight": insight,
        "mae": f"MAE ≤ −15% 的交易占 {pct(t['mae_bad'])}；漲跌停順延 {t['deferrals']} 次。",
        "trades": trades,
        "regimes": [
            [
                g["name"],
                str(g["legs"]),
                str(g["bars"]),
                pct(g["exposure"]),
                pct(g["strategy_median"]),
                pct(g["bh_median"]),
            ]
            for g in r["regimes"]
        ],
        "full": f"全進全出對照：總報酬 {pct(r['full']['strategy']['ret'])}，最大回撤 {pct(r['full']['strategy']['mdd'])}，"
        f"交易 {r['full']['trades']['count']} 筆。"
        if r.get("full")
        else None,
        "dates": cv["dates"],
        "equity": [round(v) for v in cv["equity"]],
        "bh": [round(v) for v in cv["bh"]],
        "dd": [round(v * 100, 2) for v in cv["dd"]],
        "bh_dd": [round(v * 100, 2) for v in cv["bh_dd"]],
    }


def no_backtest(last: dict | None) -> dict:
    """The 回測 tab when the stock shown has none (0.7.0): say so, and name the latest one."""
    text = "此股票尚未回測。"
    if last:
        mode = {"full": "全進全出", "staged": "分批進出"}[last["result"]["mode"]]
        stock = data.stock_name(last["symbol"]) or last["symbol"]
        text += f"最近一次回測：{stock}（{last['symbol']}）・{last['name']} v{last['version']}・{mode}。"
    return {"none": text}


def _hit(r: dict) -> str:
    if not r["disclosed"]:
        return f"{r['n']} 次，未滿 10 次不揭露"
    edge = "—" if r["edge"] is None else f"{r['edge'] * 100:+.1f}"
    return f"{r['n']}／{pct(r['hit_rate'])}／{pct(r['base_rate'])}／{edge}"


def compare_payload(rec: dict | None) -> dict | None:
    """The 比較 tab (0.7.0): every string formatted here; the page only lays it out."""
    if not rec:
        return None
    mode = {"full": "全進全出", "staged": "分批進出"}
    screen = rec["kind"] == "screen"
    kind = "訊號命中" if screen else f"回測・{mode[rec['mode']]}"
    if screen:
        head = ["股票", *rec["rules"], "合計"]
        note = "每格為 次數／命中／平常／差距（個百分點）；未滿 10 次不揭露。"
    else:
        head = [
            "股票",
            "總報酬",
            "買進持有",
            "最大回撤",
            "買進持有",
            "Sharpe",
            "買進持有",
            "交易",
            "勝率",
        ]
        head += ["MAE 中位數", "MAE ≤ −15%", "最大一筆占比", "順延"]
        note = "費用、暖機與成交規則同單檔回測；不含股利；各股各自以 100 萬本金計，不是投資組合。"

    def rows(items):
        out = []
        for r in items:
            label = f"{r['name']}（{r['symbol'].split('.')[0]}）"
            if "refused" in r:
                out.append(
                    {
                        "symbol": r["symbol"],
                        "cells": [label, f"拒絕：{r['refused']}"],
                        "refused": True,
                    }
                )
                continue
            if screen:
                cells = [label, *(_hit(x) for x in r["rules"]), _hit(r["total"])]
            else:
                cells = [label, pct(r["ret"]), pct(r["bh_ret"]), pct(r["mdd"]), pct(r["bh_mdd"])]
                cells += [
                    num(r["sharpe"]),
                    num(r["bh_sharpe"]),
                    str(r["trades"]),
                    pct(r["win_rate"]),
                ]
                cells += [
                    pct(r["mae_median"]),
                    pct(r["mae_bad"]),
                    pct(r["largest_share"]),
                    str(r["deferrals"]),
                ]
            out.append({"symbol": r["symbol"], "cells": cells, "refused": False})
        return out

    trials = "；".join(f"〈{s}〉累計 {n} 次" for s, n in rec["trials"].items())
    return {
        "title": f"〈{rec['slug']}〉v{rec['version']}（{rec['name']}）・{kind}・{len(rec['rows'])} 檔・樣本內",
        "head": head,
        "rows": rows(rec["rows"]),
        "against": (
            {"title": f"對照 {rec['against']['label']}", "rows": rows(rec["against"]["rows"])}
            if rec["against"]
            else None
        ),
        "summary": rec["summary"],
        "trials": f"試驗次數：這次比較新增 {rec['trials_added']} 次；{trials}；研究資料夾累計 {rec['trials_total']} 次。",
        "note": note,
        "at": rec["at"],
    }
