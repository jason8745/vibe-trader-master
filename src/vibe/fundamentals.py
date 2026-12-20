"""Point-in-time fundamentals (0.6.0, docs/spec.md section 17): monthly revenue from the MOPS
statistics pages and quarterly income statements from its summary query, as formula fields on
the daily bars.

A report is visible on the first trading day strictly after its legal deadline (revenue: the
10th of the next month; quarters: 5/15, 8/14, 11/14 and 3/31 of the next year; a non-trading
deadline moves to the next trading day), and holds until the next report becomes visible. A month the stock has no row for (or a page that is absent) is a gap:
NaN from that month's visibility day until the next report, never the older value held across.

Whole pages are cached next to the price cache (one page lists every company of a market), so
the first stock of a market fills the cache and the rest reuse it. MOPS shows the latest
figures, so a company's later restatement is already in an old page, and a late filer is
visible on the day after the deadline because the backfill reads pages afterwards: small biases.
"""

import datetime as dt
import json
import math
import re
import sys
import threading
import time
import urllib.error
import urllib.request

import numpy as np
import pandas as pd

from vibe import data, market
from vibe.formula import PERIOD_COL, Q_PERIOD_COL

URL = "https://mopsov.twse.com.tw/nas/t21/{mkt}/t21sc03_{roc}_{m}_{f}.html"
FIRST = (2013, 1)  # ROC 102, the first IFRS year
GAP = 3.0  # seconds between requests
RETRY = (10, 30, 90)  # seconds to wait after a network failure or 「查詢過於頻繁」
BUSY = "查詢過於頻繁"
RECENT = 60  # days after a deadline in which an empty page may still be filled: not cached
MARKET = {"TW": "sii", "TWO": "otc"}
REV = ("$rev", "$rev_yoy", "$rev_mom")
QURL = "https://mopsov.twse.com.tw/mops/web/ajax_t163sb04"
QBODY = (
    "encodeURIComponent=1&step=1&firstin=1&off=1&isQuery=Y&TYPEK={mkt}&year={roc}&season={q:02d}"
)
QFIELDS = ("$gm", "$opm", "$eps")
QDUE = {1: (5, 15), 2: (8, 14), 3: (11, 14)}  # the annual report: 3/31 of the next year
QCOLS = {  # our key → the column names it may have (the general-industry table)
    "rev": ("營業收入",),
    "gp": ("營業毛利（毛損）淨額",),
    "op": ("營業利益（損失）",),
    "eps": ("基本每股盈餘（元）",),
}
QTABLE = re.compile(r"<table class='hasBorder'.*?</table>", re.S)
QTH = re.compile(r"<th[^>]*>(.*?)</th>", re.S)
QTR = re.compile(r"<tr class='(?:even|odd)'>(.*?)</tr>", re.S)
QTD = re.compile(r"<td[^>]*>(.*?)</td>", re.S)
ROW = re.compile(
    r"產業別：([^<]*)|<tr align=right><td align=center>([0-9A-Z]+)</td>"
    r"<td align=left>[^<]*</td>(.*?)</tr>",
    re.S,
)
CELL = re.compile(r"<t[dD][^>]*>(.*?)</t[dD]>", re.S)


class FundError(data.DataError):
    """MOPS unreachable, or a refusal (FundRefused)."""


class FundRefused(FundError):
    """A stock fundamentals do not apply to: an ETF, a financial company, not listed."""


# Pages -----------------------------------------------------------------------------------------


def _dir():
    return data.cache_dir() / "mops"


def _num(s: str) -> float:
    s = re.sub(r"<[^>]+>|&nbsp;|[\s,]", "", s)
    try:
        return float(s)
    except ValueError:
        return math.nan  # 不適用 and the like


def parse(raw: bytes) -> dict[str, dict]:
    """code → {industry, rev, prev, last} (thousand NTD: this month, last month, the same month
    last year). An absent page has no rows."""
    out, industry = {}, ""
    for m in ROW.finditer(raw.decode("cp950", errors="replace")):
        if m[1] is not None:
            industry = m[1]
            continue
        cells = CELL.findall(m[3])
        if len(cells) < 3:
            continue
        out[m[2]] = {"industry": industry} | dict(
            zip(("rev", "prev", "last"), map(_num, cells[:3]), strict=True)
        )
    return out


