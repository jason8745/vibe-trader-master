"""Point-in-time monthly revenue (0.6.0): pages, visibility, gaps, Rpt, and where it shows."""

import datetime as dt
import gzip
import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from vibe import backtest as B
from vibe import formula as Fm
from vibe import fundamentals as F
from vibe import market
from vibe import strategies as S
from vibe.viewer import payload as P

PAGES = Path(__file__).parent / "fixtures" / "mops"
REAL_GET = F._get  # the module's own, imported before any test patches it


def page(name):
    return gzip.decompress((PAGES / f"{name}.html.gz").read_bytes())


def days(start, n, skip=()):
    """Weekdays from start, without the holidays in skip."""
    idx = pd.bdate_range(start, periods=n + len(skip))
    return idx[~idx.isin(pd.to_datetime(list(skip)))][:n]


def frame(index):
    c = np.linspace(100, 120, len(index))
    return pd.DataFrame({"open": c, "high": c, "low": c, "close": c, "volume": 1.0}, index=index)


def row(rev, prev, last):
    return {"industry": "半導體業", "rev": rev, "prev": prev, "last": last}


def attached(b, rows):
    todo = sorted(rows)
    cols, table = F.revenue(b, rows, todo)
    out = b.join(cols)
    out.attrs = {"fund": table}
    return out


# Pages -----------------------------------------------------------------------------------------


def test_a_recent_page_parses_to_the_fixture_numbers():
    r = F.parse(page("sii_114_9_0"))["2330"]
    assert (r["rev"], r["prev"], r["last"]) == (330980920, 335771691, 251872717)
    assert round(F._pct(r["rev"], r["prev"]), 2) == -1.43  # MOPS prints -1.42 (truncated)
    assert round(F._pct(r["rev"], r["last"]), 2) == 31.41
    assert "金融" in F.parse(page("sii_114_9_0"))["2881"]["industry"]


def test_a_2013_page_parses_and_not_applicable_is_nan():
    r = F.parse(page("sii_102_1_0"))["2330"]
    assert (r["rev"], r["last"]) == (47438687, 34606486)
    assert math.isnan(r["prev"])  # 不適用 in the first IFRS month
    assert F.parse(b"<html>no table</html>") == {}  # an absent page has no rows


def test_a_foreign_company_is_found_on_the_1_page_and_remembered(mops):
    rows, _ = F.monthly("1256.TW")
    assert rows[(2025, 9)]["rev"] == 419697
    asked = [u.rsplit("/", 1)[1] for u in mops]
    assert asked.index("t21sc03_114_9_0.html") < asked.index("t21sc03_114_9_1.html")
    assert '"sii:1256": 1' in (F._dir() / "where.json").read_text("utf-8")
    assert (F._dir() / "t21" / "sii_114_9_1.html").exists()  # whole pages are cached


def test_an_otc_stock_reads_the_otc_pages(mops):
    rows, todo = F.monthly("1264.TWO")
    assert rows[(2025, 9)]["rev"] == 626202
    assert all("/otc/" in u for u in mops)
    assert F.missing(rows, todo) == 0  # one report: no gap inside


def test_etfs_and_financial_companies_are_refused(mops):
    with pytest.raises(F.FundRefused, match="ETF"):
        F.monthly("0050.TW")
    with pytest.raises(F.FundRefused, match="金融保險業"):
        F.monthly("2881.TW")
    assert P.fund_payload("2881.TW", ["2025-10-15"]) is None  # no pane


def test_network_failures_retry_then_report_the_url(monkeypatch):
    monkeypatch.setattr(F, "_get", REAL_GET)  # the real one, without the network
    calls = []

    def boom(req, timeout):
        calls.append(req.full_url)
        raise OSError("down")

    monkeypatch.setattr(F.urllib.request, "urlopen", boom)
    monkeypatch.setattr(F.time, "sleep", lambda s: None)
    with pytest.raises(F.FundError, match="t21sc03_114_9_0"):
        F.page("sii", 2025, 9, 0)
    assert len(calls) == len(F.RETRY) + 1
    assert not (F._dir() / "t21" / "sii_114_9_0.html").exists()  # a failure is never cached


