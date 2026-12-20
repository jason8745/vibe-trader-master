"""MCP tools over stdio. Every number in a tool result is computed here, never by the model.

Blind testing was removed in 0.3.0: every mark is an after-the-fact judgement, and nothing
records what the user has seen. The look-ahead rules for the program and the reviewer stay.
"""

import datetime as dt
import os
import threading
import time
import webbrowser

from mcp.server import MCPServer

from vibe import __version__, data, factors, machine, market, store, workspace
from vibe import experiment as X
from vibe import repository as Repo
from vibe.fmt import num, pct
from vibe.patterns.wyckoff import WYCKOFF
from vibe.text import (  # noqa: F401  (also the module's own names, as before)
    CIRCLED,
    LABEL_ROWS,
    MODE_WORD,
    PERIOD_WORD,
    SHOW_TRADES,
    _applicability_text,
    _backtest_text,
    _compare_text,
    _fund_legs,
    _fund_line,
    _hit,
    _mark_line,
    _name,
    _pattern_table,
    _phase_text,
    _pp,
    _ranges_text,
    _signal_text,
    _spans_of,
    _spans_text,
    _step_text,
)

INSTRUCTIONS = """Taiwan stock strategy research: the user describes or links a strategy, Claude
writes it as a local, versioned strategy, tests it against the hindsight answer key and shows it
on the dashboard; every change is a new version. The user may not be an engineer.

At the start of every conversation, before any other vibe tool, call get_research_guide and
follow it exactly: it covers the research folder (ask before creating it), the research workflow, handling the user's marks, the glossary of quantitative
terms, number rules and formal written Chinese.

Always reply to the user in formal written Traditional Chinese (繁體中文書面語), including
verdicts and table headings, even though these instructions and the tool descriptions are in
English."""


server = MCPServer("vibe", instructions=INSTRUCTIONS)
# The dashboard tab each tool brings forward (0.5.0); a user's click holds until it changes.
TABS = {
    **dict.fromkeys(("show", "annotate", "label", "describe", "diagnose"), "chart"),
    **dict.fromkeys(
        ("apply_strategy", "save_strategy", "finalize_strategy", "fit_stretch"), "strategy"
    ),
    "backtest": "backtest",
    "compare": "compare",
    **dict.fromkeys(("add_mark", "resolve_marks"), "log"),
}


# Other tabs an action also updates: they get a dot while the action's own tab is selected.
ALSO = {
    **dict.fromkeys(
        ("apply_strategy", "save_strategy", "finalize_strategy", "add_mark"), ("chart",)
    ),
    "backtest": ("strategy",),
}


def _tab(tool: str) -> None:
    from vibe import viewer

    viewer.set_tab(_ws(), TABS[tool], ALSO.get(tool, ()))


def _ws():
    return workspace.path()


@server.tool()
def get_research_guide() -> str:
    """The research guide: workflow, glossary and rules. Call this first in every
    conversation, before any other vibe tool, and follow it."""
    return workspace.guide()


@server.tool()
def open_workspace(folder: str = "") -> str:
    """Create (if needed) and select the research folder that holds marks and experiments.

    folder: a path such as ~/Documents/vibe-research; empty keeps the folder shown by
    get_research_guide. Only call this after the user has agreed to the folder."""
    return workspace.open_workspace(folder)


@server.tool()
def search_stock(query: str) -> str:
    """Find Taiwan stocks and ETFs by code or Chinese name, e.g. "台積電" or "2330"."""
    hits = data.search_stock(query)
    if not hits:
        return f"查無符合「{query}」的上市櫃股票或 ETF。"
    kind = {"stock": "股票", "etf": "ETF"}
    market = {"TWSE": "上市", "TPEx": "上櫃"}
    lines = ["| 代號 | 名稱 | 市場 | 類別 |", "|---|---|---|---|"]
    lines += [
        f"| {h['symbol']} | {h['name']} | {market[h['market']]} | {kind[h['kind']]} |" for h in hits
    ]
    return "\n".join(lines)


@server.tool()
def list_factors(wyckoff: bool = False) -> str:
    """The factor catalog (id, theme, plain description, columns, warm-up bars, parameters the
    state machine supplies). wyckoff=true adds the Wyckoff pattern's definition: per event, its
    video quote and time, and its conditions with their params keys, thresholds and whether each
    is required (★; the others only change the confidence). Reference data only."""
    return factors.catalog() + ("\n\n" + _pattern_table() if wyckoff else "")


def _load(symbol, start, end):
    symbol = symbol.strip().upper()
    bars = market.source.bars(symbol, start, end)
    return symbol, bars, machine.run(bars, WYCKOFF, symbol)


@server.tool()
def label(symbol: str, start: str, end: str, params: dict | None = None) -> str:
    """Label one stock with the Wyckoff state machine: events (date, confirmation date,
    confidence), trading ranges, phases, and institutional net buying in each range. One
    optional lens, never the frame of an answer: call it only when the user asks for Wyckoff or
    when it adds judgment the numbers (describe, diagnose) do not give. Refused when the
    pattern does not apply (only the reasons and numbers are returned).
    params overrides thresholds, e.g. {"SC.vol_ratio20": 2.5}."""
    if msg := workspace.missing():
        return msg
    try:
        symbol = symbol.strip().upper()
        bars = market.source.bars(symbol, start, end)
        lab = machine.run(bars, WYCKOFF, symbol, params)
    except (data.DataError, ValueError) as e:
        return f"錯誤：{e}"
    a = X.applicability(bars, lab)
    if a["verdict"] == "不適用":
        return _applicability_text(symbol, a) + "\n\n不適用：不標記事件。"
    from vibe import viewer

    try:
        viewer.set_wyckoff(_ws(), data.resolve_symbol(symbol), True)
    except data.DataError:
        pass  # the overlay may now be drawn for this stock
    last = bars.index[-1].date().isoformat()
    names = {e.code: e.name for e in WYCKOFF.events}
    span = lab.spans[-1]
    days = len(bars.loc[span.start : span.end])
    out = [
        _applicability_text(symbol, a),
        "",
        f"{_name(symbol)} 目前位於{span.state}，第 {days} 個交易日（資料迄日 {last}）。",
        "",
        "| 日期 | 事件 | 確認日 | 狀態（前 → 後） | 信心 | 未通過的條件 |",
        "|---|---|---|---|---:|---|",
    ]
    counts = {}
    for e in lab.events:
        counts[e.code] = counts.get(e.code, 0) + 1
    out[-2:-2] = [
        f"事件共 {len(lab.events)} 個："
        + ("、".join(f"{c} {names[c]} {n} 個" for c, n in counts.items()) or "無")
        + f"；下表列最近 {min(len(lab.events), LABEL_ROWS)} 個，全部見 dashboard。",
        "",
    ]
    for e in lab.events[-LABEL_ROWS:]:
        miss = "、".join(c["factor"] for c in e.conditions if not c["passed"]) or "—"
        code = f"{e.code} {names[e.code]}" + (f"（至 {e.end}）" if e.end else "")
        out.append(
            f"| {e.date} | {code} | {e.confirmed_on} | {e.state_before} → {e.state_after} "
            f"| {e.confidence:.2f} | {miss} |"
        )
    if not lab.events:
        out.append("| — | 期間內沒有事件 | | | | |")
    spans = _spans_text(lab)
    out += [
        "",
        _ranges_text(symbol, bars, lab, last),
        "",
        f"階段（最近 {min(len(spans), LABEL_ROWS)} 段）：",
        *spans[-LABEL_ROWS:],
    ]
    if lab.premise_exits:
        out += ["", "前提失效（未經派發／吸籌事件即轉換階段；不是事件，不計入命中率）："]
        out += [
            f"- {x['date']}：{x['from']} → {x['to']}（{x['reason']}）" for x in lab.premise_exits
        ]
    _tab("label")
    return "\n".join(out)


