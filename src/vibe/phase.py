"""The phase layer (0.3.3): 拉升, 下跌, or 未判定 (not a phase: the evidence is not enough).

Bar by bar, reading bars up to t only. Wyckoff events are drawn as points beside it and never
change it. Parameters are provisional (暫定) and can be overridden through params.

- up_ok: close > ma60, close > ma20, ma20 rising over 5 bars, ma20 > ma60; down_ok mirrors it.
- `phase.confirm` bars of up_ok in a row → 拉升; of down_ok → 下跌.
- In 拉升, `phase.exit` closes in a row below ma20 → 未判定; in 下跌, above ma20 → 未判定.
"""

import pandas as pd

UP, DOWN, NONE = "拉升", "下跌", "未判定"
CONFIRM, EXIT = 3, 3
PARAMS = ("phase.confirm", "phase.exit")
NOT_IN_EXPERIMENTS = "階段層參數定義命中與基準，實驗中不可調整；只能用於 dashboard 檢視。"


def check(params: dict) -> None:
    for k in PARAMS:
        v = params.get(k)
        if v is not None and (type(v) is not int or v < 1):
            raise ValueError(f"{k} 須為正整數。")


def run(bars: pd.DataFrame, params: dict | None = None) -> list[str]:
    p = params or {}
    confirm, exit_ = int(p.get("phase.confirm", CONFIRM)), int(p.get("phase.exit", EXIT))
    c = bars.close
    ma20, ma60 = c.rolling(20).mean(), c.rolling(60).mean()
    sl20 = ma20 - ma20.shift(5)
    up = ((c > ma60) & (c > ma20) & (sl20 > 0) & (ma20 > ma60)).to_numpy()
    down = ((c < ma60) & (c < ma20) & (sl20 < 0) & (ma20 < ma60)).to_numpy()
    below, above = (c < ma20).to_numpy(), (c > ma20).to_numpy()
    out, s = [], NONE
    n_up = n_down = n_below = n_above = 0  # how many bars in a row, up to t
    for t in range(len(c)):
        n_up = n_up + 1 if up[t] else 0
        n_down = n_down + 1 if down[t] else 0
        n_below = n_below + 1 if below[t] else 0
        n_above = n_above + 1 if above[t] else 0
        if n_up >= confirm and s != UP:
            s = UP
        elif n_down >= confirm and s != DOWN:
            s = DOWN
        elif (s == UP and n_below >= exit_) or (s == DOWN and n_above >= exit_):
            s = NONE
        out.append(s)
    return out