def test_a_recent_empty_page_is_fetched_again_and_an_old_one_is_cached(monkeypatch):
    calls = []
    monkeypatch.setattr(F, "_get", lambda url: calls.append(url) or b"<html></html>")
    today = dt.datetime.now(F.data.TAIPEI).date()
    y, m = today.year, today.month  # this month's deadline is next month: well within RECENT
    t21 = F._dir() / "t21"
    assert F.page("sii", y, m, 0) == b"<html></html>"
    assert not (t21 / f"sii_{y - 1911}_{m}_0.html").exists()
    F.page("sii", y, m, 0)
    assert len(calls) == 2  # fetched again
    F.page("sii", 2015, 3, 0)
    F.page("sii", 2015, 3, 0)
    assert (t21 / "sii_104_3_0.html").exists() and len(calls) == 3  # old: cached once
    monkeypatch.setattr(F, "_get", lambda url: calls.append(url) or page("sii_114_9_0"))
    F.page("sii", y, m, 1)
    assert (t21 / f"sii_{y - 1911}_{m}_1.html").exists()  # a recent page with rows is cached


def test_a_second_run_fetches_only_the_recent_pages_left_uncached(mops):
    F.monthly("1264.TWO")
    first = len(mops)
    F.monthly("1264.TWO")
    again = len(mops) - first
    assert 0 < again <= 4  # the last month or two, both pages; everything else is cached


# Visibility ------------------------------------------------------------------------------------


def test_a_report_is_not_visible_on_its_deadline_and_is_the_next_trading_day():
    b = frame(days("2025-09-01", 20))
    out = attached(b, {(2025, 8): row(110, 100, 100)})
    s = out["rev"]
    assert math.isnan(s[pd.Timestamp("2025-09-10")])  # the deadline itself
    assert s[pd.Timestamp("2025-09-11")] == 110


def test_a_holiday_deadline_moves_to_the_next_trading_day_first():
    # 2025-10-10 is a holiday: the deadline becomes 10-13, visible on 10-14
    b = frame(days("2025-10-01", 15, skip=["2025-10-10"]))
    s = attached(b, {(2025, 9): row(110, 100, 100)})["rev"]
    assert math.isnan(s[pd.Timestamp("2025-10-13")]) and s[pd.Timestamp("2025-10-14")] == 110


def test_a_missing_month_is_a_gap_not_the_old_value_held():
    b = frame(days("2025-09-01", 60))
    rows = {(2025, 8): row(110, 100, 100), (2025, 10): row(130, 120, 100)}
    todo = [(2025, 8), (2025, 9), (2025, 10)]
    cols, _ = F.revenue(b, rows, todo)
    s = cols["rev"]
    assert s[pd.Timestamp("2025-10-10")] == 110
    assert math.isnan(s[pd.Timestamp("2025-10-13")])  # September's visibility: no report
    assert s[pd.Timestamp("2025-11-11")] == 130
    assert F.missing(rows, todo) == 1


def test_yoy_and_mom_come_from_the_same_page_in_percent_points():
    b = frame(days("2025-10-01", 30))
    out = attached(b, {(2025, 9): row(7920210, 7012528, 7231483)})
    last = out.iloc[-1]
    assert round(last["rev_yoy"], 2) == 9.52 and round(last["rev_mom"], 2) == 12.94


# Formulas --------------------------------------------------------------------------------------


