import ast
import sqlite3
import sys
from pathlib import Path

import pytest

from vibe import store

CODES = ("Spring", "JAC")


def mark(ws, **kw):
    args = dict(
        symbol="2330.tw",
        date="2025-03-03",
        kind="is",
        label="Spring",
        quote="這裡是彈簧",
        source="chat",
    )
    return store.add_mark(ws, **(args | kw), codes=CODES)


def test_marks_round_trip_and_resolve(tmp_path):
    a = mark(tmp_path)
    b = mark(tmp_path, kind="action", label="buy", quote="我會在這裡買", source="dashboard")
    assert (a["symbol"], a["status"], a["note"]) == ("2330.TW", "pending", None)
    assert [m["id"] for m in store.list_marks(tmp_path, status="pending")] == [a["id"], b["id"]]
    (r,) = store.resolve_marks(tmp_path, [a["id"]], "維持原定義")
    assert (r["status"], r["outcome"]) == ("discussed", "維持原定義") and r["discussed_at"]
    assert [m["id"] for m in store.list_marks(tmp_path, status="pending")] == [b["id"]]
    assert store.remove_mark(tmp_path, b["id"]) and not store.remove_mark(tmp_path, b["id"])


@pytest.mark.parametrize(
    "kw,msg",
    [
        ({"date": "2025-3-3"}, "YYYY-MM-DD"),
        ({"kind": "maybe"}, "標記種類"),
        ({"kind": "action", "label": "hold"}, "buy 或 sell"),
        ({"label": "SOS"}, "事件代碼 'SOS' 不存在"),
        ({"source": "email"}, "標記來源"),
        ({"source": "blind"}, "標記來源須為 chat 或 dashboard"),
        ({"quote": "  "}, "原話"),
    ],
)
def test_bad_marks_are_rejected(tmp_path, kw, msg):
    with pytest.raises(store.MarkError, match=msg):
        mark(tmp_path, **kw)
    assert store.list_marks(tmp_path) == []


def test_resolve_needs_an_outcome_and_known_ids(tmp_path):
    a = mark(tmp_path)
    with pytest.raises(store.MarkError, match="處理結果"):
        store.resolve_marks(tmp_path, [a["id"]], " ")
    with pytest.raises(store.MarkError, match="查無標記：999"):
        store.resolve_marks(tmp_path, [a["id"], 999], "維持原定義")
    assert store.get_mark(tmp_path, a["id"])["status"] == "pending"  # nothing half-applied


def test_store_uses_only_the_standard_library():
    tree = ast.parse(Path(store.__file__).read_text(encoding="utf-8"))
    mods = {
        a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names
    }
    mods |= {
        n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module
    }
    assert mods <= set(sys.stdlib_module_names), mods


OLD_SCHEMA = """
CREATE TABLE marks (
    id INTEGER PRIMARY KEY, symbol TEXT NOT NULL, date TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('is', 'is_not', 'action')), label TEXT NOT NULL,
    quote TEXT NOT NULL, source TEXT NOT NULL CHECK (source IN ('chat', 'dashboard', 'blind')),
    asof TEXT, session_id INTEGER REFERENCES blind_sessions(id),
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'discussed')),
    discussed_at TEXT, outcome TEXT, created_at TEXT NOT NULL,
    CHECK (source != 'blind' OR (asof IS NOT NULL AND asof >= date AND session_id IS NOT NULL))
);
CREATE TABLE seen (symbol TEXT PRIMARY KEY, seen_until TEXT NOT NULL);
CREATE TABLE blind_sessions (id INTEGER PRIMARY KEY, symbol TEXT NOT NULL, start TEXT NOT NULL,
    "end" TEXT NOT NULL, started_at TEXT NOT NULL, seen_snapshot TEXT, max_asof TEXT);
INSERT INTO blind_sessions VALUES (1, '2330.TW', '2019-01-01', '2019-12-31', 'x', NULL, '2019-06-10');
INSERT INTO seen VALUES ('2330.TW', '2025-10-31');
INSERT INTO marks VALUES (1, '2330.TW', '2019-06-06', 'is', 'Spring', '盲測時標記', 'blind',
    '2019-06-10', 1, 'discussed', '2025-01-01 10:00', '維持原定義', 'x');
INSERT INTO marks VALUES (2, '2330.TW', '2019-05-28', 'is_not', 'SC', '不是拋售高潮', 'dashboard',
    NULL, NULL, 'pending', NULL, NULL, 'x');
INSERT INTO marks VALUES (3, '2330.TW', '2019-06-24', 'action', 'buy', '這裡買', 'chat',
    NULL, NULL, 'pending', NULL, NULL, 'x');
"""


def test_a_0_2_database_is_backed_up_and_migrated_keeping_every_mark(tmp_path):
    db = store.db_path(tmp_path)
    db.parent.mkdir(parents=True)
    with sqlite3.connect(db) as con:
        con.executescript(OLD_SCHEMA)
    marks = store.list_marks(tmp_path)  # any connection migrates
    backup = db.with_name(store.BACKUP)
    with sqlite3.connect(backup) as con:  # the untouched 0.2.x contents
        assert con.execute("SELECT count(*) FROM blind_sessions").fetchone() == (1,)
        assert con.execute("SELECT seen_until FROM seen").fetchone() == ("2025-10-31",)
        assert con.execute("SELECT source, session_id FROM marks WHERE id = 1").fetchone() == (
            "blind",
            1,
        )
    assert [(m["id"], m["source"], m["note"]) for m in marks] == [
        (1, "dashboard", store.OLD_BLIND),
        (2, "dashboard", None),
        (3, "chat", None),
    ]
    assert (marks[0]["status"], marks[0]["outcome"], marks[0]["quote"]) == (
        "discussed",
        "維持原定義",
        "盲測時標記",
    )
    with sqlite3.connect(db) as con:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        cols = {r[1] for r in con.execute("PRAGMA table_info(marks)")}
    assert not {"seen", "blind_sessions", "marks_0_2"} & tables
    assert not {"asof", "session_id"} & cols and "note" in cols
    backup.write_bytes(b"keep me")  # running again never touches the backup or the marks
    assert store.list_marks(tmp_path) == marks
    assert backup.read_bytes() == b"keep me"
    assert mark(tmp_path)["source"] == "chat"  # the new table takes new marks


def test_a_new_database_has_no_backup(tmp_path):
    mark(tmp_path)
    assert not store.db_path(tmp_path).with_name(store.BACKUP).exists()


def test_old_studies_stay_and_new_folders_have_none(tmp_path):
    """0.4.0: studies and experiments are no longer read or written, never dropped."""
    import sqlite3

    new = tmp_path / "new"
    store.connect(new).close()
    with sqlite3.connect(store.db_path(new)) as con:
        names = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "studies" not in names and "experiments" not in names and "marks" in names
    old = tmp_path / "old"
    store.db_path(old).parent.mkdir(parents=True)
    with sqlite3.connect(store.db_path(old)) as con:
        con.execute("CREATE TABLE studies (id INTEGER PRIMARY KEY, pattern TEXT)")
        con.execute("INSERT INTO studies (pattern) VALUES ('wyckoff')")
    store.connect(old).close()
    with sqlite3.connect(store.db_path(old)) as con:
        assert con.execute("SELECT pattern FROM studies").fetchall() == [("wyckoff",)]
