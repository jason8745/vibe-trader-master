# vibe-trader-master：貢獻指南

本檔是實作與審查都要遵守的規則，對人與 AI 協作者一體適用。規格見 `docs/spec.md`，決策見 `docs/decisions.tsv`，使用者看得到的變更見 `CHANGELOG.md`。

## 前視（look-ahead）

- 判斷第 t 根時，只能使用到 t 為止的資料：先截斷，再計算。禁用 `shift(-k)`、`rolling(..., center=True)`、`iloc[t+k]` 這類讀到未來的寫法。
- 事件在 `confirmed_on` 當下就固定，之後的資料不得改變它；命中觀察窗從確認日的下一根開始。帶狀事件的確認日為 max(錨點的確認日, 帶的最後一根)，不得用帶內較晚的 K 線確認較早的錨點。
- 基本面資料只在法定期限之後的第一個交易日才可見（`src/vibe/fundamentals.py`）；不得以期末日或實際公布日代替。
- 截斷不變性：在 asof 之後加入（或改動）資料，asof 之前的結果不得改變。新的判定邏輯必須附上這個測試（參考 `tests/test_no_lookahead.py`）。
- 審查的回應不得含審查時點之後的判定。
- 審查者 agent 只能取得當下時點的圖（`review_image`）。主對話傳給審查者的訊息只有四種，一律原樣：「審查 session #N」「下一張已就緒」「上一則被拒：<server 回傳的原因>，請重寫」「審查結束」。

## 數字與結論

- 數字一律由程式計算；AI 協作者不自行計算、換算或四捨五入，審查者不寫數字（T-n 標記除外）。唯一例外是尚未計算的提議參數，寫成「候選門檻：1.75 倍、2.5 倍」。
- 樣本外每個版本、每檔股票只看一次（定稿與樣本外回測）；新研究與已定稿研究的股票及樣本外期間重疊時，報告須註記。每一次測試、回測、比較與定稿都計入試驗次數，並公開顯示。
- 使用者看得到的文字（工具回傳、dashboard、文件）使用繁體中文正式書面語。

## 程式

- 修正錯誤時，先寫一個在修正前會失敗的測試。
- 工具或其說明變更後，以 `uv run python scripts/gen_mcp_manifest.py` 重新產生 manifest。
- `src/vibe/store.py`、`src/vibe/workspace.py`、`src/vibe/hook_marks.py` 只用標準函式庫並相容 Python 3.9（hook 由系統的 python3 執行）。

## Pull request

- 每個 PR 附上驗證證據：測試結果，行為改變時附 dashboard 截圖或工具輸出；同一個 PR 更新受影響的 README、`docs/spec.md`、`docs/decisions.tsv` 與 `CHANGELOG.md`。
- commit 訊息、PR 描述與證據不得露出個人資訊（家目錄路徑、email、主機名稱、用量、本機資料夾或 session 名稱）；錄製或檢查證據時，可把本機名稱設定在 `VIBE_PRIVATE_TERMS`（見 README）。
- 本機的端對端測試與截圖，一律把 `VIBE_CONFIG`（與需要時的 `VIBE_CACHE`）指向暫存目錄，不改動自己的研究資料夾設定。

## 驗證

- 刻意植入錯誤的檢查（本機的 `scripts/mutation_check.sh` 或 GitHub Actions 的 Mutation workflow）耗時較長，只在維護者同意後手動觸發；審查者可以建議，但不得自行觸發。
- 規格問題與矛盾交給維護者決定，不自行決定；標示「暫定」的門檻照寫。
