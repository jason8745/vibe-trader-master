"""Local strategies (0.4.0, docs/spec.md section 16.3): versioned JSON files in the research
folder, tested against the answer key (vibe.answer).

<workspace>/strategies/<slug>/v<N>.json   one version, written once, never changed
<workspace>/strategies/<slug>/results.jsonl   append-only: one line per test or finalize
<workspace>/indicators/<name>/v<N>.json   a custom indicator version

A version pins every indicator it uses (name@vN) and keeps the expanded formula of each rule
(the snapshot); tests run the snapshot only. The rules hash is computed from the snapshot, so a
renamed indicator or rule is the same trial.

kind "signal": rules [{name, direction, when}] where when is a formula or
{"component": "wyckoff", "params": {...}} (its events carry their own direction; the signal day
is confirmed_on). kind "phase": rules {up, down, confirm, exit: {bars, up, down}}. kind
"marker": rules [{name, when, color?, style?}]; never scored, never a trial.
"""

import datetime as dt
import hashlib
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd

from vibe import answer, data, fundamentals, machine, phase
from vibe import experiment as X
from vibe import formula as Fm
from vibe.indicators import BUILTIN
from vibe.patterns.wyckoff import WYCKOFF
from vibe.starters import STARTERS
from vibe.workspace import state_dir

START = "2015-01-01"  # the strategy flow's fixed data start (reports say so)
KINDS = ("signal", "phase", "marker")
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,40}")
COLOR = re.compile(r"#[0-9a-fA-F]{6}")  # drawn into the page: nothing else gets through
PHASE_SPLIT = "均線階段（src/vibe/phase.py，confirm 3、exit 3）"


class StrategyError(ValueError):
    pass


# Indicators ------------------------------------------------------------------------------------


def _ind_dir(ws: Path) -> Path:
    return Path(ws) / "indicators"


def indicator_versions(ws: Path) -> dict[str, dict[int, dict]]:
    """name → version → {expr, source, note}; built-ins are v1."""
    out = {k: {1: {"expr": e, "source": s, "note": n}} for k, (e, s, n) in BUILTIN.items()}
    for f in sorted(_ind_dir(ws).glob("*/v*.json")):
        out.setdefault(f.parent.name, {})[int(f.stem[1:])] = json.loads(f.read_text("utf-8"))
    return out


def add_indicator(
    ws: Path, name: str, expr: str, source: str = "", note: str = ""
) -> tuple[str, bool]:
    """A new version of a custom indicator: (name@vN, True). The same formula as the latest
    version adds nothing: (that name@vN, False). Checked by parsing with every other indicator in
    scope (whitelist, names, cycles); the comparison is on the parsed formula, so spacing does
    not matter."""
    vers = indicator_versions(ws)
    if name in vers:
        last = max(vers[name])
        nodes = Fm.resolve(_defs(vers) | {"__new__": expr})
        if nodes["__new__"].text() == nodes[f"{name}@v{last}"].text():
            return f"{name}@v{last}", False
    n = max(vers.get(name, {0: None})) + 1
    defs = _defs(vers) | {f"{name}@v{n}": expr, name: expr}
    Fm.resolve(defs)
    d = _ind_dir(ws) / name
    d.mkdir(parents=True, exist_ok=True)
    _write_once(d / f"v{n}.json", {"name": name, "expr": expr, "source": source, "note": note})
    return f"{name}@v{n}", True


def _defs(vers) -> dict[str, str]:
    """Every pinned name (name@vN) and every bare name (its latest version)."""
    out = {}
    for name, by in vers.items():
        for v, d in by.items():
            out[f"{name}@v{v}"] = d["expr"]
        out[name] = by[max(by)]["expr"]
    return out


# Starter strategies ----------------------------------------------------------------------------


for _f, _src in (
    ("ROC20", "動能 ROC20"),
    ("RSV20", "RSV20"),
    ("CORD20", "CORD20"),
    ("VSUMD20", "VSUMD20"),
    ("STD20", "STD20"),
):
    STARTERS[f"alpha-{_f.lower()}"] = {
        "name": f"Alpha158 {_src}",
        "kind": "signal",
        "source": f"Microsoft qlib Alpha158 因子 {_f}；{BUILTIN[_f][1]}",
        "intent": f"{_f} 在自身過去 250 日的百分位前 10% 看漲、後 10% 看跌。方向與門檻皆為暫定。",
        "rules": [
            {"name": f"{_f} 前 10%", "direction": "up", "when": f"TsRank({_f}, 250) >= 0.9"},
            {"name": f"{_f} 後 10%", "direction": "down", "when": f"TsRank({_f}, 250) <= 0.1"},
        ],
    }


def starters() -> list[dict]:
    return [{"key": k, "name": s["name"], "kind": s["kind"]} for k, s in STARTERS.items()]


# Storage ---------------------------------------------------------------------------------------


def _dir(ws: Path, slug: str) -> Path:
    if not SLUG.fullmatch(slug or ""):
        raise StrategyError(f"策略代號只能用小寫英數與連字號：{slug!r}")
    return Path(ws) / "strategies" / slug


def _write_once(path: Path, obj) -> None:
    with path.open("x", encoding="utf-8") as f:  # only ever added, never changed
        json.dump(obj, f, ensure_ascii=False, indent=2)


def versions(ws: Path, slug: str) -> list[int]:
    return sorted(int(f.stem[1:]) for f in _dir(ws, slug).glob("v*.json"))


def load(ws: Path, slug: str, version: int | None = None) -> dict:
    vs = versions(ws, slug)
    if not vs:
        raise StrategyError(f"查無策略 {slug}。")
    v = version or vs[-1]
    if v not in vs:
        raise StrategyError(f"策略 {slug} 沒有 v{v}；現有 {'、'.join(f'v{x}' for x in vs)}。")
    return json.loads((_dir(ws, slug) / f"v{v}.json").read_text("utf-8")) | {"version": v}


def list_strategies(ws: Path) -> list[dict]:
    root = Path(ws) / "strategies"
    out = []
    for d in sorted(p for p in root.glob("*") if p.is_dir()):
        vs = versions(ws, d.name)
        if vs:
            s = load(ws, d.name)
            out.append({"slug": d.name, "name": s["name"], "kind": s["kind"], "versions": vs})
    return out


