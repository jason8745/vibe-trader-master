"""Built-in indicators (0.4.0, docs/spec.md section 16.3): named formulas a rule may use, each
with its source. They take no parameters: another length is another indicator. All are v1;
a research folder's own indicators live in <workspace>/indicators/<name>/v<N>.json.

Thresholds elsewhere are ratios or multiples, never price levels.
"""

BUILTIN = {
    "MA20": ("Mean($close, 20)", "20 日簡單移動平均。", ""),
    "MA60": ("Mean($close, 60)", "60 日簡單移動平均。", ""),
    "TR": (
        "If($high - $low > Abs($high - Ref($close, 1)), "
        "If($high - $low > Abs($low - Ref($close, 1)), $high - $low, Abs($low - Ref($close, 1))), "
        "If(Abs($high - Ref($close, 1)) > Abs($low - Ref($close, 1)), "
        "Abs($high - Ref($close, 1)), Abs($low - Ref($close, 1))))",
        "Wilder（1978），True Range：當日高低差、與前收的差距三者取大。",
        "",
    ),
    "ATR14": ("Mean(TR, 14)", "Wilder（1978）ATR。", "以簡單平均近似，與 Wilder 平滑略有差異。"),
    "ATR20": ("Mean(TR, 20)", "Wilder（1978）ATR，20 日。", "以簡單平均近似。"),
    "RSV9": (
        "($close - Min($low, 9)) / (Max($high, 9) - Min($low, 9))",
        "Lane（1950s）隨機指標的未成熟值 RSV，9 日。",
        "比例 0 至 1；高低相同時為 NaN。",
    ),
    "KD9_K": (
        "EMA(RSV9, 5)",
        "Lane 隨機指標 K 值（台灣常用 9 日、1/3 平滑）。",
        "近似：以 EMA(·,5)（α = 1/3）表示，起始值為前 5 個 RSV 的平均，與券商軟體的起始值 50 不同。",
    ),
    "KD9_D": ("EMA(KD9_K, 5)", "Lane 隨機指標 D 值。", "近似，同 KD9_K。"),
    "WR14": (
        "(Max($high, 14) - $close) / (Max($high, 14) - Min($low, 14))",
        "Williams（1973）威廉指標 %R，14 日。",
        "以 0 至 1 的比例表示（看盤軟體常乘以 −100）。",
    ),
    "BIAS20": ("$close / Mean($close, 20) - 1", "乖離率：收盤相對 20 日均線的比例。", ""),
    "OBV20": (
        "Sum(If($close > Ref($close, 1), $volume, If($close < Ref($close, 1), -$volume, 0)), 20)",
        "Granville（1963）能量潮 OBV。",
        "近似：以 20 日視窗 Sum 取代自上市起的累加，避免依賴資料起點。",
    ),
    "RSI14": (
        "100 * EMA(If(Delta($close, 1) > 0, Delta($close, 1), 0), 27) / "
        "(EMA(If(Delta($close, 1) > 0, Delta($close, 1), 0), 27) "
        "+ EMA(If(Delta($close, 1) < 0, -Delta($close, 1), 0), 27))",
        "Wilder（1978）RSI，14 日，Wilder 平滑。",
        "Wilder 平滑的係數 1/14 等於 EMA 的 2/(n+1) 取 n = 27，故寫成 EMA(·,27)；起始值為前 27 根的平均，"
        "與 Wilder 原法（前 14 根平均）略有差異。",
    ),
    "MACD_DIF": ("EMA($close, 12) - EMA($close, 26)", "Appel（1979）MACD 的 DIF。", ""),
    "MACD_DEA": ("EMA(MACD_DIF, 9)", "MACD 的訊號線 DEA。", ""),
    "MACD_H": ("MACD_DIF - MACD_DEA", "MACD 柱狀體。", ""),
    "BOLL_MID": ("Mean($close, 20)", "Bollinger（1980s）布林通道中軌，20 日。", ""),
    "BOLL_UP": (
        "Mean($close, 20) + 2 * Std($close, 20)",
        "布林通道上軌，2 倍標準差。",
        "Std 為樣本標準差（ddof=1）；看盤軟體多用母體標準差，數值可能有些微差異。",
    ),
    "BOLL_DN": ("Mean($close, 20) - 2 * Std($close, 20)", "布林通道下軌。", "同 BOLL_UP。"),
    "ROC20": (
        "$close / Ref($close, 20) - 1",
        "qlib Alpha158 的 ROC20 定義為 Ref($close,20)/$close；這裡取它的倒數減 1，方向相同但較易讀。",
        "值越大代表 20 日漲得越多。",
    ),
    "RSV20": (
        "($close - Min($low, 20)) / (Max($high, 20) - Min($low, 20))",
        "qlib Alpha158 RSV20。",
        "qlib 在分母加 1e-12；這裡分母為 0 時為 NaN。",
    ),
    "CORD20": (
        "Corr($close / Ref($close, 1), Log($volume / Ref($volume, 1) + 1), 20)",
        "qlib Alpha158 CORD20：價格變化與量變化的相關係數。",
        "",
    ),
    "VSUMD20": (
        "(Sum(If($volume > Ref($volume, 1), $volume - Ref($volume, 1), 0), 20) "
        "- Sum(If($volume < Ref($volume, 1), Ref($volume, 1) - $volume, 0), 20)) "
        "/ Sum(Abs($volume - Ref($volume, 1)), 20)",
        "qlib Alpha158 VSUMD20：量增與量減總和之差的比例。",
        "qlib 在分母加 1e-12；這裡分母為 0 時為 NaN。",
    ),
    "STD20": ("Std($close, 20) / $close", "qlib Alpha158 STD20：20 日收盤標準差相對收盤。", ""),
}