@server.tool()
def add_mark(symbol: str, date: str, kind: str, code: str, quote: str) -> str:
    """Record a mark the user stated in the conversation, after the user has confirmed the
    structured version. kind: is (this is the event `code`), is_not (the event `code` here is
    wrong), action (code buy or sell). quote: the user's own words."""
    if msg := workspace.missing():
        return msg
    codes = tuple(e.code for e in WYCKOFF.events)
    try:
        m = store.add_mark(_ws(), symbol, date, kind, code, quote, "chat", codes=codes)
    except store.MarkError as e:
        return f"標記未寫入：{e}"
    _tab("add_mark")
    return "已寫入標記（待討論）：\n" + _mark_line(m)


@server.tool()
def list_marks(symbol: str | None = None, status: str | None = None) -> str:
    """The user's marks, optionally for one stock and/or one status (pending or discussed)."""
    if msg := workspace.missing():
        return msg
    if status not in (None, "pending", "discussed"):
        return "status 須為 pending 或 discussed。"
    marks = store.list_marks(_ws(), symbol=symbol, status=status)
    if not marks:
        return "沒有符合條件的標記。"
    return "\n".join(_mark_line(m) for m in marks)


@server.tool()
def remove_mark(mark_id: int) -> str:
    """Delete one mark, only when the user asks for it."""
    if msg := workspace.missing():
        return msg
    return (
        f"已刪除標記 #{mark_id}。"
        if store.remove_mark(_ws(), mark_id)
        else f"查無標記 #{mark_id}。"
    )


@server.tool()
def resolve_marks(ids: list[int], outcome: str) -> str:
    """Mark pending marks as discussed, only after discussing them with the user and the user
    has confirmed what to do. outcome: one formal sentence, e.g. 「已將 Spring 量比門檻由 1.5 倍
    調整為 2 倍」 or 「維持原定義」."""
    if msg := workspace.missing():
        return msg
    try:
        done = store.resolve_marks(_ws(), ids, outcome)
    except store.MarkError as e:
        return f"未處理：{e}"
    _tab("resolve_marks")
    return "已處理：\n" + "\n".join(_mark_line(m) for m in done)


VIEWER_PORT = int(os.environ.get("VIBE_VIEWER_PORT", "8770"))


def _dashboard(port: int) -> str:
    from vibe import viewer

    line = f"dashboard：http://127.0.0.1:{port}/"
    if port != VIEWER_PORT and (other := viewer.other_version(VIEWER_PORT)):
        line += (
            f"\nport {VIEWER_PORT} 已有 vibe {other} 的 dashboard（本 session 為 {__version__}），"
            f"已改用 port {port}。若不再需要另一個版本，請關閉該 Claude Code session。"
        )
    return line


@server.tool()
def show(
    symbol: str,
    start: str = "2015-01-01",
    end: str = "",
    params: dict | None = None,
    layers: list[str] | None = None,
    markers: list[str] | None = None,
    open: bool = False,
) -> str:
    """Show one stock on the dashboard (always the same URL; it redraws within a second or two).
    symbol may be a bare code ("2308"): the market suffix is looked up. A new research folder
    starts with candles only; a strategy appears once apply_strategy or save_strategy draws it
    (a signal strategy as points, a phase strategy as the band). Another stock starts clean: no
    strategy, markers or Wyckoff overlay carry over. markers: marker strategy slugs to draw (at most 6 rules in all; [] clears
    them, omitted keeps them); only when they back a point being made. layers add review
    (審查層), chips (法人籌碼) and ranges (交易區間與量分布 of the Wyckoff component, only after
    label was called in this analysis and is cited); none by default. Show only what the answer
    explains; point at bars with annotate. params: Wyckoff thresholds for the Wyckoff
    component's event points, e.g. {"BC.variant": "bearish_low"}; a wrong key is refused without
    changing the page. open=true also opens the page in the default browser (the first time;
    desktop only)."""
    if msg := workspace.missing():
        return msg
    from vibe import viewer
    from vibe.viewer.payload import option_labels

    try:
        # the Wyckoff overlay lives in view.json: label turns it on, another stock, an annotate
        # with replace or a new server process turns it off
        view = viewer.write_view(
            _ws(),
            symbol,
            start,
            end or dt.date.today().isoformat(),
            params,
            layers,
            markers=viewer.KEEP if markers is None else markers,
        )
        port = viewer.ensure_running(_ws(), VIEWER_PORT)
    except ValueError as e:
        return f"錯誤：{e}（dashboard 維持原狀）"
    except OSError as e:
        return f"錯誤：dashboard 無法啟動（{e}）。"

    parts = [f"已顯示 {_name(view['symbol'])}，{view['start']} 至 {view['end']}"]
    st = view.get("strategy")
    if st:
        doc = Repo.load(_ws(), st["slug"], st["version"])
        parts.append(f"策略：{doc['name']} v{st['version']}")
    else:
        parts.append("尚未套用策略（畫面只有 K 線）")
    if view.get("markers"):
        names = [Repo.load(_ws(), m)["name"] for m in view["markers"]]
        parts.append(f"標記：{'、'.join(names)}")
    if view["layers"]:
        parts.append(f"圖層：{'、'.join(viewer.LAYERS[k] for k in view['layers'])}")
    if view["params"]:
        parts.append(f"威科夫參數：{'、'.join(option_labels(view['params']))}")
    parts += _fund_prefetch(view["symbol"])
    _tab("show")
    head = _dashboard(port)
    if open:
        opened = webbrowser.open(f"http://127.0.0.1:{port}/")
        head += "\n" + (
            "已在預設瀏覽器開啟。" if opened else "無法自動開啟瀏覽器，請手動開啟此連結。"
        )
    return f"{head}\n" + "；".join(parts) + "。"