def parse_q(raw: bytes) -> dict[str, dict]:
    """code → {rev, gp, op, eps}, year to date (thousand NTD; EPS in NTD), from the tables that
    have the column; a company in a table without gross profit (banks, holding companies) gets
    NaN there."""
    out = {}
    for t in QTABLE.findall(raw.decode("utf-8", errors="replace")):
        head = [re.sub(r"<[^>]+>|\s", "", h) for h in QTH.findall(t)]
        at = {
            k: next((head.index(n) for n in names if n in head), None) for k, names in QCOLS.items()
        }
        for tr in QTR.findall(t):
            cells = [re.sub(r"<[^>]+>|\s", "", c) for c in QTD.findall(tr)]
            if len(cells) == len(head):
                out[cells[0]] = {
                    k: math.nan if i is None else _num(cells[i]) for k, i in at.items()
                }
    return out


_last = [0.0]
fetched = [0]  # pages downloaded by this process
uncached = [0]  # recent empty pages fetched but not cached


def _get(url: str, body: str | None = None) -> bytes:
    """One request, at least GAP seconds after the last; retried with backoff on a network
    failure or 「查詢過於頻繁」. An HTTP 404 is an absent page (b"")."""
    for wait in (*RETRY, None):
        time.sleep(max(0.0, _last[0] + GAP - time.monotonic()))
        try:
            req = urllib.request.Request(
                url, data=body.encode() if body else None, headers={"User-Agent": "Mozilla/5.0"}
            )
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            _last[0] = time.monotonic()
            if e.code == 404:
                return b""
            err = f"HTTP {e.code}"
        except OSError as e:
            _last[0] = time.monotonic()
            err = str(e)
        else:
            _last[0] = time.monotonic()
            if BUSY.encode() not in raw and BUSY not in raw.decode("cp950", errors="replace"):
                return raw
            err = BUSY
        if wait is None:
            where = f"{url}?{body}" if body else url
            raise FundError(f"無法取得公開資訊觀測站的資料（{err}）：{where}")
        time.sleep(wait)
    raise AssertionError  # unreachable


def page(mkt: str, y: int, m: int, f: int, offline: bool = False) -> bytes | None:
    """A whole revenue page, cached. offline: None when it is not cached (the dashboard never
    fetches). A page without rows (absent, or not yet produced) whose deadline is less than
    RECENT days ago is not cached, so a later call fetches it again; an older empty page is."""
    return _cached(
        _dir() / "t21" / f"{mkt}_{y - 1911}_{m}_{f}.html",
        lambda: _get(URL.format(mkt=mkt, roc=y - 1911, m=m, f=f)),
        parse,
        deadline(y, m),
        offline,
        f"月營收頁面：{mkt} {y - 1911} 年 {m} 月",
    )


def qpage(mkt: str, y: int, q: int, offline: bool = False) -> bytes | None:
    """A whole quarterly summary page (every company of the market), cached as page() is."""
    return _cached(
        _dir() / "t163" / f"{mkt}_{y - 1911}_{q}.html",
        lambda: _get(QURL, QBODY.format(mkt=mkt, roc=y - 1911, q=q)),
        parse_q,
        qdeadline(y, q),
        offline,
        f"季財報頁面：{mkt} {y - 1911} 年第 {q} 季",
    )


def _cached(path, fetch, rows, due: dt.date, offline: bool, what: str) -> bytes | None:
    if path.exists():
        return path.read_bytes()
    if offline:
        return None
    print(f"下載{what}", file=sys.stderr, flush=True)
    raw = fetch()
    fetched[0] += 1
    today = dt.datetime.now(data.TAIPEI).date()
    if not rows(raw) and (today - due).days < RECENT:
        uncached[0] += 1
        return raw
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")
    tmp.write_bytes(raw)
    tmp.replace(path)
    return raw


# Report months and visibility ------------------------------------------------------------------


def _next(y: int, m: int) -> tuple[int, int]:
    return (y + 1, 1) if m == 12 else (y, m + 1)


def deadline(y: int, m: int) -> dt.date:
    """The legal deadline of month (y, m)'s revenue: the 10th of the next month (calendar)."""
    ny, nm = _next(y, m)
    return dt.date(ny, nm, 10)


def visible_at(index: pd.DatetimeIndex, day: dt.date) -> int:
    """The bar a report with deadline `day` becomes visible on: the deadline moves to the first
    trading day on or after it, and the report is visible on the next trading day. len(index)
    when that bar is not in the index yet."""
    return min(len(index), int(index.searchsorted(pd.Timestamp(day))) + 1)


