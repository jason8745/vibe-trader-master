"""The local dashboard: a stdlib HTTP server, one static page and JSON built by viewer.payload.

Writes are JSON POSTs from the page itself; the Host and Origin checks keep other sites (DNS
rebinding, cross-site forms) out. (Blind replays and the record of what the user has seen were
removed in 0.3.0.)
"""

import json
import re
import threading
import time
import urllib.parse
import urllib.request
from functools import lru_cache, partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from vibe import __version__, data, machine, market, store
from vibe import repository as Repo
from vibe.patterns.wyckoff import WYCKOFF
from vibe.viewer import payload as P
from vibe.workspace import state_dir

STATIC = Path(__file__).parent
FILES = {
    "app.js": "text/javascript",
    "app.css": "text/css",
    "lightweight-charts.js": "text/javascript",
}
PORT_RANGE = 10
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


@lru_cache(maxsize=16)
def _stock(
    ws: Path, symbol: str, start: str, end: str, phase_key: str = "null", params: str = ""
) -> dict:
    """phase_key: the view's phase strategy (JSON) that draws the band; versions never change,
    so it keys the cache."""
    return P.stock_payload(
        ws, symbol, start, end, json.loads(params) if params else None, json.loads(phase_key)
    )


def _params(q) -> str:
    """The definition params (a JSON object, passed whole: any key check_params accepts works)
    as a sorted cache key; "" for the default definitions."""
    raw = json.loads(q.get("params") or "{}")
    if not isinstance(raw, dict):
        raise ValueError("params 須為 JSON 物件。")
    out = machine.check_params(WYCKOFF, raw)
    return json.dumps(out, sort_keys=True) if out else ""


# The current view (0.3.0): Claude decides what the dashboard shows. show() writes it; the page
# polls /api/view and redraws when its rev changes. Layers beyond the program's labels, which
# are always on.
LAYERS = {"review": "審查層", "chips": "法人籌碼", "ranges": "交易區間與量分布"}
DEFAULT_LAYERS = ()


def view_path(ws: Path) -> Path:
    return state_dir(ws) / "view.json"