PREFETCH_WAIT = 20.0  # seconds show waits for the MOPS pages before answering without them
_prefetch: dict[str, tuple] = {}  # symbol → (thread, result box) of a download still running


def _fund_prefetch(symbol: str) -> list[str]:
    """Fills the revenue page cache for the 營收 pane (the dashboard reads the cache only). The
    first stock of a market downloads about two hundred pages (minutes), so the download runs
    in a thread: show waits PREFETCH_WAIT seconds, then answers, and the page redraws when the
    pages are in. An ETF or a financial company has no pane and no line."""
    job = _prefetch.get(symbol)
    if job is None or not job[0].is_alive():
        box: dict = {}
        job = (threading.Thread(target=_fund_fetch, args=(symbol, box, _ws()), daemon=True), box)
        _prefetch[symbol] = job
        job[0].start()
    job[0].join(PREFETCH_WAIT)
    if job[0].is_alive():
        return [
            "公開資訊觀測站的資料下載中（第一次查詢一個市場約需十多分鐘）；完成前營收與獲利率"
            "窗格不顯示，完成後 dashboard 會自動補上，快取供之後所有股票共用"
        ]
    _prefetch.pop(symbol, None)
    return job[1]["lines"]


def _fund_fetch(symbol: str, box: dict, ws) -> None:
    from vibe import fundamentals as Fd
    from vibe import viewer

    t0, before = time.monotonic(), Fd.fetched[0]
    try:
        rows, todo = market.source.monthly(symbol)
        qrows, qtodo = market.source.quarterly(symbol)
    except Fd.FundRefused:
        box["lines"] = []
    except Fd.FundError as e:
        box["lines"] = [f"基本面資料暫時無法取得，營收與獲利率窗格不顯示（{e}）"]
    else:
        out = []
        if n := Fd.fetched[0] - before:
            out.append(f"下載公開資訊觀測站頁面 {n} 頁（快取供之後所有股票共用）")
        if m := Fd.missing(rows, todo):
            out.append(f"月營收缺 {m} 個月（窗格留白）")
        if m := Fd.missing(qrows, qtodo):
            out.append(f"季財報缺 {m} 季（窗格留白）")
        box["lines"] = out
    if time.monotonic() - t0 >= PREFETCH_WAIT:  # show has answered without the panes
        viewer.touch(ws)


# Strategies (0.4.0, docs/spec.md section 16) ----------------------------------------------------


def _result_text(slug: str, row: dict, ins: dict | None = None) -> str:
    """Totals only: no leg dates, no per-event dates."""
    from vibe import strategies as S

    doc = Repo.load(_ws(), slug, row["version"])
    head = f"〈{slug}〉v{row['version']}（{doc['name']}）・{_name(row['symbol'])}"
    res = row["result"]
    if "markers" in res:
        return "\n".join(
            [head + f"・標記（不評分、不計入試驗；全期 {row['start']} 至 {row['end']}）"]
            + [
                f"- {m['rule']}（點）：{m['count']} 次"
                if m["style"] == "point"
                else f"- {m['rule']}（帶）：{m['bars']} 根、{m['count']} 段"
                for m in res["markers"]
            ]
        )
    sample = (
        f"樣本外（{row['oos_start']} 至 {row['end']}）"
        if row["sample"] == "out"
        else f"樣本內（{row['start']} 至 {row['end']}）"
    )
    out = [head]
    if "phase" in res:
        out += _phase_text(res["phase"], sample)
    else:
        out += _signal_text(res["signals"], sample)
        ins_agg = S.aggregate((ins or row)["result"]["signals"])
        out_agg = S.aggregate(res["signals"]) if row["sample"] == "out" else None
        mark = S.badge(ins_agg, out_agg, bool(row.get("viewed")))
        luck = (
            f"（{S.LUCK}：{S.LUCK_TIP}）"
            if row["trials"] > 1
            and mark
            in (
                "樣本內有優勢（未定稿）",
                "樣本內反向",
            )
            else ""
        )
        out.append(f"可信度：{mark}{luck}")
        out.append(f"分列依據：{res['split']}。")
    tried = f"已試 {row['trials']} 次；研究資料夾累計 {row['trials_total']} 次"
    if row["sample"] == "out":  # only a finalize names the candidates compared
        tried += f"；另比較過 {row.get('candidates', Repo.candidates(_ws()))} 個候選"
    out.append(tried + "。")
    out += row.get("notes", [])
    out += _fund_line(row)
    out.append("標準答案為事後 20% 波段（固定）；只回報彙總數字。資料起日固定為 2015-01-01。")
    return "\n".join(out)


def _view_now():
    from vibe import viewer

    view = viewer.read_view(_ws())
    if not view.get("symbol"):
        raise ValueError("請先說要看哪一檔股票（show）。")
    return view


def _split(view):
    p = view.get("phase")
    return (p["slug"], p["version"]) if p else None


def _test_and_show(slug: str, version: int, verb: str) -> str:
    from vibe import strategies as S
    from vibe import viewer

    view = _view_now()
    doc = Repo.load(_ws(), slug, version)
    phase_ref = {"slug": slug, "version": version} if doc["kind"] == "phase" else KEEP_PHASE
    today = dt.date.today().isoformat()
    if doc["kind"] == "marker":
        markers = [m for m in view.get("markers", []) if m != slug] + [slug]
        row = S.test(_ws(), slug, version, view["symbol"], today)
        viewer.write_view(
            _ws(),
            view["symbol"],
            view["start"],
            view["end"],
            view.get("params"),
            view.get("layers"),
            markers=markers,
        )
        return _result_text(slug, row)
    split = None if doc["kind"] == "phase" else _split(view)
    row = S.test(_ws(), slug, version, view["symbol"], today, split=split)
    kwargs = {"strategy": {"slug": slug, "version": version}}
    if phase_ref is not KEEP_PHASE:
        kwargs["phase"] = phase_ref
    viewer.write_view(
        _ws(),
        view["symbol"],
        view["start"],
        view["end"],
        view.get("params"),
        view.get("layers"),
        **kwargs,
    )
    return _result_text(slug, row)