def months(today: dt.date) -> list[tuple[int, int]]:
    """Every report month from FIRST whose deadline has passed."""
    out, ym = [], FIRST
    while deadline(*ym) < today:
        out.append(ym)
        ym = _next(*ym)
    return out


def qdeadline(y: int, q: int) -> dt.date:
    """The legal deadline of quarter (y, q): 5/15, 8/14, 11/14, and 3/31 of the next year."""
    return dt.date(y + 1, 3, 31) if q == 4 else dt.date(y, *QDUE[q])


def quarters(today: dt.date) -> list[tuple[int, int]]:
    """Every quarter from FIRST whose deadline has passed."""
    out, yq = [], (FIRST[0], 1)
    while qdeadline(*yq) < today:
        out.append(yq)
        yq = (yq[0] + 1, 1) if yq[1] == 4 else (yq[0], yq[1] + 1)
    return out


def _where_path():
    return _dir() / "where.json"


_memo: dict = {}


def monthly(symbol: str, offline: bool = False) -> tuple[dict, list]:
    """monthly_pages, remembered (see _remember)."""
    return _remember("t21", symbol, offline, monthly_pages)


def quarterly(symbol: str, offline: bool = False) -> tuple[dict, list]:
    """quarterly_pages, remembered (see _remember)."""
    return _remember("t163", symbol, offline, quarterly_pages)


def _remember(sub: str, symbol: str, offline: bool, fn):
    """fn's result, remembered while no page was added (cached pages never change). An online
    run that left a recent empty page uncached is not remembered, so the next one fetches it."""
    if offline:  # the dashboard reads the cache only: never waits for a download
        return _remember_locked(sub, symbol, offline, fn)
    with _lock:  # one download at a time: show's background thread and a tool may overlap
        return _remember_locked(sub, symbol, offline, fn)


_lock = threading.RLock()


def _remember_locked(sub: str, symbol: str, offline: bool, fn):
    d = _dir() / sub
    today = dt.datetime.now(data.TAIPEI).date()
    pages = len(list(d.glob("*.html"))) if d.exists() else 0
    key = (str(d), symbol.upper(), offline, today, pages)
    if key in _memo:
        return _memo[key]
    before = uncached[0]
    got = fn(symbol, offline)
    if uncached[0] == before:
        _memo[key] = got
    return got


def monthly_pages(symbol: str, offline: bool = False) -> tuple[dict, list]:
    """(report month → {rev, prev, last}, the month list) for a listed stock. Newest first: the
    stock's page (_0 domestic, _1 foreign) is found once and remembered; a month it is missing
    from is looked for on the other page before it counts as a gap. ETFs and financial
    companies are refused."""
    code, _, sfx = symbol.upper().partition(".")
    if sfx not in MARKET:
        raise FundRefused(f"{symbol} 不是上市或上櫃股票，沒有月營收資料。")
    if code.startswith("00"):
        raise FundRefused(f"{symbol} 是 ETF，沒有月營收與財報；請勿在 ETF 上使用基本面欄位。")
    mkt, todo = MARKET[sfx], months(dt.datetime.now(data.TAIPEI).date())
    try:
        where = json.loads(_where_path().read_text("utf-8"))
    except (OSError, ValueError):
        where = {}
    first = where.get(f"{mkt}:{code}", 0)
    out, checked = {}, False
    for y, m in reversed(todo):
        for f in (first, 1 - first):
            raw = page(mkt, y, m, f, offline)
            row = parse(raw).get(code) if raw else None
            if row is None:
                continue
            if not checked:
                if "金融" in row["industry"]:
                    raise FundRefused(
                        f"{symbol} 屬金融保險業，營收與毛利率的定義不同於一般公司，"
                        "不提供基本面欄位。"
                    )
                checked = True
            if f != first or f"{mkt}:{code}" not in where:
                first = f
                where[f"{mkt}:{code}"] = f
                _where_path().parent.mkdir(parents=True, exist_ok=True)
                _where_path().write_text(json.dumps(where), "utf-8")
            out[(y, m)] = row
            break
    return out, todo