def test_rpt_reads_the_report_n_months_before_and_only_on_a_bare_field():
    b = frame(days("2025-01-01", 230))
    rows = {(2024, 12): row(100, 1, 1)} | {(2025, m): row(100 + m, 1, 1) for m in range(1, 10)}
    out = attached(b, rows)
    rpt = Fm.evaluate(Fm.parse("Rpt($rev, 1)"), out)
    day = pd.Timestamp("2025-08-12")  # July's report is visible: Rpt 1 = June
    assert out["rev"][day] == 107 and rpt[day] == 106
    assert Fm.evaluate(Fm.parse("Rpt($rev, 7)"), out)[day] == 100  # 2024-12
    assert math.isnan(Fm.evaluate(Fm.parse("Rpt($rev, 8)"), out)[day])  # before the first
    for bad in ("Rpt($close, 1)", "Rpt(Mean($rev, 2), 1)", "Rpt($rev, 0)", "Rpt($rev, 1.5)"):
        with pytest.raises(Fm.FormulaError):
            Fm.parse(bad)


def test_ref_keeps_trading_days_and_fundamental_formulas_pass_the_truncation_check():
    b = frame(days("2025-01-01", 230))
    rows = {(2024, 12): row(100, 1, 1)} | {(2025, m): row(100 + m, 90, 95) for m in range(1, 10)}
    out = attached(b, rows)
    ref = Fm.evaluate(Fm.parse("Ref($rev, 1)"), out)
    assert ref[pd.Timestamp("2025-08-12")] == 106 and ref[pd.Timestamp("2025-08-13")] == 107
    nodes = {k: Fm.parse(k) for k in ("$rev_yoy > 5", "$rev > Rpt($rev, 3)", "Weekly($rev_mom)")}
    Fm.check(nodes, out, start=20)
    # visibility from bars only up to t: the columns on a cut index equal the full prefix
    cut = attached(b.iloc[:150], rows)
    pd.testing.assert_frame_equal(cut[["rev", "rev_p"]], out[["rev", "rev_p"]].iloc[:150])


def test_a_fundamental_field_without_its_data_is_an_error_not_a_silent_zero():
    with pytest.raises(Fm.FormulaError, match=r"\$rev"):
        Fm.evaluate(Fm.parse("$rev > 0"), frame(days("2025-01-01", 5)))


# Backtest trade details ------------------------------------------------------------------------


def test_a_fundamental_rule_names_the_report_it_used_in_the_trade_detail(tmp_path):
    b = frame(days("2024-01-01", 60))
    out = attached(b, {(2023, 12): row(80, 90, 100), (2024, 1): row(110, 80, 90)})
    spec = {
        "name": "營收轉正",
        "kind": "signal",
        "source": "口述",
        "intent": "x",
        "rules": [{"name": "轉正", "direction": "up", "when": "$rev_yoy > 0"}],
        "exit": [{"name": "從不", "when": "$close < 0"}],
        "position": [{"name": "轉正", "when": "$rev_yoy > 0", "weight": 1}],
    }
    doc = S.save(tmp_path, "rev", spec, "v1")
    led = B.simulate(out, B.decider(doc, out, "2330.TW", "full"), B.STOCK_FEES)
    step = led["trades"][0]["steps"][0]
    assert step["reason"] == "轉正（營收 2024-01）"
    assert step["date"] == "2024-02-14"  # visible 02-13 (deadline 02-10 → 02-12), filled next open


# Dashboard and describe ------------------------------------------------------------------------


def fake(monkeypatch, rows):
    todo = [(2025, m) for m in range(6, 11)]
    monkeypatch.setattr(market.source, "monthly", lambda sym, offline=False: (rows, todo))
    monkeypatch.setattr(market.source, "quarterly", lambda sym, offline=False: ({}, []))


ROWS = {
    (2025, 6): row(100, 90, 80),
    (2025, 7): row(110, 100, 90),
    (2025, 9): row(130, 120, 100),
    (2025, 10): row(140, 130, 100),
}


