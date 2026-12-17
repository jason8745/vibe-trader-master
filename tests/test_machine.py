"""The state machine on a hand-built Wyckoff cycle (tests/synthetic.py)."""

import pytest
from synthetic import cycle

from vibe import machine
from vibe.patterns.wyckoff import ACC, DIST, DOWN, HOLD, UP, WYCKOFF


def label(bars, **kw):
    lab = machine.run(bars, WYCKOFF, "SYN", **kw)
    pos = {d.date().isoformat(): i for i, d in enumerate(bars.index)}
    return lab, pos


def test_full_cycle_finds_all_16_events_on_their_planted_bars():
    bars, marks = cycle()
    lab, pos = label(bars)
    found = {e.code: pos[e.date] for e in lab.events}
    lock = next(e for e in lab.events if e.code == "LockUp")
    assert len(lab.events) == 16 and len(marks) == 16
    assert found == {k: (v[0] if isinstance(v, tuple) else v) for k, v in marks.items()}
    assert (pos[lock.date], pos[lock.end]) == marks["LockUp"]
    assert all(e.confidence == 1.0 for e in lab.events), [
        (e.code, [c["name"] for c in e.conditions if not c["passed"]]) for e in lab.events
    ]


def test_states_ranges_and_chain_follow_the_events():
    bars, m = cycle()
    lab, pos = label(bars)
    assert [(s.state, pos[s.start]) for s in lab.spans] == [
        (machine.UNDEFINED, 0),
        (DOWN, 79),  # first bar with a 60-day MA slope
        (ACC, m["SC"]),
        (UP, m["JAC"] + HOLD),  # from the confirmation bar: the breakout + 2 held closes
        (DIST, m["BC"]),
        (DOWN, m["SOW"] + HOLD),
    ]
    acc, dist = lab.ranges
    assert (acc.kind, pos[acc.start], pos[acc.end]) == ("accumulation", m["SC"], m["JAC"])
    assert (acc.bottom, acc.top) == (bars.low.iloc[m["SC"]], bars.high.iloc[m["AR"]])
    assert (acc.bottom_from, acc.top_from) == ("SC", "AR")
    assert (dist.kind, pos[dist.start], pos[dist.end]) == ("distribution", m["BC"], m["SOW"])
    assert (dist.top, dist.bottom) == (bars.high.iloc[m["BC"]], bars.low.iloc[m["AR_D"]])
    ids = {e.code: e.id for e in lab.events}
    trig = {e.code: e.trigger_id for e in lab.events}
    expected = {"PS": None, "SC": None, "AR": "SC", "ST": "AR", "Spring": "ST", "JAC": "AR"}
    expected |= {"SpringPOC": "ST"}
    expected |= {"BU": "JAC", "LockUp": "JAC", "PSY": "JAC", "BC": "JAC", "AR_D": "BC"}
    expected |= {"ST_D": "AR_D", "UTAD": "ST_D", "SOW": "AR_D", "LPSY": "SOW"}
    assert trig == {k: (ids[v] if v else None) for k, v in expected.items()}
    sc = next(e for e in lab.events if e.code == "SC")
    assert (sc.state_before, sc.state_after) == (DOWN, ACC)


@pytest.mark.parametrize("days,found", [(0, True), (1, True), (3, True), (4, False)])
def test_spring_must_be_back_inside_within_three_days(days, found):
    bars, m = cycle(spring_back=days)
    lab, pos = label(bars)
    springs = [e for e in lab.events if e.code == "Spring"]
    assert bool(springs) == found
    if found:
        (s,) = springs
        assert pos[s.date] == m["Spring"]  # dated on the break bar
        assert next(c for c in s.conditions if c["name"] == "back_inside")["value"] == days


def test_no_event_depends_on_later_bars():
    bars, _ = cycle()
    full, _ = label(bars)
    for cut in (110, 130, 150, 175, 190):
        part, _ = label(bars.iloc[:cut])
        # Events dated well before the cut are already known on the cut, with the same values,
        # except JAC's documented confirmation over the next three closes.
        old = [e for e in full.events if e.date < bars.index[cut - 12].date().isoformat()]
        got = {(e.code, e.date) for e in part.events}
        assert {(e.code, e.date) for e in old} <= got, cut


