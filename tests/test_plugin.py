import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_plugin_marketplace_server_and_readme_agree_on_the_name():
    plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    manifest = json.loads((ROOT / "src" / "vibe" / "mcp_manifest.json").read_text(encoding="utf-8"))
    assert plugin["name"] == "vibe" and list(plugin["mcpServers"]) == ["vibe"]
    assert market["name"] == "vibe-trader-master"
    assert [p["name"] for p in market["plugins"]] == ["vibe"]
    assert manifest["serverInfo"]["name"] == "vibe"
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "/plugin install vibe@vibe-trader-master" in readme


def test_versions_agree():
    plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    from vibe import __version__

    market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    assert plugin["version"] == __version__ == market["plugins"][0]["version"] == "1.0.1"


SKILLS = ("start", "marks", "strategy", "concept", "learn")


def test_skills_with_formal_descriptions_and_a_next_step():
    import re

    for name in SKILLS:
        text = (ROOT / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
        head = re.match(r"---\nname: (.+)\ndescription: (.+)\n---\n", text)
        assert head and head.group(1) == name, name
        assert re.search(r"[一-鿿]", head.group(2)), name
        assert "get_research_guide" in text, name
        assert "最後提示下一步" in text.strip().splitlines()[-1], name
    start = (ROOT / "skills" / "start" / "SKILL.md").read_text(encoding="utf-8")
    assert "盲測" not in start and "Claude 呼叫 `show`" in start and "BC.variant" in start


def test_guide_has_the_glossary_and_marks_are_hindsight():
    guide = (ROOT / "src" / "vibe" / "guide.md").read_text(encoding="utf-8")
    assert "先盲測" not in guide and "一律是事後判斷" in guide
    for term in (
        "前視偏差",
        "倖存者偏差",
        "過度擬合",
        "樣本內／樣本外",
        "基準率",
        "命中率",
        "二項檢定與 p 值",
        "多重比較",
        "暖機期",
    ):
        assert f"| {term} |" in guide, term
    # 1.0.0: one source per procedure: the marks steps live in /vibe:marks, the video steps in
    # /vibe:concept; the guide points at them
    assert "/vibe:marks" in guide and "## 從影片／策略到型態" not in guide
    marks = (ROOT / "skills" / "marks" / "SKILL.md").read_text(encoding="utf-8")
    assert "resolve_marks" in marks and "一律是事後判斷" in marks
    concept = (ROOT / "skills" / "concept" / "SKILL.md").read_text(encoding="utf-8")
    assert "yt-dlp" in concept and "docs/" not in concept


def test_an_updated_plugin_rebuilds_the_server():
    """The launcher runs `uv tool run --from <plugin dir>`; without source cache keys uv keeps
    serving the package built from an older checkout (seen while building 0.1.0)."""
    import tomllib

    keys = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["uv"][
        "cache-keys"
    ]
    files = {k["file"] for k in keys}
    assert {"pyproject.toml", "src/**/*.py", "src/**/*.md", "src/**/*.json"} <= files


def test_every_observation_formula_in_the_guide_parses():
    import re

    from vibe import formula as Fm

    guide = (ROOT / "src" / "vibe" / "guide.md").read_text(encoding="utf-8")
    table = guide[guide.index("| 使用者說 | 公式（暫定） | 出處 |") :].split("\n\n")[0]
    formulas = re.findall(r"^\s*\| [^|]+ \| `([^`]+)` \|", table, re.M)
    assert len(formulas) >= 10
    for f in formulas:
        Fm.parse(f)  # whitelisted, look-back only


def test_the_network_allowlist_covers_every_data_source():
    import re

    hosts = set(
        json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))[
            "network"
        ]["hosts"]
    )
    used = {
        h
        for p in (ROOT / "src" / "vibe").rglob("*.py")
        for h in re.findall(r"https://([a-z0-9.-]+)", p.read_text(encoding="utf-8"))
    }
    used -= {"www.apache.org", "www.tradingview.com"}  # licence and chart-library links
    assert used <= hosts, used - hosts


def test_every_planted_bug_still_finds_its_code():
    """A mutant whose text is gone fails its own assert, then the suite runs on unmutated code
    and reports SURVIVED. This only reads the script; it plants nothing."""
    import shlex

    text = (ROOT / "scripts" / "mutation_check.sh").read_text(encoding="utf-8")
    body = text[text.index("\nmutate src/") : text.index("\nsummary\n")]
    words = shlex.split(body)
    assert len(words) % 5 == 0 and words[::5] == ["mutate"] * (len(words) // 5)
    for i in range(0, len(words), 5):
        _, file, old, new, label = words[i : i + 5]
        assert old in (ROOT / file).read_text(encoding="utf-8"), label
        assert old != new, label


def test_the_guide_does_not_make_read_only_tools_avoid_the_out_of_sample():
    """Claude avoided the last two years in describe and asked before looking, mixing up
    look-ahead with a used-up out-of-sample. Read-only tools look at any period directly."""
    guide = (ROOT / "src" / "vibe" / "guide.md").read_text(encoding="utf-8")
    rule = next(line for line in guide.splitlines() if "前視偏差與樣本外是兩件事" in line)
    for tool in ("`describe`", "`diagnose`", "`fit_stretch`", "`annotate`"):
        assert tool in rule
    assert "不迴避" in rule and "不先徵詢" in rule
