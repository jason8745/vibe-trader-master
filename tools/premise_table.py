"""The premise-exit comparison table for docs/decisions.tsv (0.2.0 PR A).

uv run python tools/premise_table.py

For each premise.days N and premise.atr k: the share of trend-state bars whose state contradicts
the ma60 trend (close on the other side of ma60 and ma60_slope against the state, both as in
vibe.factors), the number of premise exits, the longest 拉升中 and 下跌中 spans, and the complete
ranges (SC→AR→ST or BC→AR→ST, never invalidated) found with the exits off that are gone with
them on (no complete range of the same kind overlaps it): the false-positive cost.
"""

import numpy as np

from vibe import data, machine
from vibe import factors as F
from vibe.experiment import complete_ranges
from vibe.patterns.wyckoff import DOWN, UP, WYCKOFF

SYMBOLS = "1301 2002 2308 2317 2330 2412 2454 2882 3008 3017 2059 3661 2368 6669 6285"
START, END = "2015-01-01", "2026-11-27"
GRID = [(None, None)] + [(n, k) for n in (10, 20, 40) for k in (None, 1, 2)]


def overlaps(a, b):
    return a.start <= (b.end or "9999") and b.start <= (a.end or "9999")


def main():
    bars = {s: data.load_bars(f"{s}.TW", START, END) for s in SYMBOLS.split()}
    base = {s: machine.run(b, WYCKOFF, s) for s, b in bars.items()}
    total_complete = sum(len(complete_ranges(lab)) for lab in base.values())
    print(f"{len(bars)} 檔，{START} 至 {END}；不加前提失效時的完整區間共 {total_complete} 段。\n")
    print("| N | k | 矛盾比例 | 轉換次數 | 最長拉升中（根） | 最長下跌中（根） | 消失的完整區間 |")
    print("|---|---|---:|---:|---:|---:|---:|")
    for n, k in GRID:
        params = (
            {} if n is None else {"premise.days": n} | ({} if k is None else {"premise.atr": k})
        )
        bad = total = exits = lost = 0
        longest = {UP: 0, DOWN: 0}
        for s, b in bars.items():
            lab = machine.run(b, WYCKOFF, s, params) if params else base[s]
            st = np.array([x.state for x in lab.known])
            c, ma, slope = (
                b.close.to_numpy(),
                b.close.rolling(60).mean().to_numpy(),
                F.ma60_slope(b).to_numpy(),
            )
            bad += int(
                (
                    ((st == UP) & (c < ma) & (slope < 0)) | ((st == DOWN) & (c > ma) & (slope > 0))
                ).sum()
            )
            total += int(((st == UP) | (st == DOWN)).sum())
            exits += len(lab.premise_exits)
            for sp in lab.spans:
                if sp.state in longest:
                    longest[sp.state] = max(longest[sp.state], len(b.loc[sp.start : sp.end]))
            now = complete_ranges(lab)
            lost += sum(
                not any(r.kind == o.kind and overlaps(r, o) for o in now)
                for r in complete_ranges(base[s])
            )
        print(
            f"| {n or '不加'} | {k or '—'} | {bad / total:.1%} | {exits} | {longest[UP]} | {longest[DOWN]} | {lost} |"
        )


if __name__ == "__main__":
    main()
