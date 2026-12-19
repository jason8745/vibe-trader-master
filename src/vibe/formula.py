"""Strategy formulas (0.4.0, docs/spec.md section 16.3): a qlib-like language parsed here, never
eval'd. Every operator looks back only; anything not on the whitelist is refused.

    expr := or;  or := and ("OR" and)*;  and := not ("AND" not)*;  not := "NOT" not | cmp
    cmp := sum (("<" | "<=" | ">" | ">=" | "==" | "!=") sum)?
    sum := term (("+" | "-") term)*;  term := unary (("*" | "/") unary)*;  unary := "-" unary | atom
    atom := number | $field | Op "(" args ")" | Indicator | "(" expr ")"

Values are float Series. A comparison or logical operator gives 1.0 / 0.0, and NaN when an input
is NaN (the warm-up is not judged). Division by 0 and Log(<= 0) give NaN. Window arguments are
positive integer literals (Ref also takes 0). Weekly(x) / Monthly(x) evaluate x on weekly
(ISO week) / monthly bars and give each day the value of the last completed week / month.
"""

import math
import re
from dataclasses import dataclass

import numpy as np
import pandas as pd

PRICE = ("$open", "$high", "$low", "$close", "$volume")
# point-in-time, put on the bars by vibe.fundamentals: monthly revenue, then quarterly results
FUND = ("$rev", "$rev_yoy", "$rev_mom", "$gm", "$opm", "$eps")
PERIOD_COL = "rev_p"  # the report month on each bar, as year * 12 + month - 1
Q_PERIOD_COL = "q_p"  # the report quarter on each bar, as year * 4 + quarter - 1
FUND_PERIOD = {f: PERIOD_COL if f.startswith("$rev") else Q_PERIOD_COL for f in FUND}
FIELDS = PRICE + FUND
WINDOWED = {"Ref": 1, "Mean": 1, "Std": 1, "Sum": 1, "Max": 1, "Min": 1, "Delta": 1, "TsRank": 1}
OPS = {
    **{k: 2 for k in WINDOWED},  # (x, n)
    "EMA": 2,
    "Corr": 3,  # (x, y, n)
    "Abs": 1,
    "Log": 1,
    "If": 3,
    "Weekly": 1,
    "Monthly": 1,
    "Rpt": 2,  # (fundamental field, n): the value n reports ago
}
KEYWORDS = ("AND", "OR", "NOT")
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
TOKEN = re.compile(
    r"\s*(?:(?P<num>\d+(?:\.\d+)?)|(?P<field>\$[a-z_]+)|(?P<name>[A-Za-z_][A-Za-z0-9_]*(?:@v\d+)?)"
    r"|(?P<op><=|>=|==|!=|[-+*/(),<>]))"
)


class FormulaError(ValueError):
    pass


@dataclass(frozen=True)
class Node:
    kind: str  # num | field | op | bin | cmp | and | or | not | neg
    value: object = None  # number, field name, operator name, or binary symbol
    args: tuple = ()

    def text(self) -> str:
        """The canonical form: what the rules hash is computed from."""
        if self.kind == "num":
            return (
                repr(float(self.value))
                if not float(self.value).is_integer()
                else str(int(self.value))
            )
        if self.kind == "field":
            return self.value
        if self.kind == "op":
            return f"{self.value}({', '.join(a.text() for a in self.args)})"
        if self.kind == "neg":
            return f"(-{self.args[0].text()})"
        if self.kind == "not":
            return f"(NOT {self.args[0].text()})"
        sym = {"and": "AND", "or": "OR"}.get(self.kind, self.value)
        return f"({self.args[0].text()} {sym} {self.args[1].text()})"


def _tokens(src: str) -> list[tuple[str, str]]:
    out, i = [], 0
    src = src.rstrip()
    while i < len(src):
        m = TOKEN.match(src, i)
        if not m or m.end() == i:
            raise FormulaError(f"無法解析：「{src[i : i + 12]}」")
        kind = m.lastgroup
        out.append((kind, m.group(kind)))
        i = m.end()
    return out


