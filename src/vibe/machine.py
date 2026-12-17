"""Generic state machine (docs/spec.md section 5).

Walks the bars once, oldest first. On each bar it asks every event of the pattern whose
from_states contain the current state whether it fires; an event fires when all its required
conditions pass. That bar is the event's confirmed_on: state changes and later events depend
on the event from that bar on. The event's date may be earlier (AR's peak, Spring's break bar).
Detectors only read bars up to the current one.
"""

import math
from dataclasses import dataclass, field
from typing import Callable

import numpy as np
import pandas as pd

from vibe import factors as F
from vibe import phase

UNDEFINED = "未定"


@dataclass(frozen=True)
class Condition:
    name: str
    factor_expr: str
    op: str  # ">=", "<=", ">", "<", "==", "between"
    threshold: float | tuple[float, float]
    required: bool
    concept_ref: str  # section of docs/patterns/<name>.md
    # A required condition in an alternative group: the event needs every ungrouped required
    # condition and every condition of at least one group.
    alt: str | None = None
    # (params key, value): the condition exists only when that params key has that value.
    when: tuple[str, str] | None = None


@dataclass
class Detection:
    at: int  # bar the event is dated on
    values: dict[str, float | None]
    end: int | None = None  # span events


@dataclass(frozen=True)
class EventDef:
    code: str
    name: str
    phase: str
    from_states: tuple[str, ...]
    conditions: tuple[Condition, ...]
    detect: Callable[["Ctx", int], Detection | None]
    to_state: str | None = None
    sets_range: str | None = None  # "top" | "bottom"
    direction: str | None = None  # "up" | "down": the phase the event expects (experiments)
    # once: first hit per state episode; extend: a span that grows while the following bars
    # keep qualifying.
    repeat: str = "once"
    prereq: tuple[str, ...] = ()  # trigger_id: the most recent of these events


@dataclass(frozen=True)
class Exit:
    """Leaves from_state on the bar `check` holds (invalidating the open range, if any); the
    state becomes to_state from the next bar. A premise exit is not an event and counts in no
    hit rate; Labels.premise_exits lists it."""

    reason: str
    from_state: str
    to_state: str
    check: Callable[["Ctx", int], bool]
    premise: bool = False


@dataclass(frozen=True)
class Pattern:
    name: str
    events: tuple[EventDef, ...]
    range_states: dict[str, str]  # state -> Range.kind
    initial: Callable[["Ctx", int], str | None]
    exits: tuple[Exit, ...] = ()
    extra_params: tuple[str, ...] = ()  # params keys read by exits, e.g. premise.days


@dataclass
class EventHit:
    symbol: str
    date: str
    code: str
    state_before: str
    state_after: str
    trigger_id: int | None
    conditions: list[dict]
    confidence: float
    confirmed_on: str = ""
    end: str | None = None
    id: int = 0
    alt: str | None = None  # the alternative group that held, when the event has groups


@dataclass
class Range:
    symbol: str
    kind: str
    start: str
    end: str | None
    top: float | None
    bottom: float | None
    top_from: str | None
    bottom_from: str | None
    invalid: str | None = None  # why the range was abandoned, e.g. 跌破未收回


@dataclass
class StateSpan:
    symbol: str
    state: str
    start: str
    end: str


@dataclass(frozen=True)
class Known:
    """What was known at the close of one bar: its state, the open range's edges (only once
    the event that sets them is confirmed) and the edges of the last range that ended."""

    state: str
    top: float | None
    bottom: float | None
    last_top: float | None
    last_bottom: float | None


@dataclass
class Labels:
    events: list[EventHit]
    ranges: list[Range]
    spans: list[StateSpan]
    known: list[Known]  # one per bar
    premise_exits: list[dict] = field(
        default_factory=list
    )  # date (the bar it held), from, to, reason


def holds(conds: list[dict]) -> tuple[bool, str | None]:
    """Whether the required conditions hold, and which alternative group did (the first one)."""
    if not all(c["passed"] for c in conds if c["required"] and not c.get("alt")):
        return False, None
    groups: dict[str, list[dict]] = {}
    for c in conds:
        if c["required"] and c.get("alt"):
            groups.setdefault(c["alt"], []).append(c)
    if not groups:
        return True, None
    held = next((g for g, cs in groups.items() if all(c["passed"] for c in cs)), None)
    return held is not None, held