def quarterly_pages(symbol: str, offline: bool = False) -> tuple[dict, list]:
    """(quarter → {gm, opm, eps} of that quarter alone, the quarter list). The pages are year to
    date: a single quarter is Q1, H1 − Q1, 9M − H1 and annual − 9M, so a quarter whose previous
    one is missing is missing too. gm and opm in percent points; Q4 EPS is approximate (the
    share count changes over the year). The revenue check runs first: ETFs and financial
    companies are refused the same way."""
    monthly(symbol, offline)
    code, _, sfx = symbol.upper().partition(".")
    mkt, todo = MARKET[sfx], quarters(dt.datetime.now(data.TAIPEI).date())
    ytd = {}
    for y, q in todo:
        raw = qpage(mkt, y, q, offline)
        if row := (parse_q(raw).get(code) if raw else None):
            ytd[(y, q)] = row
    out = {}
    for (y, q), r in ytd.items():
        prev = None if q == 1 else ytd.get((y, q - 1))
        if q > 1 and prev is None:
            continue
        one = r if q == 1 else {k: r[k] - prev[k] for k in r}
        out[(y, q)] = {
            "gm": _ratio(one["gp"], one["rev"]),
            "opm": _ratio(one["op"], one["rev"]),
            "eps": one["eps"],
        }
    return out, todo


def _ratio(a: float, b: float) -> float:
    return a / b * 100 if b and not math.isnan(a) and not math.isnan(b) else math.nan


# On the daily bars -----------------------------------------------------------------------------


def _pct(a: float, b: float) -> float:
    return (a / b - 1) * 100 if b and not math.isnan(b) and not math.isnan(a) else math.nan


def _rev_values(rows: dict) -> dict:
    return {
        ym: {
            "rev": r["rev"],
            "rev_yoy": _pct(r["rev"], r["last"]),
            "rev_mom": _pct(r["rev"], r["prev"]),
        }
        for ym, r in rows.items()
    }


def _step(index, todo, vals: dict, names, due, pnum, pcol) -> tuple[pd.DataFrame, dict]:
    """Every period of todo stepped in at its visibility bar (a missing one as NaN), the period
    number in pcol, and the report table per field for Rpt."""
    n = len(index)
    cols = {k: np.full(n, np.nan) for k in (*names, pcol)}
    table = {k: {} for k in names}
    for key in todo:
        v, p, i = (
            vals.get(key) or dict.fromkeys(names, math.nan),
            pnum(*key),
            visible_at(index, due(*key)),
        )
        for k in names:
            table[k][p] = v[k]
            cols[k][i:] = v[k]
        cols[pcol][i:] = p
    return pd.DataFrame(cols, index=index), table


def revenue(bars: pd.DataFrame, rows: dict, todo: list) -> tuple[pd.DataFrame, dict]:
    """Columns rev, rev_yoy, rev_mom and rev_p on bars' index, and the report table per field."""
    return _step(
        bars.index,
        todo,
        _rev_values(rows),
        ("rev", "rev_yoy", "rev_mom"),
        deadline,
        lambda y, m: y * 12 + m - 1,
        PERIOD_COL,
    )


def financials(bars: pd.DataFrame, rows: dict, todo: list) -> tuple[pd.DataFrame, dict]:
    """Columns gm, opm, eps and q_p on bars' index, and the report table per field."""
    return _step(
        bars.index,
        todo,
        rows,
        ("gm", "opm", "eps"),
        qdeadline,
        lambda y, q: y * 4 + q - 1,
        Q_PERIOD_COL,
    )


def missing(rows: dict, todo: list) -> int:
    """Periods without a report between the stock's first and last report."""
    have = [i for i, ym in enumerate(todo) if ym in rows]
    return have[-1] - have[0] + 1 - len(have) if have else 0


def attach(
    bars: pd.DataFrame, symbol: str, offline: bool = False, fields=None
) -> tuple[pd.DataFrame, dict]:
    """bars with the columns of the fields' groups (revenue, quarters; all when fields is None),
    and {"missing": {"rev": months, "q": quarters}} for the groups attached. The report tables
    ride in bars.attrs["fund"] for Rpt (a report n periods back is visible before the current
    one)."""
    fields = set(REV + QFIELDS) if fields is None else set(fields)
    out, table, gone = bars, {}, {}
    for group, names, load, build in (
        ("rev", REV, market.source.monthly, revenue),
        ("q", QFIELDS, market.source.quarterly, financials),
    ):
        if fields & set(names):
            rows, todo = load(symbol, offline)
            cols, t = build(bars, rows, todo)
            out, table, gone[group] = out.join(cols), table | t, missing(rows, todo)
    out.attrs = {**bars.attrs, "fund": table}
    return out, {"missing": gone}