def test_the_strip_and_the_pane_use_visibility_not_the_period_end(monkeypatch):
    fake(monkeypatch, ROWS)
    dates = [d.date().isoformat() for d in days("2025-07-01", 110)]
    f = P.fund_payload("2330.TW", dates)["rev"]
    pos = {d: i for i, d in enumerate(dates)}
    text = lambda d: f["items"][f["at"][pos[d]]]["text"]  # noqa: E731
    assert f["at"][pos["2025-07-10"]] is None  # June's report is due 07-10: not yet
    assert text("2025-07-11").startswith("營收 2025-06（2025-07-11 起可見）")
    assert text("2025-08-01").startswith("營收 2025-06")  # July has ended, not yet reported
    assert text("2025-09-12").startswith("營收 2025-08：未取得")  # a gap shows as a gap
    assert [x["i"] for x in f["items"]] == sorted(x["i"] for x in f["items"])
    gap = next(x for x in f["items"] if "未取得" in x["text"])
    assert gap["yoy"] is None and gap["mom"] is None


def test_the_replay_cut_never_shows_a_report_published_after_it(monkeypatch):
    """The page draws items with i <= t and the strip from at[t]: every one of them was
    visible by t, on any cut."""
    fake(monkeypatch, ROWS)
    dates = [d.date().isoformat() for d in days("2025-07-01", 110)]
    f = P.fund_payload("2330.TW", dates)["rev"]
    for t in range(len(dates)):
        shown = [x for x in f["items"] if x["i"] <= t]
        assert all(dates[x["i"]] <= dates[t] for x in shown)
        k = f["at"][t]
        assert k is None or (f["items"][k]["i"] <= t and f["items"][k] == shown[-1])
    cut = P.fund_payload("2330.TW", dates[:50])["rev"]  # the payload itself on less data agrees
    assert cut["items"] == [x for x in f["items"] if x["i"] < 50]


def test_describe_gives_the_report_visible_on_each_leg_edge_only(monkeypatch):
    from vibe import mcp_server as M

    fake(monkeypatch, ROWS)
    b = frame(days("2025-07-01", 110))
    legs = [
        {"start": "2025-07-10", "end": "2025-08-11"},  # July due 08-10, a Sunday → 08-11
        {"start": "2025-08-12", "end": "2025-10-14"},
    ]
    out = "\n".join(M._fund_legs("2330.TW", b, legs))
    assert "第 1 段：起日 尚無已公布的營收；迄日 營收 2025-06（2025-07-11 起可見）" in out
    assert "第 2 段：起日 營收 2025-07（2025-08-12 起可見）" in out
    assert "迄日 營收 2025-09（2025-10-13 起可見）" in out
    assert "2025-10（" not in out  # October's report is not out by 10-14


def test_no_activity_log_and_months_cover_2013_on():
    assert not hasattr(S, "log") and not hasattr(S, "activity")
    todo = F.months(dt.date(2026, 11, 28))
    assert todo[0] == (2013, 1) and todo[-1] == (2026, 10)  # November's deadline is 12-10


# Quarterly financials (0.6.0 part 2) -----------------------------------------------------------


def test_quarterly_pages_parse_by_column_name_at_both_ends():
    r = F.parse_q(page("q_sii_114_1"))["2330"]
    assert (r["rev"], r["gp"], r["op"], r["eps"]) == (839253664, 493395076, 407080808, 13.95)
    old = F.parse_q(page("q_sii_102_1"))["2330"]  # 2013: the columns sit elsewhere
    assert (old["rev"], old["gp"], old["eps"]) == (132754996, 60769810, 1.53)
    p = F.parse_q(page("q_sii_114_2"))
    assert math.isnan(p["1409"]["gp"])  # a table without gross profit
    assert math.isnan(p["2881"]["rev"]) and not math.isnan(p["2881"]["eps"])  # a bank
    assert F.parse_q(page("q_otc_114_2"))["1264"]["gp"] == 1073771
    assert F.parse_q(b"<html></html>") == {}


