# What do you mean?｜訊息語氣翻譯機

貼上一句訊息 → 判斷語氣（中性／催促／生氣／委屈／抱怨／拒絕）→ 依語氣策略用 Gemini 改寫成溫和版、正式版、活潑版。
政大「窺探科技中的語言應用」期末小專題。詳細設計見 [CLAUDE.md](CLAUDE.md)。

> 目前進度：**階段 4 完成（已用真實資料跑 A1）**。A4 已完成；Part B 改寫比較已跑完，等組員手填判讀。

## 安裝

需要 Python 3.10 以上（開發環境為 3.14）。

```bash
python3 -m venv .venv
```

```bash
source .venv/bin/activate
```

```bash
pip install -r requirements.txt
```

## 設定

```bash
cp .env.example .env
```

打開 `.env`：

- `GEMINI_API_KEY`：到 Google AI Studio 申請後貼上。**留空也能開發**，程式會進入示範模式（輸出會標示「示範，非模型輸出」，不能當報告結果）。
- `GEMINI_MODEL`：模型名稱，換模型只需改這裡。

**金鑰只放 `.env`**，不要寫進程式、ipynb 或繳交的 zip（`.env` 已列入 `.gitignore`）。

## 資料夾

| 路徑 | 用途 |
|---|---|
| `data/` | 標註後的 `labeled.csv`、去識別化資料 |
| `tone_translator/` | 核心：設定、策略與提示詞、Gemini 呼叫、流程 |
| `app/` | 後端 API ＋ 單頁網頁 |
| `notebooks/report.ipynb` | 要繳交的報告 |
| `results/` | 評估結果、改寫輸出 |
| `tests/` | 測試 |

## 核心模組（`tone_translator/`）

| 檔案 | 做什麼 |
|---|---|
| `config.py` | 讀 `.env`：金鑰、模型名稱；沒有金鑰 = 示範模式 |
| `strategies.py` | 6 類語氣、每類的改寫策略、提示詞 |
| `llm.py` | 呼叫 Gemini（`client.models.generate_content`，要求輸出 JSON，SDK 逾時 60 秒） |
| `demo.py` | 示範模式的假輸出（關鍵字規則，會標示「示範，非模型輸出」） |
| `pipeline.py` | `translate()`：判斷語氣 → 策略式改寫 → 安全規則；`direct_rewrite()`：直接式對照組 |

流程：只用「句子本身」判斷語氣；對象與情境只在改寫階段才傳給模型。
生氣且對象需要尊敬（敬語模式為開，如老師、主管、教授、客戶、前輩、長輩）時，預設不產生活潑版，使用者按「我知道風險，仍想看活潑版」才會產生（附提醒）；含明確威脅或辱罵時不改寫，只顯示提示。

**敬語模式**：依「對象」欄位由模型判斷是不是需要尊敬的對象（沒填預設關），網頁上可以手動切換，切換後重新改寫。開啟時溫和版有稱呼與致謝、正式版有完整敬語（可用「撥冗、煩請」）、活潑版有稱呼與基本敬語；稱呼與致謝不算新增內容。

試跑（沒有金鑰會是示範模式）：

```bash
python -c "from tone_translator.pipeline import translate; print(translate('你可以快點回我嗎', target='同學'))"
```

跑測試：

```bash
pytest -q
```

## 網頁與 API（`app/`，FastAPI）

啟動（在專案根目錄、已啟動 `.venv`）：

```bash
uvicorn app.main:app --reload
```