def confidence(conds: list[dict], held: str | None = None) -> float:
    """Share of conditions passed (auxiliary ones included), counting the ungrouped conditions and
    one alternative group only: the group that held, else the one passing most (ties: the first
    defined, BC's 原定義). Another group never lowers it."""
    groups: dict[str, list[dict]] = {}
    for c in conds:
        if c.get("alt"):
            groups.setdefault(c["alt"], []).append(c)
    if groups and held is None:
        held = max(
            groups,
            key=lambda g: (sum(bool(c["passed"]) for c in groups[g]), -list(groups).index(g)),
        )
    counted = [c for c in conds if not c.get("alt") or c["alt"] == held]
    return round(sum(bool(c["passed"]) for c in counted) / len(counted), 4)


def active(conditions, params: dict):
    return [c for c in conditions if c.when is None or params.get(c.when[0]) == c.when[1]]


def overlaps(a: tuple, b: tuple) -> bool:
    """Two bands [start, end] (bar indices or ISO dates) share at least one bar. Events, marks and
    review proposals are all compared this way: a program event is [date, confirmed_on], a mark
    on day d is [d - 2, d + 2], a review proposal is its T-a～T-b band."""
    return a[0] <= b[1] and b[0] <= a[1]


def passes(op: str, value, threshold) -> bool | None:
    if value is None:
        return None
    if isinstance(value, float) and math.isnan(value):
        return False
    if op == "between":
        return threshold[0] <= value <= threshold[1]
    return {
        ">=": value >= threshold,
        "<=": value <= threshold,
        ">": value > threshold,
        "<": value < threshold,
        "==": value == threshold,
    }[op]


@dataclass
class Ctx:
    """What a detector may read. Arrays are positional; f holds the plain factors."""

    b: pd.DataFrame
    params: dict
    o: np.ndarray = field(init=False)
    h: np.ndarray = field(init=False)
    l: np.ndarray = field(init=False)  # noqa: E741
    c: np.ndarray = field(init=False)
    v: np.ndarray = field(init=False)
    f: dict = field(init=False)
    state: str = UNDEFINED
    since: int = 0  # bar the current state began
    fired: dict = field(default_factory=dict)  # code -> (EventHit, Detection) in this episode
    range: Range | None = None
    last_range: Range | None = None
    cache: dict = field(default_factory=dict)

    def __post_init__(self):
        b = self.b
        self.o, self.h, self.l, self.c, self.v = (
            b[k].to_numpy(float) for k in ("open", "high", "low", "close", "volume")
        )
        self.f = {x.id: x.fn(b).to_numpy(float) for x in F.FACTORS if not x.params}
        self.f["ma60"] = b.close.rolling(60).mean().to_numpy(float)

    def th(self, code: str, name: str, default):
        return self.params.get(f"{code}.{name}", default)

    def at(self, code: str) -> int | None:
        hit = self.fired.get(code)
        return hit[1].at if hit else None

    def back_inside(self, level: float, side: str) -> np.ndarray:
        key = ("back_inside", level, side)
        if key not in self.cache:  # causal, so one full-length pass per level is safe
            self.cache[key] = F.back_inside(self.b, level, side).to_numpy(float)
        return self.cache[key]


def check_params(pattern: Pattern, params: dict | None) -> dict:
    params = dict(params or {})
    known = {f"{e.code}.{c.name}" for e in pattern.events for c in e.conditions}
    known |= set(pattern.extra_params) | set(phase.PARAMS)  # the phase layer reads its own
    phase.check(params)
    switches = {c.when for e in pattern.events for c in e.conditions if c.when}
    for key in {k for k, _ in switches}:
        if key in params and params[key] is not None:
            allowed = sorted(v for k, v in switches if k == key)
            if params[key] not in allowed:
                raise ValueError(f"{key} 只能是 {'、'.join(allowed)}。")
    known |= {k for k, _ in switches}
    unknown = sorted(set(params) - known)
    if unknown:
        raise ValueError(
            f"未知的參數：{', '.join(unknown)}；可用的參數：{', '.join(sorted(known))}"
        )
    return params