def test_single_quarters_come_from_year_to_date_differences_including_q4(mops):
    rows, todo = F.quarterly("2330.TW")
    assert todo[0] == (2013, 1)
    q1, q2, q4 = rows[(2025, 1)], rows[(2025, 2)], rows[(2024, 4)]
    assert q1["gm"] == pytest.approx(58.7897, abs=1e-4) and q1["eps"] == 13.95
    assert q2["gm"] == pytest.approx(58.6179, abs=1e-4)  # (H1 − Q1) gross ÷ (H1 − Q1) revenue
    assert q2["opm"] == pytest.approx(49.6282, abs=1e-4) and q2["eps"] == pytest.approx(15.36)
    assert q4["gm"] == pytest.approx(58.9984, abs=1e-4)  # annual − 9M
    assert q4["eps"] == pytest.approx(14.45)  # approximate: the share count changes
    assert (2024, 3) not in rows  # its H1 page is absent: no difference, a gap
    assert rows[(2013, 1)]["gm"] == pytest.approx(45.7759, abs=1e-4)
    assert any("ajax_t163sb04?" in u and "TYPEK=sii" in u for u in mops)


def test_an_otc_quarter_without_its_previous_page_is_missing_and_refusals_hold(mops):
    rows, _ = F.quarterly("1264.TWO")
    assert (2025, 2) not in rows  # Q1 is absent, so Q2 alone cannot be computed
    with pytest.raises(F.FundRefused, match="金融保險業"):
        F.quarterly("2881.TW")
    with pytest.raises(F.FundRefused, match="ETF"):
        F.quarterly("0056.TW")


def test_quarter_deadlines_and_a_holiday_annual_deadline():
    assert [F.qdeadline(2025, q) for q in (1, 2, 3, 4)] == [
        dt.date(2025, 5, 15),
        dt.date(2025, 8, 14),
        dt.date(2025, 11, 14),
        dt.date(2026, 3, 31),
    ]
    b = frame(days("2025-08-01", 20))
    cols, _ = F.financials(b, {(2025, 2): {"gm": 30.0, "opm": 10.0, "eps": 1.0}}, [(2025, 2)])
    assert math.isnan(cols["gm"][pd.Timestamp("2025-08-14")])
    assert cols["gm"][pd.Timestamp("2025-08-15")] == 30
    # 2024-03-31 is a Sunday: the deadline moves to 04-01, visible on 04-02
    b = frame(days("2024-03-25", 10))
    cols, _ = F.financials(b, {(2023, 4): {"gm": 30.0, "opm": 10.0, "eps": 1.0}}, [(2023, 4)])
    assert math.isnan(cols["gm"][pd.Timestamp("2024-04-01")])
    assert cols["gm"][pd.Timestamp("2024-04-02")] == 30


def quarter_frame():
    b = frame(days("2024-01-01", 260))
    rows = {(2023, 3): {"gm": 20.0, "opm": 5.0, "eps": 1.0}}
    rows |= {(2023, 4): {"gm": 22.0, "opm": 6.0, "eps": 1.2}}
    rows |= {(2024, 1): {"gm": 25.0, "opm": 8.0, "eps": 1.5}}
    rows |= {(2024, 2): {"gm": 27.0, "opm": 9.0, "eps": 1.7}}
    todo = sorted(rows)
    cols, table = F.financials(b, rows, todo)
    out = b.join(cols)
    out.attrs = {"fund": table}
    return out


def test_rpt_on_a_quarterly_field_reads_the_quarter_before():
    out = quarter_frame()
    day = pd.Timestamp("2024-06-03")  # Q1 visible (05-16), Q2 not yet
    assert out["gm"][day] == 25
    assert Fm.evaluate(Fm.parse("Rpt($gm, 1)"), out)[day] == 22
    assert Fm.evaluate(Fm.parse("$eps - Rpt($eps, 2)"), out)[day] == pytest.approx(0.5)
    Fm.check({"x": Fm.parse("$gm > Rpt($gm, 1)")}, out, start=20)


