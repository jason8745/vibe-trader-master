"""The review layer (0.2.0 PR B1): a reviewer agent looks at a chart cut at one date and judges the
structure; the program checks what it proposes. Kept apart from the program's labels and never
overwrites them.

The reviewer sees a PNG drawn from data truncated at asof (nothing later exists when it is drawn),
with no symbol, name, date or price numbers: the x axis counts bars back from asof as T-n.
"""

import hashlib
import io
import os
import re
from pathlib import Path

import numpy as np
import pandas as pd

from vibe import machine
from vibe.patterns import wyckoff as W

WINDOW = 160  # bars in one chart
MAX_BAND = 5  # bars a proposed event may span
PROMPT_VERSION = "3"  # agents/wyckoff-reviewer.md declares the same (a test checks)


def _agent() -> Path:
    """The reviewer agent file: in the plugin root the launcher passes on, else this checkout."""
    root = os.environ.get("VIBE_PLUGIN_ROOT") or Path(__file__).resolve().parents[2]
    return Path(root) / "agents" / "wyckoff-reviewer.md"


DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def reviewer_model() -> str | None:
    """The model fixed in the reviewer agent's frontmatter: what every review records (the main
    conversation cannot set it). None when the file or a fixed model is missing."""
    try:
        front = _agent().read_text(encoding="utf-8").split("---")[1]
    except (OSError, IndexError):
        return None
    m = re.search(r"^model:\s*(\S+)\s*$", front, re.M)
    return m.group(1) if m and m.group(1) != "inherit" else None


def to_reviewer(reason: str) -> str:
    """The one message the main conversation forwards after a refused answer. The reviewer must
    learn nothing it cannot see on its chart: no dates (bands are T-n), no symbol."""
    if DATE.search(reason):
        reason = "輸入不正確"
    return f"上一則被拒：{reason}，請重寫"


STATE_COLORS = {W.DOWN: "#2e7d32", W.ACC: "#1565c0", W.UP: "#c62828", W.DIST: "#f9a825"}
ACTIONS = ("否決", "改判", "補上")
AGREED, VERIFIED, UNVERIFIABLE = "一致", "已驗證（單根條件）", "無法驗證"
CONFLICT_VETO, CONFLICT_FAILED = "衝突：依結構否決條件成立的程式事件", "衝突：帶內條件不成立"
PENDING = (UNVERIFIABLE, CONFLICT_VETO, CONFLICT_FAILED)


class ReviewError(ValueError):
    pass


def window(bars: pd.DataFrame, asof: str) -> pd.DataFrame:
    """The bars a chart at asof may show: everything after asof is dropped first."""
    cut = bars.loc[:asof]
    if cut.empty or cut.index[-1].date().isoformat() != asof:
        raise ReviewError("審查時點不是交易日。")
    return cut