class _Parser:
    def __init__(self, src: str, indicators: dict[str, "Node"]):
        self.toks, self.i, self.ind = _tokens(src), 0, indicators

    def peek(self, *values):
        return self.i < len(self.toks) and self.toks[self.i][1] in values

    def take(self, value=None):
        if self.i >= len(self.toks):
            raise FormulaError("公式不完整。")
        tok = self.toks[self.i]
        if value is not None and tok[1] != value:
            raise FormulaError(f"此處應為「{value}」，實際為「{tok[1]}」。")
        self.i += 1
        return tok

    def parse(self) -> Node:
        node = self.or_()
        if self.i != len(self.toks):
            raise FormulaError(f"多餘的內容：「{self.toks[self.i][1]}」")
        return node

    def or_(self):
        node = self.and_()
        while self.peek("OR"):
            self.take()
            node = Node("or", None, (node, self.and_()))
        return node

    def and_(self):
        node = self.not_()
        while self.peek("AND"):
            self.take()
            node = Node("and", None, (node, self.not_()))
        return node

    def not_(self):
        if self.peek("NOT"):
            self.take()
            return Node("not", None, (self.not_(),))
        return self.cmp()

    def cmp(self):
        node = self.sum()
        if self.peek("<", "<=", ">", ">=", "==", "!="):
            op = self.take()[1]
            node = Node("cmp", op, (node, self.sum()))
        return node

    def sum(self):
        node = self.term()
        while self.peek("+", "-"):
            op = self.take()[1]
            node = Node("bin", op, (node, self.term()))
        return node

    def term(self):
        node = self.unary()
        while self.peek("*", "/"):
            op = self.take()[1]
            node = Node("bin", op, (node, self.unary()))
        return node

    def unary(self):
        if self.peek("-"):
            self.take()
            return Node("neg", None, (self.unary(),))
        return self.atom()

    def atom(self):
        kind, value = self.take()
        if kind == "num":
            return Node("num", float(value))
        if kind == "field":
            if value not in FIELDS:
                raise FormulaError(f"未知的欄位：{value}；可用：{'、'.join(FIELDS)}。")
            return Node("field", value)
        if value == "(":
            node = self.or_()
            self.take(")")
            return node
        if kind != "name" or value in KEYWORDS:
            raise FormulaError(f"此處不能是「{value}」。")
        if self.peek("("):
            return self.call(value)
        if value not in self.ind:
            raise FormulaError(f"未知的名稱：{value}（不是運算子，也不是已定義的指標）。")
        return self.ind[value]

    def call(self, name):
        if name not in OPS:
            raise FormulaError(f"不支援的運算子：{name}；可用：{'、'.join(OPS)}。")
        self.take("(")
        args = [self.or_()]
        while self.peek(","):
            self.take()
            args.append(self.or_())
        self.take(")")
        if len(args) != OPS[name]:
            raise FormulaError(f"{name} 需要 {OPS[name]} 個參數，實際為 {len(args)} 個。")
        if name in WINDOWED or name in ("EMA", "Corr"):
            n = args[-1]
            ok = n.kind == "num" and float(n.value).is_integer()
            low = 0 if name == "Ref" else 1
            if not ok or n.value < low:
                rule = "非負整數" if name == "Ref" else "正整數"
                raise FormulaError(f"{name} 的視窗參數只能是{rule}字面值。")
        if name == "Rpt":
            x, n = args
            if x.kind != "field" or x.value not in FUND:
                raise FormulaError(
                    f"Rpt 只能用在單一基本面欄位（{'、'.join(FUND)}）上，"
                    "例如 Rpt($rev, 12)；價格與其他運算請用 Ref／Delta（以交易日計）。"
                )
            if n.kind != "num" or not float(n.value).is_integer() or n.value < 1:
                raise FormulaError("Rpt 的期數只能是正整數字面值。")
        if name in ("Weekly", "Monthly") and _has(args[0], ("Weekly", "Monthly")):
            raise FormulaError("Weekly／Monthly 不能巢狀。")
        return Node("op", name, tuple(args))


def _has(node: Node, names) -> bool:
    return (node.kind == "op" and node.value in names) or any(_has(a, names) for a in node.args)