def test_params_override_thresholds_and_unknown_keys_fail():
    bars, _ = cycle()
    lab, _ = label(bars, params={"SC.vol_max60": 2.0})
    assert "SC" not in {e.code for e in lab.events}
    lab, _ = label(bars, params={"ST.vol_vs_sc": 0.05})
    st = [e for e in lab.events if e.code == "ST"]
    assert not st
    with pytest.raises(ValueError, match="未知的參數"):
        label(bars, params={"SC.nope": 1})


def test_conditions_carry_value_threshold_and_concept():
    bars, _ = cycle()
    lab, _ = label(bars)
    sc = next(e for e in lab.events if e.code == "SC")
    vr = next(c for c in sc.conditions if c["name"] == "vol_ratio20")
    assert vr["op"] == ">=" and vr["threshold"] == 2.0 and vr["value"] >= 2 and vr["passed"]
    assert vr["required"] is False and vr["concept_ref"].endswith("§4 SC")


def test_a_second_cycle_starts_fresh():
    from synthetic import Tape

    tape = Tape()
    cycle(t=tape)
    first_len = len(tape.rows)
    bars, m2 = cycle(t=tape)
    lab, pos = label(bars)
    second = {e.code: pos[e.date] for e in lab.events if pos[e.date] >= first_len}
    assert second == {k: (v[0] if isinstance(v, tuple) else v) for k, v in m2.items()}


def test_second_cycle_climax_points_back_to_the_previous_segment():
    from synthetic import Tape

    tape = Tape()
    cycle(t=tape)
    bars, _ = cycle(t=tape)
    lab, _ = label(bars)
    sow1 = next(e for e in lab.events if e.code == "SOW")
    sc2 = [e for e in lab.events if e.code == "SC"][1]
    ps2 = [e for e in lab.events if e.code == "PS"][1]
    assert sc2.trigger_id == sow1.id and ps2.trigger_id == sow1.id


def test_real_breakdown_invalidates_the_accumulation_range():
    from synthetic import false_accumulation

    bars, m = false_accumulation()
    lab, pos = label(bars)
    (r,) = lab.ranges
    assert r.invalid == "跌破未收回" and pos[r.end] == m["invalid"] == m["break"] + 3
    assert [(s.state, pos[s.start]) for s in lab.spans][-2:] == [
        (ACC, m["SC"]),
        (DOWN, m["invalid"] + 1),
    ]
    assert "Spring" not in {e.code for e in lab.events}


def test_no_ar_within_15_bars_invalidates_the_range():
    from synthetic import false_accumulation

    bars, m = false_accumulation(breakdown=False)
    lab, pos = label(bars)
    (r,) = lab.ranges
    assert r.invalid == "SC 之後 15 根內 AR 未成立" and r.top is None
    assert pos[r.end] == m["SC"] + 15
    assert lab.spans[-1].state == DOWN and pos[lab.spans[-1].start] == m["SC"] + 16


def test_jac_and_sow_need_the_next_hold_closes_beyond_the_line():
    """Video 29:22–33:00: the breakout holds 2–3 days. Dated on the breakout bar, confirmed on the
    (hold+1)-th; a close back inside the range in between means no event."""
    bars, m = cycle()
    lab, pos = label(bars)
    for code in ("JAC", "SOW"):
        e = next(e for e in lab.events if e.code == code)
        assert (pos[e.date], pos[e.confirmed_on]) == (m[code], m[code] + HOLD), code
        held = next(c for c in e.conditions if c["name"] == "hold")
        assert held["required"] and held["value"] == HOLD and held["passed"], code
    short, _ = label(bars.iloc[: m["JAC"] + HOLD])  # one held close: not yet
    assert "JAC" not in {e.code for e in short.events}
    three = machine.run(bars, WYCKOFF, "X", {"JAC.hold": 3})
    (j,) = [e for e in three.events if e.code == "JAC"]
    assert (pos[j.date], pos[j.confirmed_on]) == (m["JAC"], m["JAC"] + 3)
    back = bars.copy()  # the second close after the breakout falls back under the top
    k = back.index[m["JAC"] + 2]
    top = next(r for r in lab.ranges if r.kind == "accumulation").top
    back.loc[k, ["low", "close"]] = [top - 1.0, top - 0.5]
    back.loc[k, "open"] = min(back.loc[k, "open"], back.loc[k, "high"])
    jacs = [e for e in machine.run(back, WYCKOFF, "X").events if e.code == "JAC"]
    assert all(pos[e.date] != m["JAC"] for e in jacs)


