"""The research folder and the research guide.

Standard library only: the instant-start launcher serves get_research_guide and
open_workspace from this module before pandas and the real server are installed.
"""

from __future__ import annotations

import os
from pathlib import Path

GUIDE = Path(__file__).with_name("guide.md")
DEFAULT = Path.home() / "Documents" / "vibe-research"


def _choice_file() -> Path:
    """Where open_workspace records the chosen folder, shared by the server, CLI and dashboard."""
    base = os.environ.get("VIBE_CONFIG") or Path.home() / ".config" / "vibe-trader-master"
    return Path(base) / "workspace"


def path() -> Path:
    """The research folder: VIBE_WORKSPACE (tests), else the last open_workspace, else the default."""
    override = os.environ.get("VIBE_WORKSPACE")
    if override:
        return Path(override).expanduser().resolve()
    f = _choice_file()
    if f.is_file():
        return Path(f.read_text(encoding="utf-8").strip())
    return DEFAULT


def state_dir(ws: Path) -> Path:
    return ws / ".vibe"


def missing() -> str | None:
    ws = path()
    if state_dir(ws).is_dir():
        return None
    return (
        f"研究資料夾尚未開啟：{ws}\n"
        "請先向使用者說明此資料夾用於存放標記與實驗紀錄，取得同意後呼叫 open_workspace。"
    )


def guide() -> str:
    ws = path()
    state = "已開啟" if state_dir(ws).is_dir() else "尚未開啟，建立前須徵得使用者同意"
    return f"{GUIDE.read_text(encoding='utf-8')}\n\n目前的研究資料夾：{ws}（{state}）"


def open_workspace(folder: str = "") -> str:
    """Create (if needed) and select the research folder; an empty folder means the current one."""
    ws = Path(folder).expanduser().resolve() if folder.strip() else path()
    existed = state_dir(ws).is_dir()
    state_dir(ws).mkdir(parents=True, exist_ok=True)
    if not os.environ.get("VIBE_WORKSPACE"):
        f = _choice_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(str(ws), encoding="utf-8")
    head = "已開啟研究資料夾" if existed else "已建立並開啟研究資料夾"
    return f"{head}：{ws}\n標記與實驗紀錄存放於 {state_dir(ws)}。"