def read_view(ws: Path) -> dict:
    try:
        view = json.loads(view_path(ws).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    # A view written before 0.3.3 may name the profile layer, now part of ranges.
    view["layers"] = [k for k in view.get("layers", []) if k in LAYERS]
    return view


KEEP = object()  # write_view: keep this part of the current view
MAX_MARKERS = 6


def write_view(
    ws: Path,
    symbol: str,
    start: str,
    end: str,
    params=None,
    layers=None,
    strategy=KEEP,
    phase=KEEP,
    markers=KEEP,
    wyckoff=KEEP,
) -> dict:
    """Validates everything first: a refused view leaves view.json (and the page) as they were.
    strategy / phase: {"slug", "version"} of the strategy shown and of the phase strategy that
    draws the band (None: the phase layer); markers: marker strategy slugs. Each keeps the
    current view's value unless given, for the same stock only: another stock starts with no
    strategy, no markers and no Wyckoff overlay (0.4.4: only what is explained is shown)."""
    old = read_view(ws)
    try:
        same = old.get("symbol") == data.resolve_symbol(symbol)
    except data.DataError:
        same = False
    if not same:
        old = {}
    if wyckoff is not KEEP:  # labelled in this process (the MCP server knows)
        old = old | {"wyckoff": bool(wyckoff)}
    strategy = old.get("strategy") if strategy is KEEP else strategy
    phase = old.get("phase") if phase is KEEP else phase
    markers = old.get("markers", []) if markers is KEEP else list(markers or [])
    for ref in (strategy, phase):
        if ref is not None:
            Repo.load(ws, ref["slug"], ref["version"])  # raises when it does not exist
    n = 0
    for slug in markers:
        doc = Repo.load(ws, slug)
        if doc["kind"] != "marker":
            raise ValueError(f"〈{slug}〉不是標記類規則。")
        n += len(doc["rules"])
    if n > MAX_MARKERS:
        raise ValueError(f"標記最多同時顯示 {MAX_MARKERS} 組，目前為 {n} 組；請先關掉幾組。")
    if not symbol.strip():
        raise ValueError("請指定股票代號。")
    try:
        symbol = data.resolve_symbol(symbol)
    except data.DataError as e:
        raise ValueError(str(e)) from None
    _dates({"start": start, "end": end})
    params = machine.check_params(WYCKOFF, params)
    try:  # a code or period with no bars would leave the page on an error screen
        if market.source.bars(symbol, start, end).empty:
            raise data.DataError(f"{symbol} 在 {start} 至 {end} 沒有資料。")
    except data.DataError as e:
        raise ValueError(str(e)) from None
    layers = list(DEFAULT_LAYERS if layers is None else layers)
    if unknown := sorted(set(layers) - set(LAYERS)):
        raise ValueError(f"未知的圖層：{'、'.join(unknown)}；可用的圖層：{'、'.join(LAYERS)}。")
    if "ranges" in layers and not old.get("wyckoff"):
        raise ValueError("交易區間圖層屬於威科夫標記：須先以 label 標記這檔股票，並在回答中引用。")
    view = {
        "symbol": symbol,
        "start": start,
        "end": end,
        "params": params,
        "layers": [k for k in LAYERS if k in layers],
        "strategy": strategy,
        "phase": phase,
        "markers": markers,
        "wyckoff": bool(old.get("wyckoff")),
        "tab": old.get("tab"),
        "tab_rev": old.get("tab_rev", 0),
    }
    return _save_view(ws, view)


def set_wyckoff(ws: Path, symbol: str, on: bool) -> None:
    """The Wyckoff overlay (events, ranges) is drawn only after label for the stock shown, in
    this server process; annotate with replace, another stock or a restart clears it."""
    view = read_view(ws)
    if view.get("symbol") == symbol and bool(view.get("wyckoff")) != on:
        _save_view(
            ws,
            view
            | {"wyckoff": on}
            | ({} if on else {"layers": [k for k in view["layers"] if k != "ranges"]}),
        )


TABS = ("chart", "strategy", "backtest", "compare", "log")


def set_tab(ws: Path, tab: str, also: tuple[str, ...] = ()) -> None:
    """The tab the last tool brings forward (0.5.0): tab_rev advances on every tool action, so the
    page switches even to the tab already named; `also` are other tabs the action updated (a
    dot). Nothing to do before a stock is shown."""
    if unknown := {tab, *also} - set(TABS):
        raise ValueError(f"未知的頁籤：{'、'.join(sorted(unknown))}")
    if (view := read_view(ws)).get("symbol"):
        rev = view.get("tab_rev", 0) + 1
        _save_view(ws, view | {"tab": tab, "tab_rev": rev, "fresh": list(also)})


def touch(ws: Path) -> None:
    """A new rev only: the page fetches the stock again (for data that arrived later)."""
    if view_path(ws).exists():
        _save_view(ws, read_view(ws))


def _save_view(ws: Path, view: dict) -> dict:
    view = view | {"rev": time.time_ns()}  # a new rev: the page redraws
    path = view_path(ws)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(view, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)  # atomic: the page never reads half a file
    return view


# Annotations (0.4.4): the bars an answer points at, one set per stock, replaced by the next
# analysis unless added to. Not a strategy, no version, no trial.
MAX_NOTES = 20  # ①..⑳


def notes_path(ws: Path, symbol: str) -> Path:
    return ws / "annotations" / f"{symbol.upper()}.json"


def read_notes(ws: Path, symbol: str) -> list[dict]:
    try:
        return json.loads(notes_path(ws, symbol).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def write_notes(ws: Path, symbol: str, items: list[dict], replace: bool = True) -> list[dict]:
    """items: {date} or {start, end}, with title and note; already checked. Redraws the page."""
    items = items if replace else read_notes(ws, symbol) + items
    if len(items) > MAX_NOTES:
        raise ValueError(f"標註最多 {MAX_NOTES} 項，目前為 {len(items)} 項。")
    path = notes_path(ws, symbol)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)
    if (view := read_view(ws)).get("symbol") == symbol:
        if replace:  # a new analysis: the Wyckoff overlay goes until label is cited again
            view = view | {"wyckoff": False, "layers": [k for k in view["layers"] if k != "ranges"]}
        _save_view(ws, view)
    return items


# The latest backtest of each stock (0.5.0): what the 回測 tab draws.
def backtest_path(ws: Path, symbol: str) -> Path:
    return state_dir(ws) / "backtest" / f"{symbol.upper()}.json"


def write_backtest(ws: Path, symbol: str, row: dict) -> None:
    """The backtest the tab shows for this stock: the record (with slug and name) only; its
    curve stays in the one curve store (repository.curve_path) and is read back from there."""
    path = backtest_path(ws, symbol)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    row = {k: v for k, v in row.items() if k != "curve"}
    tmp.write_text(json.dumps(row, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def latest_backtest_file(ws: Path) -> dict | None:
    """The most recent backtest shown on any stock: for the empty 回測 tab's pointer."""
    files = sorted((state_dir(ws) / "backtest").glob("*.json"), key=lambda f: f.stat().st_mtime)
    for f in reversed(files):
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
    return None


def set_compare(ws: Path, file: str) -> None:
    """The comparison the 比較 tab shows (0.7.0): the last one compare ran."""
    path = state_dir(ws) / "compare" / "current.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(Path(file).name, encoding="utf-8")


def current_compare(ws: Path) -> dict | None:
    from vibe import compare as C

    try:
        name = (state_dir(ws) / "compare" / "current.txt").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return C.read(ws, name)


def open_compare_row(ws: Path, symbol: str) -> dict:
    """A click on a 比較 row (0.7.0): show that stock with the compared strategy, and for a
    backtest comparison its stored backtest (repository.latest_backtest). Reads only: nothing
    is tested or backtested, so no trial is added."""
    from vibe import strategies as S

    rec = current_compare(ws)
    if rec is None:
        raise ValueError("沒有正在顯示的比較。")
    row = next((r for r in rec["rows"] if r["symbol"] == symbol), None)
    if row is None or "refused" in row:
        raise ValueError(f"{symbol} 不在這張比較中，或該列被拒絕。")
    doc = Repo.load(ws, rec["slug"], rec["version"])
    ref = {"slug": rec["slug"], "version": rec["version"]}
    view = read_view(ws)
    kw = {"strategy": ref} | ({"phase": ref} if doc["kind"] == "phase" else {})
    write_view(ws, symbol, view.get("start") or S.START, view.get("end") or rec["at"][:10], **kw)
    tab = "chart"
    if rec["kind"] == "backtest":
        got = Repo.latest_backtest(ws, rec["slug"], rec["version"], symbol, rec["mode"], "in")
        if got and got["curve"] is not None:
            write_backtest(ws, symbol, {"slug": rec["slug"], "name": doc["name"]} | got)
            tab = "backtest"
    set_tab(ws, tab, tuple(t for t in ("chart", "strategy", "backtest") if t != tab))
    return {"symbol": symbol, "tab": tab}


def read_backtest(ws: Path, symbol: str) -> dict | None:
    try:
        row = json.loads(backtest_path(ws, symbol).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if "curve" in row:  # written before 1.0.0, with the curve inside
        return row
    curve = Repo.read_curve(ws, row["slug"], row)
    return row | {"curve": curve} if curve is not None else None


def _dates(q):
    start, end = q["start"], q["end"]
    if not (DATE.fullmatch(start) and DATE.fullmatch(end)):
        raise ValueError("日期須為 YYYY-MM-DD 格式。")
    return start, end


class Handler(BaseHTTPRequestHandler):
    def __init__(self, *args, workspace: Path, **kw):
        self.workspace = workspace
        super().__init__(*args, **kw)

    def log_message(self, *_):
        pass

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, status: int = 200) -> None:
        self._send(
            status, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8"
        )

    def _local(self) -> bool:
        port = self.server.server_address[1]
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if self.headers.get("Host") not in hosts:
            return False  # DNS rebinding
        if self.headers.get("Sec-Fetch-Site") == "cross-site":
            return False
        origin = self.headers.get("Origin")
        if origin is not None and urllib.parse.urlsplit(origin).netloc not in hosts:
            return False
        # API calls must come from the page: a custom header cannot be sent cross-site without a
        # CORS preflight, which this server never answers.
        path = urllib.parse.urlsplit(self.path).path
        return not path.startswith("/api/") or self.headers.get("X-Vibe") == "1"

    def do_GET(self):
        if not self._local():
            return self._send(403, b"forbidden", "text/plain")
        url = urllib.parse.urlsplit(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        ws = self.workspace
        try:
            if url.path == "/api/view":
                return self._json(read_view(ws) | {"version": __version__})
            if url.path == "/api/info":
                return self._json(
                    {"workspace": str(ws), "version": __version__, "stocks": _stocks(ws)}
                )
            if url.path == "/api/stock":
                sym = q["symbol"].upper()
                view = read_view(ws)
                view = view if view.get("symbol") == sym else {"symbol": sym}
                start, end = _dates(q)
                p = _stock(ws, sym, start, end, json.dumps(view.get("phase")), _params(q))
                st = P.strategy_payload(ws, view, market.source.bars(sym, start, end), p["label"])
                if not view.get("wyckoff"):  # not labelled in this analysis: never drawn
                    p = p | {"events": [], "ranges": [], "premise_exits": []}
                    p["profiles"] = [None] * len(p["dates"])
                    st["wyckoff"] = False
                notes = P.notes_payload(read_notes(ws, sym), p["dates"])
                return self._json(
                    p
                    | P.marks_payload(ws, sym, p["dates"])
                    | {
                        "strategy": st,
                        "notes": notes,
                        "backtest": P.backtest_payload(read_backtest(ws, sym))
                        or P.backtest_payload(
                            Repo.stored_for(ws, sym, view.get("strategy")), stored=True
                        )
                        or P.no_backtest(latest_backtest_file(ws)),
                        "compare": P.compare_payload(current_compare(ws)),
                        "fund": P.fund_payload(sym, p["dates"]),
                    }
                )
            if url.path == "/api/marks":
                p = _stock(ws, q["symbol"].upper(), *_dates(q))
                return self._json(P.marks_payload(ws, q["symbol"].upper(), p["dates"]))
            if url.path == "/api/strategy/hits":
                return self._json(P.strategy_hits(ws, read_view(ws)))
        except (KeyError, ValueError, data.DataError) as e:
            return self._json({"error": f"錯誤：{e}"}, 400)
        if m := re.fullmatch(r"/static/([\w.-]+)", url.path):
            if m.group(1) in FILES:
                return self._send(200, (STATIC / m.group(1)).read_bytes(), FILES[m.group(1)])
        if url.path == "/favicon.ico":
            return self._send(204, b"", "image/x-icon")
        if url.path == "/":
            return self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
        self._send(404, b"not found", "text/plain")

    def do_POST(self):
        if not self._local() or not (self.headers.get("Content-Type") or "").startswith(
            "application/json"
        ):
            return self._send(403, b"forbidden", "text/plain")
        try:
            body = json.loads(
                self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}"
            )
            ws = self.workspace
            if self.path == "/api/marks":
                codes = tuple(e.code for e in P.WYCKOFF.events)
                m = store.add_mark(
                    ws,
                    body["symbol"],
                    body["date"],
                    body["kind"],
                    body["label"],
                    body.get("quote") or "（未填原話）",
                    "dashboard",
                    codes=codes,
                )
                return self._json(m)
            if self.path == "/api/compare/open":
                return self._json(open_compare_row(ws, str(body["symbol"])))
        except store.MarkError as e:
            return self._json({"error": str(e)}, 400)
        except (KeyError, ValueError, TypeError) as e:
            return self._json({"error": f"請求格式錯誤：{e}"}, 400)
        self._send(404, b"not found", "text/plain")


def _stocks(ws) -> list[str]:
    syms = {m["symbol"] for m in store.list_marks(ws)}
    for s in Repo.list_strategies(ws):
        syms |= {r["symbol"] for r in Repo.results(ws, s["slug"])}
    return sorted(syms)


def make_server(workspace: Path, port: int) -> ThreadingHTTPServer:
    return ThreadingHTTPServer(("127.0.0.1", port), partial(Handler, workspace=workspace))


def _info(port: int) -> dict | None:
    """What a dashboard on this port says about itself; None when nothing answers as one."""
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/info", headers={"X-Vibe": "1"})
        with urllib.request.urlopen(req, timeout=1) as r:
            return json.load(r)
    except Exception:
        return None


def _serves(port: int, workspace: Path) -> bool:
    """Reuse only a dashboard of this workspace and this version: an older one (kept alive by an
    old session) lacks newer endpoints and would show an empty page."""
    info = _info(port) or {}
    return info.get("workspace") == str(workspace) and info.get("version") == __version__


def other_version(port: int) -> str | None:
    """The version of a dashboard of another version holding this port, else None. Versions
    before 0.3.1 sent none."""
    info = _info(port)
    if info is None or info.get("version") == __version__:
        return None
    return info.get("version") or "0.3.0 或更早"


def ensure_running(workspace: Path, port: int) -> int:
    """Start a background dashboard for this workspace, or reuse one already serving it; a port
    held by another workspace's or another version's dashboard is skipped."""
    for p in range(port, port + PORT_RANGE):
        if _serves(p, workspace):
            return p
        try:
            srv = make_server(workspace, p)
        except OSError:
            continue
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return p
    raise OSError(f"no free port in {port}-{port + PORT_RANGE - 1} for the dashboard")


def serve(workspace: Path, port: int) -> None:
    srv = make_server(workspace, port)
    print(f"vibe dashboard: http://127.0.0.1:{port}/", flush=True)
    srv.serve_forever()
