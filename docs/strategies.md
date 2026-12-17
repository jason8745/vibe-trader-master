# 策略、公式與指標（0.4.0）

規格見 `docs/spec.md` 第 16.3 節。本檔列出公式的寫法、內建指標與初始策略；內容由 `src/vibe/indicators.py` 與 `src/vibe/strategies.py` 產生，測試確認每個指標與初始策略都列在這裡。

## 公式

- 欄位：`$open` `$high` `$low` `$close` `$volume`。
- 基本面欄位（0.6.0，時點正確；規格見 `docs/spec.md` 第 17 節）：`$rev`（當月營收，千元）、`$rev_yoy`（較去年同月增減，百分點，如 9.52 代表 9.52%）、`$rev_mom`（較上月增減，百分點）。YoY 與 MoM 以同一頁的「上月營收」「去年當月營收」欄計算。每份月報在法定期限（次月 10 日；非交易日順延至下一個交易日）**之後**的第一個交易日才可見，之後維持到下一份可見為止；期限當天仍看不到。缺漏的月份自其可見日起為 NaN，直到下一份月報，不沿用舊值。ETF 與金融保險業不提供，使用時拒絕。可用於套用、診斷、出場、部位與回測。
- 季財報欄位（0.6.0）：`$gm`（單季毛利率，百分點）、`$opm`（單季營益率，百分點）、`$eps`（單季基本每股盈餘，元）。觀測站的季報為年初至今累計，單季為 Q1、H1 − Q1、9M − H1、全年 − 9M；前一季缺漏時該季也缺漏。第四季 EPS 為近似值（全年與前三季的流通股數不同）。法定期限為第一季 5/15、第二季 8/14、第三季 11/14、年度 3/31（次年），可見日規則同月營收。沒有毛利欄的公司（例如部分控股或特殊格式）`$gm` 為 NaN。
- 運算子（白名單，只能往過去看）：`Ref`、`Mean`、`Std`、`Sum`、`Max`、`Min`、`Delta`、`TsRank`、`EMA`、`Corr`、`Abs`、`Log`、`If`、`Weekly`、`Monthly`、`Rpt`，加上四則運算、比較（`<` `<=` `>` `>=` `==` `!=`）與 `AND`／`OR`／`NOT`。
- 視窗參數只能是正整數字面值（`Ref` 可為 0）。除以 0 與 `Log(≤0)` 得到 NaN；比較與邏輯在任一輸入為 NaN 時為 NaN（暖機期不判定）。
- `Std` 為樣本標準差（ddof=1）；看盤軟體多用母體標準差，可能有些微差異。
- `TsRank(x, n)`：視窗內（含當天）≤ 當天值的比例，同值也算在內。
- `EMA(x, n)`：α = 2/(n+1)；在第 n 個非 NaN 輸入時產生第一個值，起始值為前 n 個非 NaN 輸入的平均；之後輸入為 NaN 時該根為 NaN，遞迴狀態維持上一個有效值。
- `Rpt(x, n)`：x 往前第 n 份報告的值，例如 `Rpt($rev, 12)` 為去年同月營收、`Rpt($gm, 4)` 為去年同季毛利率；x 只能是單一基本面欄位（`Rpt($close, 1)`、`Rpt(Mean($rev, 3), 1)` 皆拒絕），n 為正整數。`Ref`、`Delta` 維持以交易日計：`Ref($rev, 1)` 是前一個交易日看到的營收，通常與當天相同。
- `Weekly(x)`／`Monthly(x)`：x 在週 K（ISO 週）／月 K 上計算；日線第 t 天取 t 所在週（月）之前最後一個已完成週（月）的值。視窗單位為週（月）；不能巢狀。
- 不支援 let 或指派；具名的中間式請用自訂指標（不支援參數，不同天數就是不同的指標）。
- 每次執行前做截斷檢查：在評估區間內均勻取 6 點（不含最後一根），每個子式在 ≤ t 的輸出都必須與完整資料相同，否則拒絕執行。

## 內建指標（皆為 v1）