def fund_fields(nodes) -> set[str]:
    """The fundamental fields the formulas use."""
    out = set()

    def walk(n):
        if n.kind == "field" and n.value in FUND:
            out.add(n.value)
        for a in n.args:
            walk(a)

    for n in nodes:
        walk(n)
    return out


def parse(src: str, indicators: dict[str, Node] | None = None) -> Node:
    return _Parser(src, indicators or {}).parse()


def resolve(defs: dict[str, str]) -> dict[str, Node]:
    """Indicator definitions (name or name@vN → formula) parsed with each other in scope, in any
    order; names must not shadow operators, fields or keywords, and must not form a cycle."""
    for name in defs:
        base = name.split("@")[0]
        if base in OPS or base in KEYWORDS or f"${base}" in FIELDS or not NAME.fullmatch(base):
            raise FormulaError(
                f"指標名稱不能是「{base}」（與運算子、欄位或關鍵字相同，或不是合法名稱）。"
            )
    done: dict[str, Node] = {}

    def get(name, path):
        if name in done:
            return done[name]
        if name in path:
            raise FormulaError(f"指標循環引用：{' → '.join([*path, name])}。")
        refs = {v for k, v in _tokens(defs[name]) if k == "name" and v in defs and v != name}
        scope = {r: get(r, [*path, name]) for r in refs}
        if name in {v for k, v in _tokens(defs[name]) if k == "name"}:
            raise FormulaError(f"指標循環引用：{name} → {name}。")
        done[name] = parse(defs[name], scope)
        return done[name]

    for name in defs:
        get(name, [])
    return done


# Evaluation ------------------------------------------------------------------------------------


def _ema(x: np.ndarray, n: int) -> np.ndarray:
    """First value on the n-th non-NaN input: the mean of those n; leading NaN skipped. After
    that a NaN input gives NaN and the state keeps the last valid value."""
    out = np.full(len(x), np.nan)
    a, seen, state, acc = 2 / (n + 1), 0, None, 0.0
    for i, v in enumerate(x):
        if math.isnan(v):
            continue
        if state is None:
            seen, acc = seen + 1, acc + v
            if seen == n:
                state = acc / n
                out[i] = state
            continue
        state = a * v + (1 - a) * state
        out[i] = state
    return out


def _tsrank(w: np.ndarray) -> float:
    return float((w <= w[-1]).mean())


def _bool(mask: pd.Series, *inputs: pd.Series) -> pd.Series:
    out = mask.astype(float)
    for s in inputs:
        out[s.isna()] = np.nan
    return out


def _periods(index: pd.DatetimeIndex, freq: str) -> np.ndarray:
    if freq == "W":
        iso = index.isocalendar()
        return (iso.year.to_numpy() * 100 + iso.week.to_numpy()).astype(int)
    return (index.year * 100 + index.month).to_numpy()


def _resample(bars: pd.DataFrame, freq: str) -> tuple[pd.DataFrame, np.ndarray]:
    key = _periods(bars.index, freq)
    g = bars.groupby(key, sort=False)
    agg = pd.DataFrame(
        {
            "open": g.open.first(),
            "high": g.high.max(),
            "low": g.low.min(),
            "close": g.close.last(),
            "volume": g.volume.sum(),
        }
    )
    for col in bars.columns.difference(agg.columns):  # fundamentals: as of the period's end
        agg[col] = g[col].last()
    agg.attrs = bars.attrs
    return agg, key


def evaluate(node: Node, bars: pd.DataFrame, memo: dict | None = None) -> pd.Series:
    """The node on bars (columns open/high/low/close/volume). memo collects every sub-node's
    output, keyed by the node: the truncation check compares all of them."""
    memo = {} if memo is None else memo
    if node in memo:
        return memo[node]
    ev = lambda n: evaluate(n, bars, memo)  # noqa: E731
    k, v, a = node.kind, node.value, node.args
    idx = bars.index
    if k == "num":
        out = pd.Series(float(v), index=idx)
    elif k == "field":
        if v[1:] not in bars:
            raise FormulaError(f"{v} 需要基本面資料，但這次計算沒有載入；請回報此問題。")
        out = bars[v[1:]].astype(float)
    elif k == "neg":
        out = -ev(a[0])
    elif k == "not":
        x = ev(a[0])
        out = (1.0 - x).where(x.notna())
    elif k in ("and", "or"):
        x, y = ev(a[0]), ev(a[1])
        m = (x == 1) & (y == 1) if k == "and" else (x == 1) | (y == 1)
        out = _bool(m, x, y)
    elif k == "cmp":
        x, y = ev(a[0]), ev(a[1])
        m = {"<": x < y, "<=": x <= y, ">": x > y, ">=": x >= y, "==": x == y, "!=": x != y}[v]
        out = _bool(m, x, y)
    elif k == "bin":
        x, y = ev(a[0]), ev(a[1])
        if v == "/":
            out = x / y.where(y != 0)
        else:
            out = {"+": x + y, "-": x - y, "*": x * y}[v]
    else:
        out = _op(v, a, bars, ev)
    out = out.astype(float)
    memo[node] = out
    return out