- 網頁：<http://127.0.0.1:8000>（暗色系；語氣老虎機、輪播提示語、敬語模式列）。純 HTML／CSS／JS（不用建置工具、不載入外部資源）：六種語氣各有顏色與表情符號、範例按鈕（含反諷、委屈句）、等待時的骨架卡片與真實階段文字、卡片依序滑入、複製鈕（點擊顯示「已複製」）、AI 新增內容標示（黃底，可開關；說明文字「AI 自評的新增內容，僅供參考，可能漏標或誤標」）、尊重 `prefers-reduced-motion`、手機版、429／逾時／網路錯誤的友善提示。不記錄使用者輸入。
- API 文件（可直接試打）：<http://127.0.0.1:8000/docs>
- **編輯與重新生成**：每張結果卡片可「編輯」（純文字，只在瀏覽器、不送後端、不儲存；可「還原」；「複製」複製目前看到的文字）。「不滿意？」可勾理由（太正式、太長、太冷淡、不像我會說的、太浮誇、太生硬）、補一句話（100 字內），或「直接換一個」，只重新生成該卡片，並可用「上一版／下一版」看最近 5 個版本。後端 `POST /api/regenerate`（欄位：`text, tone, version(gentle|formal|lively), current_text, honorific_mode, target/relation/situation/goal, feedback_options, feedback_text, previous_texts`；回傳同 `/api/rewrite`，另有 `ignored_feedback`、`unchanged`、`retried`）。回饋只當風格偏好，不能放寬規則；要求辱罵或新增承諾會被忽略並提示。示範模式回傳固定替代文字（不耗額度）。
- **關係三級**：「關係」是單選（未指定／不熟／普通／很熟，API 欄位 `relationship`: `unspecified|distant|normal|close`）。只有敬語模式開（對象是老師、教授、主管、客戶、前輩等）時才改規則：未指定、不熟＝完整敬語；普通＝保留稱呼與基本禮貌、不堆疊敬語、正式版不用「撥冗」「煩請」；很熟＝不用「您」與書面詞、口吻自然。生氣＋需尊敬對象時，很熟會直接產生活潑版並附提醒，其餘預設隱藏、按按鈕才產生。
- **六大語氣以外的句子**：偵測多四類——正向（例：我好愛你）、閒聊（在幹嘛）、自述低落（我今天好累，沒有對象）、其他（亂打）。這四類不改寫，網頁顯示「這句不需要翻譯」與一兩句回應（`POST /api/reply`；只有正向、閒聊會呼叫 Gemini，提示詞要求「對使用者說明這句話的語氣」、不扮演對話對象、不回答問題、不編造、不給建議；自述低落與其他一律用固定句，不呼叫 Gemini；Gemini 失敗時也用固定句）。針對對象的負面句（你每次都這樣）仍是原本六類。網頁偵測提示詞與 notebook 的 A4 提示詞不同，**A4 的分數不代表網頁表現**。
- **自傷或痛苦訊號（安全規則，最高優先）**：偵測到時不改寫、不回應，只顯示固定訊息與安心專線 1925（衛福部頁面確認：全年無休、24 小時、免付費）。固定訊息還列了生命線 1995、張老師 1980，來源：衛福部 <https://www.mohw.gov.tw/cp-2704-19209-1.html>（原文：「或撥打生命線1995及張老師1980，亦可提供適當的心理支持」；該頁面更新日期為民國 111 年 4 月 21 日，**交件前建議再核對生命線與張老師官方網站**）。**這個偵測沒有評估過準確率，不保證可靠。** Gemini 判斷與本機關鍵字取聯集（示範模式也有）。關鍵字清單（`tone_translator/safety.py` 的 `SELF_HARM_KEYWORDS`，請組員審閱）：`不想活`、`想自殺`、`想結束生命`、`活不下去`、`輕生`、`自殘`、`想死`；慣用語例外：`想死你／妳／他／她／牠／它／大家`、`想死我了`（想念的意思）不觸發；`笑死`、`累死了`、`煩死了` 不在清單內。
- 沒有金鑰時網頁頂端會有黃色橫幅「示範，非模型輸出」。
- 網頁把工作拆成**兩次請求**，讓語氣標籤先出現：`POST /api/detect`（只送句子，回傳語氣與是否含威脅／辱罵）→ `POST /api/rewrite`（句子＋語氣＋選填情境，回傳三個版本與 `added_spans`；伺服器端會再擋一次威脅／辱罵）。`POST /api/translate` 一次做完兩步（API 用）；`GET /api/status`：是否示範模式（不回傳金鑰）；`POST /api/rewrite` 之外另有 `POST /api/lively`（按需活潑版）與 `POST /api/regenerate`（單張卡片重新生成）；`GET /api/fallback`：備案。
- 備案：呼叫失敗（網路、額度）時，網頁會顯示 `app/fallback.json` 並明確說明「不是你輸入的句子」。目前內容是示範假資料，拿到金鑰後要換成真實模型輸出再用於現場展示。

## 資料（`data/labeled.csv`）

表單 195 句（原始 210 句，排除 15 句只描述行為、不是訊息的句子）＋自找 147 句＝342 句。
扣除組員決定移除 2 句（M076、M165）、完全重複 1 句（M081）、近似重複 6 句（兩輪：第一輪 3 句、第二輪 3 句，重新切分後各做一次），
共 **333 句真實句**（表單 186、自找 147）：測試集 84 句、訓練真實句 249 句。另有 60 句合成句（Claude 生成，組員逐句審閱），**只進訓練集**。

## 報告（`notebooks/report.ipynb`）

章節依老師要求：研究動機、痛點、研究目的、研究方法、成果呈現與分析解釋、結論。標【待填】的地方由組員補。
A1（字元 1–3 gram TF-IDF ＋ 邏輯迴歸）的流程已寫好：讀資料 → 去近似重複 → 切分 → 訓練 → 混淆矩陣 → 錯誤分析。