| 名稱 | 公式 | 出處 | 說明 |
|---|---|---|---|
| `MA20` | `Mean($close, 20)` | 20 日簡單移動平均。 | — |
| `MA60` | `Mean($close, 60)` | 60 日簡單移動平均。 | — |
| `TR` | `If($high - $low > Abs($high - Ref($close, 1)), If($high - $low > Abs($low - Ref($close, 1)), $high - $low, Abs($low - Ref($close, 1))), If(Abs($high - Ref($close, 1)) > Abs($low - Ref($close, 1)), Abs($high - Ref($close, 1)), Abs($low - Ref($close, 1))))` | Wilder（1978），True Range：當日高低差、與前收的差距三者取大。 | — |
| `ATR14` | `Mean(TR, 14)` | Wilder（1978）ATR。 | 以簡單平均近似，與 Wilder 平滑略有差異。 |
| `ATR20` | `Mean(TR, 20)` | Wilder（1978）ATR，20 日。 | 以簡單平均近似。 |
| `RSV9` | `($close - Min($low, 9)) / (Max($high, 9) - Min($low, 9))` | Lane（1950s）隨機指標的未成熟值 RSV，9 日。 | 比例 0 至 1；高低相同時為 NaN。 |
| `KD9_K` | `EMA(RSV9, 5)` | Lane 隨機指標 K 值（台灣常用 9 日、1/3 平滑）。 | 近似：以 EMA(·,5)（α = 1/3）表示，起始值為前 5 個 RSV 的平均，與券商軟體的起始值 50 不同。 |
| `KD9_D` | `EMA(KD9_K, 5)` | Lane 隨機指標 D 值。 | 近似，同 KD9_K。 |
| `WR14` | `(Max($high, 14) - $close) / (Max($high, 14) - Min($low, 14))` | Williams（1973）威廉指標 %R，14 日。 | 以 0 至 1 的比例表示（看盤軟體常乘以 −100）。 |
| `BIAS20` | `$close / Mean($close, 20) - 1` | 乖離率：收盤相對 20 日均線的比例。 | — |
| `OBV20` | `Sum(If($close > Ref($close, 1), $volume, If($close < Ref($close, 1), -$volume, 0)), 20)` | Granville（1963）能量潮 OBV。 | 近似：以 20 日視窗 Sum 取代自上市起的累加，避免依賴資料起點。 |
| `RSI14` | `100 * EMA(If(Delta($close, 1) > 0, Delta($close, 1), 0), 27) / (EMA(If(Delta($close, 1) > 0, Delta($close, 1), 0), 27) + EMA(If(Delta($close, 1) < 0, -Delta($close, 1), 0), 27))` | Wilder（1978）RSI，14 日，Wilder 平滑。 | Wilder 平滑的係數 1/14 等於 EMA 的 2/(n+1) 取 n = 27，故寫成 EMA(·,27)；起始值為前 27 根的平均，與 Wilder 原法（前 14 根平均）略有差異。 |
| `MACD_DIF` | `EMA($close, 12) - EMA($close, 26)` | Appel（1979）MACD 的 DIF。 | — |
| `MACD_DEA` | `EMA(MACD_DIF, 9)` | MACD 的訊號線 DEA。 | — |
| `MACD_H` | `MACD_DIF - MACD_DEA` | MACD 柱狀體。 | — |
| `BOLL_MID` | `Mean($close, 20)` | Bollinger（1980s）布林通道中軌，20 日。 | — |
| `BOLL_UP` | `Mean($close, 20) + 2 * Std($close, 20)` | 布林通道上軌，2 倍標準差。 | Std 為樣本標準差（ddof=1）；看盤軟體多用母體標準差，數值可能有些微差異。 |
| `BOLL_DN` | `Mean($close, 20) - 2 * Std($close, 20)` | 布林通道下軌。 | 同 BOLL_UP。 |
| `ROC20` | `$close / Ref($close, 20) - 1` | qlib Alpha158 的 ROC20 定義為 Ref($close,20)/$close；這裡取它的倒數減 1，方向相同但較易讀。 | 值越大代表 20 日漲得越多。 |
| `RSV20` | `($close - Min($low, 20)) / (Max($high, 20) - Min($low, 20))` | qlib Alpha158 RSV20。 | qlib 在分母加 1e-12；這裡分母為 0 時為 NaN。 |
| `CORD20` | `Corr($close / Ref($close, 1), Log($volume / Ref($volume, 1) + 1), 20)` | qlib Alpha158 CORD20：價格變化與量變化的相關係數。 | — |
| `VSUMD20` | `(Sum(If($volume > Ref($volume, 1), $volume - Ref($volume, 1), 0), 20) - Sum(If($volume < Ref($volume, 1), Ref($volume, 1) - $volume, 0), 20)) / Sum(Abs($volume - Ref($volume, 1)), 20)` | qlib Alpha158 VSUMD20：量增與量減總和之差的比例。 | qlib 在分母加 1e-12；這裡分母為 0 時為 NaN。 |
| `STD20` | `Std($close, 20) / $close` | qlib Alpha158 STD20：20 日收盤標準差相對收盤。 | — |