KEEP_PHASE = object()


@server.tool()
def list_strategies() -> str:
    """The starter strategies (copied as the research folder's own v1 when applied), the
    research folder's strategies with their versions, and the indicator names a formula can use
    (built-in and the folder's own)."""
    if msg := workspace.missing():
        return msg
    from vibe import strategies as S

    kind = {"phase": "階段類", "signal": "訊號類", "marker": "標記類"}
    out = ["初始策略："] + [f"- {x['key']}：{x['name']}（{kind[x['kind']]}）" for x in S.starters()]
    mine = Repo.list_strategies(_ws())
    out += ["", "研究資料夾的策略："] + (
        [
            f"- {x['slug']}：{x['name']}（{kind[x['kind']]}），版本 {'、'.join(f'v{v}' for v in x['versions'])}"
            for x in mine
        ]
        or ["- 尚無"]
    )
    from vibe.indicators import BUILTIN

    custom = [k for k in Repo.indicator_versions(_ws()) if k not in BUILTIN]
    out += ["", "公式可直接以名稱引用的指標（內建）：" + "、".join(BUILTIN)]
    out += ["研究資料夾的自訂指標：" + ("、".join(custom) or "尚無")]
    return "\n".join(out)


@server.tool()
def apply_strategy(name: str, version: int = 0) -> str:
    """Apply a strategy to the stock on the dashboard: a starter key (copied as the research
    folder's v1 the first time) or one of the folder's strategies (its latest version, or
    `version`). Tests it in-sample (nothing after the in-sample's last day is loaded; the last
    two years are kept for finalize) and draws it. A phase strategy also becomes the split of
    later signal results. Totals only."""
    if msg := workspace.missing():
        return msg
    from vibe import strategies as S

    try:
        _view_now()
        if name in S.STARTERS and not Repo.versions(_ws(), name):
            S.apply_starter(_ws(), name)
        v = version or Repo.versions(_ws(), name)[-1] if Repo.versions(_ws(), name) else 0
        if not v:
            raise S.StrategyError(f"查無策略 {name}。")
        out = _test_and_show(name, v, "測試")
        _tab("apply_strategy")
        return out
    except (data.DataError, ValueError) as e:
        return f"錯誤：{e}"


@server.tool()
def save_strategy(name: str, strategy: dict, note: str) -> str:
    """Save a new version of a strategy (v1 if the name is new) and test it on the stock shown.
    name: the strategy's code (lowercase letters, digits, hyphens), as in apply_strategy.
    strategy: the whole JSON {name, kind, source, intent, rules} (docs/spec.md section 16.3,
    docs/strategies.md); confirm the intent with the user before the first save. Formulas may
    use the point-in-time monthly revenue fields $rev, $rev_yoy, $rev_mom (percent points), the
    single-quarter $gm, $opm (percent points) and $eps, and Rpt(field, n), the value n reports
    ago (not on ETFs or financial companies). note: one
    sentence on what this version changes. Every version is kept; nothing is overwritten."""
    if msg := workspace.missing():
        return msg
    from vibe import strategies as S

    try:
        _view_now()
        doc = S.save(_ws(), name, strategy, note)
        out = _test_and_show(name, doc["version"], "測試")
        _tab("save_strategy")
        return out
    except (data.DataError, ValueError) as e:
        return f"錯誤：{e}"


@server.tool()
def finalize_strategy(name: str, version: int = 0) -> str:
    """Test one version (0: the latest) on the out-of-sample (the last two years) once, for the
    stock shown. Ask the user first: afterwards that version can no longer change; a change is a
    new version and counts again. Refused when that period was already seen in an in-sample
    test or backtest. Counts one trial."""
    if msg := workspace.missing():
        return msg
    from vibe import strategies as S

    try:
        view = _view_now()
        doc = Repo.load(_ws(), name, version or None)
        version = doc["version"]
        split = None if doc["kind"] == "phase" else _split(view)
        row = S.finalize(_ws(), name, version, view["symbol"], dt.date.today().isoformat(), split)
        ins = Repo.latest(_ws(), name, version, view["symbol"], "in")
        from vibe import viewer

        viewer.write_view(
            _ws(),
            view["symbol"],
            view["start"],
            view["end"],
            view.get("params"),
            view.get("layers"),
            strategy={"slug": name, "version": version},
        )
        _tab("finalize_strategy")
        return _result_text(name, row, ins)
    except (data.DataError, ValueError) as e:
        return f"錯誤：{e}"


@server.tool()
def backtest(name: str, version: int = 0, mode: str = "full", period: str = "in") -> str:
    """Simulated trading of one strategy version on the stock shown (0.5.0): long-only, decide
    at the close, fill at the next open in whole shares from 1,000,000; Taiwan commission and
    tax; no dividends; an order on a bar locked at the limit is deferred. Before calling, ask
    the user with a choice card: mode full (全進全出) or staged (分批進出, needs position rules:
    propose a plan of at most 4 and confirm it; mark scale-out rules "reduce": true so they only cut a position held). A signal strategy needs exit rules (no default:
    define them with the user and save a new version). period "in": the in-sample; "out": only
    a finalized version, once. Every run counts a trial. Interpret like a senior trader:
    concentration, sample size, buy-and-hold, MAE, deferrals. The dashboard cannot start one."""
    if msg := workspace.missing():
        return msg
    from vibe import strategies as S
    from vibe import viewer

    try:
        view = _view_now()
        v = version or (Repo.versions(_ws(), name) or [0])[-1]
        doc = Repo.load(_ws(), name, v or None)
        row, curve = S.backtest(
            _ws(), name, doc["version"], view["symbol"], dt.date.today().isoformat(), mode, period
        )
    except (data.DataError, ValueError) as e:
        return f"錯誤：{e}"
    viewer.write_backtest(_ws(), view["symbol"], {"slug": name, "name": doc["name"]} | row)
    _tab("backtest")
    return _backtest_text(name, doc, row)


