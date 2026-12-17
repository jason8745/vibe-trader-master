"""Review layer (0.2.0 PR B1): truncated charts, T-n bands, bar-local checks and the session."""

import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from conftest import list_reviews

from vibe import machine
from vibe import review as R
from vibe.patterns.wyckoff import WYCKOFF

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = Path(__file__).parent / "fixtures" / "2330.TW.csv"


@pytest.fixture(scope="module")
def bars():
    return pd.read_csv(FIXTURE, index_col="date", parse_dates=["date"]).loc[
        "2015-01-01":"2025-10-31"
    ]


def t_of(bars, asof, date):
    """T-n of date in the chart at asof."""
    cut = bars.loc[:asof]
    return len(cut) - 1 - cut.index.get_loc(pd.Timestamp(date))


SC_DATE, ASOF = (
    "2019-05-28",
    "2019-07-31",
)  # the program's SC on 2330 (bar-local: vol_max60, bearish)


def test_bands_are_checked_against_asof_and_width(bars):
    with pytest.raises(R.ReviewError, match="晚於 asof"):
        R.parse_band([2, -1], 160)
    with pytest.raises(R.ReviewError, match="超過上限 5 根"):
        R.parse_band([10, 5], 160)
    with pytest.raises(R.ReviewError, match="a ≥ b"):
        R.parse_band([3, 5], 160)
    assert R.parse_band([4, 0], 160) == (4, 0)


def test_an_anchor_on_the_first_bar_is_confirmed_at_the_band_end(bars):
    k = t_of(bars, ASOF, SC_DATE)
    (it,) = R.classify(bars, ASOF, [{"band": [k, k - 2], "code": "SC", "action": "補上"}])
    assert it["class"] == R.VERIFIED and it["anchor"] == SC_DATE
    end = bars.loc[:ASOF].index[-1 - (k - 2)].date().isoformat()
    assert it["confirmed_on"] == end and it["confirmed_on"] > it["anchor"]
    notes = [r for r in it["conditions"] if r["passed"] is None]
    assert [r["name"] for r in notes] == ["state"] and "需前序，未檢查" in notes[0]["note"]


def test_a_band_where_no_bar_passes_is_a_conflict(bars):
    k = t_of(bars, ASOF, SC_DATE)
    (it,) = R.classify(bars, ASOF, [{"band": [k - 10, k - 12], "code": "BC", "action": "補上"}])
    assert it["class"] == R.CONFLICT_FAILED and len(it["tried"]) == 3


def test_an_event_with_no_bar_local_condition_cannot_be_verified(bars):
    (it,) = R.classify(bars, ASOF, [{"band": [3, 1], "code": "AR", "action": "補上"}])
    assert it["class"] == R.UNVERIFIABLE
    assert all(r["passed"] is None for r in it["conditions"])


def test_vetoing_a_program_event_is_a_conflict_and_needs_one_in_the_band(bars):
    k = t_of(bars, ASOF, SC_DATE)
    (it,) = R.classify(bars, ASOF, [{"band": [k + 1, k - 1], "code": "SC", "action": "否決"}])
    assert it["class"] == R.CONFLICT_VETO and it["program"] == SC_DATE
    with pytest.raises(R.ReviewError, match="沒有程式的 BC 事件"):
        R.classify(bars, ASOF, [{"band": [k + 1, k - 1], "code": "BC", "action": "否決"}])


def test_bar_local_values_match_the_program_on_its_own_events(bars):
    lab = machine.run(bars, WYCKOFF, "X")
    x = machine.Ctx(bars, {})
    pos = {d.date().isoformat(): i for i, d in enumerate(bars.index)}
    checked = 0
    for e in lab.events:
        if not R.LOCAL.get(e.code):
            continue
        rows, ok, known = R.condition_table(x, e.code, pos[e.date], len(bars) - 1)
        prog = {c["name"]: c["value"] for c in e.conditions}
        for r in rows:
            if r["passed"] is not None:
                assert r["value"] == pytest.approx(prog[r["name"]]), (e.code, e.date, r["name"])
        assert ok and known == pos[e.confirmed_on], (e.code, e.date)
        checked += 1
    assert checked >= 10


def test_the_chart_is_drawn_from_truncated_data(bars):
    png = R.render(bars, ASOF)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    later = bars.copy()
    late = later.index > pd.Timestamp(ASOF)
    later.loc[late, ["open", "high", "low", "close"]] *= np.linspace(0.3, 3, late.sum())[:, None]
    assert R.image_hash(R.render(later, ASOF)) == R.image_hash(png)
    assert R.image_hash(R.render(bars, "2019-08-01")) != R.image_hash(png)


def test_review_points_add_a_chart_every_20_bars_away_from_state_changes(bars):
    lab = machine.run(bars, WYCKOFF, "X")
    dates = [d.date().isoformat() for d in bars.index]
    pts = R.review_points(bars)  # default: the last 250 bars
    s = len(dates) - R.SPAN
    key = {dates.index(x.start) for x in lab.spans[1:] if dates.index(x.start) >= s}
    key.add(len(dates) - 1)
    regular = [i for i in range(s, len(dates), R.EVERY) if all(abs(i - k) >= R.NEAR for k in key)]
    assert pts == [dates[i] for i in sorted(key | set(regular))]
    assert pts[-1] == "2025-10-31" and pts[0] >= dates[s]
    assert len(regular) >= 8  # a stuck stretch still gets charts
    gaps = [abs(i - k) for i in regular for k in key]
    assert min(gaps) >= R.NEAR
    assert R.review_points(bars, "2019-01-01")[0] >= "2019-01-01"
    assert R.token_estimate(1) == 9000 and R.token_estimate(3) == 17400


