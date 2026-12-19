# 系統架構

本文件說明 vibe-trader-master 的元件、資料流，以及防止前視、過度擬合與數字幻覺的機制分別落在哪一層。規格見 `docs/spec.md`，決策見 `docs/decisions.tsv`，協作規則見 `CLAUDE.md`。

![vibe-trader-master 架構：Client、Adapter、Application、Domain、Infrastructure 五層](architecture.svg)

## 元件與資料流

| 層 | 元件 | 位置 | 職責 |
|---|---|---|---|
| Client | Claude Code | 使用者的對話 session | 依 `guide.md`、6 個 skill 與 UserPromptSubmit hook 與使用者對話，只透過工具取得數字。 |
| Adapter | MCP Server | `src/vibe/mcp_server.py`、`text.py` | 28 個工具；回傳伺服器端排好格式的繁體中文文字。 |
| Adapter | Web Dashboard | `src/vibe/viewer/` | 瀏覽器每秒讀取 `/api/view`；只讀取已存的結果，不計算結論。 |
| Application | Strategy Service | `src/vibe/strategies.py`、`compare.py` | 驗證與存版、樣本內測試、回測、定稿、診斷、多檔比較；樣本外只看一次的規則在這一層。 |
| Domain | Rule Engine | `src/vibe/formula.py`、`factors.py`、`indicators.py`、`experiment.py` | 公式求值（只用到當根為止的資料）與訊號評分；不做 I/O。 |
| Domain | Backtest Engine | `src/vibe/backtest.py` | 只做多，第 t 根收盤決策、第 t+1 根開盤成交，整股，台股手續費 0.1425% 與賣出證交稅 0.3%，鎖漲跌停延後成交；不做 I/O。 |
| Port | MarketData | `src/vibe/market.py` | 服務層與 dashboard 取得日線、月營收、季報與法人買賣超的唯一介面；正式實作 `Live` 交由 `data.py`、`fundamentals.py`、`chips.py`，測試注入 fake。 |
| Infrastructure | Repository | `src/vibe/repository.py`、`store.py`、`workspace.py` | 研究資料夾的檔案與 SQLite：策略版本、`results.jsonl`、權益曲線、檢視區間；試驗次數由紀錄推導。 |
| External | 公開資料來源 | Yahoo、FinMind、MOPS | 僅允許 `plugin.json` 的 `network.hosts` 列出的主機；基本面依法定期限決定可見日。 |

依賴只往內：Domain 不 import 任何讀網路或檔案的模組；Strategy Service 經由 `market.source` 取資料、經由 Repository 讀寫紀錄。

一次典型的請求如下：使用者在對話中描述想法；Claude 呼叫 `apply_strategy` 或 `backtest`；MCP Server 交給 Strategy Service；服務經 MarketData 載入資料，交給 Rule Engine 與 Backtest Engine 計算，把結果與試驗紀錄寫入 Repository，並更新 `view.json`；Dashboard 讀到新版本後重繪；Claude 只引用工具回傳的文字回答使用者。

## 規則在程式中的落點

以下規則都由程式強制，而非只寫在提示中。違反時工具拒絕執行或明確標示，Claude 無法繞過。

**不前視。**
- 公式與因子只用到第 t 根為止的資料，判斷在 t 收盤、成交在 t+1 開盤。
- 威科夫事件在確認日固定；每次執行都以截斷檢查比對，事件不同即拒絕執行（`strategies.py`）。
- 營收在次月 10 日、季報在 5/15、8/14、11/14、年報在 3/31 之後的第一個交易日才可見（`fundamentals.py`）。缺漏的期別從可見日起留空，不以前值補。
- `tests/test_no_lookahead.py` 驗證截斷不變性：在 asof 之後加入資料，asof 之前的結果不變。

**試驗次數。** 試驗以 (規則雜湊, 股票, 種類, 模式, 期間) 為鍵，在讀取時推導。測試、回測、多檔比較與定稿都計入，並顯示於工具回傳與 dashboard。

**樣本外只看一次。** 每個版本、每檔股票的樣本外期間只能看一次。樣本外回測使用定稿紀錄的期間，而非當下的最新日期；新研究的樣本外期間若與既有定稿重疊，報告會註記。

