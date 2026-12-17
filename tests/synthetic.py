"""A hand-built, complete Wyckoff cycle: each of the 16 events is planted on a known bar.

Prices are built bar by bar; every planted bar's comment states the conditions it is built to
meet. Volume elsewhere is kept low and drifting so no other bar meets an event's conditions.
"""

import numpy as np
import pandas as pd


class Tape:
    def __init__(self, close=200.0):
        self.rows, self.last = [], close
        self.marks = {}

    def bar(self, o, h, l, c, v, mark=None):  # noqa: E741
        assert l <= min(o, c) and h >= max(o, c), (o, h, l, c)
        if mark:
            self.marks[mark] = len(self.rows)
        self.rows.append((o, h, l, c, v))
        self.last = c
        return len(self.rows) - 1

    def step(self, d, v, wick=0.2):
        """A plain bar opening at the last close and moving by d."""
        o = self.last
        c = o + d
        return self.bar(o, max(o, c) + wick, min(o, c) - wick, c, v)

    def frame(self):
        df = pd.DataFrame(
            self.rows, columns=["open", "high", "low", "close", "volume"], dtype=float
        )
        df.index = pd.bdate_range("2020-01-01", periods=len(df))
        return df


def cycle(spring_back=0, t=None, poc_back=0, poc_volume=400):
    """One cycle appended to tape `t` (a new tape at 200 by default); returns (bars, marks)
    with marks as bar positions in the whole tape."""
    t = t or Tape()
    t.marks = {}
    # Markdown: 100 bars, -0.6 a day, volume drifting down from the previous level so no bar is
    # a 60-day volume max or a PS.
    base = t.rows[-1][4] if t.rows else 1000.0
    for i in range(100):
        t.step(-0.6, base * (1 - i / 1000))
    # PS: down day on 1.6x volume, smaller drop than the last five; a bullish candle (gap down,
    # close above open) so it cannot be an SC.
    o = t.last - 1.0
    t.bar(o, o + 0.9, o - 0.2, o + 0.8, 1.5 * base, "PS")
    for _ in range(4):
        t.step(-0.6, 0.9 * base)
    # SC: long bearish bar on the largest volume in 60 days, a new 60-day low.
    o = t.last
    t.bar(o, o + 0.2, o - 6.5, o - 6.0, 4000, "SC")
    sc_low = o - 6.5
    # AR: five up bars, the fifth is the highest point within 15 bars of SC.
    for _ in range(5):
        t.step(+1.5, 1200)
    t.marks["AR"] = len(t.rows) - 1
    peak = t.rows[-1][1]
    # Back down towards the SC low; the ST bar is the first whose low is within 1 ATR of it,
    # on volume below a third of SC's.
    while t.last - 2.0 > sc_low + 3.0:
        t.step(-2.0, 900)
    o = t.last
    t.bar(o, o + 0.2, sc_low + 0.3, sc_low + 0.6, 800, "ST")
    # A volume peak: flat, heavy bars exactly on the midpoint of bucket 12 of the range's
    # profile (20 buckets between the SC low and the AR high), so that bucket becomes the POC.
    edges = sc_low + (peak - sc_low) * np.arange(21) / 20
    poc = (edges[12] + edges[13]) / 2
    while t.last < poc - 1.0:  # a light climb without lower wicks: no dip under the peak
        o = t.last
        t.bar(o, o + 1.2, o, o + 1.0, 300)
    o = t.last
    t.bar(o, poc, o, poc, 300)
    for _ in range(4):
        t.bar(poc, poc, poc, poc, 6000)
    # SpringPOC: a light dip under the peak into a thin bucket (9), back on the POC `poc_back`
    # trading days later (0: the same bar).
    dip = (edges[9] + edges[10]) / 2
    if poc_back == 0:
        t.bar(poc, poc + 0.1, dip, poc, poc_volume, "SpringPOC")
    else:
        t.bar(poc, poc, dip, dip + 0.2, poc_volume, "SpringPOC")
        for _ in range(poc_back - 1):
            t.bar(dip + 0.2, dip + 0.4, dip + 0.1, dip + 0.3, 400)
        t.bar(dip + 0.3, poc + 0.1, dip + 0.2, poc, 400)
    o = t.last
    t.bar(o, o + 0.5, o, o + 0.3, 850)  # no lower wick: it must not dip under the peak again
    while t.last > sc_low + 2.5:
        t.step(-1.0, 850)
    # Spring: low breaks the SC low on about 1.8x volume (SC's 4000 is still in the 20-day
    # average) and closes back inside `spring_back` trading days later (0: the same bar, a
    # long lower shadow).
    o = sc_low + 1.0
    if spring_back == 0:
        t.bar(o, o + 0.2, sc_low - 1.5, sc_low + 0.8, 4500, "Spring")
    else:
        t.bar(o, o + 0.2, sc_low - 1.5, sc_low - 0.5, 4500, "Spring")
        for _ in range(spring_back - 1):
            t.bar(sc_low - 0.5, sc_low - 0.3, sc_low - 1.2, sc_low - 0.6, 800)
        t.bar(sc_low - 0.6, sc_low + 1.0, sc_low - 0.7, sc_low + 0.8, 800)
    # Rally inside the range to just under the AR high.
    while t.last < peak - 2.5:
        t.step(+1.0, 850)
    # JAC: closes 3 above the AR high on 2x volume with a full body; the next three bars hold.
    o = t.last
    t.bar(o, peak + 3.2, o - 0.1, peak + 3.0, 3500, "JAC")
    t.step(+1.5, 900)
    t.step(-0.5, 800)
    t.step(-0.5, 800)
    # BU: back to the old top on low volume, small body, close above it.
    o = peak + 1.0
    t.bar(o, o + 0.1, peak + 0.3, peak + 0.8, 500, "BU")
    # LockUp: one down bar, then up closes on flat volume.
    t.step(-0.3, 600)
    lock_start = len(t.rows) - 1
    for _ in range(8):
        t.step(+0.8, 600)
    t.step(-0.4, 600)
    lock_end = len(t.rows) - 1  # its 5-bar window still holds four up closes
    t.step(-0.4, 600)
    for i in range(12):
        t.step(+0.6 if i % 3 else -0.4, 650)
    t.marks["LockUp"] = (lock_start, lock_end)
    # PSY: long upper shadow on 1.6x volume.
    o = t.last
    t.bar(o, o + 3.0, o - 0.2, o + 0.5, 1100, "PSY")
    t.step(+0.5, 650)
    t.step(+0.5, 650)
    # BC: wide bullish bar on the largest volume in 60 days, closing well below its high.
    o = t.last
    t.bar(o, o + 6.0, o - 0.2, o + 4.0, 8000, "BC")
    bc_high = o + 6.0
    # AR (distribution): five down bars; the fifth is the lowest point within 15 bars of BC.
    for _ in range(5):
        t.step(-1.5, 900)
    t.marks["AR_D"] = len(t.rows) - 1
    trough = t.rows[-1][2]
    # Climb back towards the BC high; ST is the first bar whose high is within 1 ATR of it.
    while t.last + 1.5 < bc_high - 3.0:
        t.step(+1.5, 800)
    o = t.last
    t.bar(o, bc_high - 0.3, o - 0.1, bc_high - 0.6, 800, "ST_D")
    # Drift down, then back up under the top.
    for _ in range(3):
        t.step(-1.0, 800)
    for _ in range(2):
        t.step(+0.8, 800)
    # UTAD: opens above the BC high, then a long bearish bar back inside on 1.8x volume.
    o = bc_high + 1.5
    t.bar(o, bc_high + 2.0, bc_high - 3.2, bc_high - 3.0, 2600, "UTAD")
    # Fall inside the range to just above the AR low.
    while t.last - 1.2 > trough + 1.0:
        t.step(-1.2, 800)
    # SOW: long bearish bar closing under the AR low, almost no lower shadow, 2.5x volume.
    o = t.last
    t.bar(o, o + 0.1, trough - 3.05, trough - 3.0, 2200, "SOW")
    # Weak rebound to the broken level on low volume; LPSY is the first high within 1 ATR. The
    # two closes after SOW stay under the bottom, so SOW is confirmed before the rebound starts.
    t.step(-0.5, 700)
    t.step(-0.3, 700)
    while t.last + 0.8 < trough - 3.5:
        t.step(+0.8, 600)
    o = t.last
    t.bar(o, trough - 0.2, o - 0.1, trough - 0.5, 500, "LPSY")
    for _ in range(10):
        t.step(-0.8, 600)
    return t.frame(), t.marks