def test_spring_poc_breaks_the_volume_peak_on_light_volume_into_a_thin_bucket():
    from vibe import factors as F

    bars, m = cycle()
    lab, pos = label(bars)
    (e,) = [e for e in lab.events if e.code == "SpringPOC"]
    v = {c["name"]: c["value"] for c in e.conditions}
    i = m["SpringPOC"]
    poc = F.poc_at(bars, m["SC"], i)  # the range's profile up to the bar before the break
    assert (pos[e.date], pos[e.confirmed_on]) == (i, i)
    assert v["low_below_poc"] == pytest.approx(bars.low.iloc[i] - poc) and v["low_below_poc"] < 0
    assert v["back_inside"] == 0 and v["vol_ratio20"] < 1 and v["lvn"] < 0.5
    assert bars.close.iloc[i] >= poc > bars.low.iloc[i] and bars.close.iloc[i - 1] >= poc
    assert e.trigger_id == next(x.id for x in lab.events if x.code == "ST")


@pytest.mark.parametrize("days,found", [(0, True), (2, True), (3, True), (4, False)])
def test_spring_poc_must_close_back_on_the_peak_within_three_days(days, found):
    bars, m = cycle(poc_back=days)
    lab, pos = label(bars)
    hits = [e for e in lab.events if e.code == "SpringPOC"]
    assert bool(hits) == found
    if found:
        (e,) = hits
        assert (pos[e.date], pos[e.confirmed_on]) == (m["SpringPOC"], m["SpringPOC"] + days)
        assert next(c["value"] for c in e.conditions if c["name"] == "back_inside") == days


def test_spring_poc_measures_the_peak_before_the_break_bar():
    from vibe import factors as F

    bars, m = cycle(poc_back=1, poc_volume=200_000)  # would move the peak if it were counted
    lab, _ = label(bars)
    (e,) = [e for e in lab.events if e.code == "SpringPOC"]
    i = m["SpringPOC"]
    before = F.poc_at(bars, m["SC"], i)
    assert F.poc_at(bars, m["SC"], i + 1) != before
    low_below = next(c["value"] for c in e.conditions if c["name"] == "low_below_poc")
    assert low_below == pytest.approx(bars.low.iloc[i] - before)


def test_spring_poc_cannot_break_on_the_st_bar():
    from synthetic import st_under_the_peak

    from vibe import factors as F

    bars, m = st_under_the_peak()
    lab, pos = label(bars)
    st = next(e for e in lab.events if e.code == "ST")
    i = m["ST"]
    assert pos[st.date] == i
    poc = F.poc_at(bars, m["SC"], i)
    assert bars.low.iloc[i] < poc <= bars.close.iloc[i] and bars.close.iloc[i - 1] >= poc
    assert "SpringPOC" not in {e.code for e in lab.events}


def test_spring_poc_lvn_measures_the_profile_before_the_break_bar():
    from vibe import factors as F

    bars, m = cycle(poc_back=1, poc_volume=200_000)
    lab, _ = label(bars)
    (e,) = [e for e in lab.events if e.code == "SpringPOC"]
    i, low = m["SpringPOC"], bars.low.iloc[m["SpringPOC"]]
    lvn = next(c["value"] for c in e.conditions if c["name"] == "lvn")
    assert lvn == pytest.approx(F.lvn_at(bars, m["SC"], i, low))
    assert F.lvn_at(bars, m["SC"], i + 1, low) != pytest.approx(lvn)
