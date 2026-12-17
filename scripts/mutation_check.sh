#!/bin/bash
# Plants known bugs; each one must make the test suite fail.
#
# MUTATE_ONLY, when set, is a newline-separated list of source files: only mutants targeting one
# of them run (an empty list runs none). Unset, every mutant runs.
set -u
cd "$(dirname "$0")/.."
# A mutant restored within the same second, with the same byte length, would otherwise leave
# a stale .pyc that Python accepts as current.
export PYTHONDONTWRITEBYTECODE=1
# Serial on purpose: with -x a mutant usually dies in its first failing test within seconds;
# pytest-xdist pays worker start-up on every mutant and stops later (2.0 s vs 7.5 s measured).
PYTEST=(uv run --no-sync pytest tests -q -x -p no:cacheprovider)
# Two stages: the cheap tests first; only a mutant they miss pays for the slow truncation tests.
# It survives only if both stages pass.
status=0 ran=0 survived=()
baseline() {
  # Every mutant counts as killed when pytest fails, so a suite that fails unmutated (missing
  # dependency, a broken test) would report all of them killed. Check that first.
  # Both stage commands exactly as the mutants run them: a stage that selects no test exits 5,
  # which would otherwise count every mutant reaching it as killed.
  if ! "${PYTEST[@]}" -m "not slow" >/dev/null 2>&1 || ! "${PYTEST[@]}" -m slow >/dev/null 2>&1; then
    echo "baseline failed: the unmutated suite does not pass; no mutant was run"
    exit 2
  fi
}
mutate() {
  local file=$1 from=$2 to=$3 label=$4
  if [ -n "${MUTATE_ONLY+x}" ] && ! grep -qxF "$file" <<<"$MUTATE_ONLY"; then return; fi
  [ $ran = 0 ] && baseline
  ran=$((ran + 1))
  cp "$file" "$file.bak"
  python3 -c "import sys;p,a,b=sys.argv[1:];s=open(p).read();assert a in s,a;open(p,'w').write(s.replace(a,b,1))" "$file" "$from" "$to"
  if "${PYTEST[@]}" -m "not slow" >/dev/null 2>&1 && "${PYTEST[@]}" -m slow >/dev/null 2>&1; then
    echo "SURVIVED  $label"; status=1; survived+=("$file: $label")
  else
    echo "KILLED    $label"
  fi
  mv "$file.bak" "$file"
}
summary() {
  [ $ran = 0 ] && echo "no mutant targets the changed files"
  [ -n "${GITHUB_STEP_SUMMARY:-}" ] || return 0
  {
    echo "### Mutation check: $ran run, ${#survived[@]} survived"
    for x in ${survived[@]+"${survived[@]}"}; do echo "- SURVIVED $x"; done
  } >>"$GITHUB_STEP_SUMMARY"
}
mutate src/vibe/factors.py 'b.volume.shift(1).rolling(20).mean()' 'b.volume.shift(-1).rolling(20).mean()' "vol_ratio20 uses data after today (lookahead)"
mutate src/vibe/factors.py 'b.volume.shift(1).rolling(20).mean()' 'b.volume.rolling(20).mean()' "vol_ratio20 includes today"
mutate src/vibe/factors.py 'res[t] = run' 'res[t] = run + 1' "back_inside off by one"
mutate src/vibe/factors.py 'prev = b.close.shift(1)' 'prev = b.close' "atr20 ignores the previous close"
mutate src/vibe/factors.py 'w = b.iloc[s:t]' 'w = b.iloc[s : t + 1]' "poc counts today"
mutate src/vibe/factors.py 'prev = b.low.shift(1).rolling(60).min()' 'prev = b.low.rolling(60).min()' "new_low60 compares with itself"
mutate src/vibe/patterns/wyckoff.py 'return t - int(k), k' 'return t - int(k) + 1, k' "Spring dated one bar after the break"
mutate src/vibe/patterns/wyckoff.py 'C("back_inside", "back_inside", "<=", 3, True, "Spring")' 'C("back_inside", "back_inside", "<", 3, True, "Spring")' "Spring back-inside days off by one"
mutate src/vibe/patterns/wyckoff.py 'w = slice(s + 1, t + 1)' 'w = slice(s, t + 1)' "AR window includes the climax bar"
mutate src/vibe/machine.py 'ctx.fired = {ev.code: (hit, det)}' 'pass' "events never reset on a state change"
mutate src/vibe/machine.py '                enter(ev.to_state, t)  # from its confirmation: JAC, SOW are dated earlier' '                enter(ev.to_state, det.at)' "state backdated to the breakout bar"
mutate src/vibe/patterns/wyckoff.py '        s = t - hold' '        s = t - hold + 1' "JAC, SOW hold one close too few"
mutate src/vibe/patterns/wyckoff.py '        if s < x.since:  # the breakout must fall in this state episode' '        if s < 0:' "JAC, SOW breakout may fall in the previous state"
mutate src/vibe/patterns/wyckoff.py 'return float(x.c[t] < x.o[t])' 'return float(x.c[min(t + 1, len(x.c) - 1)] < x.o[t])' "label reads the bar after confirmed_on"
mutate src/vibe/patterns/wyckoff.py 'w = slice(s + 1, t + 1)' 'w = slice(s + 1, s + n + 1)' "AR takes the highest of all 15 bars (hindsight)"
mutate src/vibe/patterns/wyckoff.py 'k = int(x.th(*window, default)) + 1' 'k = int(x.th(*window, default))' "breakdown invalidates one bar early"
mutate src/vibe/machine.py '            enter(pending, t)' '            enter(pending, t - 1)' "invalidated state applied on the confirming bar"
mutate src/vibe/machine.py 'confirmed_on=dates[t],' 'confirmed_on=dates[det.at],' "confirmed_on set to the event date"
mutate src/vibe/factors.py '    share[flat, k] = 1.0' '    pass' "profile drops bars with no range"
mutate src/vibe/factors.py 'k = min(int(np.searchsorted(edges, price, side="right")) - 1, buckets - 1)' 'k = min(int(np.searchsorted(edges, price, side="right")), buckets - 1)' "lvn reads the bucket above the low"
mutate src/vibe/patterns/wyckoff.py 'x.l[i] < p and x.c[i - 1] >= p and' 'x.l[i] < p and' "SpringPOC break may start after a close already under the POC"
mutate src/vibe/patterns/wyckoff.py 'x.cache[key] = poc_at(x.b, x.since, i)' 'x.cache[key] = poc_at(x.b, x.since, i + 1)' "SpringPOC POC includes the break bar"
mutate src/vibe/patterns/wyckoff.py '"lvn": lvn_at(x.b, x.since, i, x.l[i]),' '"lvn": lvn_at(x.b, x.since, i + 1, x.l[i]),' "lvn profile includes the break bar"
mutate src/vibe/patterns/wyckoff.py 'for i in range(max(a + 1, x.since + 1, t - n), t + 1):' 'for i in range(max(a, x.since + 1, t - n), t + 1):' "SpringPOC break may be the ST bar"
mutate src/vibe/factors.py 'np.searchsorted(edges, price, side="right")' 'np.searchsorted(edges, price, side="left")' "lvn puts a price on a grid line in the bucket below"
mutate src/vibe/chips.py 'net = inst.reindex(days)["total"]' 'net = inst.shift(-1).reindex(days)["total"]' "chips moved one day earlier"
mutate src/vibe/chips.py 'net = inst.reindex(days)["total"]' 'net = inst.shift(1).reindex(days)["total"]' "chips moved one day later"
mutate src/vibe/chips.py 'df["net"] = (df["buy"] - df["sell"]) / 1000' 'df["net"] = df["buy"] - df["sell"]' "chips left in shares"
mutate src/vibe/chips.py 'total = net.sum(min_count=1)' 'total = net.sum()' "a range with no chip data reported as zero"
mutate src/vibe/chips.py 'vol_lots = bars.loc[days, "volume"][have].sum() / 1000' 'vol_lots = bars.loc[days, "volume"].sum() / 1000' "net_ratio divides by the whole range's volume"
mutate src/vibe/chips.py 'stop = asof if end is None else min(end, asof)' 'stop = asof if end is None else end' "range_flow ignores asof"
mutate src/vibe/chips.py '        if unknown:' '        if False:' "unknown investor names dropped silently"
mutate src/vibe/chips.py '    if not coverage >= MIN_COVERAGE:' '    if False:' "low chip coverage still reports a ratio"
mutate src/vibe/chips.py '"in_progress": end is None or asof < end,' '"in_progress": end is None or asof <= end,' "range ending on asof reported in progress"
mutate src/vibe/strategies.py 'sorted(pos[e.confirmed_on] for e in lab.events' 'sorted(pos[e.date] for e in lab.events' "a Wyckoff signal counts from its event date, not confirmed_on"
mutate src/vibe/strategies.py '        if last is not None and d - last <= answer.WINDOW:' '        if last is not None and d - last < answer.WINDOW:' "a repeat on the 20th bar after the last counted signal is counted"
mutate src/vibe/formula.py '            low = 0 if name == "Ref" else 1' '            low = -5 if name == "Ref" else 1' "a negative shift (the future) is accepted"
mutate src/vibe/formula.py '        prev = inner.shift(1)' '        prev = inner' "Weekly uses the week in progress"
mutate src/vibe/formula.py '    r = x.rolling(n, min_periods=n)' '    r = x.rolling(n, min_periods=1)' "rolling operators judge the warm-up"
mutate src/vibe/formula.py '            if seen == n:' '            if seen == 1:' "EMA starts on the first input"
mutate src/vibe/formula.py '    return float((w <= w[-1]).mean())' '    return float((w < w[-1]).mean())' "TsRank drops ties and the day itself"
mutate src/vibe/strategies.py '    if seen := [r for r in mine if r["end"] >= oos]:' '    if seen := []:' "finalize accepts an out-of-sample already seen in-sample"
mutate src/vibe/strategies.py '    return np.flatnonzero((x == 1) & (prev == 0))' '    return np.flatnonzero((x == 1) & (prev != 1))' "the end of the warm-up counts as a signal"
mutate src/vibe/answer.py '    w = leg[d + 1 : d + 1 + WINDOW]' '    w = leg[d : d + WINDOW]' "hit window includes the signal bar"
mutate src/vibe/answer.py '    if len(w) < WINDOW or (w == "").any():' '    if len(w) < WINDOW:' "a window touching an unconfirmed bar is scored"
mutate src/vibe/answer.py '    return int((w == LEG[direction]).sum()) > NEED' '    return int((w == LEG[direction]).sum()) >= NEED' "ten of twenty bars count as a hit"
mutate src/vibe/answer.py '        out[a + 1 : z + 1] = ' '        out[a : z + 1] = ' "the pivot bar belongs to the leg it starts"
mutate src/vibe/strategies.py 'stop = end if doc["kind"] == "marker" else X.day_before(oos)' 'stop = end' "in-sample loads (and lets windows run into) the out-of-sample"
mutate src/vibe/strategies.py '        raise StrategyError(f"{slug} v{version} 已在 {symbol} 上定稿，樣本外只能檢視一次。")' '        pass' "a version is finalized twice"
mutate src/vibe/strategies.py '    lo = int(bars.index.searchsorted(pd.Timestamp(oos)))' '    lo = 0' "the out-of-sample counts in-sample signals again"
mutate src/vibe/strategies.py '    return len({k for s in slugs for r in results(ws, s) if (k := trial_key(r))})' '    return len([k for s in slugs for r in results(ws, s) if (k := trial_key(r))])' "the same look counts as a new trial"
mutate src/vibe/store.py '" WHERE status = '"'"'pending'"'"' ORDER BY id"' '" ORDER BY id"' "hook also injects discussed marks"
mutate src/vibe/viewer/payload.py 'top_i = next((t for t in range(s, stop + 1) if lab.known[t].top is not None), None)' 'top_i = s if r.top is not None else None' "dashboard draws the range top before AR is confirmed"
mutate src/vibe/viewer/payload.py 'p = _profile(bars, r["start_i"], t) if r else None' 'p = _profile(bars, r["start_i"], t + 1) if r else None' "dashboard profile includes the replay bar itself"
mutate src/vibe/viewer/__init__.py 'return not path.startswith("/api/") or self.headers.get("X-Vibe") == "1"' 'return True' "API answers plain cross-site GETs (state-changing GET)"
mutate src/vibe/machine.py '        if not moved:  # also outside a range' '        if not moved and ctx.range is not None:  # also outside a range' "premise exits checked only inside a range"
mutate src/vibe/patterns/wyckoff.py '        w = slice(t - n + 1, t + 1)
        c, ma, slope' '        w = slice(t - n + 2, t + 1)
        c, ma, slope' "premise exit counts one bar short of N in a row"