@server.tool()
def compare(
    name: str,
    symbols: list[str],
    version: int = 0,
    kind: str = "screen",
    mode: str = "full",
    against: dict | None = None,
    against_rule: str = "",
) -> str:
    """One trading idea across stocks (0.7.0), in-sample only: a strategy version's per-stock
    screen (kind="screen": per rule and total 次數／命中／平常／差距, undisclosed under 10
    signals; signal strategies) or backtest (kind="backtest", mode full or staged: return,
    drawdown and Sharpe against buy-and-hold, trades, win rate, MAE, largest-trade share,
    deferrals; same fees and warm-up as backtest). version 0: the latest. against: another
    strategy {"name", "version"} on the same stocks (e.g. filter vs base rule); against_rule:
    a rule of the same strategy to compare every other rule's 差距 with (screen only); not both.
    The summary lines are computed by the tool: quote them, never recount. An ETF or financial
    company with fundamental fields is a refused row, not a failure. Every stock counts one
    trial (rules hash, stock, kind, mode); an identical rerun adds none. Ask the user before
    running, as for a backtest. The out-of-sample stays per stock, finalized, once."""
    if msg := workspace.missing():
        return msg
    from vibe import compare as C
    from vibe import viewer

    try:
        rec = C.run(
            _ws(),
            name,
            version,
            symbols,
            kind,
            mode,
            dt.date.today().isoformat(),
            against=against,
            against_rule=against_rule or None,
        )
        view = viewer.read_view(_ws())
        if not view.get("symbol"):  # nothing shown yet: the first stock that ran, candles only
            first = next((r["symbol"] for r in rec["rows"] if "refused" not in r), None)
            if first:
                view = viewer.write_view(_ws(), first, "2015-01-01", dt.date.today().isoformat())
        viewer.set_compare(_ws(), rec["file"])
    except (data.DataError, ValueError) as e:
        return f"錯誤：{e}"
    _tab("compare")
    return _compare_text(rec)


@server.tool()
def list_comparisons() -> str:
    """The comparisons kept in the research folder (the latest per strategy version, kind and
    mode), newest first, with their summary lines. Read-only."""
    if msg := workspace.missing():
        return msg
    from vibe import compare as C

    rows = C.listing(_ws())
    if not rows:
        return "研究資料夾還沒有比較。"
    out = []
    for r in rows:
        kind = "訊號命中" if r["kind"] == "screen" else f"回測（{MODE_WORD[r['mode']]}）"
        out.append(
            f"- {r['at']}：〈{r['slug']}〉v{r['version']}（{r['name']}）・{kind}・"
            f"{len(r['symbols'])} 檔（{'、'.join(r['symbols'])}）：{'；'.join(r['summary'])}"
        )
    return "\n".join(out)


@server.tool()
def add_indicator(name: str, expr: str, source: str = "", note: str = "") -> str:
    """A custom indicator (a named formula) for rules to use by name, e.g. KD_K < 20. The same
    formula as the latest version adds nothing; a different one is a new version (also of a
    built-in name, e.g. MACD_H). No parameters: another length is another name (KD9_K,
    KD14_K). Must not shadow an operator or field, nor form a cycle. list_strategies and
    docs/strategies.md list the built-in indicators."""
    if msg := workspace.missing():
        return msg
    from vibe import strategies as S
    from vibe.indicators import BUILTIN

    try:
        ref, created = S.add_indicator(_ws(), name, expr, source, note)
    except ValueError as e:
        return f"錯誤：{e}"
    if not created:
        return f"已存在 {ref}，內容相同，未新增版本。"
    warn = (
        f"這是 {name} 的新版本，與內建定義（{name}@v1）不同；只寫 {name} 的規則之後會用這一版。"
        if name in BUILTIN
        else ""
    )
    return f"已新增指標 {ref}。{warn}規則存檔時會固定使用當時的版本。"


@server.tool()
def diagnose(start: str, end: str, name: str = "", version: int = 0) -> str:
    """Why a strategy did (not) catch a stretch: each rule, and each condition of its AND chain,
    over [start, end] on the stock shown, with the days each held, and the strategy's state
    (phase) or signals (signal) there. name: any saved strategy of the research folder, a marker
    too; empty: the strategy on screen. version: 0 for the version on screen when it is that
    strategy, else the latest. Read-only: no trial, no
    answer key; call it without asking. Use it for "why was it missed", "is the late leg weaker",
    "what marked the end", with describe for the numbers. At most 120 trading days."""
    if msg := workspace.missing():
        return msg
    from vibe import strategies as S

    try:
        view = _view_now()
        shown = view.get("strategy")
        if name:
            vs = Repo.versions(_ws(), name)
            if not vs:
                raise ValueError(f"研究資料夾沒有策略 {name}；list_strategies 列出可用的代號。")
            on_screen = shown["version"] if shown and shown["slug"] == name else vs[-1]
            ref = {"slug": name, "version": version or on_screen}
            if ref["version"] not in vs:
                raise ValueError(f"〈{name}〉沒有 v{ref['version']}。")
        elif not (ref := shown):
            raise ValueError("目前沒有套用策略；請指定 name，或先套用或存一個策略。")
        elif version:
            ref = ref | {"version": version}
        r = S.diagnose(_ws(), ref["slug"], ref["version"], view["symbol"], start, end)
    except (data.DataError, ValueError) as e:
        return f"錯誤：{e}"
    d = r["dates"]
    out = [
        f"{r['name']} v{ref['version']}・{_name(r['symbol'])}・{d[0]} 至 {d[-1]}（{len(d)} 個交易日）"
    ]
    if "states" in r:
        out.append(
            "狀態："
            + "；".join(
                f"{s} {_spans_of(d, r['states'], s)}"
                for s in ("拉升", "下跌", "未判定")
                if s in r["states"]
            )
        )
    if "signals" in r:
        sig = [f"{x}（{name}，{'看漲' if dr == 'up' else '看跌'}）" for x, name, dr in r["signals"]]
        out.append("訊號：" + ("、".join(sig) or "這段沒有訊號"))

    def line(label, held):
        n = sum(1 for x in held if x)
        warm = sum(1 for x in held if x is None)
        return f"{label}：成立 {n}／{len(d)} 天（{_spans_of(d, held, True)}）" + (
            f"；暖機{'或基本面缺漏' if any((r.get('fund_missing') or {}).values()) else ''}未判定 {warm} 天"
            if warm
            else ""
        )

    for rule in r["rules"]:
        out.append(line(f"規則「{rule['rule']}」", rule["held"]))
        if len(rule["conditions"]) > 1:
            out += [f"- {line(c['formula'], c['held'])}" for c in rule["conditions"]]
    out += _fund_line(r)
    out += [r["oos_note"]] if r.get("oos_note") else []
    _tab("diagnose")
    return "\n".join(out)


