"""The research folder's SQLite store (.vibe/vibe.db): marks and the review layer.

The studies and experiments tables of 0.3.x folders are left as they are (never dropped) and no
longer read or written; v0.3.4 reads them. New folders do not create them (0.4.0).

Standard library only and Python 3.9+: the UserPromptSubmit hook imports the queries below
without pandas.
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
from contextlib import closing
from pathlib import Path

MARKS = """CREATE TABLE IF NOT EXISTS marks (
    id INTEGER PRIMARY KEY,
    symbol TEXT NOT NULL,
    date TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('is', 'is_not', 'action')),
    label TEXT NOT NULL,
    quote TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('chat', 'dashboard')),
    note TEXT,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'discussed')),
    discussed_at TEXT,
    outcome TEXT,
    created_at TEXT NOT NULL
)"""
SCHEMA = (
    MARKS
    + """;
CREATE TABLE IF NOT EXISTS review_sessions (
    id INTEGER PRIMARY KEY,
    symbol TEXT NOT NULL,
    start TEXT NOT NULL,
    "end" TEXT NOT NULL,
    params TEXT NOT NULL,
    points TEXT NOT NULL,
    pos INTEGER NOT NULL DEFAULT 0,
    rejects INTEGER NOT NULL DEFAULT 0,
    model TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES review_sessions(id),
    symbol TEXT NOT NULL,
    asof TEXT NOT NULL,
    phase TEXT NOT NULL,
    confidence TEXT NOT NULL,
    agree INTEGER NOT NULL,
    items TEXT NOT NULL,
    image_hash TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS review_items (
    id INTEGER PRIMARY KEY,
    review_id INTEGER NOT NULL REFERENCES reviews(id),
    symbol TEXT NOT NULL,
    asof TEXT NOT NULL,
    class TEXT NOT NULL,
    code TEXT,
    target TEXT,
    action TEXT,
    band_start TEXT,
    band_end TEXT,
    anchor TEXT,
    confirmed_on TEXT,
    model TEXT NOT NULL,
    data TEXT NOT NULL,
    status TEXT NOT NULL,
    decision TEXT,
    note TEXT,
    resolved_at TEXT
);
"""
)
TAIPEI = dt.timezone(dt.timedelta(hours=8))
ACTIONS = ("buy", "sell")


class MarkError(ValueError):
    pass


def db_path(ws: Path) -> Path:
    return ws / ".vibe" / "vibe.db"  # workspace.state_dir; this module stays standard-library only


BACKUP = "vibe.db.bak-0.2.0"
OLD_BLIND = "原為盲測"


# Kept in 1.0.0: research folders from 0.2.x still open through it.
def _migrate_blind(con: sqlite3.Connection, path: Path) -> None:
    """0.3.0 removed blind testing (docs/decisions.tsv, no-blind). A 0.2.x database still has the
    seen and blind_sessions tables and marks.asof／session_id: back it up once (deleting data
    cannot be undone; an existing backup is never overwritten), then rebuild marks with every row
    kept, blind marks becoming dashboard marks noted 原為盲測, and drop the old tables."""
    cols = {r[1] for r in con.execute("PRAGMA table_info(marks)")}
    if "session_id" not in cols:
        return
    backup = path.with_name(BACKUP)
    if not backup.exists():
        with closing(sqlite3.connect(backup)) as dst:
            con.backup(dst)
    with con:
        con.execute("ALTER TABLE marks RENAME TO marks_0_2")
        con.execute(MARKS)
        con.execute(
            "INSERT INTO marks (id, symbol, date, kind, label, quote, source, note, status,"
            " discussed_at, outcome, created_at)"
            " SELECT id, symbol, date, kind, label, quote,"
            " CASE source WHEN 'blind' THEN 'dashboard' ELSE source END,"
            " CASE source WHEN 'blind' THEN ? END, status, discussed_at, outcome, created_at"
            " FROM marks_0_2",
            (OLD_BLIND,),
        )
        con.execute("DROP TABLE marks_0_2")
        con.execute("DROP TABLE IF EXISTS blind_sessions")
        con.execute("DROP TABLE IF EXISTS seen")


def connect(ws: Path) -> sqlite3.Connection:
    path = db_path(ws)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    _migrate_blind(con, path)
    con.executescript(SCHEMA)
    cols = {r[1] for r in con.execute("PRAGMA table_info(review_sessions)")}
    if "rejects" not in cols:  # sessions created before 0.2.0 PR B2
        con.execute("ALTER TABLE review_sessions ADD COLUMN rejects INTEGER NOT NULL DEFAULT 0")
    return con


def now() -> str:
    return dt.datetime.now(TAIPEI).strftime("%Y-%m-%d %H:%M")


def _date(s: str, what: str) -> str:
    try:
        return dt.date.fromisoformat(s).isoformat()
    except (TypeError, ValueError) as e:
        raise MarkError(f"{what}須為 YYYY-MM-DD 格式，收到 {s!r}。") from e


def add_mark(ws, symbol, date, kind, label, quote, source, codes=()) -> dict:
    """Validates at the boundary: marks come from chat and from the dashboard. Every mark is an
    after-the-fact judgement (hindsight), never evidence of predictive power."""
    date = _date(date, "標記日期")
    if kind not in ("is", "is_not", "action"):
        raise MarkError("標記種類須為 is、is_not 或 action。")
    if kind == "action" and label not in ACTIONS:
        raise MarkError("交易意圖標記的內容須為 buy 或 sell。")
    if kind != "action" and codes and label not in codes:
        raise MarkError(f"事件代碼 {label!r} 不存在；可用的代碼：{'、'.join(codes)}。")
    if source not in ("chat", "dashboard"):
        raise MarkError("標記來源須為 chat 或 dashboard。")
    if not (quote or "").strip():
        raise MarkError("請附上使用者原話。")
    with closing(connect(ws)) as con, con:
        cur = con.execute(
            "INSERT INTO marks (symbol, date, kind, label, quote, source, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (symbol.strip().upper(), date, kind, label, quote.strip(), source, now()),
        )
        return get_mark(ws, cur.lastrowid, con)


def get_mark(ws, mark_id: int, con=None) -> dict | None:
    if con is None:
        with closing(connect(ws)) as c:
            return get_mark(ws, mark_id, c)
    row = con.execute("SELECT * FROM marks WHERE id = ?", (mark_id,)).fetchone()
    return dict(row) if row else None


def list_marks(ws, symbol=None, status=None, source=None) -> list[dict]:
    q, args = "SELECT * FROM marks WHERE 1=1", []
    for col, val in (
        ("symbol", symbol and symbol.strip().upper()),
        ("status", status),
        ("source", source),
    ):
        if val:
            q, args = q + f" AND {col} = ?", [*args, val]
    with closing(connect(ws)) as con:
        return [dict(r) for r in con.execute(q + " ORDER BY id", args)]


def remove_mark(ws, mark_id: int) -> bool:
    with closing(connect(ws)) as con, con:
        return con.execute("DELETE FROM marks WHERE id = ?", (mark_id,)).rowcount == 1


def resolve_marks(ws, ids: list[int], outcome: str) -> list[dict]:
    """Marks the given pending marks as discussed with a one-sentence outcome."""
    if not (outcome or "").strip():
        raise MarkError("請以一句正式書面語寫明處理結果，例如「維持原定義」。")
    with closing(connect(ws)) as con, con:
        found = (
            {
                r["id"]
                for r in con.execute(
                    f"SELECT id FROM marks WHERE id IN ({','.join('?' * len(ids))})", ids
                )
            }
            if ids
            else set()
        )
        missing = sorted(set(ids) - found)
        if not ids or missing:
            raise MarkError(f"查無標記：{', '.join(map(str, missing)) or '未指定'}。")
        con.executemany(
            "UPDATE marks SET status = 'discussed', discussed_at = ?, outcome = ? WHERE id = ?",
            [(now(), outcome.strip(), i) for i in ids],
        )
        return [get_mark(ws, i, con) for i in ids]


def _session(row) -> dict:
    d = dict(row)
    d["points"], d["params"] = json.loads(d["points"]), json.loads(d["params"])
    return d


def reviewed_dates(ws, symbol) -> set[str]:
    with closing(connect(ws)) as con:
        rows = con.execute("SELECT asof FROM reviews WHERE symbol = ?", (symbol,)).fetchall()
    return {r[0] for r in rows}


def start_review_session(ws, symbol, start, end, params, points, model, prompt_version) -> dict:
    """The review points are fixed here, in time order; the session only moves forward."""
    with closing(connect(ws)) as con, con:
        cur = con.execute(
            'INSERT INTO review_sessions (symbol, start, "end", params, points, model,'
            " prompt_version, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                symbol,
                _date(start, "審查起日"),
                _date(end, "審查迄日"),
                json.dumps(params or {}, sort_keys=True),
                json.dumps(sorted(points)),
                model,
                prompt_version,
                now(),
            ),
        )
    return get_review_session(ws, cur.lastrowid)


def get_review_session(ws, session_id) -> dict | None:
    with closing(connect(ws)) as con:
        row = con.execute("SELECT * FROM review_sessions WHERE id = ?", (session_id,)).fetchone()
    return _session(row) if row else None


def add_review(ws, session_id, asof, phase, confidence, agree, items, image_hash) -> dict:
    """Writes the review of the session's current point and only then moves to the next one; the
    point written must be the current one (no skipping, no going back)."""
    with closing(connect(ws)) as con, con:
        row = con.execute("SELECT * FROM review_sessions WHERE id = ?", (session_id,)).fetchone()
        sess = _session(row)
        if sess["pos"] >= len(sess["points"]) or sess["points"][sess["pos"]] != asof:
            raise ValueError("只能寫入目前時點的審查結果。")
        cur = con.execute(
            "INSERT INTO reviews (session_id, symbol, asof, phase, confidence, agree, items,"
            " image_hash, model, prompt_version, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                session_id,
                sess["symbol"],
                asof,
                phase,
                confidence,
                int(agree),
                json.dumps(items, ensure_ascii=False),
                image_hash,
                sess["model"],
                sess["prompt_version"],
                now(),
            ),
        )
        # The reviewer restates earlier proposals on every later chart: an item already on record
        # (same model, event, action and class, overlapping band) stays in the review, not listed again.
        known = con.execute(
            "SELECT target, action, class, band_start, band_end FROM review_items"
            " WHERE symbol = ? AND model = ?",
            (sess["symbol"], sess["model"]),
        ).fetchall()

        def repeat(it):
            band = it.get("band") or [None, None]
            target = it.get("to", it.get("code"))
            return any(
                (k[0], k[1], k[2]) == (target, it.get("action"), it["class"])
                and k[3] is not None
                and band[0] is not None
                and k[3] <= band[1]
                and band[0] <= k[4]
                for k in known
            )

        items = [it for it in items if not repeat(it)]
        con.executemany(
            "INSERT INTO review_items (review_id, symbol, asof, class, code, target, action,"
            " band_start, band_end, anchor, confirmed_on, model, data, status)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    cur.lastrowid,
                    sess["symbol"],
                    asof,
                    it["class"],
                    it.get("code"),
                    it.get("to", it.get("code")),
                    it.get("action"),
                    (it.get("band") or [None, None])[0],
                    (it.get("band") or [None, None])[1],
                    it.get("anchor"),
                    it.get("confirmed_on"),
                    sess["model"],
                    json.dumps(it, ensure_ascii=False),
                    "pending" if it["class"] in REVIEW_PENDING else "auto",
                )
                for it in items
            ],
        )
        con.execute(
            "UPDATE review_sessions SET pos = pos + 1, rejects = 0 WHERE id = ?", (session_id,)
        )
    return {"id": cur.lastrowid, **get_review_session(ws, session_id)}


def reject_review(ws, session_id) -> int:
    """Counts a refused answer for the current point; returns the count so far."""
    with closing(connect(ws)) as con, con:
        con.execute("UPDATE review_sessions SET rejects = rejects + 1 WHERE id = ?", (session_id,))
        return con.execute(
            "SELECT rejects FROM review_sessions WHERE id = ?", (session_id,)
        ).fetchone()[0]


# The hook's queries (src/vibe/hook_marks.py): one definition of the tables it reads.
PENDING_MARKS_SQL = (
    "SELECT id, symbol, date, kind, label, quote, source FROM marks"
    " WHERE status = 'pending' ORDER BY id"
)
PENDING_REVIEWS_SQL = "SELECT COUNT(*) FROM review_items WHERE status = 'pending'"


# Classes that wait for the user (review.PENDING; kept here so the stdlib hook needs no import).
REVIEW_PENDING = ("無法驗證", "衝突：依結構否決條件成立的程式事件", "衝突：帶內條件不成立")
REVIEW_DECISIONS = ("同意 Claude", "維持程式", "暫緩")


def list_review_items(ws, symbol=None, status=None) -> list[dict]:
    q, args = "SELECT * FROM review_items WHERE 1 = 1", []
    if symbol:
        q, args = q + " AND symbol = ?", args + [symbol]
    if status:
        q, args = q + " AND status = ?", args + [status]
    with closing(connect(ws)) as con:
        rows = con.execute(q + " ORDER BY asof, id", args).fetchall()
    return [dict(r) | {"data": json.loads(r["data"])} for r in rows]


def resolve_review_items(ws, ids: list[int], decision: str, note: str) -> list[dict]:
    """The user's call on pending review items: 同意 Claude, 維持程式 or 暫緩 (still listed, not
    counted as pending). Like resolve_marks, with a one-sentence note. Nothing changes the
    program's labels; a rule changes only through an experiment the user agrees to."""
    if decision not in REVIEW_DECISIONS:
        raise ValueError(f"處理方式須為 {'／'.join(REVIEW_DECISIONS)}。")
    if not (note or "").strip():
        raise ValueError("請以一句正式書面語寫明處理理由。")
    status = "deferred" if decision == "暫緩" else "resolved"
    with closing(connect(ws)) as con, con:
        found = (
            {
                r[0]
                for r in con.execute(
                    f"SELECT id FROM review_items WHERE status IN ('pending', 'deferred')"
                    f" AND id IN ({','.join('?' * len(ids))})",
                    ids,
                )
            }
            if ids
            else set()
        )
        missing = sorted(set(ids) - found)
        if not ids or missing:
            raise ValueError(f"查無待討論的審查項目：{', '.join(map(str, missing)) or '未指定'}。")
        con.executemany(
            "UPDATE review_items SET status = ?, decision = ?, note = ?, resolved_at = ? WHERE id = ?",
            [(status, decision, note.strip(), now(), i) for i in ids],
        )
    return [x for x in list_review_items(ws) if x["id"] in set(ids)]