## 初始策略

套用時複製一份成為研究資料夾的 v1；門檻皆為暫定。

| 代號 | 名稱 | 類別 | 出處 | 意圖 |
|---|---|---|---|---|
| `ma-phase` | 均線階段 | 階段類 | 本專案 0.3.3 的階段層（src/vibe/phase.py） | 收盤在 20 日與 60 日均線之上、20 日均線上升且在 60 日之上，連續 3 根為拉升；對稱為下跌；連續 3 根收在 20 日均線另一側時離開。門檻皆為暫定。 |
| `donchian-phase` | 唐奇安 20 日 | 階段類 | Donchian 通道；海龜交易法則（Faith, Way of the Turtle, 2007）的 20 日進場、10 日出場 | 收盤突破前 20 日最高為拉升，跌破前 10 日最低離開；下跌對稱。天數為暫定。 |
| `bollinger-phase` | 布林通道趨勢 | 階段類 | Bollinger, Bollinger on Bollinger Bands（2001） | 收盤在上軌以上為拉升，跌回中軌以下離開；下跌對稱。20 日、2 倍標準差為暫定；Std 為樣本標準差，看盤軟體多用母體標準差，可能有些微差異。 |
| `macd-phase` | MACD 趨勢 | 階段類 | Appel, Technical Analysis: Power Tools for Active Investors（2005） | DIF 在 DEA 之上且 DIF > 0 為拉升，DIF 跌破 DEA 離開；下跌對稱。12／26／9 為暫定。 |
| `wyckoff` | 威科夫 | 訊號類 | docs/patterns/wyckoff.md（影片） | 威科夫 16 個事件，各依型態檔宣告的方向（AR 不計）；訊號日為確認日。門檻見型態檔。 |
| `ma-cross` | 均線交叉 | 訊號類 | 常見的移動平均交叉（例：Murphy, Technical Analysis of the Financial Markets, 1999） | 5 日均線由下往上穿越 20 日為黃金交叉（看漲），反之為死亡交叉（看跌）。5／20 為暫定。 |
| `bollinger-signal` | 布林通道突破與回歸 | 訊號類 | Bollinger, Bollinger on Bollinger Bands（2001） | 突破上軌看漲、跌破下軌看跌；由下軌下方回到通道內看漲、由上軌上方回到通道內看跌。20 日、2 倍標準差為暫定。 |
| `rsi` | RSI 超買超賣 | 訊號類 | Wilder, New Concepts in Technical Trading Systems（1978） | RSI 14 日低於 30 為超賣（看漲），高於 70 為超買（看跌）。門檻為暫定。 |
| `new-high-low` | N 日新高新低 | 訊號類 | 常見的突破法（Donchian；Murphy 1999） | 收盤創 20 日新高看漲、創 20 日新低看跌。20 日為暫定。 |
| `gap` | 跳空缺口 | 訊號類 | Edwards & Magee, Technical Analysis of Stock Trends（缺口） | 當日最低高於前一日最高為向上跳空（看漲），反之為向下跳空（看跌）。 |
| `big-candle` | 大黑 K／大紅 K | 訊號類 | K 線型態（Nison, Japanese Candlestick Charting Techniques, 1991） | 實體 ≥ 1.5 倍 ATR20，或收在漲跌停（近似：漲跌幅 ≥ 9.5%，未考慮升降單位，資料為分割調整價）。大紅 K 看漲、大黑 K 看跌；不看量。門檻為暫定。 |
| `alpha-roc20` | Alpha158 動能 ROC20 | 訊號類 | Microsoft qlib Alpha158 因子 ROC20；qlib Alpha158 的 ROC20 定義為 Ref($close,20)/$close；這裡取它的倒數減 1，方向相同但較易讀。 | ROC20 在自身過去 250 日的百分位前 10% 看漲、後 10% 看跌。方向與門檻皆為暫定。 |
| `alpha-rsv20` | Alpha158 RSV20 | 訊號類 | Microsoft qlib Alpha158 因子 RSV20；qlib Alpha158 RSV20。 | RSV20 在自身過去 250 日的百分位前 10% 看漲、後 10% 看跌。方向與門檻皆為暫定。 |
| `alpha-cord20` | Alpha158 CORD20 | 訊號類 | Microsoft qlib Alpha158 因子 CORD20；qlib Alpha158 CORD20：價格變化與量變化的相關係數。 | CORD20 在自身過去 250 日的百分位前 10% 看漲、後 10% 看跌。方向與門檻皆為暫定。 |
| `alpha-vsumd20` | Alpha158 VSUMD20 | 訊號類 | Microsoft qlib Alpha158 因子 VSUMD20；qlib Alpha158 VSUMD20：量增與量減總和之差的比例。 | VSUMD20 在自身過去 250 日的百分位前 10% 看漲、後 10% 看跌。方向與門檻皆為暫定。 |
| `alpha-std20` | Alpha158 STD20 | 訊號類 | Microsoft qlib Alpha158 因子 STD20；qlib Alpha158 STD20：20 日收盤標準差相對收盤。 | STD20 在自身過去 250 日的百分位前 10% 看漲、後 10% 看跌。方向與門檻皆為暫定。 |

