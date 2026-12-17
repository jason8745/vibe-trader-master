"""The UserPromptSubmit hook that hands Claude the user's pending marks."""

import ast
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from vibe import store, workspace

HOOK = Path(__file__).resolve().parents[1] / "src" / "vibe" / "hook_marks.py"
ROOT = HOOK.parents[2]


def run_hook(ws: Path) -> tuple[str, float]:
    env = dict(os.environ, VIBE_WORKSPACE=str(ws))
    t0 = time.perf_counter()
    out = subprocess.run(
        [sys.executable, "-I", str(HOOK)], env=env, capture_output=True, text=True, check=True
    )
    return out.stdout, time.perf_counter() - t0


def add(ws, n=1, **kw):
    return [
        store.add_mark(
            ws, "2330.TW", f"2025-03-{d + 1:02d}", "is", "Spring", f"第 {d + 1} 筆", "chat", **kw
        )
        for d in range(n)
    ]


def test_no_research_folder_prints_nothing(tmp_path):
    assert run_hook(tmp_path / "nowhere")[0] == ""
    assert not (tmp_path / "nowhere").exists()  # the hook never creates anything


def test_no_pending_marks_prints_nothing(tmp_path):
    workspace_dir = tmp_path / "ws"
    (workspace_dir / ".vibe").mkdir(parents=True)
    assert run_hook(workspace_dir)[0] == ""  # no database yet
    (m,) = add(workspace_dir)
    store.resolve_marks(workspace_dir, [m["id"]], "維持原定義")
    assert run_hook(workspace_dir)[0] == ""


def test_pending_marks_are_injected_until_resolved(tmp_path):
    a, b = add(tmp_path, 2)
    out, took = run_hook(tmp_path)
    ctx = json.loads(out)["hookSpecificOutput"]
    assert ctx["hookEventName"] == "UserPromptSubmit"
    text = ctx["additionalContext"]
    assert "2 筆尚未討論的標記" in text and "resolve_marks" in text
    assert f"#{a['id']} 2330.TW 2025-03-01 是 Spring（對話）「第 1 筆」" in text
    store.resolve_marks(tmp_path, [a["id"]], "已將 Spring 量比門檻由 1.5 倍調整為 2 倍")
    text = json.loads(run_hook(tmp_path)[0])["hookSpecificOutput"]["additionalContext"]
    assert f"#{a['id']} " not in text and f"#{b['id']} " in text and "1 筆尚未討論" in text
    assert took < 2.0, took  # the interpreter's own start-up dominates; the query is instant


def test_at_most_twenty_marks_are_listed(tmp_path):
    add(tmp_path, 25)
    text = json.loads(run_hook(tmp_path)[0])["hookSpecificOutput"]["additionalContext"]
    assert text.count("\n- #") == 20 and "另有 5 筆，請以 list_marks 查詢。" in text


def test_the_query_itself_is_fast(tmp_path, monkeypatch):
    import importlib.util

    add(tmp_path, 25)
    monkeypatch.setenv("VIBE_WORKSPACE", str(tmp_path))
    spec = importlib.util.spec_from_file_location("hook_marks", HOOK)
    hook = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hook)
    t0 = time.perf_counter()
    text = hook.context(hook.pending())
    assert time.perf_counter() - t0 < 0.1 and text


def test_hook_is_python39_and_standard_library_only():
    for path in (HOOK, HOOK.with_name("workspace.py"), HOOK.with_name("store.py")):
        src = path.read_text(encoding="utf-8")
        tree = ast.parse(src, feature_version=(3, 9))
        mods = {
            a.name.split(".")[0]
            for n in ast.walk(tree)
            if isinstance(n, ast.Import)
            for a in n.names
        }
        mods |= {
            n.module.split(".")[0]
            for n in ast.walk(tree)
            if isinstance(n, ast.ImportFrom) and n.module
        }
        assert mods <= set(sys.stdlib_module_names) | {"workspace", "store"}, (path.name, mods)
        assert "from __future__ import annotations" in src  # `X | None` hints on 3.9


def test_plugin_registers_the_hook():
    cfg = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    (entry,) = cfg["hooks"]["UserPromptSubmit"]
    assert entry["hooks"][0]["command"].endswith('/src/vibe/hook_marks.py"')
    assert workspace.state_dir(Path("x")) == Path("x") / ".vibe"


def _review_items(ws, classes):
    sess = store.start_review_session(
        ws, "2330.TW", "2025-01-02", "2025-01-03", {}, ["2025-01-02"], "m-1", "1"
    )
    items = [
        {"class": c, "action": "否決", "code": "SC", "band": ["2025-01-01", "2025-01-02"]}
        for c in classes
    ]
    store.add_review(ws, sess["id"], "2025-01-02", "拉升中", "中", False, items, "h")
    return [x["id"] for x in store.list_review_items(ws)]


def test_review_conflicts_are_counted_never_listed(tmp_path):
    from vibe import review as R

    assert store.REVIEW_PENDING == R.PENDING
    ids = _review_items(tmp_path, [R.CONFLICT_VETO, R.UNVERIFIABLE, R.VERIFIED])
    text = json.loads(run_hook(tmp_path)[0])["hookSpecificOutput"]["additionalContext"]
    assert "審查層有 2 筆待討論" in text and "2025-01-02" not in text and "SC" not in text
    store.resolve_review_items(tmp_path, [ids[0]], "暫緩", "等更多資料再議")
    text = json.loads(run_hook(tmp_path)[0])["hookSpecificOutput"]["additionalContext"]
    assert "審查層有 1 筆待討論" in text
    store.resolve_review_items(tmp_path, [ids[1]], "維持程式", "結構判斷不足以改變定義")
    assert run_hook(tmp_path)[0] == ""
