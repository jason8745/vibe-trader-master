"""Evaluates the phase layer against the answer key (0.4.0: vibe.answer, hindsight 20% legs; the
pivot bar belongs to the leg it ends).

uv run python tools/phase_eval.py

Each bar from the 251st on whose leg is known is compared: precision (share of a model's 拉升 bars on an
up leg; 下跌 likewise), coverage (share of up-leg bars the model calls 拉升), and the share of the
model's 拉升 and 下跌 bars that sit on the opposite leg. 未判定 counts in none of them.
"""

import numpy as np

from vibe import answer, data, machine, phase
from vibe.patterns import wyckoff as W

UNIVERSE = "6285 2368 1301 2002 2308 2317 2330 2412 2454 2882 3008 3017 2059 3661 6669"
START, END = "2015-01-01", "2026-11-27"
SKIP = 250  # about a year of warm-up: the evaluation starts in 2016
OLD = {"JAC.hold": 0, "SOW.hold": 0}  # the Wyckoff definition before 0.3.3
V10 = {"BC.variant": "bearish_low", "premise.days": 10}


def wyckoff(params):
    to = {W.UP: phase.UP, W.DOWN: phase.DOWN}
    return lambda b, s: [
        to.get(k.state, phase.NONE) for k in machine.run(b, W.WYCKOFF, s, params).known
    ]


MODELS = {
    "威科夫狀態機・預設（0.3.3 前）": wyckoff(OLD),
    "威科夫狀態機・變體＋前提失效 10 日（0.3.3 前）": wyckoff(V10 | OLD),
    "威科夫狀態機・預設（JAC、SOW 守住）": wyckoff({}),
    "威科夫狀態機・變體＋前提失效 10 日（JAC、SOW 守住）": wyckoff(V10),
    "階段層（confirm 3、exit 3）": lambda b, s: phase.run(b),
}


def main():
    agg = {k: np.zeros(6) for k in MODELS}
    for s in UNIVERSE.split():
        b = data.load_bars(f"{s}.TW", START, END)
        leg = answer.legs(b.close.to_numpy(float))[SKIP:]
        known = leg != ""
        for name, model in MODELS.items():
            st = np.array(model(b, f"{s}.TW"))[SKIP:][known]
            lg = leg[known]
            agg[name] += [
                ((st == phase.UP) & (lg == "up")).sum(),
                (st == phase.UP).sum(),
                (lg == "up").sum(),
                ((st == phase.DOWN) & (lg == "down")).sum(),
                (st == phase.DOWN).sum(),
                (lg == "down").sum(),
            ]
    print(
        f"{len(UNIVERSE.split())} 檔，{START} 至 {END}，自第 {SKIP + 1} 根起；標準答案為事後 20% 波段（vibe.answer）。\n"
    )
    print("| 模型 | 拉升精確 | 拉升涵蓋 | 下跌精確 | 下跌涵蓋 | 方向相反 |")
    print("|---|---:|---:|---:|---:|---:|")
    for name, (uh, un, ut, dh, dn, dt) in agg.items():
        wrong = (un - uh) + (dn - dh)
        print(
            f"| {name} | {uh / un:.1%} | {uh / ut:.1%} | {dh / dn:.1%} | {dh / dt:.1%} | {wrong / (un + dn):.1%} |"
        )


def phase_table():
    """The phase layer scored as a phase strategy (docs/spec.md section 16.2), per direction."""
    tot = {k: np.zeros(5, int) for k in ("up", "down")}
    for s in UNIVERSE.split():
        b = data.load_bars(f"{s}.TW", START, END)
        mask = np.zeros(len(b), bool)
        mask[SKIP:] = True
        sc = answer.phase_score(phase.run(b), answer.legs(b.close.to_numpy(float)), mask)
        for k in tot:
            r = sc[k]
            tot[k] += [r["called"], r["correct"], r["legs"], r["reached"], r["false"]]
    print("\n階段層的階段類評分（兩種計數各自獨立，段落依起點計入）：\n")
    print("| 方向 | 逐日精確率 | 段被標到 | 誤判段數 |")
    print("|---|---:|---:|---:|")
    for k, name in (("up", "上漲"), ("down", "下跌")):
        called, correct, legs, reached, false = tot[k]
        print(f"| {name} | {correct / called:.1%} | {reached}/{legs} | {false} |")


if __name__ == "__main__":
    main()
    phase_table()