規則的完整公式見 `src/vibe/strategies.py` 的 `STARTERS`。階段類的 `exit` 為 `{bars, up, down}`：拉升中 `exit.up` 連續成立 `bars` 根時離開拉升，下跌中 `exit.down` 對稱。均線階段與 `src/vibe/phase.py` 逐根相同（有測試）。


## 出場與部位（0.5.0，回測用）

訊號類策略可在 `rules` 旁加上 `exit` 與 `position`，存在版本檔內，並計入規則雜湊（不同的出場或部位即為不同的一組試驗；沒有這兩項的策略雜湊不變）。階段類與標記類不可使用。

`exit`：非空清單，每一項為下列之一，可並用，先觸發者為準；回測時訊號類策略一定要有 `exit`，系統不提供預設出場。

| 寫法 | 觸發 | 成交 |
|---|---|---|
| `{name, when}` | 持有中，`when` 在收盤成立（看當天是否成立，不是上升邊緣） | 隔日開盤 |
| `{stop_pct}` | 持有中，收盤 ≤ 平均成本 ×（1 − stop_pct／100）；平均成本含手續費 | 隔日開盤 |
| `{trail_pct}` | 持有中，收盤 ≤ 峰值 ×（1 − trail_pct／100）；峰值為自進場訊號日（決定進場的那根，不是成交日）收盤起到當天的最高收盤，加碼不重設，部位歸零才清除 | 隔日開盤 |

百分比為正數，8 代表 8%，須大於 0、小於 100；`stop_pct` 與 `trail_pct` 各最多一項。

