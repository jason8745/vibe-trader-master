"""The 16 starter strategies (0.4.0; moved out of strategies.py in 1.0.0): copied into the
research folder as its own v1 when applied. Thresholds without a source are marked 暫定."""


def _ma(n):
    return f"Mean($close, {n})"


STARTERS = {
    "ma-phase": {
        "name": "均線階段",
        "kind": "phase",
        "source": "本專案 0.3.3 的階段層（src/vibe/phase.py）",
        "intent": "收盤在 20 日與 60 日均線之上、20 日均線上升且在 60 日之上，連續 3 根為拉升；"
        "對稱為下跌；連續 3 根收在 20 日均線另一側時離開。門檻皆為暫定。",
        "rules": {
            "up": f"$close > {_ma(60)} AND $close > {_ma(20)} AND Delta({_ma(20)}, 5) > 0 "
            f"AND {_ma(20)} > {_ma(60)}",
            "down": f"$close < {_ma(60)} AND $close < {_ma(20)} AND Delta({_ma(20)}, 5) < 0 "
            f"AND {_ma(20)} < {_ma(60)}",
            "confirm": 3,
            "exit": {"bars": 3, "up": f"$close < {_ma(20)}", "down": f"$close > {_ma(20)}"},
        },
    },
    "donchian-phase": {
        "name": "唐奇安 20 日",
        "kind": "phase",
        "source": "Donchian 通道；海龜交易法則（Faith, Way of the Turtle, 2007）的 20 日進場、10 日出場",
        "intent": "收盤突破前 20 日最高為拉升，跌破前 10 日最低離開；下跌對稱。天數為暫定。",
        "rules": {
            "up": "$close > Ref(Max($high, 20), 1)",
            "down": "$close < Ref(Min($low, 20), 1)",
            "confirm": 1,
            "exit": {
                "bars": 1,
                "up": "$close < Ref(Min($low, 10), 1)",
                "down": "$close > Ref(Max($high, 10), 1)",
            },
        },
    },
    "bollinger-phase": {
        "name": "布林通道趨勢",
        "kind": "phase",
        "source": "Bollinger, Bollinger on Bollinger Bands（2001）",
        "intent": "收盤在上軌以上為拉升，跌回中軌以下離開；下跌對稱。20 日、2 倍標準差為暫定；"
        "Std 為樣本標準差，看盤軟體多用母體標準差，可能有些微差異。",
        "rules": {
            "up": "$close > BOLL_UP",
            "down": "$close < BOLL_DN",
            "confirm": 1,
            "exit": {"bars": 1, "up": "$close < BOLL_MID", "down": "$close > BOLL_MID"},
        },
    },
    "macd-phase": {
        "name": "MACD 趨勢",
        "kind": "phase",
        "source": "Appel, Technical Analysis: Power Tools for Active Investors（2005）",
        "intent": "DIF 在 DEA 之上且 DIF > 0 為拉升，DIF 跌破 DEA 離開；下跌對稱。12／26／9 為暫定。",
        "rules": {
            "up": "MACD_DIF > MACD_DEA AND MACD_DIF > 0",
            "down": "MACD_DIF < MACD_DEA AND MACD_DIF < 0",
            "confirm": 1,
            "exit": {"bars": 1, "up": "MACD_DIF < MACD_DEA", "down": "MACD_DIF > MACD_DEA"},
        },
    },
    "wyckoff": {
        "name": "威科夫",
        "kind": "signal",
        "source": "docs/patterns/wyckoff.md（影片）",
        "intent": "威科夫 16 個事件，各依型態檔宣告的方向（AR 不計）；訊號日為確認日。門檻見型態檔。",
        "rules": [{"name": "威科夫事件", "when": {"component": "wyckoff", "params": {}}}],
    },
    "ma-cross": {
        "name": "均線交叉",
        "kind": "signal",
        "source": "常見的移動平均交叉（例：Murphy, Technical Analysis of the Financial Markets, 1999）",
        "intent": "5 日均線由下往上穿越 20 日為黃金交叉（看漲），反之為死亡交叉（看跌）。5／20 為暫定。",
        "rules": [
            {"name": "黃金交叉", "direction": "up", "when": f"{_ma(5)} > {_ma(20)}"},
            {"name": "死亡交叉", "direction": "down", "when": f"{_ma(5)} < {_ma(20)}"},
        ],
    },
    "bollinger-signal": {
        "name": "布林通道突破與回歸",
        "kind": "signal",
        "source": "Bollinger, Bollinger on Bollinger Bands（2001）",
        "intent": "突破上軌看漲、跌破下軌看跌；由下軌下方回到通道內看漲、由上軌上方回到通道內看跌。"
        "20 日、2 倍標準差為暫定。",
        "rules": [
            {"name": "突破上軌", "direction": "up", "when": "$close > BOLL_UP"},
            {"name": "跌破下軌", "direction": "down", "when": "$close < BOLL_DN"},
            {
                "name": "回到通道內（自下軌）",
                "direction": "up",
                "when": "$close >= BOLL_DN AND Ref($close, 1) < Ref(BOLL_DN, 1)",
            },
            {
                "name": "回到通道內（自上軌）",
                "direction": "down",
                "when": "$close <= BOLL_UP AND Ref($close, 1) > Ref(BOLL_UP, 1)",
            },
        ],
    },
    "rsi": {
        "name": "RSI 超買超賣",
        "kind": "signal",
        "source": "Wilder, New Concepts in Technical Trading Systems（1978）",
        "intent": "RSI 14 日低於 30 為超賣（看漲），高於 70 為超買（看跌）。門檻為暫定。",
        "rules": [
            {"name": "超賣", "direction": "up", "when": "RSI14 < 30"},
            {"name": "超買", "direction": "down", "when": "RSI14 > 70"},
        ],
    },
    "new-high-low": {
        "name": "N 日新高新低",
        "kind": "signal",
        "source": "常見的突破法（Donchian；Murphy 1999）",
        "intent": "收盤創 20 日新高看漲、創 20 日新低看跌。20 日為暫定。",
        "rules": [
            {"name": "20 日新高", "direction": "up", "when": "$close > Ref(Max($close, 20), 1)"},
            {"name": "20 日新低", "direction": "down", "when": "$close < Ref(Min($close, 20), 1)"},
        ],
    },
    "gap": {
        "name": "跳空缺口",
        "kind": "signal",
        "source": "Edwards & Magee, Technical Analysis of Stock Trends（缺口）",
        "intent": "當日最低高於前一日最高為向上跳空（看漲），反之為向下跳空（看跌）。",
        "rules": [
            {"name": "向上跳空", "direction": "up", "when": "$low > Ref($high, 1)"},
            {"name": "向下跳空", "direction": "down", "when": "$high < Ref($low, 1)"},
        ],
    },
    "big-candle": {
        "name": "大黑 K／大紅 K",
        "kind": "signal",
        "source": "K 線型態（Nison, Japanese Candlestick Charting Techniques, 1991）",
        "intent": "實體 ≥ 1.5 倍 ATR20，或收在漲跌停（近似：漲跌幅 ≥ 9.5%，未考慮升降單位，"
        "資料為分割調整價）。大紅 K 看漲、大黑 K 看跌；不看量。門檻為暫定。",
        "rules": [
            {
                "name": "大紅 K",
                "direction": "up",
                "when": "($close - $open >= 1.5 * ATR20) OR ($close / Ref($close, 1) - 1 >= 0.095)",
            },
            {
                "name": "大黑 K",
                "direction": "down",
                "when": "($open - $close >= 1.5 * ATR20) OR ($close / Ref($close, 1) - 1 <= -0.095)",
            },
        ],
    },
}