def run(bars: pd.DataFrame, pattern: Pattern, symbol: str, params: dict | None = None) -> Labels:
    ctx = Ctx(bars, check_params(pattern, params))
    dates = [d.date().isoformat() for d in bars.index]
    events: list[EventHit] = []
    ranges: list[Range] = []
    states: list[tuple[str, int]] = []  # (state, first bar)
    last: dict[str, EventHit] = {}  # most recent hit of each code, whole history

    def enter(state: str, t: int):
        ctx.state, ctx.since = state, t
        states.append((state, t))

    known: list[Known] = []
    premise_exits: list[dict] = []

    def snap(t):
        r, lr = ctx.range, ctx.last_range
        known.append(
            Known(
                ctx.state,
                r.top if r else None,
                r.bottom if r else None,
                lr.top if lr else None,
                lr.bottom if lr else None,
            )
        )

    enter(UNDEFINED, 0)
    pending = None  # state an exit confirmed on the previous bar
    for t in range(len(bars)):
        if pending:
            enter(pending, t)
            ctx.fired, pending = {}, None
        if ctx.state == UNDEFINED:
            if s := pattern.initial(ctx, t):
                enter(s, t)
            snap(t)
            continue
        before, moved = ctx.state, False
        for ev in pattern.events:
            if before not in ev.from_states or (moved and ev.to_state):
                continue
            prev = ctx.fired.get(ev.code)
            if prev and ev.repeat == "once":
                continue
            if prev and ev.repeat == "extend" and prev[1].end != t - 1:
                continue
            det = ev.detect(ctx, t)
            if det is None:
                continue
            conds = [
                {
                    "name": c.name,
                    "factor": c.factor_expr,
                    "value": det.values.get(c.name),
                    "op": c.op,
                    "threshold": ctx.th(ev.code, c.name, c.threshold),
                    "required": c.required,
                    "passed": passes(
                        c.op, det.values.get(c.name), ctx.th(ev.code, c.name, c.threshold)
                    ),
                    "concept_ref": c.concept_ref,
                    "alt": c.alt,
                }
                for c in active(ev.conditions, ctx.params)
            ]
            ok, held = holds(conds)
            if not ok:
                continue
            if prev and ev.repeat == "extend":
                prev[1].end = t
                prev[0].end = dates[t]
                continue
            after = ev.to_state or before
            hit = EventHit(
                symbol=symbol,
                date=dates[det.at],
                code=ev.code,
                state_before=before,
                state_after=after,
                trigger_id=None,
                conditions=conds,
                confidence=confidence(conds, held),
                confirmed_on=dates[t],
                end=dates[det.end] if det.end is not None else None,
                alt=held,
            )
            prior = [last[c] for c in ev.prereq if c in last]
            hit.id = len(events)  # confirmation order: a later bar never renumbers earlier events
            hit.trigger_id = max(e.id for e in prior) if prior else None
            events.append(hit)
            last[ev.code] = hit
            ctx.fired[ev.code] = (hit, det)
            if ev.to_state:
                moved = True
                if ctx.range is not None:
                    ctx.range.end = dates[det.at]
                    ctx.last_range, ctx.range = ctx.range, None
                enter(ev.to_state, t)  # from its confirmation: JAC, SOW are dated earlier
                ctx.fired = {ev.code: (hit, det)}
                if ev.to_state in pattern.range_states:
                    kind = pattern.range_states[ev.to_state]
                    ctx.range = Range(symbol, kind, dates[det.at], None, None, None, None, None)
                    ranges.append(ctx.range)
            if ev.sets_range and ctx.range is not None:
                level = ctx.h[det.at] if ev.sets_range == "top" else ctx.l[det.at]
                setattr(ctx.range, ev.sets_range, float(level))
                setattr(ctx.range, f"{ev.sets_range}_from", ev.code)

        if not moved:  # also outside a range: a trend can end without a climax event
            ex = next(
                (x for x in pattern.exits if x.from_state == before and x.check(ctx, t)), None
            )
            if ex:
                if ctx.range is not None:
                    ctx.range.end, ctx.range.invalid = dates[t], ex.reason
                ctx.range, pending = None, ex.to_state
                if ex.premise:
                    premise_exits.append(
                        {"date": dates[t], "from": before, "to": ex.to_state, "reason": ex.reason}
                    )
        snap(t)

    events.sort(key=lambda e: (e.date, e.id))
    ends = [t for _, t in states[1:]] + [len(bars)]
    spans = [
        StateSpan(symbol, s, dates[t0], dates[t1 - 1])
        for (s, t0), t1 in zip(states, ends, strict=True)
        if t1 > t0
    ]
    return Labels(events, ranges, spans, known, premise_exits)
