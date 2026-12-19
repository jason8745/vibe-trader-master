"""The research repository (1.0.1): strategy versions, test records, curves and the views
looked at, as files in the research folder. Only this module reads or writes them.

<workspace>/strategies/<slug>/v<N>.json       one version, written once, never changed
<workspace>/strategies/<slug>/results.jsonl   append-only: one line per test or finalize
<workspace>/strategies/<slug>/curves/          the latest equity curve per backtest key
<workspace>/indicators/<name>/v<N>.json       a custom indicator version
<workspace>/.vibe/viewed.jsonl, candidates.jsonl
"""

import datetime as dt
import json
import re
from pathlib import Path

from vibe import experiment as X
from vibe.indicators import BUILTIN
from vibe.workspace import state_dir

SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,40}")


class StrategyError(ValueError):
    pass


def _ind_dir(ws: Path) -> Path:
    return Path(ws) / "indicators"


def indicator_versions(ws: Path) -> dict[str, dict[int, dict]]:
    """name → version → {expr, source, note}; built-ins are v1."""
    out = {k: {1: {"expr": e, "source": s, "note": n}} for k, (e, s, n) in BUILTIN.items()}
    for f in sorted(_ind_dir(ws).glob("*/v*.json")):
        out.setdefault(f.parent.name, {})[int(f.stem[1:])] = json.loads(f.read_text("utf-8"))
    return out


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


def append_result(ws: Path, slug: str, row: dict) -> None:
    with (_dir(ws, slug) / "results.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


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


def curve_path(ws: Path, slug: str, row: dict) -> Path:
    """The equity curve of a backtest record (0.7.0): the latest per version, stock, mode and
    period, so a compare row can show it without running anything. A later backtest of the
    same key overwrites it, so the file names the record it belongs to (read_curve)."""
    name = f"v{row['version']}-{row['symbol']}-{row['mode']}-{row['period']}.json"
    return _dir(ws, slug) / "curves" / name


def write_curve(ws: Path, slug: str, row: dict, curve: dict) -> None:
    """Stores the curve of a backtest record, naming the record (read_curve)."""
    path = curve_path(ws, slug, row)
    curve = {"of": _curve_of(row), "curve": curve}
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


def latest(ws: Path, slug: str, version: int, symbol: str, sample: str) -> dict | None:
    rows = [
        r
        for r in results(ws, slug)
        if r["version"] == version and r["symbol"] == symbol and r["sample"] == sample
    ]
    return rows[-1] if rows else None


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


def write_version(ws: Path, slug: str, doc: dict) -> int:
    """Writes doc as the next version of slug (v1 if new); returns its number."""
    d = _dir(ws, slug)
    d.mkdir(parents=True, exist_ok=True)
    v = (versions(ws, slug) or [0])[-1] + 1
    _write_once(d / f"v{v}.json", doc)
    return v


def write_indicator(ws: Path, name: str, n: int, doc: dict) -> None:
    d = _ind_dir(ws) / name
    d.mkdir(parents=True, exist_ok=True)
    _write_once(d / f"v{n}.json", doc)


def add_candidates(ws: Path, row: dict) -> None:
    """Records how many candidates a fit_stretch compared (finalize reports the total)."""
    with (_vibe(ws) / "candidates.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")
