# vibe-trader-master

[![CI](https://github.com/jason8745/vibe-trader-master/actions/workflows/ci.yaml/badge.svg?branch=master)](https://github.com/jason8745/vibe-trader-master/actions/workflows/ci.yaml)

在 Claude Code 裡，用對話把對台股個股的交易想法寫成可以檢驗的規則：先在圖上調整策略，再以台股成本回測，並把同一個想法放到多檔股票上對照。所有數字由程式計算，Claude 只負責提問、撰寫規則與解讀結果。

https://github.com/user-attachments/assets/b490bce4-d6f9-41c7-86db-f3354697fc8e

48 秒的 demo 影片（一句話開始、寫成規則、回測、多檔對照）：畫面全部來自實際操作（台達電 2308 的公開資料，暫存研究資料夾）。

## 它是什麼，不是什麼

**它是**個人的策略研究工作台：

- 在對話中把「我想在回踩時上車」這類盤感寫成公式，立刻看到它在圖上的位置與樣本內成績；
- 以模擬交易回測（第 t 根收盤決策、第 t+1 根開盤成交、整股、手續費 0.1425% 與賣出證交稅 0.3%，不含股利）；
- 用紀律保護結論：不看未來的資料、樣本外每個版本每檔只看一次、每一次測試都計入並公開試驗次數；
- 月營收與季財報依法定公布期限之後才可見，回測不會提前用到財報。

**它不是**：

- 自動下單或券商串接；
- 選股推薦或明牌；
- 投資建議；
- 保證獲利的策略產生器。回測成績是歷史模擬，不代表未來表現。

## 安裝

需要：

- [Claude Code](https://docs.anthropic.com/en/docs/claude-code)；
- [uv](https://docs.astral.sh/uv/)（Python 3.12 由 uv 自動下載，不需要另外安裝）；
- macOS 或 Linux，以及可連線到下方[資料來源](#資料來源)的網路；不需要任何 API 金鑰或帳號。

在 Claude Code 中執行：

```
/plugin marketplace add jason8745/vibe-trader-master
/plugin install vibe@vibe-trader-master
```

裝好後重新開啟 Claude Code。第一次呼叫工具時會自動安裝相依套件，可能需要一至數分鐘。

更新與移除（在終端機執行，完成後重新開啟 Claude Code）：

```
claude plugin marketplace update vibe-trader-master
claude plugin update vibe@vibe-trader-master
claude plugin uninstall vibe@vibe-trader-master   # 移除；研究資料夾與快取不會被刪除
```

## 五分鐘上手

1. 輸入 `/vibe:start`。Claude 會先徵求同意再建立研究資料夾（預設 `~/Documents/vibe-research`），並在瀏覽器開啟本機 dashboard（只支援電腦，最小寬度 1280px）。
2. 說出想看的股票與期間，例如「看 2308，2019 年底到 2021 年中」。第一次顯示一個市場（上市或上櫃）的股票時，會在背景下載公開資訊觀測站的財報頁面，約需十多分鐘；期間 K 線照常顯示，下載完成後 dashboard 自動補上營收與獲利率窗格。這份快取由之後所有股票共用。
3. 描述一段走勢或一個想法，例如「2020 年 3 月到 2021 年 6 月感覺有兩段上漲，差在哪裡？」或「60 日均線上升時，回踩月線再轉強就進場」。Claude 會用一句話寫出它的理解，經你確認後才存成策略，並立刻在樣本內評分。
4. 問「為什麼 9 月底那次沒有抓到？」看哪個條件擋住；說「把 2% 放寬到 4%」存成新版本，比較前後的成績。
5. 說「回測樣本內」看權益曲線、回撤與買進持有的對照；或說「放到 2317、2454、1301 上比較」看這個想法是不是只在一檔上有效。

每一步的完整對話與工具輸出見下方的[教學](#教學)。

## 怎麼用

### 第一階段：在圖上調整策略

1. 用對話描述想法，例如「60 日均線上升時，回踩月線再轉強就進場」。Claude 先用一句話寫出理解，經你確認後以 `save_strategy` 存成第一版。
2. 存檔即在樣本內評分：訊號次數、命中率、平常的比例與差距，以及可信度。dashboard 的策略頁籤逐列顯示規則與成績。
3. 問「為什麼這次沒抓到」，`diagnose` 逐條指出哪個條件擋住、從哪天開始成立。
4. 一個版本只改一件事；每一版都保留，每一次存檔都計入試驗次數。

### 第二階段：回測與樣本外

1. `backtest` 以模擬交易回測樣本內，可選全進全出或分批進出（部位規則）；回測頁籤顯示權益曲線、回撤、與買進持有並列的指標與交易明細。
2. 滿意後以 `finalize_strategy` 定稿；定稿後該版本不能再改，樣本外（最近兩年）每個版本每檔只能看一次。

### 多檔對照

`compare` 把同一個策略版本放到最多 30 檔股票上，列出逐檔的訊號命中或回測對照表；「差距為正：k／n」「總報酬高於買進持有：k／n」這類摘要行由工具計算。dashboard 的比較頁籤點一列即可看該股，只讀取已存的結果，不另外計入試驗。

### Dashboard

![dashboard 的回測頁籤：台達電（2308）的指標、權益曲線與回撤](docs/media/demo-poster.jpg)

頁首固定顯示股票、策略版本與狀態；左側五個頁籤：

- **圖表**：K 線、成交量、籌碼分布、月營收與獲利率窗格、圖上標註；
- **策略**：規則與意圖、成績列、逐筆命中、版本；
- **回測**：權益曲線與回撤、指標、交易明細；
- **比較**：多檔對照表與摘要行；
- **紀錄**：使用者標記與回放。

dashboard 只負責顯示，所有操作都在對話中進行；要看什麼直接告訴 Claude，例如「看 2330 的回測」。

### 指令

| 指令 | 作用 |
|---|---|
| `/vibe:start` | 開始研究：研究資料夾、選股與期間、開啟 dashboard |
| `/vibe:strategy` | 把想法（連結或口述）寫成策略並測試，用對話調整成新版，必要時定稿 |
| `/vibe:concept` | 從影片網址或策略描述整理可量化的規則與出處 |
| `/vibe:learn <名詞>` | 以目前研究的實際數字解釋一個量化名詞 |
| `/vibe:marks` | 逐筆討論你在 dashboard 上的標記 |
| `/vibe:review` | 選用：審查者 agent 逐張看圖審查威科夫型態的判定 |

威科夫（Wyckoff）是選用的一種看法，規則逐條附出處（[`docs/patterns/wyckoff.md`](docs/patterns/wyckoff.md)）；不用它也能完成上述流程。

## 教學

每篇的工具輸出都是在全新的暫存研究資料夾實際執行的結果，文中的數字都出自工具輸出。

1. [看懂一段走勢](docs/tutorials/01-read-a-stretch.md)：describe、annotate、量能與波動度
2. [把盤感寫成規則並檢驗](docs/tutorials/02-hunch-to-rule.md)：fit_stretch、save_strategy、diagnose、試驗次數
3. [財報和價格對照](docs/tutorials/03-price-and-fundamentals.md)：時點正確的基本面、分批進出的回測
4. [一個想法在多檔上驗證](docs/tutorials/04-one-idea-many-stocks.md)：compare、定稿與樣本外

## 常見問題

**回測的成績可以直接拿來交易嗎？**
不行。回測是歷史模擬，不含股利，也沒有模擬滑價與成交量不足；它回答的是「這個規則在過去是否比平常好」，不是「未來會賺錢」。

**為什麼樣本外只能看一次？**
看過樣本外再回頭調整，樣本外就變成了樣本內，結果會過度樂觀。所以定稿之後才看，而且每個版本每檔只看一次。

**為什麼要公開試驗次數？**
同一個想法換的寫法越多，越容易碰巧找到看起來不錯的版本。每一次測試、回測、比較與定稿都計入，結果旁邊一律列出次數。

**訊號太少時為什麼不顯示命中率？**
訊號少於 10 次時，命中率與差距一律不揭露（顯示「—」），避免以少數幾次下結論。

**財報資料怎麼避免偷看未來？**
月營收在次月 10 日、季報在 5/15、8/14、11/14、年報在次年 3/31 之後的第一個交易日才可見；缺漏的期間留空，不沿用舊值。ETF 與金融保險業不提供基本面欄位。

**Claude 會不會自己算錯數字？**
數字一律由工具計算並排好格式，Claude 照原文引用；`scripts/check_transcript.py` 可檢查對話紀錄中的每個數字都出自工具輸出。

**dashboard 沒有開啟，或顯示的是舊版？**
對話中說「打開 dashboard」即可重新開啟，或直接在瀏覽器開啟工具輸出中的 dashboard 網址。dashboard 預設使用 port 8770；這個 port 已被另一個版本佔用時會改用其他 port，並在工具輸出中說明。更新 plugin 後，請關閉仍在使用舊版的 Claude Code session。

**資料放在哪裡？**
策略、試驗紀錄與 dashboard 狀態存在你選定的研究資料夾；行情與財報快取在 `~/.cache/vibe-trader-master`。不需要帳號，也不上傳任何資料。

## 資料來源

- 日線：Yahoo Finance（經分割調整，未經股利調整），上市 `.TW`、上櫃 `.TWO`，自 2015 年起；
- 三大法人買賣超：FinMind；
- 月營收與季財報：公開資訊觀測站（MOPS）。

plugin 只連線到 `.claude-plugin/plugin.json` 的 `network.hosts` 列出的主機。

## 架構與文件

![vibe-trader-master 架構：Client、Adapter、Application、Domain、Infrastructure 五層](docs/architecture.svg)

- [系統架構](docs/architecture.md)：元件、資料流，以及防止前視、過度擬合與數字錯誤的機制落在哪一層；
- [規格](docs/spec.md)、[決策紀錄](docs/decisions.tsv)、[更新紀錄](CHANGELOG.md)；
- [研究指南與量化名詞表](src/vibe/guide.md)；
- [貢獻指南](CLAUDE.md)。

## 開發

```
uv sync
uv run pytest
uv run python scripts/gen_mcp_manifest.py   # 工具或其說明變更後重新產生 manifest
```

PR 會自動執行測試（約 1 分鐘）。`scripts/mutation_check.sh` 會逐項植入已知錯誤並確認測試能抓到，耗時較長，只在維護者同意後手動執行（本機，或 GitHub Actions 的 Mutation workflow）；設定 `MUTATE_ONLY`（以換行分隔的檔案清單）可以只跑針對這些檔案的項目。

錄製或檢查證據時，可以把不得出現在證據中的本機名稱以逗號分隔，設定在環境變數 `VIBE_PRIVATE_TERMS`；`scripts/check_transcript.py` 與文件掃描測試都會一併檢查。這些名稱不寫進 repo。

## 免責聲明

本專案僅供研究與教育用途，不構成任何投資建議或買賣推薦。回測與統計結果為歷史資料的模擬，不保證未來表現；使用者應自行判斷並承擔投資風險。

## 授權

MIT，見 [`LICENSE`](LICENSE)；第三方出處見 [`NOTICE`](NOTICE)。