def test_the_reviewer_agent_has_exactly_one_tool_and_the_prompt_version():
    text = (ROOT / "agents" / "wyckoff-reviewer.md").read_text(encoding="utf-8")
    front = text.split("---")[1]
    (tools,) = re.findall(r"^tools:\s*(.+)$", front, re.M)
    assert tools.strip() == "mcp__plugin_vibe_vibe__review_image"
    assert f"prompt-version: {R.PROMPT_VERSION}" in text


ALIASES = {"opus", "sonnet", "haiku", "fable", "inherit", "default"}


def test_the_reviewer_model_is_a_fixed_full_id():
    model = R.reviewer_model()
    assert model and model not in ALIASES
    assert re.fullmatch(r"[a-z]+-[a-z]+-\d+(-\d+)*", model), model  # a full id, not an alias


def test_a_refusal_for_the_reviewer_carries_no_date():
    assert (
        R.to_reviewer("帶寬為 6 根，超過上限 5 根。")
        == "上一則被拒：帶寬為 6 根，超過上限 5 根。，請重寫"
    )
    assert R.DATE.search(R.to_reviewer("2019-05-28 至 2019-06-03 不成立")) is None


def test_the_model_is_read_from_the_plugin_root_the_launcher_passes(tmp_path, monkeypatch):
    agent = tmp_path / "agents" / "wyckoff-reviewer.md"
    agent.parent.mkdir()
    monkeypatch.setenv("VIBE_PLUGIN_ROOT", str(tmp_path))
    agent.write_text("---\nname: x\nmodel: some-model-1\n---\n", encoding="utf-8")
    assert R.reviewer_model() == "some-model-1"
    agent.write_text("---\nname: x\nmodel: inherit\n---\n", encoding="utf-8")
    assert R.reviewer_model() is None


def test_numbers_in_reasons_are_found():
    for bad in ("一倍半", "3 倍", "兩成", "三千張", "均量的 1.5 倍", "二十根", "三天", "兩週"):
        assert R.number_violations(bad), bad
    for ok in (
        "一致",
        "一張圖",
        "上一張",
        "這張圖",
        "這一張",
        "T-12",
        "T-12～T-8 之間",
        "六十日均線",
        "二十日均量",
        "連續數根",
    ):
        assert R.number_violations(ok) == [], ok


def test_rule_hints_appear_at_the_threshold_only():
    def item(cls, code="SC"):
        return {"class": cls, "code": code, "target": code}

    four = [item(R.CONFLICT_VETO)] * 4 + [item(R.CONFLICT_FAILED)] * 5 + [item(R.UNVERIFIABLE)] * 9
    hints = R.rule_hints(four)
    assert len(hints) == 1 and hints[0].startswith(f"SC 的「{R.CONFLICT_FAILED}」已累積 5 筆")
    assert "未經使用者同意，不修改規則" in hints[0]
    assert len(R.rule_hints(four + [item(R.CONFLICT_VETO)])) == 2
    assert R.rule_hints(four, pattern_min=4)[0].startswith(f"SC 的「{R.CONFLICT_VETO}」已累積 4 筆")


def test_resolving_review_items_needs_a_known_decision_and_a_note(tmp_path):
    from vibe import store

    sess = store.start_review_session(
        tmp_path, "2330.TW", "2025-01-02", "2025-01-03", {}, ["2025-01-02"], "m-1", "1"
    )
    store.add_review(
        tmp_path,
        sess["id"],
        "2025-01-02",
        "拉升中",
        "中",
        False,
        [
            {
                "class": R.CONFLICT_VETO,
                "code": "SC",
                "action": "否決",
                "band": ["2025-01-01", "2025-01-02"],
            }
        ],
        "h",
    )
    (it,) = store.list_review_items(tmp_path, status="pending")
    with pytest.raises(ValueError, match="處理方式須為"):
        store.resolve_review_items(tmp_path, [it["id"]], "刪除", "x")
    with pytest.raises(ValueError, match="理由"):
        store.resolve_review_items(tmp_path, [it["id"]], "同意 Claude", " ")
    (done,) = store.resolve_review_items(tmp_path, [it["id"]], "同意 Claude", "此處確為上升趨勢")
    assert (done["status"], done["decision"]) == ("resolved", "同意 Claude")
    with pytest.raises(ValueError, match="查無待討論"):
        store.resolve_review_items(tmp_path, [it["id"]], "維持程式", "再改一次")


def test_bands_overlap_when_they_share_a_bar():
    assert machine.overlaps((3, 5), (5, 9)) and machine.overlaps(
        ("2019-05-28", "2019-05-30"), ("2019-05-30", "2019-05-30")
    )
    assert not machine.overlaps((3, 5), (6, 9))


def test_a_restated_proposal_is_listed_once(tmp_path):
    from vibe import store

    pts = ["2025-01-02", "2025-01-03"]
    sess = store.start_review_session(tmp_path, "2330.TW", pts[0], pts[1], {}, pts, "m-1", "2")
    veto = {"class": R.CONFLICT_VETO, "code": "SC", "action": "否決"}
    store.add_review(
        tmp_path,
        sess["id"],
        pts[0],
        "拉升中",
        "中",
        False,
        [veto | {"band": ["2024-12-26", "2024-12-30"]}],
        "h",
    )
    store.add_review(
        tmp_path,
        sess["id"],
        pts[1],
        "拉升中",
        "中",
        False,
        [
            veto | {"band": ["2024-12-27", "2024-12-31"]},
            veto | {"band": ["2025-01-02", "2025-01-03"]},
        ],
        "h",
    )
    items = store.list_review_items(tmp_path)
    assert [x["band_start"] for x in items] == ["2024-12-26", "2025-01-02"]
    assert len(list_reviews(tmp_path)[1]["items"]) == 2  # the review itself keeps both