@server.tool()
def describe(
    start: str, end: str, split_dates: list[str] | None = None, daily: bool = False
) -> str:
    """What the stock shown did over [start, end], leg by leg: trading days, change, geometric
    per-day change, daily-return std, volume ÷ the mean of the 40 bars before start, efficiency
    (|net move| ÷ the sum of |daily moves|), limit-up / limit-down days (|ret| >= 9.5%) and the
    largest drawdown inside each leg; then sd20 on the last day and its percentile in the
    stock's own history before start (causal), with the highest sd20 before start.
    split_dates: the leg edges, normally from Claude's own reading of the chart; empty (a
    fallback): a zigzag inside the range on closes, swing max(8%, 3 × the daily-return std of
    the 60 bars before start), legs of at least 3 bars; a description only, never the answer
    key. Per leg it also gives the latest monthly revenue report and quarter visible on its
    first and last day (YoY, MoM, gross and operating margin, EPS), for explaining price
    against fundamentals. daily=true adds a per-day table (at most 120 days). Read-only:
    no trial; call it without asking. The default first tool for "why", "is the late leg
    weaker", "what signalled the end"; hindsight description, not a signal."""
    if msg := workspace.missing():
        return msg
    import pandas as pd

    from vibe import describe as Dsc
    from vibe import strategies as S

    try:
        view = _view_now()
        symbol = view["symbol"]
        bars = market.source.bars(symbol, S.START, end)
        a, b = S._span(bars, start, end)
        if b <= a:
            raise ValueError("區間至少要有兩個交易日。")
        if daily and b - a + 1 > S.MAX_DIAGNOSE:
            raise ValueError(f"逐日表一次最多 {S.MAX_DIAGNOSE} 個交易日；請縮短區間或不加 daily。")
        idx = [
            int(bars.index.searchsorted(pd.Timestamp(data._parse_date(x)), side="right")) - 1
            for x in split_dates or []
        ]
        r = Dsc.describe(bars, a, b, idx, daily)
    except (data.DataError, ValueError) as e:
        return f"錯誤：{e}"
    dates = [x.date().isoformat() for x in bars.index]
    oos_note = Repo.record_view(_ws(), symbol, dates[a], dates[b], "describe")
    how = (
        f"自動切段：區間內收盤 {pct(r['swing'])} 轉折（8% 與起日前 60 根日報酬標準差 3 倍取大者），"
        f"每段至少 {Dsc.MIN_LEG} 根；轉折以收盤判定，首段與末段以區間起訖為界、不是轉折點，"
        "漲跌可能小於門檻；僅為描述，不是標準答案，也不評分"
        if r["auto"]
        else "依指定日期切段"
    )
    base = f"起日前 {r['base_bars']} 根均量" if r["base_bars"] else "起日前無資料"
    out = [
        f"{_name(symbol)} {dates[a]} 至 {dates[b]}：{len(r['legs'])} 段（{how}）。",
        "",
        f"| 段 | 起 | 迄 | 交易日 | 漲跌 | 每日幾何 | 日報酬標準差 | 量比（÷ {base}） | 效率 | 漲停 | 跌停 | 段內最大回落 |",
        "|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for k, x in enumerate(r["legs"], 1):
        out.append(
            f"| {k} | {x['start']} | {x['end']} | {x['days']} | {pct(x['change'])} "
            f"| {pct(x['per_day'])} | {pct(x['std'])} | {num(x['vol_ratio'])} 倍 "
            f"| {num(x['efficiency'])} | {x['limit_up']} | {x['limit_down']} | {pct(x['max_drawdown'])} |"
        )
    out += _fund_legs(symbol, bars, r["legs"])
    c = r["context"]
    if c["pct"] is None:
        out += ["", f"脈絡：迄日 sd20 {pct(c['sd20'])}；起日以前沒有足夠資料比較。"]
    else:
        out += [
            "",
            f"脈絡：迄日 sd20（近 20 日日報酬標準差）{pct(c['sd20'])}，"
            f"在起日以前（{c['since']} 起）的 sd20 中位於第 {c['pct'] * 100:.2f} 百分位；"
            f"起日以前最高 {pct(c['max'])}（{c['max_on']}）。",
        ]
    if daily:
        out += [
            "",
            "| 日期 | 漲跌 | 振幅（÷ 前收） | 量比（÷ 前 20 日均量） | sd20 | 乖離（收盤 ÷ MA20 − 1） |",
            "|---|---:|---:|---:|---:|---:|",
        ]
        out += [
            f"| {x['date']} | {pct(x['ret'])} | {pct(x['range'])} | {num(x['vol_ratio'])} 倍 "
            f"| {pct(x['sd20'])} | {pct(x['bias20'])} |"
            for x in r["daily"]
        ]
    out += [
        "",
        "以上為事後描述，不是訊號：切段看過整段走勢；只有脈絡行的百分位與最高值僅用起日以前的資料。",
    ]
    out += [oos_note] if oos_note else []
    _tab("describe")
    return "\n".join(out)


@server.tool()
def annotate(items: list[dict], replace: bool = True) -> str:
    """Point at the bars an answer explains, on the stock shown: each item is {date, title, note}
    for one bar or {start, end, title, note} for a short range, e.g. {"date": "2026-07-01",
    "title": "創高收黑反轉日", "note": "振幅 15.40%、量比 2.40"} (numbers quoted from tool
    output). The dashboard draws numbered callouts (a thin bracket for a range) and a numbered
    list beside the chart; the reply repeats the numbers, so the answer can say 「見圖 ①」.
    replace=true (default) clears the previous set for this stock; false adds to it. At most
    20. Not a strategy, no version, no trial; call it without asking."""
    if msg := workspace.missing():
        return msg
    from vibe import viewer

    try:
        view = _view_now()
        bars = market.source.bars(view["symbol"], view["start"], view["end"])
        clean = []
        for x in items:
            if not isinstance(x, dict) or not str(x.get("title", "")).strip():
                raise ValueError("每一項都要有 title。")
            keys = ("date",) if x.get("date") else ("start", "end")
            if not all(x.get(k) for k in keys):
                raise ValueError(f"「{x['title']}」要有 date，或 start 與 end。")
            days = {d.date().isoformat() for d in bars.index}
            when = [str(x[k]) for k in keys]
            if bad := [w for w in when if w not in days]:
                raise ValueError(f"「{x['title']}」的 {bad[0]} 不是目前顯示期間內的交易日。")
            if len(when) == 2 and when[1] < when[0]:
                raise ValueError(f"「{x['title']}」的 start 晚於 end。")
            clean.append(
                dict(zip(keys, when, strict=True))
                | {"title": str(x["title"]).strip(), "note": str(x.get("note", "")).strip()}
            )
        notes = viewer.write_notes(_ws(), view["symbol"], clean, replace)
    except (data.DataError, ValueError) as e:
        return f"錯誤：{e}"
    if replace:
        viewer.set_wyckoff(_ws(), view["symbol"], False)  # a new analysis: label again
    _tab("annotate")
    out = [
        f"已標註 {_name(view['symbol'])} {len(notes)} 項（{'取代先前的標註' if replace else '加在先前的標註之後'}）："
    ]
    for n, x in enumerate(notes):
        when = x.get("date") or f"{x['start']} 至 {x['end']}"
        out.append(f"{CIRCLED[n]} {when}　{x['title']}" + (f"：{x['note']}" if x["note"] else ""))
    return "\n".join(out)


@server.tool()
def fit_stretch(start: str, end: str) -> str:
    """The user names a move to catch ("我想抓到幾號到幾號的主升段") and no strategy: every
    starter strategy is compared on that stretch of the stock shown, without saving any. Phase
    strategies: the day each first calls the stretch's direction (from 20 bars before start),
    the share of the stretch's days it calls so, and its false stretches in the in-sample (a
    total). Signal strategies: the first signal of that direction and the signals inside.
    Use it to propose candidates; save one only after the user confirms (save_strategy)."""
    if msg := workspace.missing():
        return msg
    from vibe import strategies as S

    try:
        view = _view_now()
        r = S.fit_stretch(_ws(), view["symbol"], start, end, view["end"])
    except (data.DataError, ValueError) as e:
        return f"錯誤：{e}"
    word = "上漲" if r["direction"] == "up" else "下跌"
    state = "拉升" if r["direction"] == "up" else "下跌"
    out = [
        f"{_name(r['symbol'])} {r['start']} 至 {r['end']}（{word}段）：比較 {r['compared']} 個初始策略。",
        "階段類：",
    ]
    for p in r["phases"]:
        if p["first"] is None:
            when = f"這段內沒有判為{state}"
        elif p["first"] < r["start"]:
            when = f"早已在{state}（自 {p['first']} 起）"
        else:
            when = f"首次判為{state} {p['first']}"
        out.append(
            f"- {p['name']}（{p['key']}）：{when}，涵蓋這段 {pct(p['covered'])}，"
            f"樣本內誤判 {p['false_in_sample']} 段"
        )
    out.append("訊號類：")
    for x in r["signals"]:
        line = f"- {x['name']}（{x['key']}）：段內最早的{word}訊號 {x['first'] or '沒有'}，段內 {x['inside']} 次"
        if x["before"]:
            line += f"；段前 20 根內另有 {len(x['before'])} 次（最早 {x['before'][0]}）"
        out.append(line)
    out += [r["oos_note"]] if r.get("oos_note") else []
    _tab("fit_stretch")
    return "\n".join(out)


# Review layer (0.2.0 PR B1) --------------------------------------------------------------------


def _review_bars(symbol, end):
    from vibe import review as R

    return market.source.bars(symbol, R.HISTORY_START, end)


@server.tool()
def review_points(symbol: str, start: str = "", end: str = "", params: dict | None = None) -> str:
    """How many charts a structure review of one stock would take: from start (default: the last
    250 bars) to end, the dates where the program changed state (by an event or a premise exit),
    the last bar, and one every 20 bars (skipped within 5 bars of the others), minus dates already
    reviewed. Returns the count and the token estimate only, no dates or judgements. Ask the user
    before starting a review of more than 20 charts."""
    from vibe import review as R

    if msg := workspace.missing():
        return msg
    try:
        symbol, end = symbol.strip().upper(), end or dt.date.today().isoformat()
        bars = _review_bars(symbol, end)
        done = store.reviewed_dates(_ws(), symbol)
        pts = [d for d in R.review_points(bars, start or None, params) if d not in done]
    except (data.DataError, ValueError) as e:
        return f"錯誤：{e}"
    span = f"自 {start} 起" if start else f"最近 {R.SPAN} 根"
    note = "；超過 20 張，須先告知使用者並取得同意" if len(pts) > 20 else ""
    return (
        f"{_name(symbol)} {span}的審查圖共 {len(pts)} 張，審查者 context 估計約 "
        f"{R.token_estimate(len(pts)):,} token（首張約 {R.TOKENS_FIRST:,}，之後每張約 "
        f"{R.TOKENS_EACH:,}）{note}；已審查過的 {len(done)} 個時點不重複審查。"
    )


@server.tool()
def start_review(symbol: str, start: str = "", end: str = "", params: dict | None = None) -> str:
    """Start a structure review: the review points (see review_points) are fixed now, in time
    order. Then launch the wyckoff-reviewer agent with the session number; it calls review_image,
    which always returns the current point only. Write each answer with add_review, which then
    moves to the next point. Every review records the model fixed in the reviewer agent's file
    (agents/wyckoff-reviewer.md), never a value passed in; without a fixed model it refuses."""
    from vibe import review as R

    if msg := workspace.missing():
        return msg
    try:
        symbol, end = symbol.strip().upper(), end or dt.date.today().isoformat()
        bars = _review_bars(symbol, end)
        params = machine.check_params(WYCKOFF, params)
        done = store.reviewed_dates(_ws(), symbol)
        pts = [d for d in R.review_points(bars, start or None, params) if d not in done]
        if not pts:
            return "沒有需要審查的時點。"
        model = R.reviewer_model()
        if not model:
            return "錯誤：審查者 agent 檔沒有固定的 model（不可為 inherit），無法記錄審查者的模型。"
        sess = store.start_review_session(
            _ws(), symbol, pts[0], end, params, pts, model, R.PROMPT_VERSION
        )
    except (data.DataError, ValueError) as e:
        return f"錯誤：{e}"
    return (
        f"審查 session #{sess['id']}：{_name(symbol)}，共 {len(pts)} 個時點，依時間順序逐張審查。"
        f"請以 session 編號 {sess['id']} 啟動 wyckoff-reviewer。"
    )


def _current(session: int):
    sess = store.get_review_session(_ws(), session)
    if sess is None:
        raise ValueError(f"查無審查 session #{session}。")
    if sess["pos"] >= len(sess["points"]):
        return sess, None
    return sess, sess["points"][sess["pos"]]


@server.tool()
def review_image(session: int) -> list:
    """The chart of the review session's current point, with the rules. Always the current point:
    it moves only after add_review writes it. The chart is drawn from data cut at that point;
    no symbol, name, date or price numbers."""
    from mcp.server.mcpserver.utilities.types import Image

    from vibe import review as R

    if msg := workspace.missing():
        return [msg]
    try:
        sess, asof = _current(session)
        if asof is None:
            return ["本 session 的審查已完成。"]
        png = R.render(_review_bars(sess["symbol"], asof), asof, sess["params"])
    except (data.DataError, ValueError) as e:
        return [f"錯誤：{e}"]
    n = len(sess["points"])
    return [Image(data=png, format="png"), f"時點 {sess['pos'] + 1}／{n}\n\n{R.rules_text()}"]


@server.tool()
def add_review(
    session: int,
    phase: str,
    confidence: str,
    agree: bool,
    adjustments: list[dict] | None = None,
) -> str:
    """Write the reviewer's answer for the session's current point, then move to the next.
    adjustments: [{"band": [a, b], "code": "SC", "action": "否決"|"改判"|"補上", "to": "BC",
    "reason": "..."}], band = T-a～T-b (at most 5 bars, never after the point). The program then
    checks each item: 已驗證（單根條件） when every bar-local required condition passes on some
    bar of the band (state-, earlier-event- or range-dependent ones are listed 需前序，未檢查),
    衝突 when the conditions fail or the reviewer vetoes an event whose conditions hold, 無法驗證
    when the event has no bar-local condition. Nothing overwrites the program's labels."""
    from vibe import review as R

    if msg := workspace.missing():
        return msg
    try:
        sess, asof = _current(session)
        if asof is None:
            return "本 session 的審查已完成。"
        if phase not in R.STATE_COLORS:
            raise ValueError(f"階段須為 {'／'.join(R.STATE_COLORS)}。")
        if confidence not in ("高", "中", "低"):
            raise ValueError("信心須為 高／中／低。")
        bad = R.number_violations(" ".join(str(a.get("reason", "")) for a in adjustments or []))
        if bad:
            return _refuse_numbers(session, asof, bad)
        bars = _review_bars(sess["symbol"], asof)
        items = R.classify(bars, asof, adjustments or [], sess["params"])
        png = R.render(bars, asof, sess["params"])
        after = store.add_review(
            _ws(), session, asof, phase, confidence, agree, items, R.image_hash(png)
        )
    except data.DataError:
        return R.to_reviewer("資料暫時無法取得")
    except ValueError as e:
        return R.to_reviewer(str(e))
    out = [
        f"已記錄 {asof} 的審查：{phase}（信心{confidence}），{'同意' if agree else '不同意'}程式。"
    ]
    if not items:
        out.append(f"- {R.AGREED if agree else '無調整'}")
    for it in items:
        what = f"改判為 {it['to']}" if it["action"] == "改判" else it["action"]
        line = f"- {it['band'][0]} 至 {it['band'][1]} {it['code']} {what}：{it['class']}"
        if it.get("anchor"):
            line += f"（錨點 {it['anchor']}，確認日 {it['confirmed_on']}）"
        out.append(line)
    left = len(after["points"]) - after["pos"]
    out.append("下一張已就緒。" if left else "本 session 的審查已完成，請傳「審查結束」。")
    return "\n".join(out)


@server.tool()
def list_review_items(symbol: str = "", status: str = "pending", pattern_min: int = 5) -> str:
    """The review layer's items waiting for the user (status pending; deferred, resolved or auto
    to see the others): conflicts and 無法驗證, with ids for resolve_review_items. Also hints,
    when conflicts of one kind on one event reach pattern_min (review.pattern_min, 暫定 5), that
    a rule may be missing, with an experiment to try; rules change only with the user's consent.
    Aggregate review records only (dates the reviewer already discussed), no new labels."""
    from vibe import review as R

    if msg := workspace.missing():
        return msg
    sym = symbol.strip().upper() or None
    items = store.list_review_items(_ws(), sym, status or None)
    label = {"pending": "待討論", "deferred": "暫緩", "resolved": "已處理", "auto": "自動記錄"}
    out = [f"審查層的{label.get(status, '全部')}項目共 {len(items)} 筆。"]
    if items:
        out += [
            "",
            "| # | 股票 | 審查時點 | 帶 | 提議 | 分類 | 處理 |",
            "|---|---|---|---|---|---|---|",
        ]
        for it in items:
            what = it["code"] + (
                f" 改判為 {it['target']}" if it["action"] == "改判" else f" {it['action']}"
            )
            band = f"{it['band_start']} 至 {it['band_end']}" if it["band_start"] else "—"
            done = f"{it['decision']}：{it['note']}" if it["decision"] else "—"
            out.append(
                f"| {it['id']} | {it['symbol']} | {it['asof']} | {band} | {what} | {it['class']} | {done} |"
            )
    hints = R.rule_hints(store.list_review_items(_ws(), sym), pattern_min)
    if hints:
        out += ["", "規則建議：", *[f"- {h}" for h in hints]]
    return "\n".join(out)


@server.tool()
def resolve_review_items(ids: list[int], decision: str, note: str) -> str:
    """The user's decision on pending review items, after discussing them: 同意 Claude, 維持程式 or
    暫緩 (stays listed, no longer counted as pending), with a one-sentence note. Nothing here
    changes the program's labels; experiments always use the program's labels."""
    if msg := workspace.missing():
        return msg
    try:
        done = store.resolve_review_items(_ws(), ids, decision, note)
    except ValueError as e:
        return f"錯誤：{e}"
    return "\n".join(
        f"- #{x['id']} {x['symbol']} {x['asof']}：{decision}（{note.strip()}）" for x in done
    )


def _refuse_numbers(session: int, asof: str, bad: list[str]) -> str:
    from vibe import review as R

    n = store.reject_review(_ws(), session)
    if n < R.MAX_REJECTS:
        return R.to_reviewer(
            f"理由中出現數字（{'、'.join(dict.fromkeys(bad))}），審查者不得寫數字（T-n 標記除外）；"
            f"還可重寫 {R.MAX_REJECTS - n} 次"
        )
    item = {"class": R.UNVERIFIABLE, "action": "整張", "note": "理由含數字，重寫兩次仍被拒，不採納"}
    after = store.add_review(_ws(), session, asof, "未採納", "—", False, [item], "")
    left = len(after["points"]) - after["pos"]
    return f"{asof} 的審查重寫兩次仍含數字，整張標為「{R.UNVERIFIABLE}」，不採納。" + (
        "下一張已就緒。" if left else "本 session 的審查已完成，請傳「審查結束」。"
    )


def forget_labels() -> None:
    """A new process: nothing was labelled in it yet, so no Wyckoff overlay is drawn."""
    if workspace.missing() is None:
        from vibe import viewer

        view = viewer.read_view(_ws())
        if view.get("symbol"):
            viewer.set_wyckoff(_ws(), view["symbol"], False)


def main() -> None:
    forget_labels()
    server.run("stdio")