def false_accumulation(breakdown=True):
    """Markdown, SC, AR, ST, then either a real breakdown (four closes under the SC low: the
    Spring window passes without a return) or no AR at all within 15 bars of SC."""
    t = Tape()
    for i in range(100):
        t.step(-0.6, 1000 - i)
    o = t.last
    t.bar(o, o + 0.2, o - 6.5, o - 6.0, 4000, "SC")
    sc_low = o - 6.5
    if not breakdown:
        for i in range(20):  # a tight drift: no 1-ATR pullback from any high
            t.step(0.2 if i % 2 else -0.15, 900)
        return t.frame(), t.marks
    for _ in range(5):
        t.step(+1.5, 1200)
    while t.last - 2.0 > sc_low + 3.0:
        t.step(-2.0, 900)
    o = t.last
    t.bar(o, o + 0.2, sc_low + 0.3, sc_low + 0.6, 800, "ST")
    t.step(+0.5, 850)
    o = t.last
    t.bar(o, o + 0.1, sc_low - 1.6, sc_low - 1.5, 1500, "break")  # first close under the bottom
    for _ in range(3):
        t.step(-1.2, 1400, wick=0.1)
    t.marks["invalid"] = len(t.rows) - 1  # the third bar after the break
    for _ in range(10):
        t.step(-1.0, 1000)
    return t.frame(), t.marks


def st_under_the_peak():
    """A volume peak built on the midpoint of the range's lowest bucket, then the ST bar itself
    dips under it on light volume and closes back on it: the break is on the ST bar."""
    t = Tape()
    for i in range(100):
        t.step(-0.6, 1000 - i)
    o = t.last
    t.bar(o, o + 0.2, o - 6.5, o - 6.0, 4000, "SC")
    sc_low = o - 6.5
    for _ in range(5):
        t.step(+1.5, 1200)
    peak = t.rows[-1][1]
    edges = sc_low + (peak - sc_low) * np.arange(21) / 20
    poc = (edges[0] + edges[1]) / 2
    while t.last - 2.0 > sc_low + 2.5:  # no lower wick, and never within 1 ATR of the SC low
        o = t.last
        t.bar(o, o, o - 2.0, o - 2.0, 900)
    o = t.last
    t.bar(o, o, poc, poc, 6000)  # heavy, so not an ST
    for _ in range(3):
        t.bar(poc, poc, poc, poc, 6000)
    t.bar(poc, poc, sc_low + 0.05, poc, 400, "ST")
    for _ in range(10):  # up, without lower wicks
        o = t.last
        t.bar(o, o + 0.6, o, o + 0.5, 900)
    return t.frame(), t.marks