def _op(name, a, bars, ev):
    if name in ("Weekly", "Monthly"):
        agg, key = _resample(bars, name[0])
        inner = evaluate(a[0], agg)  # one value per period, the last one possibly in progress
        prev = inner.shift(1)  # the last completed period before each one
        return pd.Series(prev.reindex(key).to_numpy(), index=bars.index)
    if name == "Rpt":  # the report n periods before each bar's own report
        f, n = a[0].value, int(a[1].value)
        table, p = bars.attrs["fund"][f[1:]], bars[FUND_PERIOD[f]].to_numpy(float)
        vals = [np.nan if math.isnan(q) else table.get(int(q) - n, np.nan) for q in p]
        return pd.Series(vals, index=bars.index, dtype=float)
    x = ev(a[0])
    if name == "Abs":
        return x.abs()
    if name == "Log":
        return np.log(x.where(x > 0))
    if name == "If":
        c, y, z = x, ev(a[1]), ev(a[2])
        return y.where(c == 1, z).where(c.notna())
    n = int(a[-1].value)
    if name == "Ref":
        return x.shift(n)
    if name == "Delta":
        return x - x.shift(n)
    if name == "EMA":
        return pd.Series(_ema(x.to_numpy(float), n), index=x.index)
    if name == "Corr":
        return x.rolling(n, min_periods=n).corr(ev(a[1]))
    r = x.rolling(n, min_periods=n)
    if name == "TsRank":
        return r.apply(_tsrank, raw=True)
    return {"Mean": r.mean, "Std": r.std, "Sum": r.sum, "Max": r.max, "Min": r.min}[name]()


# Truncation check ------------------------------------------------------------------------------

CHECK_POINTS = 6


def check(rules: dict[str, Node], bars: pd.DataFrame, start: int = 0) -> None:
    """Six evenly spaced cut points in [start, last), never the last bar (a cut there is the full
    data and checks nothing). For each t, every sub-node's output on bars[:t+1] must equal its
    output on all bars up to t (NaN equal). A mismatch refuses the run."""
    last = len(bars) - 1
    if last - start < CHECK_POINTS:
        return
    full: dict = {}
    for node in rules.values():
        evaluate(node, bars, full)
    cuts = np.linspace(start, last - 1, CHECK_POINTS).astype(int)
    for t in cuts:
        for name, node in rules.items():
            part: dict = {}
            evaluate(node, bars.iloc[: t + 1], part)
            for sub, s in part.items():
                a, b = s.to_numpy(float), full[sub].to_numpy(float)[: t + 1]
                bad = ~((a == b) | (np.isnan(a) & np.isnan(b)))
                if bad.any():
                    day = bars.index[int(np.argmax(bad))].date().isoformat()
                    raise FormulaError(
                        f"截斷檢查失敗：規則「{name}」的公式 {node.text()}，"
                        f"子式 {sub.text()} 在 {day} 的值於資料截在 "
                        f"{bars.index[t].date().isoformat()} 時不同；拒絕執行。"
                    )


def period_label(p: float, col: str = PERIOD_COL) -> str:
    """rev_p → 「營收 2025-09」; q_p → 「財報 2025Q3」."""
    p = int(p)
    if col == Q_PERIOD_COL:
        return f"財報 {p // 4}Q{p % 4 + 1}"
    return f"營收 {p // 12}-{p % 12 + 1:02d}"