def test_a_rule_on_both_groups_names_both_reports(tmp_path):
    b = quarter_frame()
    rev, _ = F.revenue(
        b, {(2024, 4): row(110, 100, 90), (2024, 3): row(80, 90, 100)}, [(2024, 3), (2024, 4)]
    )
    out = b.join(rev)
    out.attrs = b.attrs
    spec = {
        "name": "營收與毛利",
        "kind": "signal",
        "source": "口述",
        "intent": "x",
        "rules": [{"name": "雙確認", "direction": "up", "when": "$rev_yoy > 0 AND $gm > 20"}],
        "exit": [{"name": "毛利轉弱", "when": "$gm < Rpt($gm, 1) - 100"}],
    }
    doc = S.save(tmp_path, "both", spec, "v1")
    led = B.simulate(out, B.decider(doc, out, "2330.TW", "full"), B.STOCK_FEES)
    step = led["trades"][0]["steps"][0]
    # April's revenue is visible on 05-13; Q1 only on 05-16, so the quarter used is 2023Q4
    assert step["reason"] == "雙確認（營收 2024-04、財報 2023Q4）"
    assert step["date"] == "2024-05-14"


def test_the_strip_gives_the_latest_visible_quarter_with_its_qoq(monkeypatch):
    rows = {
        (2025, 1): {"gm": 25.0, "opm": 8.0, "eps": 1.5},
        (2025, 2): {"gm": 27.5, "opm": 9.0, "eps": 1.25},
    }
    monkeypatch.setattr(market.source, "monthly", lambda sym, offline=False: ({}, []))
    monkeypatch.setattr(market.source, "quarterly", lambda sym, offline=False: (rows, sorted(rows)))
    dates = [d.date().isoformat() for d in days("2025-05-01", 90)]
    f = P.fund_payload("2330.TW", dates)
    assert f["rev"] is None
    q, pos = f["q"], {d: i for i, d in enumerate(dates)}
    assert q["at"][pos["2025-05-15"]] is None  # Q1's deadline itself
    assert q["items"][q["at"][pos["2025-08-14"]]]["text"].startswith(
        "財報 2025Q1（2025-05-16 起可見）"
    )
    last = q["items"][q["at"][pos["2025-08-15"]]]["text"]
    assert last == (
        "財報 2025Q2（2025-08-15 起可見）：毛利率 27.50%（QoQ +2.50 個百分點），"
        "營益率 9.00%（QoQ +1.00 個百分點），EPS 1.25 元（QoQ -0.25 元）"
    )
    assert "QoQ —" in q["items"][0]["text"]  # no 2024Q4 to compare with


def test_describe_gives_the_gross_margin_visible_on_each_leg_edge(monkeypatch):
    from vibe import mcp_server as M

    rows = {
        (2025, 1): {"gm": 25.0, "opm": 8.0, "eps": 1.5},
        (2025, 2): {"gm": 27.5, "opm": 9.0, "eps": 1.25},
    }
    monkeypatch.setattr(market.source, "monthly", lambda sym, offline=False: ({}, []))
    monkeypatch.setattr(market.source, "quarterly", lambda sym, offline=False: (rows, sorted(rows)))
    b = frame(days("2025-05-01", 90))
    legs = [
        {"start": "2025-05-15", "end": "2025-08-14"},
        {"start": "2025-08-14", "end": "2025-08-15"},
    ]
    out = "\n".join(M._fund_legs("2330.TW", b, legs))
    assert (
        "第 1 段：起日 尚無已公布的季財報；迄日 財報 2025Q1（2025-05-16 起可見）：毛利率 25.00%"
        in out
    )
    assert "迄日 財報 2025Q2（2025-08-15 起可見）：毛利率 27.50%" in out