- 讀 `data/labeled.csv`（UTF-8 with BOM，用 `utf-8-sig`）。欄位：`id, text, label, label_name, source, split, label_basis, n_annotators, need_context_votes, note`。
- **切分已經做好**：`split=train` 訓練、`split=test` 評估，notebook 不再自己切分，也不再對測試集去重（只檢查一次 train 與 test 相似度 ≥ 0.75 的配對數）。
- 合成句（`source=synthetic_claude`）只能在訓練集，程式有 `assert` 檢查。
- A1 跑兩個版本：(a) 只用真實句訓練；(b) 真實句＋合成句；兩者用同一份測試集評估。
- 結果存到 `results/`：`a1_overall.csv`、`a1_per_class.csv`、`a1_predictions.csv`、`a1_errors.csv`（`error_type` 欄由組員手填）、`a1_confusion.png`。
- **A4（Gemini 零樣本）**：對測試集 84 句各呼叫一次，輸入只有句子本身，提示詞只有六類定義（沒有範例句），用 JSON schema 限制只回 0–5。模型名稱讀 `.env` 的 `GEMINI_MODEL`（目前是輕量模型 `gemini-3.5-flash-lite`，實際模型與日期記在 `results/a4_meta.json`）。
  - **介面用 `client.models.generate_content`，不用 `interactions`**：實測 `interactions` 對 SDK 的 timeout 沒有反應，額度用完時也不回傳錯誤而是一直沒回應。
  - 速率：兩次呼叫至少間隔 5 秒（每分鐘 ≤ 12 次）；單次呼叫外層強制逾時 60 秒；先用 1 句確認可用再跑全部，每 10 句印一次進度。
  - **429 額度錯誤不重試**，直接中止並說明是哪個額度、已完成幾句；其他暫時性錯誤與解析失敗最多重試 1 次，仍失敗記為失敗（保留原始回覆、計為錯誤、另外列出數量）。
  - 每句完成立刻存到 `results/a4_raw.jsonl`（含模型名稱、日期）；重跑時成功的句子直接讀快取，**沒有金鑰也能用快取重現評估**。換模型或改提示詞，快取自動失效，評估前會檢查 84 句都來自同一個模型。舊的 `gemini-3.6-flash` 部分結果已封存為 `results/a4_raw_gemini-3.6-flash_partial.jsonl`（不使用）。
  - 另存：`a4_meta.json`、`a4_confusion.png`、`compare_*.csv`（A1(a)／A1(b)／A4 並排）、`a4_vs_a1_errors.csv`。
- **Part B（策略式 vs 直接式改寫）**：從測試集用固定種子 42 分層抽 15 句（每類至少 2 句）加 3 句難例，兩種方法用同一模型、同一輸入、只差提示詞，各產生溫和版與正式版；幽默版（Part B 的 v1 實驗提示詞用語）只對 4 句做質性展示。不使用收件人、關係、情境。
  - 每項結果立刻存到 `results/partb_raw.jsonl`（含模型、日期、提示詞雜湊），沒有金鑰也能用快取重現；規則同 A4（間隔 ≥ 5 秒、60 秒強制逾時、429 不重試）。
  - 盲評：`partb_comparison_blind.csv`（X、Y 隨機對應，種子 42）與對照鍵 `partb_key.csv`；組員判讀結果在 `partb_blind_judged.csv`，notebook 讀入後還原 (a)／(b) 並統計，輸出 `partb_judged_summary.csv`、`partb_judged_diff.csv`。每列只有 1 位評分者，無法算一致性。
  - 輸出：`partb_comparison.csv`（並排表，後六欄留給組員手填「是／否」）、`partb_humor.csv`、`partb_meta.json`。不做統計檢定。
- 交付版 ipynb 不留執行結果；要重現就重新執行。
- 啟動：`jupyter notebook notebooks/report.ipynb`

## 提示詞版本（v1／v2）

- **v1**：`tone_translator/strategies.py`，Part B 實驗用，**已凍結，不要改**（`tests/test_frozen_v1.py` 會檢查）。第三個版本叫「幽默版」。
- **v2**：`tone_translator/strategies_v2.py`，網頁產品用（含敬語模式；第二輪調整前的提示詞快照在 `scripts/strategies_v2b_snapshot.py`）。第三個版本叫「活潑版」；規則包含台灣大學生口吻、只做一件事、不自己編理由／時間／替代方案（只能用使用者填的內容）、3 組自編示範；輸出每版附 `added_spans`（**模型自評，沒有驗證**，程式只丟棄不是文字子字串的片段）。
- `added_spans` 是**模型自評加規則過濾**（丟掉原句／欄位內容的子字串與只有客套詞的片段，並記錄數量）；稱呼只在有明確職稱時用「職稱＋好」，泛稱用「您好」或不加。
- v2 只做過目測檢查（需要金鑰；不是正式評估）：`scripts/product_v2_check.py`（初版）、`product_v2b_check.py`（第一輪調整）、`product_v2c_check.py`（敬語模式，新舊提示詞並排）、`product_v2d_check.py`（規則過濾與稱呼）→ `results/product_v2_check.csv`、`product_v2b_check.csv`、`product_v2c_check.csv`、`product_v2d_check.csv`。
- API 錯誤：額度用完回 429（說明是哪個額度）、逾時回 504、其他回 502。呼叫間隔 ≥ 5 秒，所以一次翻譯（兩次呼叫）至少需要約 5 秒以上。

## 怎麼確認安裝正確

```bash
python -c "import google.genai, dotenv, sklearn, pandas; print('ok')"
```

印出 `ok` 即可。