`position`：1 至 4 條，每條為 `{name, when, weight}`（`when` 由不成立變成立的那天觸發，與訊號相同）或 `{name, gain_pct, weight}`（持有中，收盤 ≥ 平均成本 ×（1 + gain_pct／100）時觸發）。`weight` 在 0 到 1 之間。0.6.0 起規則的用途只看 `reduce` 標記，不比較權重：一般規則只會提高部位，`weight` 須大於 0；不會提高時不交易，也不消耗觸發次數（例如已持有 100% 時「試單 50%」成立，不做任何事）。減碼請用下述減碼規則。1.0.0 起「目前部位」是收盤時實際持有的權重（價格變動後的權重，差距在 1 個百分點以內視為相同），不是上一次的目標；成交時加碼單只會買、減碼單只會賣，方向不符就不交易並保留觸發次數；買不到任何股數時，目標回到實際持有的部位。**每條規則每筆交易限觸發一次**；一筆交易自第一次買進起，到部位歸零為止，歸零後所有規則重新可用。

減碼規則（0.6.0）：在部位規則加上 `"reduce": true`，`weight` 須在 0 到 1 之間（不含 1，0 代表出清）。減碼規則只在持有時觸發：空手時成立不建立部位，也不消耗它在這筆交易的觸發次數；觸發時目標部位為 `weight`，只在它低於實際持有的權重時觸發，所以永遠不會加碼；不會降低時不交易，也不消耗觸發次數；`weight` 為 0 時出清，出場理由為規則名稱。全進全出時與其他持有中的調整一樣不計。`reduce` 計入規則雜湊（沒有寫的規則雜湊不變）。分批進出的部位規則全是減碼時拒絕回測（沒有規則能建立部位）；全進全出時改由進場訊號建立部位。例：`{"name": "毛利連降減碼", "when": "$gm < Rpt($gm, 1) AND Rpt($gm, 1) < Rpt($gm, 2)", "weight": 0.5, "reduce": true}`。

- 分批進出（`mode="staged"`）：只有 `position` 規則設定部位，訊號本身不進場；出場一律歸零。沒有 `position` 時拒絕。
- 引擎版本：0.6.0 起每筆回測紀錄帶 `engine: 2`（沒有此欄的舊紀錄為 1，分批模式的語意不同）。回測頁籤顯示舊紀錄時加註「舊規則語意（0.6.0 前），分批模式結果可能不同」，「最新回測」只取目前引擎的紀錄。規則雜湊、試驗次數與「樣本外只看一次」不因引擎改變：同一版本在新引擎重跑樣本內不增加試驗，已看過樣本外的版本仍不能再看。
- 全進全出（`mode="full"`）：有 `position` 時，空手時任一 `when` 規則（權重大於 0）觸發即 100% 進場，持有中的加碼與減碼一律不計，`gain_pct` 規則不使用；沒有 `position` 時，任一看漲訊號的上升邊緣即 100% 進場。出場歸零。

例：

```json
{
  "rules": [{"name": "突破", "direction": "up", "when": "$close > Ref(Max($high, 20), 1)"}],
  "exit": [{"name": "跌破均線", "when": "$close < Mean($close, 20)"}, {"stop_pct": 8}, {"trail_pct": 15}],
  "position": [
    {"name": "試單", "when": "$close > Ref(Max($high, 20), 1)", "weight": 0.5},
    {"name": "加碼", "gain_pct": 20, "weight": 1}
  ]
}
```

條件式出場看收盤當天是否成立（不是上升邊緣）；任一出場條件與進場訊號（或部位規則）在同一根成立時，該根不進場。

撮合：收盤決定、隔日開盤以整股成交，本金 1,000,000 元；手續費 0.1425%（最低 20 元）、賣出證交稅 0.3%（代號 00 開頭的 ETF 為 0.1%），金額無條件捨去至元；不含股利。成交日開盤鎖在漲跌停（開＝高＝低，且相對前一日收盤漲跌 ≥ 9.5%）時，漲停不能買、跌停不能賣，委託順延到可成交為止；順延中目標改變則依最新目標，目標回到現有部位時取消，交易明細記下順延天數與取消。MAE／MFE 為每筆交易自進場根到出場根的最低價與最高價相對首次進場成交價，加碼不改變它；`stop_pct` 與 `gain_pct` 仍以平均成本計算。
