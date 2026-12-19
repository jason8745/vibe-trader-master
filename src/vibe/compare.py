"""One trading idea across stocks (0.7.0, docs/spec.md section 18): a strategy version screened
(signal hits against the usual rate) or backtested on each stock's in-sample, side by side.

Each stock runs the single-stock path (strategies.test or strategies.backtest), so every number,
warm-up and fee rule is the same and each row is a record in results.jsonl: the strategy tab
and latest_backtest find it, and the trial count dedups it like any run. The out-of-sample is
never touched here. A stock that cannot run (an ETF or a financial company with fundamental
fields, no data) is a refused row, not a failed comparison. The tool computes the summary lines
users quote. The latest comparison per (version, kind, mode) is kept in the research folder.
"""

import datetime as dt
import json
from pathlib import Path

from vibe import backtest as B
from vibe import data
from vibe import formula as Fm
from vibe import repository as Repo
from vibe import strategies as S
from vibe.workspace import state_dir

KINDS = ("screen", "backtest")
MODES = ("full", "staged")
MAX_SYMBOLS = 30
# What a stock can refuse with: no data or fundamentals (data.DataError and its FundRefused /
# FundError), a strategy or backtest refusal, a formula refused by the truncation check.
REFUSALS = (data.DataError, S.StrategyError, B.BacktestError, Fm.FormulaError)


class CompareError(ValueError):
    pass


def _dir(ws: Path) -> Path:
    return state_dir(Path(ws)) / "compare"


def _file(ws: Path, slug: str, version: int, kind: str, mode: str | None) -> Path:
    return _dir(ws) / f"{slug}-v{version}-{kind}{'-' + mode if kind == 'backtest' else ''}.json"


def _ref(ws: Path, name: str, version: int) -> dict:
    vs = Repo.versions(ws, name)
    if not vs:
        raise CompareError(f"研究資料夾沒有策略 {name}；list_strategies 列出可用的代號。")
    v = version or vs[-1]
    if v not in vs:
        raise CompareError(f"〈{name}〉沒有 v{v}。")
    return Repo.load(ws, name, v)


def _screen_row(ws, slug, version, symbol, end) -> dict:
    res = S.test(ws, slug, version, symbol, end)["result"]
    rules = [
        {k: r[k] for k in ("rule", "n", "hits", "hit_rate", "base_rate", "edge")}
        | {"disclosed": r["hit_rate"] is not None and r["base_rate"] is not None}
        for r in res["signals"]
    ]
    total = S.aggregate(res["signals"])
    total["disclosed"] = total["edge"] is not None  # aggregate discloses from MIN_EVENTS on
    return {"rules": rules, "total": total}


def _backtest_row(ws, slug, version, symbol, end, mode) -> dict:
    row, _ = S.backtest(ws, slug, version, symbol, end, mode, "in")
    r = row["result"]
    m, b, t, c = r["strategy"], r["bh"], r["trades"], r["concentration"]
    return {
        "ret": m["ret"],
        "bh_ret": b["ret"],
        "mdd": m["mdd"],
        "bh_mdd": b["mdd"],
        "sharpe": m["sharpe"],
        "bh_sharpe": b["sharpe"],
        "trades": t["count"],
        "win_rate": t["win_rate"],
        "mae_median": t["mae_median"],
        "mae_bad": t["mae_bad"],
        "largest_share": c["share"] if c else None,
        "deferrals": t["deferrals"],
        "first_tradable": row["first_tradable"],
    }


def _rows(ws, doc, slug, symbols, kind, mode, end) -> list[dict]:
    out = []
    for sym in symbols:
        base = {"symbol": sym, "name": data.stock_name(sym) or sym}
        try:
            got = (
                _screen_row(ws, slug, doc["version"], sym, end)
                if kind == "screen"
                else _backtest_row(ws, slug, doc["version"], sym, end, mode)
            )
            out.append(base | got)
        except REFUSALS as e:  # one stock's refusal never stops the rest; a bug still raises
            out.append(base | {"refused": str(e)})
    return out


def _count(pairs) -> tuple[int, int]:
    pairs = list(pairs)
    return sum(1 for ok in pairs if ok), len(pairs)


def _line(label: str, k: int, n: int, total: int, why: str) -> str:
    gone = total - n
    return f"{label}：{k}／{n}" + (f"（排除 {gone} 檔：{why}）" if gone else "")


