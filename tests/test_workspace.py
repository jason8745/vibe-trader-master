from vibe import workspace


def test_guide_reports_an_unopened_folder(isolated):
    assert workspace.missing() is not None
    assert "尚未開啟" in workspace.guide() and str(isolated / "research") in workspace.guide()


def test_open_workspace_creates_and_remembers_the_folder(isolated):
    chosen = isolated / "elsewhere"
    assert workspace.open_workspace(str(chosen)).startswith("已建立並開啟研究資料夾")
    assert workspace.path() == chosen.resolve()
    assert (chosen / ".vibe").is_dir() and workspace.missing() is None
    assert workspace.open_workspace("").startswith("已開啟研究資料夾")
    assert workspace.path() == chosen.resolve()


def test_env_override_wins_and_is_not_recorded(isolated, monkeypatch):
    monkeypatch.setenv("VIBE_WORKSPACE", str(isolated / "tests"))
    workspace.open_workspace("")
    monkeypatch.delenv("VIBE_WORKSPACE")
    assert workspace.path() == isolated / "research"