def results(ws: Path, slug: str) -> list[dict]:
    f = _dir(ws, slug) / "results.jsonl"
    if not f.exists():
        return []
    return [json.loads(x) for x in f.read_text("utf-8").splitlines() if x.strip()]


def _append(ws: Path, slug: str, row: dict) -> None:
    with (_dir(ws, slug) / "results.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


MAX_POSITION = 4


def _formulas(kind: str, rules, exits=(), position=()) -> dict[str, str]:
    """rule key → formula text, for every formula in the rules; a signal's exit and position
    rules (0.5.0) under exit: and position: keys."""
    if kind == "phase":
        e = rules["exit"]
        return {
            "up": rules["up"],
            "down": rules["down"],
            "exit.up": e["up"],
            "exit.down": e["down"],
        }
    out = {r["name"]: r["when"] for r in rules if isinstance(r["when"], str)}
    out |= {f"exit:{x['name']}": x["when"] for x in exits or () if "when" in x}
    return out | {f"position:{x['name']}": x["when"] for x in position or () if "when" in x}


def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _validate_trading(spec: dict) -> None:
    """exit: [{name, when} | {stop_pct} | {trail_pct}]; position: up to MAX_POSITION
    {name, when | gain_pct, weight, reduce?}. Percentages are positive: 8 means 8%. A reduce
    rule (0.6.0) has weight in [0, 1)."""
    exits, pos = spec.get("exit"), spec.get("position")
    if spec["kind"] != "signal":
        if exits is not None or pos is not None:
            raise StrategyError("exit 與 position 只能用於 signal 類策略。")
        return
    if exits is not None:
        if not isinstance(exits, list) or not exits:
            raise StrategyError("exit 須為非空的清單。")
        for x in exits:
            pct = [k for k in ("stop_pct", "trail_pct") if isinstance(x, dict) and k in x]
            if pct:
                v = x[pct[0]]
                if len(pct) > 1 or not _num(v) or not 0 < v < 100:
                    raise StrategyError(
                        f"{pct[0]} 須為大於 0、小於 100 的百分比（8 代表 8%），每項只寫一種。"
                    )
            elif not (isinstance(x, dict) and x.get("name") and isinstance(x.get("when"), str)):
                raise StrategyError("exit 的每一項須為 {name, when}、{stop_pct} 或 {trail_pct}。")
        for k in ("stop_pct", "trail_pct"):
            if sum(k in x for x in exits) > 1:
                raise StrategyError(f"{k} 最多一項。")
    if pos is not None:
        if not isinstance(pos, list) or not 0 < len(pos) <= MAX_POSITION:
            raise StrategyError(f"position 須為 1 至 {MAX_POSITION} 條規則的清單。")
        for x in pos:
            if not (isinstance(x, dict) and x.get("name")):
                raise StrategyError("position 的每一條須有 name。")
            if "gain_pct" in x:
                if "when" in x or not _num(x["gain_pct"]) or not 0 < x["gain_pct"] < 100:
                    raise StrategyError(
                        f"position「{x['name']}」的 gain_pct 須為大於 0、小於 100 的百分比，"
                        "且不與 when 並用。"
                    )
            elif not isinstance(x.get("when"), str):
                raise StrategyError(f"position「{x['name']}」須有 when 或 gain_pct。")
            if not _num(x.get("weight")) or not 0 <= x["weight"] <= 1:
                raise StrategyError(f"position「{x['name']}」的 weight 須在 0 到 1 之間。")
            if "reduce" in x and not isinstance(x["reduce"], bool):
                raise StrategyError(f"position「{x['name']}」的 reduce 須為 true 或 false。")
            if not x.get("reduce") and x["weight"] == 0:
                raise StrategyError(
                    f"position「{x['name']}」的 weight 為 0：出清請寫成減碼規則"
                    '（"reduce": true, "weight": 0）；一般規則只會提高部位。'
                )
            if x.get("reduce") and not x["weight"] < 1:
                raise StrategyError(
                    f"position「{x['name']}」是減碼規則（reduce），weight 須在 0（出清）到 1 之間"
                    "（不含 1）。"
                )
    names = [x["name"] for x in (exits or []) + (pos or []) if "name" in x]
    if len(set(names)) != len(names):
        raise StrategyError("exit 與 position 的 name 不得重複。")


def _validate(spec: dict) -> None:
    need = {
        "name": "策略名稱（name）",
        "kind": "類別（kind：signal、phase 或 marker）",
        "source": "出處（source：連結，或寫「口述」）",
        "rules": "規則（rules）",
    }
    if spec.get("kind") != "marker":  # a marker only draws: its intent is optional
        need["intent"] = (
            "意圖（intent：概念原句 → 量化條件 → 命中，附出處；原文沒給的門檻標「暫定」）"
        )
    for k, what in need.items():
        if not spec.get(k):
            raise StrategyError(f"缺少{what}。")
    kind, rules = spec["kind"], spec["rules"]
    if kind not in KINDS:
        raise StrategyError(f"kind 只能是 {'、'.join(KINDS)}。")
    _validate_trading(spec)
    if kind == "phase":
        e = rules.get("exit") or {}
        for v in (rules.get("confirm"), e.get("bars")):
            if type(v) is not int or v < 1:
                raise StrategyError("phase 的 confirm 與 exit.bars 須為正整數。")
        if not all(
            isinstance(x, str)
            for x in (rules.get("up"), rules.get("down"), e.get("up"), e.get("down"))
        ):
            raise StrategyError("phase 需要 up、down 與 exit 的 up、down 公式。")
        return
    if not isinstance(rules, list) or not rules:
        raise StrategyError("rules 須為非空的清單。")
    names = [r.get("name") for r in rules]
    if len(set(names)) != len(names) or not all(names):
        raise StrategyError("每條規則都要有不重複的 name。")
    for r in rules:
        w = r.get("when")
        if isinstance(w, dict):
            if kind != "signal" or w.get("component") != "wyckoff":
                raise StrategyError("內建元件目前只有 wyckoff，且只能用於 signal。")
            machine.check_params(WYCKOFF, w.get("params"))
        elif not isinstance(w, str):
            raise StrategyError(f"規則「{r.get('name')}」缺少 when。")
        elif kind == "signal" and r.get("direction") not in ("up", "down"):
            raise StrategyError(f"規則「{r['name']}」的 direction 須為 up 或 down。")
        if kind == "marker" and r.get("direction") not in (None, "up", "down"):
            raise StrategyError(f"標記「{r['name']}」的 direction 只能是 up、down 或不寫。")
        if kind == "marker" and r.get("style", "auto") not in ("point", "band", "auto"):
            raise StrategyError("標記的 style 只能是 point、band 或 auto。")
        if "color" in r and not COLOR.fullmatch(str(r["color"])):
            raise StrategyError("標記的 color 只能是 #RRGGBB 形式的色碼。")


def _snapshot(ws: Path, spec: dict) -> tuple[dict[str, str], dict[str, str]]:
    """(rule key → expanded formula, indicator pins). Names resolve to their latest version now
    unless written name@vN; later runs use the snapshot, never the names."""
    vers = indicator_versions(ws)
    nodes = Fm.resolve(_defs(vers))
    pins, expanded = {}, {}
    for key, src in _formulas(
        spec["kind"], spec["rules"], spec.get("exit"), spec.get("position")
    ).items():
        for kind, tok in Fm._tokens(src):
            if kind == "name" and tok in nodes:
                base, _, v = tok.partition("@v")
                pins[tok] = f"{base}@v{v or max(vers[base])}"
        expanded[key] = Fm.parse(src, nodes).text()
    return expanded, pins


def rules_hash(kind: str, rules, expanded: dict[str, str], exits=None, position=None) -> str:
    """From the snapshot, without rule names: a renamed rule or indicator is the same trial. A
    signal's exit and position rules count too (0.5.0); without them the hash is as before."""
    if kind == "phase":
        body = [expanded[k] for k in ("up", "down", "exit.up", "exit.down")]
        body += [rules["confirm"], rules["exit"]["bars"]]
    else:
        body = sorted(
            json.dumps(
                [r.get("direction"), expanded.get(r["name"]) or r["when"]],
                ensure_ascii=False,
                sort_keys=True,
            )
            for r in rules
        )
    trade = []
    if exits:
        trade.append(
            sorted(
                json.dumps(
                    {k: x[k] for k in ("stop_pct", "trail_pct") if k in x}
                    or expanded[f"exit:{x['name']}"]
                )
                for x in exits
            )
        )
    if position:
        trade.append(
            sorted(
                json.dumps(
                    [
                        {"gain_pct": x["gain_pct"]}
                        if "gain_pct" in x
                        else expanded[f"position:{x['name']}"],
                        x["weight"],
                    ]
                    + (["reduce"] if x.get("reduce") else [])  # absent: the 0.5.0 hash
                )
                for x in position
            )
        )
    blob = json.dumps(
        [kind, body, *trade] if trade else [kind, body], ensure_ascii=False, sort_keys=True
    )
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def save(ws: Path, slug: str, spec: dict, note: str) -> dict:
    """A new version of slug (v1 if new). The rules are parsed and pinned now; nothing is run."""
    if not (note or "").strip():
        raise StrategyError("請寫明這一版改了什麼（note）。")
    _validate(spec)
    expanded, pins = _snapshot(ws, spec)
    d = _dir(ws, slug)
    d.mkdir(parents=True, exist_ok=True)
    v = (versions(ws, slug) or [0])[-1] + 1
    doc = {k: spec.get(k, "") for k in ("name", "kind", "source", "intent", "rules")}
    doc |= {k: spec[k] for k in ("exit", "position") if spec.get(k) is not None}
    doc |= {"note": note.strip(), "indicators": pins, "snapshot": expanded}
    doc["rules_hash"] = rules_hash(
        spec["kind"], spec["rules"], expanded, spec.get("exit"), spec.get("position")
    )
    _write_once(d / f"v{v}.json", doc)
    return doc | {"version": v}


def apply_starter(ws: Path, key: str, slug: str | None = None) -> dict:
    """A copy of a starter as the research folder's own v1."""
    if key not in STARTERS:
        raise StrategyError(f"查無初始策略 {key}；可用：{'、'.join(STARTERS)}。")
    slug = slug or key
    if versions(ws, slug):
        raise StrategyError(f"策略 {slug} 已存在；請改用它的版本，或另取代號。")
    return save(ws, slug, STARTERS[key], "由初始策略套用。")


# Running ---------------------------------------------------------------------------------------


def _nodes(doc: dict) -> dict[str, Fm.Node]:
    return {k: Fm.parse(src) for k, src in doc["snapshot"].items()}


def _wyckoff_check(bars, symbol, params, start: int) -> None:
    full = machine.run(bars, WYCKOFF, symbol, params).events
    last = len(bars) - 1
    for t in np.linspace(start, last - 1, Fm.CHECK_POINTS).astype(int):
        day = bars.index[t].date().isoformat()
        part = machine.run(bars.iloc[: t + 1], WYCKOFF, symbol, params).events
        a = sorted((e.code, e.date, e.confirmed_on) for e in part)
        b = sorted((e.code, e.date, e.confirmed_on) for e in full if e.confirmed_on <= day)
        if a != b:
            raise Fm.FormulaError(
                f"截斷檢查失敗：威科夫元件在資料截在 {day} 時的事件不同；拒絕執行。"
            )


def signal_days(series: pd.Series) -> np.ndarray:
    """The first day of each run of 1 whose day before is 0 (False → True). A day after NaN
    never counts: the end of the warm-up, or a recovery after a NaN, is no crossing."""
    x = series.to_numpy(float)
    prev = np.concatenate([[np.nan], x[:-1]])
    return np.flatnonzero((x == 1) & (prev == 0))


def _signals(doc: dict, bars, symbol) -> list[tuple[str, str, np.ndarray]]:
    """(rule label, direction, signal bars) per rule; a Wyckoff component gives one per event
    code with a direction, its days being confirmed_on."""
    nodes, pos, out = _nodes(doc), {d.date().isoformat(): i for i, d in enumerate(bars.index)}, []
    for r in doc["rules"]:
        w = r["when"]
        if isinstance(w, dict):
            lab = machine.run(bars, WYCKOFF, symbol, w.get("params"))
            for ev in WYCKOFF.events:
                if ev.direction:
                    days = sorted(pos[e.confirmed_on] for e in lab.events if e.code == ev.code)
                    out.append((f"{r['name']}・{ev.code}", ev.direction, np.array(days, int)))
        else:
            out.append(
                (r["name"], r["direction"], signal_days(Fm.evaluate(nodes[r["name"]], bars)))
            )
    return out


def phase_states(doc: dict, bars) -> list[str]:
    """As vibe.phase.run, with the strategy's formulas: up (down) holds `confirm` bars in a row →
    拉升 (下跌); in 拉升, exit.up holds exit.bars in a row → 未判定 (下跌 mirrors it)."""
    nodes, rules = _nodes(doc), doc["rules"]
    memo: dict = {}
    up, down, xu, xd = (
        Fm.evaluate(nodes[k], bars, memo).to_numpy(float) == 1
        for k in ("up", "down", "exit.up", "exit.down")
    )
    confirm, bars_out = rules["confirm"], rules["exit"]["bars"]
    out, s, nu, nd, nxu, nxd = [], phase.NONE, 0, 0, 0, 0
    for t in range(len(bars)):
        nu, nd = (nu + 1 if up[t] else 0), (nd + 1 if down[t] else 0)
        nxu, nxd = (nxu + 1 if xu[t] else 0), (nxd + 1 if xd[t] else 0)
        if nu >= confirm and s != phase.UP:
            s = phase.UP
        elif nd >= confirm and s != phase.DOWN:
            s = phase.DOWN
        elif (s == phase.UP and nxu >= bars_out) or (s == phase.DOWN and nxd >= bars_out):
            s = phase.NONE
        out.append(s)
    return out


def _counted(direction, leg, days, lo: int):
    """(bar, outcome) for each signal from lo on: "repeat" within WINDOW bars of the last counted
    one, "excluded" when its window is short or unconfirmed, else True / False (hit or not)."""
    last = None
    for d in days:
        if d < lo:
            continue
        if last is not None and d - last <= answer.WINDOW:
            yield d, "repeat"
            continue
        ok = answer.signal_hit(direction, leg, d)
        if ok is None:
            yield d, "excluded"
            continue
        last = d
        yield d, ok


def _score_signals(sigs, leg, ph, lo: int) -> list[dict]:
    base = {d: answer.base_rate(d, leg, lo) for d in ("up", "down")}
    rows = []
    for label, direction, days in sigs:
        n = hits = excluded = repeated = 0
        split = {k: {"n": 0, "hits": 0} for k in X.PHASES}
        for d, ok in _counted(direction, leg, days, lo):
            if ok == "repeat":
                repeated += 1
                continue
            if ok == "excluded":
                excluded += 1
                continue
            n, hits = n + 1, hits + ok
            split[ph[d]]["n"] += 1
            split[ph[d]]["hits"] += ok
        br = base[direction]
        rate = hits / n if n >= X.MIN_EVENTS else None
        rows.append(
            {
                "rule": label,
                "direction": direction,
                "n": n,
                "hits": hits,
                "excluded": excluded,
                "repeated": repeated,
                "hit_rate": rate,
                "base_rate": br,
                "edge": rate - br if rate is not None and br is not None else None,
                "p_value": X.binom_sf(hits, n, br) if rate is not None and br is not None else None,
                "by_phase": split,
            }
        )
    return rows


def _bars(symbol: str, end: str, doc: dict | None = None, offline: bool = False):
    """Daily bars from START; with the fundamental columns when doc's formulas use any
    (bars.attrs["fund_missing"]: periods without a report). offline: cached pages only."""
    return with_fund(data.load_bars(symbol, START, end), symbol, doc, offline)


def with_fund(bars, symbol: str, doc: dict | None, offline: bool = False):
    """bars with the fundamental groups doc's formulas use; bars.attrs["fund_missing"]:
    {"rev": months, "q": quarters} without a report."""
    fields = Fm.fund_fields(_nodes(doc).values()) if doc and doc.get("snapshot") else set()
    if not fields:
        return bars
    bars, info = fundamentals.attach(bars, symbol, offline, fields)
    bars.attrs["fund_missing"] = info["missing"]
    return bars


def _split(ws: Path, split: tuple[str, int] | None):
    """The phase strategy that splits signal results: a version of the research folder's phase
    strategy, or the phase layer by default. Returns (label, states(bars), formulas to check,
    plain name for the page)."""
    if split is None:
        return PHASE_SPLIT, phase.run, {}, "均線階段"
    doc = load(ws, *split)
    if doc["kind"] != "phase":
        raise StrategyError(f"分列只能用階段類策略；〈{split[0]}〉是 {doc['kind']}。")
    label = f"〈{split[0]}〉v{doc['version']}（{doc['name']}）"
    return label, lambda b: phase_states(doc, b), _nodes(doc), f"{doc['name']} v{doc['version']}"


def _check_causal(doc: dict, bars, symbol: str) -> None:
    """The truncation check of every formula (and Wyckoff component) the strategy uses: a run is
    refused on a mismatch."""
    warm = min(len(bars) - 1, 60)
    Fm.check(_nodes(doc), bars, start=warm)
    if doc["kind"] == "signal":
        for r in doc["rules"]:
            if isinstance(r["when"], dict):
                _wyckoff_check(bars, symbol, r["when"].get("params"), warm)


def _run(
    doc: dict, bars, symbol: str, lo: int, split=(PHASE_SPLIT, phase.run, {}, "均線階段")
) -> dict:
    """Checks the snapshot, and the splitting phase strategy's, by truncation (refused on a
    mismatch): the split may only use what was known on the signal day. Then scores from lo."""
    nodes = _nodes(doc)
    _check_causal(doc, bars, symbol)
    if split[2]:
        Fm.check(split[2], bars, start=min(len(bars) - 1, 60))
    if doc["kind"] == "marker":
        return {
            "markers": [
                {"rule": r["name"]} | marker_stats(nodes[r["name"]], bars, r.get("style", "auto"))
                for r in doc["rules"]
            ]
        }
    leg = answer.legs(bars.close.to_numpy(float))
    if doc["kind"] == "phase":
        mask = np.zeros(len(bars), bool)
        mask[lo:] = True
        return {"phase": answer.phase_score(phase_states(doc, bars), leg, mask)}
    label, states, _, plain = split
    sigs = _score_signals(_signals(doc, bars, symbol), leg, states(bars), lo)
    return {"signals": sigs, "split": label, "split_name": plain}


def trials(ws: Path, slug: str | None = None) -> int:
    """Distinct (rules hash, stock, kind, mode, period) looked at (0.7.0): an in-sample test is a
    one-stock screen, a backtest a one-stock backtest, and compare adds one per stock, so the
    same look counts once wherever it was run. One strategy's, or the whole research folder's.
    Derived from the records at read time; the files are never rewritten."""
    root = Path(ws) / "strategies"
    slugs = [slug] if slug else [p.name for p in root.glob("*") if p.is_dir()]
    return len({k for s in slugs for r in results(ws, s) if (k := trial_key(r))})


def trial_key(r: dict) -> tuple | None:
    """A record's trial: (rules hash, stock, kind, mode, period), or None for one that is not a
    trial (a marker). A finalize is one too (1.0.0): tweak, new version, finalize again is a
    new look, never free."""
    if r["sample"] == "in":
        return (r["rules_hash"], r["symbol"], "screen", None, "in")
    if r["sample"] == "out":
        return (r["rules_hash"], r["symbol"], "finalize", None, "out")
    if r["sample"] == "backtest":
        return (r["rules_hash"], r["symbol"], "backtest", r["mode"], r["period"])
    return None


def backtest(ws: Path, slug: str, version: int, symbol: str, end: str, mode: str, period: str):
    """Simulated trading (0.5.0). period "in": the in-sample, nothing after its last day loaded.
    "out": only a finalized version, once per version and stock, from the out-of-sample start
    with the earlier history as warm-up. Trading starts at the first bar where every formula is
    non-NaN. Appends a results line (the curve goes to the dashboard file, not the log) and
    returns (row, curve). For "out" the window is the finalize record's (its oos_start and end);
    the end passed now is ignored, so the one look is always the window that was finalized."""
    from vibe import backtest as B

    doc = load(ws, slug, version)
    B.check(doc, mode)
    if period not in ("in", "out"):
        raise B.BacktestError("period 須為 in（樣本內）或 out（樣本外）。")
    oos = X.oos_start(end)
    rows = results(ws, slug)
    mine = [r for r in rows if r["version"] == doc["version"] and r["symbol"] == symbol]
    notes, seen = [], []
    if period == "out":
        fin = [r for r in mine if r["sample"] == "out"]
        if not fin:
            raise B.BacktestError(
                f"{slug} v{doc['version']} 尚未在 {symbol} 上定稿：樣本外回測只用於定稿的版本"
                "（先以 finalize_strategy 定稿）。"
            )
        if any(r["sample"] == "backtest" and r["period"] == "out" for r in mine):
            raise B.BacktestError(
                f"{slug} v{doc['version']} 已在 {symbol} 上做過樣本外回測；樣本外只能看一次。"
            )
        oos, end = fin[-1]["oos_start"], fin[-1]["end"]  # the finalized window, not this end
        bars = _bars(symbol, end, doc)
        lo = int(bars.index.searchsorted(pd.Timestamp(oos)))
        seen = viewed_in(ws, symbol, oos, end)
        notes = [f"樣本外中 {a} 至 {b} 曾在調整時檢視過" for a, b in seen]
    else:
        bars = _bars(symbol, X.day_before(oos), doc)
        lo = 0
    if len(bars) - lo < 2:
        raise B.BacktestError(f"{symbol} 在回測期間的資料不足。")
    _check_causal(doc, bars, symbol)
    first = max(lo, B.first_tradable(doc, bars) if doc["snapshot"] else lo)
    if first >= len(bars) - 1:
        raise B.BacktestError("指標暖機後沒有可交易的交易日。")
    res = B.run(doc, bars, symbol, mode, first)
    if mode == "staged":  # the all-in, all-out comparison on the same bars
        full = B.run(doc, bars, symbol, "full", first)
        res["full"] = {k: full[k] for k in ("strategy", "trades", "concentration")}
    curve = res.pop("curve")
    period_start = bars.index[lo].date().isoformat()
    row = {
        "version": doc["version"],
        "rules_hash": doc["rules_hash"],
        "symbol": symbol,
        "start": period_start,
        "end": bars.index[-1].date().isoformat(),
        "oos_start": oos,
        "sample": "backtest",
        "engine": B.ENGINE,
        "mode": mode,
        "period": period,
        "first_tradable": res["start"],
        "skipped": first - lo,
        "snapshot": doc["snapshot"],
        "result": res,
        "notes": notes,
        "viewed": [list(x) for x in seen],
        "at": dt.datetime.now().isoformat(timespec="seconds"),
    }
    if "fund_missing" in bars.attrs:
        row["fund_missing"] = bars.attrs["fund_missing"]
    _append(ws, slug, row)
    _write_curve(curve_path(ws, slug, row), {"of": _curve_of(row), "curve": curve})
    return row | {"trials": trials(ws, slug), "trials_total": trials(ws)}, curve


def curve_path(ws: Path, slug: str, row: dict) -> Path:
    """The equity curve of a backtest record (0.7.0): the latest per version, stock, mode and
    period, so a compare row can show it without running anything. A later backtest of the
    same key overwrites it, so the file names the record it belongs to (read_curve)."""
    name = f"v{row['version']}-{row['symbol']}-{row['mode']}-{row['period']}.json"
    return _dir(ws, slug) / "curves" / name


def _write_curve(path: Path, curve: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(curve), "utf-8")
    tmp.replace(path)


def stored_for(ws: Path, symbol: str, prefer: dict | None = None) -> dict | None:
    """The stock's latest stored backtest of the current engine (a compare row's, say), for the
    回測 tab when nothing was shown there: the view's strategy first, else any. Read only: the
    record with slug and name, and its curve; None when there is none."""
    from vibe import backtest as B

    found = []
    for s in list_strategies(ws):
        for r in results(ws, s["slug"]):
            if (
                r["sample"] == "backtest"
                and r.get("symbol") == symbol
                and r.get("engine", 1) == B.ENGINE
                and "result" in r
            ):
                mine = bool(prefer) and (s["slug"], r["version"]) == (
                    prefer["slug"],
                    prefer["version"],
                )
                found.append((mine, r["at"], s["slug"], r))
    for _, _, slug, row in sorted(found, key=lambda x: (x[0], x[1]), reverse=True):
        if (curve := read_curve(ws, slug, row)) is not None:
            return row | {
                "slug": slug,
                "name": load(ws, slug, row["version"])["name"],
                "curve": curve,
            }
    return None


def latest_backtest(ws: Path, slug: str, version: int, symbol: str, mode: str, period: str):
    """The latest backtest record of the current engine with its stored curve (row["curve"],
    None when the curve file is gone), or None: one from an older engine (no "engine": 1) is
    never the latest. Read only. Trials and the out-of-sample once still count every record."""
    from vibe import backtest as B

    rows = [
        r
        for r in results(ws, slug)
        if r["sample"] == "backtest"
        and (r["version"], r["symbol"], r["mode"], r["period"]) == (version, symbol, mode, period)
        and r.get("engine", 1) == B.ENGINE
    ]
    return rows[-1] | {"curve": read_curve(ws, slug, rows[-1])} if rows else None


def _curve_of(row: dict) -> list:
    return [row["at"], row["start"], row["end"]]


def read_curve(ws: Path, slug: str, row: dict) -> dict | None:
    """The stored curve of this record, or None when the file is gone or now holds a later
    backtest's curve (1.0.0). A 0.7.0 file names no record and is taken as it is."""
    try:
        got = json.loads(curve_path(ws, slug, row).read_text("utf-8"))
    except (OSError, ValueError):
        return None
    if "of" not in got:
        return got
    return got["curve"] if got["of"] == _curve_of(row) else None


def test(ws: Path, slug: str, version: int | None, symbol: str, end: str, split=None) -> dict:
    """In-sample only: nothing after the in-sample's last day is loaded (the out-of-sample starts
    two calendar years before end). Appends a results line and returns it with the trial counts.
    split: (slug, version) of a phase strategy to split signal results by (default: the phase
    layer); the result names it."""
    doc = load(ws, slug, version)
    oos = X.oos_start(end)
    # A marker is never scored: it counts over the whole period, as the dashboard draws it.
    stop = end if doc["kind"] == "marker" else X.day_before(oos)
    bars = _bars(symbol, stop, doc)
    if bars.empty:
        raise StrategyError(f"{symbol} 在 {START} 至 {stop} 沒有資料。")
    result = _run(doc, bars, symbol, 0, _split(ws, split))
    row = {
        "version": doc["version"],
        "rules_hash": doc["rules_hash"],
        "symbol": symbol,
        "start": START,
        "end": stop,
        "oos_start": oos,
        "sample": "marker" if doc["kind"] == "marker" else "in",
        "snapshot": doc["snapshot"],
        "result": result,
        "at": dt.datetime.now().isoformat(timespec="seconds"),
    }
    if "fund_missing" in bars.attrs:
        row["fund_missing"] = bars.attrs["fund_missing"]
    _append(ws, slug, row)
    if doc["kind"] != "marker":
        row |= {"trials": trials(ws, slug), "trials_total": trials(ws)}
    return row


def finalize(ws: Path, slug: str, version: int, symbol: str, end: str, split=None) -> dict:
    """The out-of-sample, once per version and stock: data up to end, scored from oos_start on.
    The version can no longer change (it never could: a change is a new version)."""
    doc = load(ws, slug, version)
    if doc["kind"] == "marker":
        raise StrategyError("標記類規則不評分，沒有定稿。")
    rows = results(ws, slug)
    if not any(
        r["version"] == version and r["symbol"] == symbol and r["sample"] == "in" for r in rows
    ):
        raise StrategyError(f"{slug} v{version} 尚未在 {symbol} 上跑過樣本內測試。")
    if any(
        r["version"] == version and r["symbol"] == symbol and r["sample"] == "out" for r in rows
    ):
        raise StrategyError(f"{slug} v{version} 已在 {symbol} 上定稿，樣本外只能檢視一次。")
    oos = X.oos_start(end)
    # Every record of this version on this stock that read data (a test, or a backtest: its
    # "end" is the last bar it loaded) counts: one reaching the new out-of-sample saw it.
    mine = [
        r
        for r in rows
        if r["version"] == version and r["symbol"] == symbol and r["sample"] in ("in", "backtest")
    ]
    if seen := [r for r in mine if r["end"] >= oos]:
        last = max(r["end"] for r in seen)
        raise StrategyError(
            f"樣本外 {oos} 至 {end} 與 v{version} 先前的樣本內測試或回測（資料至 {last}）重疊，"
            "等於已經看過；請以不早於這些紀錄的迄日定稿。"
        )
    bars = _bars(symbol, end, doc)
    lo = int(bars.index.searchsorted(pd.Timestamp(oos)))
    notes = []
    for s in (p.name for p in (Path(ws) / "strategies").glob("*") if p.is_dir()):
        for r in results(ws, s):
            if r["symbol"] != symbol or (s, r["version"]) == (slug, version):
                continue
            if r["sample"] == "out" and r["oos_start"] <= end and oos <= r["end"]:
                notes.append(f"樣本外已於〈{s}〉v{r['version']} 定稿時檢視")
            elif r["sample"] == "in" and r["end"] >= oos:
                notes.append(
                    f"樣本外的一部分已在〈{s}〉v{r['version']} 的樣本內測試（至 {r['end']}）中看過"
                )
            elif r["sample"] == "backtest" and r["end"] >= oos and r["start"] <= end:
                what = "樣本內回測" if r["period"] == "in" else "樣本外回測"
                notes.append(
                    f"樣本外的一部分已在〈{s}〉v{r['version']} 的{what}（資料至 {r['end']}）中看過"
                )
    notes = list(dict.fromkeys(notes))
    seen = viewed_in(ws, symbol, oos, end)
    notes += [f"樣本外中 {a} 至 {b} 曾在調整時檢視過" for a, b in seen]
    row = {
        "version": version,
        "rules_hash": doc["rules_hash"],
        "symbol": symbol,
        "start": START,
        "end": end,
        "oos_start": oos,
        "sample": "out",
        "snapshot": doc["snapshot"],
        "result": _run(doc, bars, symbol, lo, _split(ws, split)),
        "notes": notes,
        "viewed": [list(x) for x in seen],
        "at": dt.datetime.now().isoformat(timespec="seconds"),
    }
    if "fund_missing" in bars.attrs:
        row["fund_missing"] = bars.attrs["fund_missing"]
    _append(ws, slug, row)
    extra = {"trials": trials(ws, slug), "trials_total": trials(ws), "candidates": candidates(ws)}
    return row | extra


# Scores and badges (PR C) ----------------------------------------------------

LUCK = "試越多次越容易碰巧"
LUCK_TIP = (
    "同一個想法換很多種寫法去試，總有幾種會剛好看起來不錯；已試的次數越多，越要等樣本外再相信。"
)


def binom_cdf(k: int, n: int, p: float) -> float:
    """P(X <= k): the lower tail, for results below the usual rate."""
    return 1.0 - X.binom_sf(k + 1, n, p) if k < n else 1.0


def aggregate(rows: list[dict]) -> dict:
    """All rules of a signal strategy together: counts add up, the base rate is each rule's
    weighted by its count (an approximation). Under MIN_EVENTS signals
    the hit rate and edge are None (not disclosed), so no caller can print them."""
    n, hits = sum(r["n"] for r in rows), sum(r["hits"] for r in rows)
    w = [(r["n"], r["base_rate"]) for r in rows if r["base_rate"] is not None and r["n"]]
    base = sum(a * b for a, b in w) / sum(a for a, _ in w) if w else None
    rate = hits / n if n >= X.MIN_EVENTS else None
    ok = n >= X.MIN_EVENTS and base is not None
    return {
        "n": n,
        "hits": hits,
        "hit_rate": rate,
        "base_rate": base,
        "edge": rate - base if rate is not None and base is not None else None,
        "p_high": X.binom_sf(hits, n, base) if ok else None,
        "p_low": binom_cdf(hits, n, base) if ok else None,
    }


def badge(ins: dict, out: dict | None = None, seen: bool = False) -> str:
    """The six badges (decisions.tsv strategy badges): thresholds as experiment.verdict, 10
    events and p < 0.05, the reverse direction with the lower tail. seen: part of the
    out-of-sample was looked at with diagnose or fit_stretch while tuning, so it is never shown
    as held."""
    if ins["n"] < X.MIN_EVENTS or ins["base_rate"] is None:
        return "樣本不足"
    if out is not None and seen:
        return "樣本外（曾檢視）"
    if out is not None:
        if out["n"] < X.MIN_EVENTS or out["base_rate"] is None:
            return "樣本外不成立"
        up = ins["edge"] > 0
        held = (
            (out["edge"] > 0 and out["p_high"] < 0.05)
            if up
            else (out["edge"] < 0 and out["p_low"] < 0.05)
        )
        return "樣本外成立" if held else "樣本外不成立"
    if ins["edge"] > 0 and ins["p_high"] < 0.05:
        return "樣本內有優勢（未定稿）"
    if ins["edge"] < 0 and ins["p_low"] < 0.05:
        return "樣本內反向"
    return "沒有明顯優勢"


def latest(ws: Path, slug: str, version: int, symbol: str, sample: str) -> dict | None:
    rows = [
        r
        for r in results(ws, slug)
        if r["version"] == version and r["symbol"] == symbol and r["sample"] == sample
    ]
    return rows[-1] if rows else None


def in_sample_events(doc: dict, bars, symbol: str) -> list[tuple[int, str, bool]]:
    """(bar, rule, hit) of every counted signal, the same counting as _score_signals: for the
    dashboard's collapsed in-sample list only."""
    leg = answer.legs(bars.close.to_numpy(float))
    out = []
    for label, direction, days in _signals(doc, bars, symbol):
        out += [
            (int(d), label.split("・")[-1], ok)
            for d, ok in _counted(direction, leg, days, 0)
            if isinstance(ok, bool)
        ]
    return sorted(out)


def marker_stats(node, bars, style: str = "auto") -> dict:
    """How a marker rule is drawn and counted; the dashboard and the tool reply both use it, so
    they never disagree. auto: a point when the median run is 2 or less, else a band; a rule
    whose outermost operator is Weekly / Monthly holds whole weeks (months) on daily bars, so its
    runs are measured in weeks (months). A point is the first bar of each run, and of each week
    (month) of a Weekly / Monthly run, so two weeks in a row are two points; it counts in 次. A
    band counts bars and its continuous runs."""
    on = Fm.evaluate(node, bars).to_numpy(float) == 1
    runs = answer.stretches(on, True)
    periodic = node.kind == "op" and node.value in ("Weekly", "Monthly")
    key = Fm._periods(bars.index, node.value[0]) if periodic else None
    if periodic:
        lengths = sorted(len(set(key[a:b])) for a, b in runs)
    else:
        lengths = sorted(b - a for a, b in runs)
    if style == "auto":  # the drawing only: never a value or a check
        style = "point" if lengths and lengths[len(lengths) // 2] <= 2 else "band"
    if style == "point" and periodic:  # one point per week (month) it holds
        runs = [
            (s, None)
            for a, b in runs
            for s in [a] + [i for i in range(a + 1, b) if key[i] != key[i - 1]]
        ]
    return {
        "style": style,
        "points": [int(a) for a, _ in runs] if style == "point" else [],
        "runs": [[int(a), int(b) - 1] for a, b in runs] if style == "band" else [],
        "bars": int(on.sum()),
        "count": len(runs),
    }


# Looking at a stretch (0.4.2): diagnose, fit_stretch and the record of what was looked at --------
# Both only ever show price formulas and states; fit_stretch's false stretches use the answer key
# as a total. Every call records the stretch it looked at (never said in the conversation); a
# finalize whose out-of-sample overlaps one says so and its badge is 樣本外（曾檢視）.


def _vibe(ws: Path) -> Path:
    d = state_dir(Path(ws))
    d.mkdir(parents=True, exist_ok=True)
    return d


def record_view(
    ws: Path, symbol: str, start: str, end: str, tool: str, slug=None, version=None
) -> str | None:
    """Records a range looked at; returns the one line to show when it reaches today's
    out-of-sample (1.0.0), so spending part of it is never silent."""
    oos = X.oos_start(dt.date.today().isoformat())
    row = {
        "symbol": symbol,
        "start": start,
        "end": end,
        "tool": tool,
        "slug": slug,
        "version": version,
    }
    with (_vibe(ws) / "viewed.jsonl").open("a", encoding="utf-8") as f:
        f.write(
            json.dumps(
                row | {"at": dt.datetime.now().isoformat(timespec="seconds")}, ensure_ascii=False
            )
            + "\n"
        )
    return f"此區間含樣本外（自 {oos}），已記為檢視過。" if end >= oos else None


def viewed_in(ws: Path, symbol: str, start: str, end: str) -> list[tuple[str, str]]:
    """The parts of [start, end] looked at for this stock, merged and clipped."""
    f = state_dir(Path(ws)) / "viewed.jsonl"
    if not f.exists():
        return []
    spans = sorted(
        (max(r["start"], start), min(r["end"], end))
        for r in map(json.loads, f.read_text("utf-8").splitlines())
        if r["symbol"] == symbol and r["start"] <= end and start <= r["end"]
    )
    out: list[list[str]] = []
    for a, b in spans:
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [tuple(x) for x in out]


def candidates(ws: Path) -> int:
    f = state_dir(Path(ws)) / "candidates.jsonl"
    if not f.exists():
        return 0
    return sum(json.loads(x)["n"] for x in f.read_text("utf-8").splitlines() if x.strip())


def _terms(node: Fm.Node) -> list[Fm.Node]:
    """The parts of an AND chain: each is one condition the user can read."""
    if node.kind == "and":
        return _terms(node.args[0]) + _terms(node.args[1])
    return [node]


def _span(bars, start: str, end: str) -> tuple[int, int]:
    a = int(bars.index.searchsorted(pd.Timestamp(start)))
    b = int(bars.index.searchsorted(pd.Timestamp(end), side="right")) - 1
    if b < a:
        raise StrategyError(f"{start} 至 {end} 之間沒有交易日。")
    return a, b


MAX_DIAGNOSE = 120  # bars


def diagnose(ws: Path, slug: str, version: int, symbol: str, start: str, end: str) -> dict:
    """Each rule's conditions (the parts of its AND chain) bar by bar over [start, end], with the
    strategy's state or signals there: what held, what did not, and since when. Any kind, a
    marker too. Price formulas only: no leg of the answer key, no hit, no trial."""
    doc = load(ws, slug, version)
    bars = _bars(symbol, end, doc)
    a, b = _span(bars, start, end)
    if b - a + 1 > MAX_DIAGNOSE:
        raise StrategyError(f"一次最多檢視 {MAX_DIAGNOSE} 個交易日；請縮短區間。")
    oos_note = record_view(ws, symbol, start, end, "diagnose", slug, version)
    dates = [d.date().isoformat() for d in bars.index[a : b + 1]]
    rules = []
    nodes = _nodes(doc)

    def held(node):
        v = Fm.evaluate(node, bars).to_numpy(float)[a : b + 1]
        return [None if np.isnan(x) else bool(x == 1) for x in v]

    for key, node in nodes.items():
        conds = [{"formula": t.text(), "held": held(t)} for t in _terms(node)]
        rules.append({"rule": key, "held": held(node), "conditions": conds})
    out = {
        "symbol": symbol,
        "dates": dates,
        "rules": rules,
        "kind": doc["kind"],
        "name": doc["name"],
        "fund_missing": bars.attrs.get("fund_missing"),
        "oos_note": oos_note,
    }
    if doc["kind"] == "phase":
        out["states"] = phase_states(doc, bars)[a : b + 1]
    elif doc["kind"] == "signal":
        out["signals"] = [
            (dates[d - a], label.split("・")[-1], direction)
            for label, direction, days in _signals(doc, bars, symbol)
            for d in days
            if a <= d <= b
        ]
    return out


def fit_stretch(ws: Path, symbol: str, start: str, end: str, through: str) -> dict:
    """Every starter strategy against the stretch the user names, [start, end], without any
    being saved: phase strategies by the day they first call its direction (from 20 bars before
    start), the share of its bars they call so, and their false stretches in the in-sample
    (answer key on data cut at the in-sample's last day, a total only); signal strategies by
    their first signal of that direction from
    20 bars before start and their signals inside it. The direction is the stretch's: up when it
    ends higher. Not a trial; it adds the starters compared to the candidate count."""
    bars = _bars(symbol, through)
    a, b = _span(bars, start, end)
    c = bars.close.to_numpy(float)
    direction = "up" if c[b] >= c[a] else "down"
    want = phase.UP if direction == "up" else phase.DOWN
    lead = max(0, a - 20)
    dates = [d.date().isoformat() for d in bars.index]
    k = int(bars.index.searchsorted(pd.Timestamp(X.oos_start(through))))  # in-sample: bars [0, k)
    leg = answer.legs(c[:k])  # the legs never see a price after the in-sample's last day
    mask = np.ones(k, bool)
    phases, signals = [], []
    for key, spec in STARTERS.items():
        expanded, _ = _snapshot(ws, spec)
        doc = spec | {"snapshot": expanded}
        warm = min(len(bars) - 1, 60)
        Fm.check(_nodes(doc), bars, start=warm)  # look-back only, as any run
        for r in spec["rules"] if spec["kind"] == "signal" else []:
            if isinstance(r["when"], dict):
                _wyckoff_check(bars, symbol, r["when"].get("params"), warm)
        if spec["kind"] == "phase":
            st = phase_states(doc, bars)
            first = next((i for i in range(lead, b + 1) if st[i] == want), None)
            while first is not None and first > 0 and st[first - 1] == want:
                first -= 1  # already in it: report where that stretch really began
            inside = sum(st[i] == want for i in range(a, b + 1))
            false = answer.phase_score(st[:k], leg, mask)[direction]["false"]
            phases.append(
                {
                    "key": key,
                    "name": spec["name"],
                    "first": dates[first] if first is not None else None,
                    "covered": inside / (b - a + 1),
                    "false_in_sample": int(false),
                }
            )
        elif spec["kind"] == "signal":
            days = sorted(
                int(d)
                for _, dr, ds in _signals(doc, bars, symbol)
                if dr == direction
                for d in ds
                if lead <= d <= b
            )
            inside = [d for d in days if d >= a]
            signals.append(
                {
                    "key": key,
                    "name": spec["name"],
                    "first": dates[inside[0]] if inside else None,  # inside the stretch only
                    "before": [dates[d] for d in days if d < a],  # the 20 bars before it
                    "inside": len(inside),
                }
            )
    n = len(phases) + len(signals)
    with (_vibe(ws) / "candidates.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"symbol": symbol, "start": start, "end": end, "n": n}) + "\n")
    oos_note = record_view(ws, symbol, start, end, "fit_stretch")
    phases.sort(key=lambda x: (-x["covered"], x["false_in_sample"]))
    # by the earliest signal inside the stretch; those with signals only before it come next,
    # those with none last
    signals.sort(key=lambda x: (x["first"] is None, not x["before"], x["first"] or ""))
    return {
        "symbol": symbol,
        "start": dates[a],
        "end": dates[b],
        "direction": direction,
        "phases": phases,
        "signals": signals,
        "compared": n,
        "oos_note": oos_note,
    }