def render(bars: pd.DataFrame, asof: str, params: dict | None = None) -> bytes:
    """The review chart at asof as PNG bytes. Labels are recomputed on the truncated bars, so the
    picture cannot depend on anything after asof."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    cut = window(bars, asof)
    lab = machine.run(cut, W.WYCKOFF, "X", params)
    n = len(cut)
    s = max(0, n - WINDOW)
    t = cut.iloc[s:]
    m = len(t)
    x = np.arange(m)
    up = (t.close >= t.open).to_numpy()
    ma = cut.close.rolling(60).mean().iloc[s:].to_numpy()
    vavg = cut.volume.shift(1).rolling(20).mean().iloc[s:].to_numpy()

    fig, (a, v) = plt.subplots(
        2, 1, figsize=(12, 6.5), gridspec_kw={"height_ratios": [3, 1]}, sharex=True
    )
    for i, k in enumerate(lab.known[s:]):
        if k.state in STATE_COLORS:
            a.axvspan(i - 0.5, i + 0.5, color=STATE_COLORS[k.state], alpha=0.10, lw=0)
    color = np.where(up, "#c62828", "#2e7d32")
    a.vlines(x, t.low, t.high, color=color, lw=0.8)
    body = (t.close - t.open).abs().clip(lower=1e-9)
    a.bar(x, body, bottom=np.minimum(t.open, t.close), color=color, width=0.7)
    a.plot(x, ma, color="#555", lw=1)
    pos = {d.date().isoformat(): i - s for i, d in enumerate(cut.index)}
    for r in lab.ranges:
        x0 = pos[r.start]
        x1 = pos[r.end] if r.end else m - 1
        if x1 < 0:
            continue
        for level in (r.top, r.bottom):
            if level is not None:
                a.hlines(level, max(x0, 0), x1, color="#333", ls="--", lw=0.8)
    for e in lab.events:
        i = pos[e.date]
        if i >= 0:
            a.annotate(
                e.code,
                (i, t.high.iloc[i]),
                xytext=(0, 10),
                textcoords="offset points",
                ha="center",
                fontsize=8,
                arrowprops={"arrowstyle": "-", "lw": 0.5},
            )
    v.bar(x, t.volume, color=np.where(up, "#e57373", "#81c784"), width=0.7)
    v.plot(x, vavg, color="#333", lw=0.8)
    v.plot(x, 1.5 * vavg, color="#333", lw=0.6, ls=":")
    for ax in (a, v):
        ax.set_yticklabels([])
        ax.tick_params(axis="y", length=0)
    ticks = list(range(m - 1, -1, -20))
    v.set_xticks(ticks)
    v.set_xticklabels([f"T-{m - 1 - k}" for k in ticks])
    fig.tight_layout()
    buf = io.BytesIO()
    # No timestamp or software tag: the same bars give the same bytes (and hash).
    fig.savefig(buf, format="png", dpi=90, metadata={"Software": None})
    plt.close(fig)
    return buf.getvalue()


def image_hash(png: bytes) -> str:
    return hashlib.sha256(png).hexdigest()


def rules_text() -> str:
    """What the reviewer reads next to each chart: the legend, the events and the answer format."""
    out = [
        "## 圖例",
        "底色＝程式判定的階段：紅＝拉升中、黃＝派發區間、綠＝下跌中、藍＝吸籌區間、白＝未定。",
        "虛線＝程式判定的交易區間上下緣；灰線＝60 日均線；量柱的實線＝前 20 日均量，點線＝其 1.5 倍。",
        "K 線上方的英文代碼＝程式判定的事件。x 軸 T-0 為最後一根（之後的資料不存在），T-n 為往前第 n 根。",
        "價格與成交量不標數字。",
        "",
        "## 威科夫事件（docs/patterns/wyckoff.md）",
    ]
    for e in W.WYCKOFF.events:
        _, quote = W.QUOTES[e.code]
        req = "、".join(c.factor_expr for c in e.conditions if c.required)
        out.append(f"- {e.code} {e.name}（{e.phase}）：{quote} 必要條件：{req}。")
    out += [
        "",
        "## 回覆格式（不得寫任何數字，T-n 標記除外）",
        "階段：<下跌中／吸籌區間／拉升中／派發區間>；信心：<高／中／低>",
        "是否同意程式：<同意／不同意>",
        "每一項調整一行：T-a～T-b 事件代碼 否決／改判為 X／補上 ＋ 看圖的理由（帶寬最多 5 根）",
        "沒有調整時寫「無調整」。",
    ]
    return "\n".join(out)


# Bar-local required conditions: the ones a single bar (or a fixed window ending at it) decides,
# with no state, earlier event or range edge. Each returns (values, the bar it is known on).
def _local(code: str, x: machine.Ctx, d: int):
    f = x.f
    if code == "PS":
        return {"vol_ratio20": f["vol_ratio20"][d]}, d
    if code == "SC":
        return {"vol_max60": f["vol_max60"][d], "bearish": W._bear(x, d)}, d
    if code in ("JAC", "SOW"):  # known once the hold closes after the breakout exist
        e = d + int(x.th(code, "hold", W.HOLD))
        if e >= len(x.c):
            return None, e
        if code == "JAC":
            return {"vol_ratio20": f["vol_ratio20"][d]}, e
        return {"bearish": W._bear(x, d)}, e
    if code == "LockUp":  # dated on the first of 5 bars, known on the fifth
        e = d + 4
        if d < 1 or e >= len(x.c):
            return None, e
        ups = float((x.c[d : e + 1] > x.c[d - 1 : e]).sum())
        return {
            "up_closes": ups,
            "mean_vol_ratio20": float(np.mean(f["vol_ratio20"][d : e + 1])),
        }, e
    if code == "PSY":
        return {"kup": f["kup"][d], "vol_ratio20": f["vol_ratio20"][d]}, d
    if code == "BC":
        return {
            "vol_max60": f["vol_max60"][d],
            "bullish": W._bull(x, d),
            "close_pos": f["close_pos"][d],
            "bearish": W._bear(x, d),
            "close_pos_low": f["close_pos"][d],
            "vol_ratio20_low": f["vol_ratio20"][d],
        }, d
    return {}, d


LOCAL = {
    code: names
    for code, names in {
        "PS": ("vol_ratio20",),
        "SC": ("vol_max60", "bearish"),
        "JAC": ("vol_ratio20",),
        "LockUp": ("up_closes", "mean_vol_ratio20"),
        "PSY": ("kup", "vol_ratio20"),
        "BC": ("vol_max60", "bullish", "close_pos", "bearish", "close_pos_low", "vol_ratio20_low"),
        "SOW": ("bearish",),
    }.items()
}
EVENTS = {e.code: e for e in W.WYCKOFF.events}


def condition_table(x: machine.Ctx, code: str, d: int, asof_i: int):
    """The required conditions of `code` at bar d: bar-local ones evaluated, the others listed as
    需前序，未檢查. Returns (rows, all bar-local passed, confirmed index) or None when the bar-local
    values would need bars after asof."""
    ev = EVENTS[code]
    values, known = _local(code, x, d)
    if values is None or known > asof_i:
        return None
    rows = []
    for c in machine.active(ev.conditions, x.params):
        if not c.required:
            continue
        if c.name in values:
            th = x.th(code, c.name, c.threshold)
            rows.append(
                {
                    "name": c.name,
                    "factor": c.factor_expr,
                    "value": values[c.name],
                    "op": c.op,
                    "threshold": th,
                    "passed": bool(machine.passes(c.op, values[c.name], th)),
                    "required": True,
                    "alt": c.alt,
                }
            )
        else:
            rows.append(
                {
                    "name": c.name,
                    "factor": c.factor_expr,
                    "passed": None,
                    "note": "需前序，未檢查：依賴狀態、前序事件或區間，審查層不重放狀態機",
                }
            )
    ok, _ = machine.holds([r for r in rows if r["passed"] is not None])
    return rows, ok, known


def parse_band(band, n_window: int) -> tuple[int, int]:
    """[a, b] as T-a～T-b (a ≥ b ≥ 0): bars back from asof, at most MAX_BAND wide."""
    try:
        a, b = (int(v) for v in band)
    except (TypeError, ValueError):
        raise ReviewError("帶狀區間須為 [a, b]，代表 T-a～T-b。") from None
    if b < 0:
        raise ReviewError("帶的最後一根晚於 asof：T-n 的 n 不得小於 0。")
    if a < b:
        raise ReviewError("帶狀區間須為 T-a～T-b，且 a ≥ b。")
    if a - b + 1 > MAX_BAND:
        raise ReviewError(f"帶寬為 {a - b + 1} 根，超過上限 {MAX_BAND} 根。")
    if a >= n_window:
        raise ReviewError(f"T-{a} 超出圖中的範圍（T-0 至 T-{n_window - 1}）。")
    return a, b


def classify(bars: pd.DataFrame, asof: str, items: list[dict], params: dict | None = None):
    """Check each adjustment the reviewer proposed at asof and classify it. Dates come from the
    truncated bars only; nothing after asof is read."""
    cut = window(bars, asof)
    lab = machine.run(cut, W.WYCKOFF, "X", params)
    x = machine.Ctx(cut, machine.check_params(W.WYCKOFF, params))
    dates = [d.date().isoformat() for d in cut.index]
    last = len(cut) - 1
    n_window = min(WINDOW, len(cut))
    out = []
    for it in items:
        action, code = it.get("action"), it.get("code")
        if action not in ACTIONS:
            raise ReviewError(f"動作須為 {'／'.join(ACTIONS)}。")
        if code not in EVENTS:
            raise ReviewError(f"未知的事件代碼：{code}")
        a, b = parse_band(it.get("band"), n_window)
        lo, hi = last - a, last - b
        band = (dates[lo], dates[hi])
        row = {"action": action, "code": code, "band": list(band), "reason": it.get("reason", "")}
        hits = [
            e
            for e in lab.events
            if e.code == code and machine.overlaps(band, (e.date, e.confirmed_on))
        ]
        if action == "否決":
            if not hits:
                raise ReviewError(f"T-{a}～T-{b} 內沒有程式的 {code} 事件，無法否決。")
            row |= {"class": CONFLICT_VETO, "program": hits[0].date}
            out.append(row)
            continue
        target = it.get("to") if action == "改判" else code
        if target not in EVENTS:
            raise ReviewError(f"改判的事件代碼不正確：{target}")
        if action == "改判":
            if not hits:
                raise ReviewError(f"T-{a}～T-{b} 內沒有程式的 {code} 事件，無法改判。")
            row |= {"to": target, "program": hits[0].date}
        if not LOCAL.get(target):
            rows = condition_table(x, target, lo, last)
            row |= {"class": UNVERIFIABLE, "conditions": rows[0] if rows else []}
            out.append(row)
            continue
        anchor = None
        tried = []
        for d in range(lo, hi + 1):
            res = condition_table(x, target, d, last)
            if res is None:
                continue
            rows, ok, known = res
            tried.append({"date": dates[d], "conditions": rows})
            if ok:
                anchor = (d, known, rows)
                break
        if anchor is None:
            row |= {"class": CONFLICT_FAILED, "tried": tried}
        else:
            d, known, rows = anchor
            # Never let a later bar in the band confirm an earlier anchor before the band ends.
            row |= {
                "class": VERIFIED,
                "anchor": dates[d],
                "confirmed_on": dates[max(known, hi)],
                "conditions": rows,
            }
        out.append(row)
    return out


HISTORY_START = "2015-01-01"  # labels need the history before a review window
SPAN = 250  # bars reviewed by default, ending on the last bar
EVERY, NEAR = 20, 5  # a chart every 20 bars, skipped within 5 bars of another point
TOKENS_FIRST, TOKENS_EACH = (
    9000,
    4200,
)  # reviewer context on one stock, replies included: 16 charts ended near 73k


def review_points(bars: pd.DataFrame, start: str | None = None, params: dict | None = None):
    """The dates a reviewer is asked about, from start (default: the last SPAN bars) to the last
    bar: where the program changed state (by an event or a premise exit) and the last bar, plus
    one every EVERY bars from the start, skipped when within NEAR bars of one of those. A stuck
    state changes rarely, which is when a review matters most, hence the regular charts."""
    dates = [d.date().isoformat() for d in bars.index]
    s = max(0, len(dates) - SPAN) if start is None else int(np.searchsorted(dates, start))
    lab = machine.run(bars, W.WYCKOFF, "X", params)
    pos = {d: i for i, d in enumerate(dates)}
    key = {pos[x.start] for x in lab.spans[1:] if pos[x.start] >= s}
    key |= {pos[x["date"]] for x in lab.premise_exits if pos[x["date"]] >= s}
    key.add(len(dates) - 1)
    regular = {i for i in range(s, len(dates), EVERY) if all(abs(i - k) >= NEAR for k in key)}
    return [dates[i] for i in sorted(key | regular)]


def token_estimate(n: int) -> int:
    return 0 if n <= 0 else TOKENS_FIRST + TOKENS_EACH * (n - 1)


# The reviewer must not write numbers (the program computes them): Arabic digits outside T-n
# labels, and Chinese numerals right before a unit. 張 before 圖, and 上一張／下一張／這一張, name
# charts, not lots. 日 is not a unit, so indicator names such as 六十日均線 pass.
T_LABEL = re.compile(r"T-\d+")
CN_NUM = "一二三四五六七八九十百千萬半兩"
CN_UNIT = re.compile(f"[{CN_NUM}]+[倍成％%元股張根天週月年]")
MAX_REJECTS = 3  # the first answer and two rewrites


def number_violations(text: str) -> list[str]:
    t = T_LABEL.sub("", text)
    out = re.findall(r"\d+(?:\.\d+)?", t)
    for m in CN_UNIT.finditer(t):
        if m.group().endswith("張"):
            if t[m.end() : m.end() + 1] == "圖" or t[m.start() - 1 : m.end()] in (
                "上一張",
                "下一張",
                "這一張",
            ):
                continue
        out.append(m.group())
    return out


PATTERN_MIN = 5  # 暫定 (review.pattern_min): conflicts of one kind on one event before a hint


def rule_hints(items: list[dict], pattern_min: int = PATTERN_MIN) -> list[str]:
    """Conflicts of the same kind on the same event, piling up: a hint that the definition may
    be missing something, with an experiment to try. Never changes a rule by itself."""
    count: dict[tuple[str, str], int] = {}
    for it in items:
        if it["class"] in (CONFLICT_VETO, CONFLICT_FAILED):
            key = (it["target"] or it["code"], it["class"])
            count[key] = count.get(key, 0) + 1
    out = []
    for (code, cls), n in sorted(count.items()):
        if n < pattern_min:
            continue
        if cls == CONFLICT_VETO:
            exp = (
                f"把審查者據以否決的結構寫成 {code} 的條件（例如前一段的趨勢方向），"
                "以威科夫策略存成新版，比較加入前後的訊號數與命中"
            )
        else:
            exp = (
                f"列出審查者提議的 {code} 是哪一個單根條件不通過，以 params 調整該門檻，"
                "存成威科夫策略的新版做樣本內比較"
            )
        out.append(
            f"{code} 的「{cls}」已累積 {n} 筆（門檻 {pattern_min} 筆），可考慮寫成規則。"
            f"建議實驗：{exp}。未經使用者同意，不修改規則。"
        )
    return out
