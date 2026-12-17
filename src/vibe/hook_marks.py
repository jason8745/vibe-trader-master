"""UserPromptSubmit hook: hands Claude the user's pending marks with every message.

Standard library only and Python 3.9+, so the system python3 runs it in a few milliseconds
without uv or pandas. Prints nothing when there is no research folder or no pending mark.

    python3 src/vibe/hook_marks.py
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import store  # noqa: E402  (stdlib-only modules shared with the server)
import workspace  # noqa: E402

LIMIT = 20
KIND = {"is": "是", "is_not": "不是", "action": "交易意圖"}
SOURCE = {"chat": "對話", "dashboard": "dashboard"}


def pending() -> list[tuple]:
    db = workspace.state_dir(workspace.path()) / "vibe.db"
    if not db.is_file():
        return []
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            return con.execute(store.PENDING_MARKS_SQL).fetchall()
        finally:
            con.close()
    except sqlite3.Error:
        return []


def review_pending() -> int:
    """How many review-layer items wait for the user (a count only: the hook never lists them)."""
    db = workspace.state_dir(workspace.path()) / "vibe.db"
    if not db.is_file():
        return 0
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            return con.execute(store.PENDING_REVIEWS_SQL).fetchone()[0]
        finally:
            con.close()
    except sqlite3.Error:  # no review table yet
        return 0


def review_line(n: int) -> str | None:
    if not n:
        return None
    return f"審查層有 {n} 筆待討論的項目（衝突或無法驗證）。使用者要求時，以 list_review_items 查詢並討論；不必逐筆主動提出。"


def context(rows: list[tuple]) -> str | None:
    if not rows:
        return None
    lines = [
        f"使用者有 {len(rows)} 筆尚未討論的標記。請依 /vibe:marks 的步驟逐筆提出解讀、"
        "要調整的條件與要存成策略新版的調整，經使用者確認後才調整，處理完畢後呼叫 resolve_marks："
    ]
    for i, sym, date, kind, label, quote, source in rows[:LIMIT]:
        src = SOURCE.get(source, "dashboard，原為盲測")  # a 0.2.x database not yet migrated
        lines.append(f"- #{i} {sym} {date} {KIND[kind]} {label}（{src}）「{quote}」")
    if len(rows) > LIMIT:
        lines.append(f"另有 {len(rows) - LIMIT} 筆，請以 list_marks 查詢。")
    return "\n".join(lines)


def main() -> None:
    text = "\n\n".join(x for x in (context(pending()), review_line(review_pending())) if x)
    if text:
        out = {
            "hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": text}
        }
        print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