def summary(kind, rows, against=None, against_rule=None) -> list[str]:
    """The lines users quote, computed here: undisclosed or no-data stocks are left out of n,
    and each line says how many were."""
    total, ok = len(rows), [r for r in rows if "refused" not in r]
    out = []
    if kind == "screen":
        shown = [r for r in ok if r["total"]["disclosed"]]
        out.append(
            _line(
                "差距為正",
                *_count(r["total"]["edge"] > 0 for r in shown),
                total,
                "次數未滿 10 次、無資料或拒絕",
            )
        )
        if against:
            other = {r["symbol"]: r for r in against["rows"] if "refused" not in r}
            both = [
                (r, other[r["symbol"]])
                for r in shown
                if r["symbol"] in other and other[r["symbol"]]["total"]["disclosed"]
            ]
            out.append(
                _line(
                    f"高於 {against['label']}",
                    *_count(a["total"]["edge"] > b["total"]["edge"] for a, b in both),
                    total,
                    "任一方次數未滿 10 次、無資料或拒絕",
                )
            )
        if against_rule:
            names = [x["rule"] for x in ok[0]["rules"]] if ok else []
            for name in names:
                if name == against_rule:
                    continue
                both = []
                for r in ok:
                    by = {x["rule"]: x for x in r["rules"]}
                    a, b = by.get(name), by.get(against_rule)
                    if a and b and a["disclosed"] and b["disclosed"]:
                        both.append(a["edge"] > b["edge"])
                out.append(
                    _line(
                        f"{name} 高於 {against_rule}",
                        *_count(both),
                        total,
                        "任一規則次數未滿 10 次、無資料或拒絕",
                    )
                )
    else:
        out.append(
            _line(
                "總報酬高於買進持有",
                *_count(r["ret"] > r["bh_ret"] for r in ok),
                total,
                "無資料或拒絕",
            )
        )
        out.append(
            _line(
                "最大回撤小於買進持有",
                *_count(r["mdd"] > r["bh_mdd"] for r in ok),
                total,
                "無資料或拒絕",
            )
        )
        if against:
            other = {r["symbol"]: r for r in against["rows"] if "refused" not in r}
            both = [(r, other[r["symbol"]]) for r in ok if r["symbol"] in other]
            out.append(
                _line(
                    f"總報酬高於 {against['label']}",
                    *_count(a["ret"] > b["ret"] for a, b in both),
                    total,
                    "任一方無資料或拒絕",
                )
            )
    return out


def run(
    ws: Path,
    name: str,
    version: int,
    symbols: list[str],
    kind: str,
    mode: str,
    end: str,
    against: dict | None = None,
    against_rule: str | None = None,
) -> dict:
    """Runs and keeps one comparison; returns its record (rows, summary, trials)."""
    if kind not in KINDS:
        raise CompareError("kind 須為 screen（訊號命中）或 backtest（模擬交易）。")
    if kind == "backtest" and mode not in MODES:
        raise CompareError("mode 須為 full（全進全出）或 staged（分批進出）。")
    if against and against_rule:
        raise CompareError("against 與 against_rule 只能擇一。")
    if against_rule and kind != "screen":
        raise CompareError("against_rule 只用於 screen：同一策略內各規則的差距對照。")
    syms = list(dict.fromkeys(s.strip() for s in symbols or [] if s.strip()))
    if not syms:
        raise CompareError("請列出要比較的股票。")
    if len(syms) > MAX_SYMBOLS:
        raise CompareError(f"一次最多比較 {MAX_SYMBOLS} 檔。")
    resolved = []
    for s in syms:
        try:
            resolved.append(data.resolve_symbol(s))
        except data.DataError:
            resolved.append(s.upper())  # an unknown code becomes a refused row
    doc = _ref(ws, name, version)
    if kind == "screen" and doc["kind"] != "signal":
        raise CompareError(f"screen 只用於訊號類策略；〈{name}〉是 {doc['kind']}。")
    if kind == "backtest":  # the refusals that need no data, before any stock runs
        B.check(doc, mode)
    if against_rule and against_rule not in [r["name"] for r in doc["rules"]]:
        raise CompareError(f"〈{name}〉沒有名為「{against_rule}」的規則。")
    other = None
    if against:
        other = _ref(ws, against["name"], against.get("version", 0))
        if kind == "screen" and other["kind"] != "signal":
            raise CompareError(
                f"screen 只用於訊號類策略；〈{against['name']}〉是 {other['kind']}。"
            )
    slugs = {name} | ({against["name"]} if against else set())
    before = {s: Repo.trials(ws, s) for s in slugs}
    total_before = Repo.trials(ws)
    m = mode if kind == "backtest" else None
    rows = _rows(ws, doc, name, resolved, kind, m, end)
    vs = None
    if other:
        label = f"〈{against['name']}〉v{other['version']}"
        vs = {"label": label, "rows": _rows(ws, other, against["name"], resolved, kind, m, end)}
    rec = {
        "slug": name,
        "version": doc["version"],
        "name": doc["name"],
        "kind": kind,
        "mode": m,
        "symbols": resolved,
        "rules": [r["name"] for r in doc["rules"]] if doc["kind"] == "signal" else [],
        "rows": rows,
        "against": vs,
        "against_rule": against_rule,
        "summary": summary(kind, rows, vs, against_rule),
        "trials_added": Repo.trials(ws) - total_before,
        "trials": {s: Repo.trials(ws, s) for s in slugs},
        "trials_before": before,
        "trials_total": Repo.trials(ws),
        "at": dt.datetime.now().isoformat(timespec="seconds"),
    }
    f = _file(ws, name, doc["version"], kind, m)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(rec, ensure_ascii=False), "utf-8")
    tmp.replace(f)
    return rec | {"file": f.name}


def listing(ws: Path) -> list[dict]:
    """The comparisons kept (the latest per version, kind and mode), newest first."""
    out = []
    for f in _dir(ws).glob("*.json"):
        try:
            r = json.loads(f.read_text("utf-8"))
        except (OSError, ValueError):
            continue
        out.append(
            {
                k: r.get(k)
                for k in ("slug", "version", "name", "kind", "mode", "symbols", "summary", "at")
            }
            | {"file": f.name}
        )
    return sorted(out, key=lambda r: r["at"] or "", reverse=True)


def read(ws: Path, file: str) -> dict | None:
    f = _dir(ws) / Path(file).name  # a name inside the folder only
    try:
        return json.loads(f.read_text("utf-8"))
    except (OSError, ValueError):
        return None