def reports(index: pd.DatetimeIndex, rows: dict, todo: list) -> tuple[list[dict], list]:
    """The revenue reports visible within index, each {period, i, vis, missing, rev, yoy, mom}:
    see _reports."""
    vals = {
        ym: {"rev": v["rev"], "yoy": v["rev_yoy"], "mom": v["rev_mom"]}
        for ym, v in _rev_values(rows).items()
    }
    return _reports(index, todo, vals, deadline, lambda y, m: f"{y}-{m:02d}", ("rev", "yoy", "mom"))


def qreports(index: pd.DatetimeIndex, rows: dict, todo: list) -> tuple[list[dict], list]:
    """The quarterly reports visible within index, each {period, i, vis, missing, gm, opm, eps,
    and d_gm, d_opm, d_eps: the change from the quarter before (QoQ)}: see _reports."""
    vals = {}
    for (y, q), v in rows.items():
        before = rows.get((y - 1, 4) if q == 1 else (y, q - 1))
        vals[(y, q)] = v | {
            f"d_{k}": v[k] - before[k] if before else math.nan for k in ("gm", "opm", "eps")
        }
    names = ("gm", "opm", "eps", "d_gm", "d_opm", "d_eps")
    return _reports(index, todo, vals, qdeadline, lambda y, q: f"{y}Q{q}", names)


def _reports(index, todo, vals, due, label, names) -> tuple[list[dict], list]:
    """The reports visible within index, in order, each {period, i (its visibility bar), vis,
    missing, and the values}, and per bar the position of the latest visible one (None before
    the first). A missing period is an item too: from its visibility bar on there is no value.
    Items before the stock's first report are dropped: not a gap."""
    n, items = len(index), []
    at = np.full(n, -1)
    for key in todo:
        i = visible_at(index, due(*key))
        if i >= n:
            continue
        v = vals.get(key)
        items.append(
            {
                "period": label(*key),
                "i": i,
                "vis": index[i].date().isoformat(),
                "missing": v is None,
            }
            | {k: v[k] if v else None for k in names}
        )
        at[i:] = len(items) - 1
    first = next((k for k, x in enumerate(items) if not x["missing"]), None)
    if first is None:
        return [], [None] * n
    lo = items[first]["i"]  # before the stock's first report: nothing, not a gap
    items = items[first:]
    return items, [None if t < lo else int(at[t]) - first for t in range(n)]


def for_symbol(symbol: str, index: pd.DatetimeIndex, offline: bool = True) -> dict | None:
    """{"rev": (items, at) or None, "q": (items, at) or None} for a stock (reports(), qreports()),
    or None for one without fundamentals (an ETF, a financial company, nothing cached)."""
    try:
        out = {
            "rev": reports(index, *market.source.monthly(symbol, offline)),
            "q": qreports(index, *market.source.quarterly(symbol, offline)),
        }
    except FundRefused:
        return None
    out = {k: v if v[0] else None for k, v in out.items()}
    return out if out["rev"] or out["q"] else None


def _p(x) -> str:
    return "—" if x is None or math.isnan(x) else f"{x:.2f}%"


def _d(x, unit: str, d: int = 2) -> str:
    return "—" if x is None or math.isnan(x) else f"{x:+.{d}f}{unit}"


def qreport_text(x: dict) -> str:
    """One quarterly report in words, with the day it became visible and the QoQ changes."""
    if x["missing"]:
        return f"財報 {x['period']}：未取得（{x['vis']} 起無資料）"
    eps = "—" if math.isnan(x["eps"]) else f"{x['eps']:.2f} 元"
    return (
        f"財報 {x['period']}（{x['vis']} 起可見）：毛利率 {_p(x['gm'])}（QoQ {_d(x['d_gm'], ' 個百分點')}），"
        f"營益率 {_p(x['opm'])}（QoQ {_d(x['d_opm'], ' 個百分點')}），"
        f"EPS {eps}（QoQ {_d(x['d_eps'], ' 元')}）"
    )


def report_text(x: dict) -> str:
    """One revenue report in words, with the day it became visible."""
    if x["missing"]:
        return f"營收 {x['period']}：未取得（{x['vis']} 起無資料）"
    rev = "—" if math.isnan(x["rev"]) else f"{x['rev'] / 1e5:,.2f} 億元"
    return f"營收 {x['period']}（{x['vis']} 起可見）：{rev}，YoY {_p(x['yoy'])}，MoM {_p(x['mom'])}"