mutate src/vibe/patterns/wyckoff.py '        if t - x.since + 1 < n:
            return False
        w = slice(t - n + 1' '        if t + 1 < n:
            return False
        w = slice(t - n + 1' "premise exit counts bars from before the state began"
mutate src/vibe/review.py '    return cut' '    return bars' "review chart includes bars after asof"
mutate src/vibe/review.py '"confirmed_on": dates[max(known, hi)]' '"confirmed_on": dates[known]' "band event confirmed on its anchor, not the band end"
mutate src/vibe/mcp_server.py '    return sess, sess["points"][sess["pos"]]' '    return sess, sess["points"][-1]' "review_image jumps to a later point"
mutate src/vibe/store.py 'if sess["pos"] >= len(sess["points"]) or sess["points"][sess["pos"]] != asof:' 'if sess["pos"] >= len(sess["points"]):' "add_review writes a point other than the current one"
mutate src/vibe/review.py '    if a - b + 1 > MAX_BAND:' '    if a - b > MAX_BAND:' "band wider than five bars accepted"
mutate src/vibe/review.py '    if DATE.search(reason):' '    if False:' "a refusal for the reviewer carries a date"
mutate src/vibe/review.py '    out = re.findall(r"\d+(?:\.\d+)?", t)' '    out = []' "reviewer reasons may carry Arabic numbers"
mutate src/vibe/review.py '            if t[m.end() : m.end() + 1] == "圖" or' '            if True or' "every numeral before 張 is excused"
mutate src/vibe/mcp_server.py '    if n < R.MAX_REJECTS:' '    if n < 1:' "a chart with numbers is dropped without a rewrite"
mutate src/vibe/review.py 'if all(abs(i - k) >= NEAR for k in key)' 'if all(abs(i - k) >= 0 for k in key)' "regular review charts crowd the state changes"
mutate src/vibe/store.py '"SELECT COUNT(*) FROM review_items WHERE status = '"'"'pending'"'"'"' '"SELECT COUNT(*) FROM review_items"' "hook counts resolved review items"
mutate src/vibe/machine.py 'if not all(c["passed"] for c in conds if c["required"] and not c.get("alt")):' 'if False:' "a grouped event skips its ungrouped required conditions"
mutate src/vibe/machine.py '    return [c for c in conditions if c.when is None or params.get(c.when[0]) == c.when[1]]' '    return list(conditions)' "variant conditions apply without the switch"
mutate src/vibe/machine.py '    counted = [c for c in conds if not c.get("alt") or c["alt"] == held]' '    counted = conds' "confidence counts the group that did not hold"
mutate src/vibe/store.py '            " FROM marks_0_2",' '            " FROM marks_0_2 WHERE source != '"'"'blind'"'"'",' "the 0.3.0 migration drops the blind marks"
mutate src/vibe/viewer/__init__.py '    params = machine.check_params(WYCKOFF, params)' '    params = params or {}' "show writes a view with params the pattern refuses"
mutate src/vibe/viewer/__init__.py '    out = machine.check_params(WYCKOFF, raw)' '    out = raw' "the dashboard takes params the pattern refuses"
summary
exit $status