**揭露門檻。** 訊號少於 10 次時，不回傳命中率與優勢（`experiment.py` 的 `MIN_EVENTS`）。

## Harness engineering

- **Launcher。** `mcp_launcher.py` 只用標準函式庫，先依 `mcp_manifest.json` 回應工具清單，再以 uv 啟動真正的伺服器，因此 Claude Code 啟動時不需等待安裝相依套件。
- **工具即邊界。** 28 個工具是 Claude 取得數字的唯一途徑。拒絕條件寫在程式裡（重複看樣本外、ETF 與金融股要求基本面、截斷檢查失敗等），回傳原因讓 Claude 轉述。
- **文字結果。** 工具回傳格式固定的文字，不回傳原始資料表，數字由 `fmt.py` 統一格式化。
- **顯示與計算分離。** Dashboard 與 MCP Server 同一個行程（預設埠 8770 的背景執行緒），只讀 `view.json` 與 Workspace 的紀錄；點選表格列只讀取既有紀錄，不觸發新的試驗。
- **網路白名單。** 外部主機限定於 `plugin.json` 的 `network.hosts`；`tests/` 中有測試確認 `src/vibe` 內每一個 https 主機都在白名單內。

## Context engineering

- **研究指南。** `src/vibe/guide.md`（約一萬字）由 `get_research_guide` 在每個 session 開始時載入，內容為工具用法、詢問方式、名詞表、數字規範與用語規範。
- **Skills。** `start`、`learn`、`concept`、`marks`、`strategy`、`review` 六個 skill 各自負責一種流程，只在觸發時載入。
- **Hook。** UserPromptSubmit hook（`hook_marks.py`）在使用者每次送出訊息時讀取 `vibe.db`，列出尚未處理的 dashboard 標記（最多 20 筆，其餘請 Claude 以 `list_marks` 查詢）並附上待討論的審查項目筆數，讓 Claude 不必輪詢。
- **輸出長度。** 回測文字只列最近 3 筆交易（`SHOW_TRADES`），完整清單在 dashboard；診斷最多 120 根，多檔比較最多 30 檔。
- **審查者隔離。** `wyckoff-reviewer` agent 只能取得當下時點的圖，主對話傳給它的訊息只有四種固定格式，避免把後見資訊帶入審查。

## 數字與幻覺的防護

1. **數字由程式產生。** 所有數字在伺服器端計算並格式化，Claude 依原格式引用，不自行計算、換算、加總或四捨五入（`guide.md` 數字規範）。
2. **比較由工具完成。** 「高於買進持有」「差距為正 k／n」這類比較由 `compare` 等工具算出並寫成文字，Claude 不必自己比大小。
3. **缺值明確呈現。** 沒有的資料顯示為「—」或圖上的空白，不補值、不推估。
4. **舊結果標示。** 回測紀錄帶有引擎版本；0.6.0 之前的紀錄標示「舊規則語意」，`latest_backtest` 只取目前版本。
5. **事後檢查。** `scripts/check_transcript.py` 檢查對話紀錄：每個數字都必須以相同的帶號字串出現在某個工具回傳中；研究指南與 Claude 自己輸入的內容（如 annotate 的備註）不列入比對來源。它也檢查口語用詞與個人資訊。
6. **已知的檢查盲點。** 標籤錯置的正確數字（例如把基準率說成命中率）、以中文數字書寫的數字、寫在「候選門檻：」之後的偽裝結果，仍無法自動偵測。

## 已知限制

- **不含股利。** 日線經分割調整但未經股利調整，所有回測輸出皆註記「不含股利」。
- **財報修正偏誤。** MOPS 頁面提供的是目前版本；若公司事後重編，歷史數字會是重編後的值。
- **第四季 EPS 為近似值。** 第四季由年度減前三季推得，股數變動時會有誤差。
- **資料可得性。** 部分股票或期別在公開來源缺漏時，該期留空。
- **Mutation testing 未執行。** 依使用者決定，mutant 清單有靜態檢查，但是否全數被測試殺死未驗證。
