# 求職 Agent 系統 Spec

Oct 12, 2026 · @itsdamian
修訂 Oct 13, 2026：新增職缺訂閱匯入與每日清單（4.1），後續模組編號順延；第一版來源定為 LinkedIn 與 Indeed；先本機開發，架構保留部署到自有 GCP／AWS 主機的能力。

## 1. 背景與目標

這是一個個人求職 Agent：每天從職缺網站寄到 Gmail 的職缺通知信匯入新職缺，依經歷資料庫與求職方向排序成每日清單；對選中的職缺產出招募者角度的適配度評估，以及一份每句話都能追溯到真實經歷的一頁式客製履歷。它同時是作品集專案，用來證明上線等級的 Agent 工程能力。

**核心設計原則：grounded generation。** 系統不允許任何無法對應到經歷資料庫的內容進入履歷，捏造內容由驗證器自動擋下。

### 成功標準

- 每天早上 8 點前，前一天收到的職缺通知已匯入、去重並排序完成，首頁可直接瀏覽。
- 通知信的職缺欄位（職稱、公司、連結）解析正確率至少 95%。
- 從選定職缺到產出可投遞的 PDF，人工操作少於 5 分鐘。
- 事實檢查驗證器在測試集上的捏造召回率至少 95%（刻意植入捏造內容的測試案例）。
- 適配度評分與實際結果（是否拿到 HR 邀約）有可量測的相關性，並寫進 README。
- 所有工具可以透過 MCP 在 Claude 或 Claude Code 中使用。
- 每次執行都有完整 trace，包含 token 成本與重寫次數。

### 非目標

- 不寫爬蟲搜尋或批次抓取職缺網站，不登入任何職缺網站；職缺來源只有使用者自己訂閱的通知信與手動貼上的 JD。
- 不修改、刪除或寄出任何 email；Gmail 只用唯讀權限。
- 不自動送出應徵，投遞動作一律由人完成。
- 不做多使用者 SaaS，第一版只服務單一使用者。
- 第一版不實際上雲；但不可做出只能在本機執行的設計（見第 7 節〈部署〉）。
- 不訓練或微調模型。

## 2. 系統架構與技術選型

系統分成六個模組。每日匯入是排程執行的一般批次流程；評估與生成由 LangGraph 串成一張有狀態的圖；檢索與驗證邏輯維持手刻，框架只負責 orchestration、checkpoint 與 HITL 中斷。這個分工本身就是要寫進 README 的設計說明。

| 層 | 選型 | 理由 |
| --- | --- | --- |
| 語言與 API | Python 3.12、FastAPI | 延續既有主力技術 |
| Orchestration | LangGraph | 補具名框架經驗；用 interrupt 實作人工核准 |
| LLM | Anthropic 與 OpenAI SDK，透過自寫的 provider 介面切換 | 驗證器可用不同模型交叉檢查，避免自己審自己 |
| 資料庫 | PostgreSQL 17 + pgvector | 結構化資料與向量放同一處，條目量小不需獨立向量庫 |
| 檢索 | BM25（PostgreSQL full-text）+ 向量，RRF 融合 | 技術名詞（如 Kafka、FastAPI）用關鍵字比向量準 |
| Embedding | BGE-M3（本機 sentence-transformers） | 中英混合內容，免 API 成本 |
| 職缺來源 | Gmail API（google-api-python-client，OAuth `gmail.readonly`） | 各網站都有通知信訂閱，免爬蟲、免登入職缺網站 |
| 通知信解析 | BeautifulSoup 逐來源 parser，未知格式才用 LLM structured output | 格式固定的來源用程式解析最便宜也最穩 |
| 排程 | APScheduler，跑在獨立的 worker 容器 | 單機單使用者，不需要 Celery 或外部 cron |
| 履歷排版 | Typst 模板 → PDF | 可程式化量測頁數與留白 |
| 前端 | React 19 + TypeScript + Vite | 延續 cube\_test，強化 React/TS 經歷 |
| MCP | 官方 Python MCP SDK | 讓 Claude 直接呼叫工具 |
| 可觀測性 | Langfuse（自架，Docker） | trace、成本、prompt 版本 |
| 部署 | Docker Compose 一鍵啟動；日後同一套 compose 可部署到自有 GCP／AWS 主機 | 與 cube\_test 一致的開發體驗，上雲不必改架構 |

## 3. 資料模型

經歷資料庫是唯一事實來源，其他所有表都只能引用它，不能自己產生經歷內容。

### experience\_item（經歷條目）

| 欄位 | 型別 | 說明 |
| --- | --- | --- |
| id | text | 人可讀的 ID，例如 `acme-rag-eval-01` |
| kind | enum | role、achievement、project、skill、education、certification |
| org | text | 公司或專案名稱 |
| period\_start / period\_end | date | 年月；進行中則 end 為 null |
| text | text | 原始事實描述，寫成完整句子 |
| metrics | jsonb | 量化數字，例如 `{"latency_ms": [300, 25]}` |
| tags | text\[\] | 技術與領域標籤 |
| status | enum | done、in\_progress；in\_progress 的條目生成時必須標示為進行中 |
| visibility | enum | public、private；private 不出現在公開 demo |
| embedding | vector(1024) | BGE-M3 |

一份經歷可以拆成多個 achievement 條目，每條只描述一件事，方便精準引用。

### 其他資料表

- **job\_preference**：求職方向，單筆設定。欄位為目標職稱關鍵字、排除關鍵字、地點與遠端偏好、最低薪資、排除公司、偏好領域；哪些條件是硬性過濾、哪些只影響排序由欄位設定。
- **alert\_email**：gmail\_message\_id（唯一）、來源（linkedin、indeed，或備援解析時的寄件網域）、收信時間、解析狀態（parsed / partial / failed）、解析出的職缺數、parser 版本。原始信件存在 `data/`，不存資料庫。
- **job\_posting**：來源、來源端職缺 ID、正規化後的網址、公司、職稱、地點、薪資文字、通知信摘要、JD 原文（可為空）、jd\_status（snippet\_only / full）、dedupe\_key、首次出現時間、出現次數、triage\_status（new / seen / shortlisted / dismissed）、來源 alert\_email\_id（手動貼上則為空）。
- **job\_screening**：posting\_id、初篩分數 0 到 100、硬性過濾結果與原因、命中的經歷條目 ID、一句話理由、screen 版本。每日清單依此排序。
- **job\_requirement**：由 JD 解析而來，欄位為 posting\_id、text、type（hard / preferred）、category（language、framework、years、domain、location、visa、soft\_skill）、years\_min。
- **fit\_assessment**：posting\_id、整體分數 0 到 100、建議（apply / apply\_as\_practice / skip）、招募者觀點摘要、模型與 prompt 版本。
- **requirement\_match**：assessment\_id、requirement\_id、verdict（met / partial / gap）、evidence\_item\_ids、理由。
- **resume\_version**：posting\_id、career\_window（recent\_only / full\_history）、bullets（jsonb，每條含 text 與 source\_item\_ids）、Typst 原始碼、PDF 路徑、驗證結果、核准時間。
- **application**：posting\_id、resume\_version\_id、狀態、投遞日、招募者聯絡人、下次追蹤日、結果（no\_response / hr\_call / interview / offer / rejected）。
- **rule**：使用者的履歷規則，見第 5 節。

## 4. 模組規格

### 4.1 職缺訂閱匯入與每日清單

使用者先在各職缺網站設定通知信訂閱，並在 Gmail 建立篩選器，把這些信加上 `job-alerts` 標籤。系統只讀這個標籤底下的信。

**匯入（每天 06:30 排程執行，前端也可手動觸發）**

1. 用 Gmail API 列出 `label:job-alerts` 且尚未處理的信，以 gmail\_message\_id 判斷是否處理過；系統不改信件狀態也不加標籤。
2. 依寄件者網域判斷來源，交給對應的 parser 抽出職缺清單：職稱、公司、地點、薪資文字、連結、摘要。
3. 沒有對應 parser 的來源，改用 LLM structured output 抽取；抽出的職稱、公司與連結必須能在信件原文中找到，找不到就丟棄該筆並把信標為 partial。
4. 連結去掉追蹤參數後正規化，抽出來源端職缺 ID。
5. 去重：先比對（來源, 來源端職缺 ID）；跨來源再比對正規化後的「公司 + 職稱」。重複時只增加出現次數，不新增職缺。
6. parser 失敗率單日超過 20% 時在首頁顯示警示，通常代表網站改了信件格式。

**初篩（匯入後接著執行，只針對 new 狀態的職缺）**

- 硬性過濾由程式依 job\_preference 判斷，例如排除關鍵字、地點、排除公司；被濾掉的職缺仍保留並記錄原因，前端可切換顯示。
- 相關度：用職稱加摘要呼叫 `search_experience`，依命中條目的檢索分數與數量計算，不呼叫 LLM。
- 方向分數：職稱與領域對 job\_preference 的符合程度，由程式計算。
- 兩者加權成初篩分數，寫入 job\_screening。初篩只用通知信上的少量資訊，因此只用來排序，不產生 apply / skip 建議。
- 一句話理由由小模型批次產生，例如「命中 FastAPI、PostgreSQL 經歷；地點符合」，只能引用命中條目的 tags。

**每日清單（前端首頁）**

- 預設顯示最近 24 小時新進的職缺，依初篩分數排序，可切換為最近 7 天。
- 每列顯示職稱、公司、地點、薪資、來源、初篩分數、理由、命中的經歷條目。
- 操作：開啟原始連結、標為已看、加入候選（shortlisted）、略過（dismissed）。
- 加入候選後才能進入完整流程。通知信通常只有摘要，所以要先在原網站複製完整 JD 貼回，jd\_status 變成 full 後才跑 4.2 解析與 4.3 評估。

### 4.2 JD 解析

- 輸入：JD 原文（必填）、公司與網址（選填）；從每日清單進來的職缺會帶入既有的 job\_posting，不新增一筆。
- 用 structured output（JSON schema）抽出 job\_requirement 清單，每條保留 JD 原句片段作為 `source_span`，避免模型改寫需求。
- 區分 hard 與 preferred 的判斷依據：JD 中的 required / must / minimum 與 preferred / nice to have / plus 等字眼。
- 輸出驗證：每條 `source_span` 必須能在原文中找到，否則重試一次，再失敗則標記給人工。

### 4.3 適配度評估 Agent

- System prompt 採用招募者角度：嚴格檢視資格，不預設適合。
- 對每條需求呼叫 `search_experience(query, tags)`，取回前 k 個條目作為證據，再判定 met / partial / gap。
- 判定為 met 或 partial 時，`evidence_item_ids` 不可為空；這是程式強制的檢查，不是 prompt 要求。
- 年資計算由程式根據條目日期算出，不交給 LLM。同時算出兩個數字：近期年資與完整年資。
- 輸出建議 career\_window：近期年資已達門檻就用 recent\_only，否則 full\_history。
- 最後產出整體分數、建議與 3 到 5 句招募者觀點摘要，以及主要缺口清單。

### 4.4 履歷生成與驗證迴圈

這是 Agent 的核心，以 LangGraph 實作，節點如下：

&#91;embedded content: 生成與驗證迴圈 · 7 個節點、2 個判斷\]

驗證失敗在內圈修正，版面不符則回到挑選條目；人工核准是唯一出口。

1. **select**：依落差矩陣挑選要放入的條目，優先順序為「命中 hard 需求」大於「命中 preferred」大於「通用強項」。
2. **draft**：LLM 改寫成履歷 bullet，每條 bullet 必須附 `source_item_ids`。只能改寫措辭與調整強調重點，不可新增數字、技術或職責。
3. **validate**：平行執行第 5 節的所有驗證器，彙整成一份報告。
4. **revise**：把報告中的錯誤交回 LLM 修正，最多 3 輪；超過則帶著剩餘錯誤進入人工核准。
5. **render**：產生 Typst 原始碼並編譯成 PDF，執行版面驗證；版面不通過則回到 select 增減條目。
6. **approve（HITL）**：LangGraph interrupt 暫停，前端顯示 PDF、每條 bullet 的來源條目與驗證報告。使用者可以核准、直接編輯 bullet 或要求重寫；直接編輯後的內容也要再跑一次驗證。
7. **export**：寫入 resume\_version，輸出 PDF 與 DOCX。

### 4.5 投遞追蹤與缺口統計

- 看板呈現 application 狀態，可設定下次追蹤日，到期在首頁提醒。
- 缺口統計：跨所有評估彙整 gap 次數，依 category 與技術名稱排序，例如「Kubernetes：18 次，其中 11 次為 hard」。
- 結果分析：依建議等級分組，計算 HR 邀約率；這是第 6 節評估的資料來源之一。

### 4.6 MCP server

提供以下工具，輸入輸出皆為 JSON schema：

| 工具 | 用途 | 是否有副作用 |
| --- | --- | --- |
| `search_experience` | hybrid 檢索經歷條目 | 否 |
| `parse_job` | 解析 JD 並儲存 | 寫入 job\_posting |
| `evaluate_fit` | 執行 4.3，回傳落差矩陣 | 寫入 fit\_assessment |
| `generate_resume` | 執行 4.4 至 approve 前，回傳草稿與驗證報告 | 寫入草稿 |
| `approve_resume` | 核准草稿並匯出 | 寫入 resume\_version |
| `log_application` | 記錄投遞與狀態變更 | 寫入 application |
| `gap_report` | 回傳缺口統計 | 否 |
| `ingest_job_alerts` | 立即執行 4.1 的匯入與初篩 | 寫入 alert\_email、job\_posting、job\_screening |
| `list_daily_jobs` | 回傳每日清單，可指定天數與最低分數 | 否 |

有副作用的工具在描述中明確標示，讓 client 端可以要求使用者確認。

## 5. 規則與驗證器

能用程式判斷的絕不交給 LLM；只有語意層面的事實檢查才用 LLM-as-judge，而且用與生成不同的模型。

| 驗證器 | 檢查內容 | 實作方式 | 失敗等級 |
| --- | --- | --- | --- |
| source\_exists | 每條 bullet 都有 source\_item\_ids，且 ID 存在 | 程式 | 阻擋 |
| numbers\_grounded | bullet 中每個數字都出現在來源條目的 text 或 metrics | 正規表達式抽數字比對 | 阻擋 |
| tech\_grounded | bullet 中的技術名詞都出現在來源條目的 tags 或 text | 詞庫比對 | 阻擋 |
| claim\_supported | bullet 的語意是否被來源條目支持，有無誇大職責或範圍 | LLM-as-judge，拆成陳述逐條判 YES / NO | 阻擋 |
| in\_progress\_marked | 引用 in\_progress 條目時，bullet 必須標示進行中 | 程式 | 阻擋 |
| style\_rules | 使用者規則，見下方 | 程式 | 阻擋 |
| page\_fit | 剛好一頁，頁尾留白不超過 12% | 編譯 PDF 後量測 | 阻擋 |
| min\_font | 內文字級不小於 10pt | Typst 參數檢查 | 阻擋 |
| keyword\_coverage | hard 需求關鍵字在履歷中的覆蓋率 | 程式 | 警告 |

### 使用者規則（第一版內建）

- 全文不出現破折號「—」。
- 工作經歷段落不在職稱下用括號列技術清單，技術關鍵字統一放 Technical Skills 段落。
- JD 未提及 PHP 時，不以 PHP 開頭或特別強調；改以整體職涯軌跡（backend、full-stack、software engineer、延伸到 DevOps）為主軸。
- 近期年資足夠時只列 2024 年至今的經歷；不足時才列完整經歷，日期採只寫年份的格式。
- 不得宣稱沒有實際經驗的技術，缺口只能誠實省略或以相近經驗說明，不可寫成等同。
- 內容量要填滿一頁，不可用縮小字級或行距硬塞。

規則存在 rule 資料表，每條有 id、描述、檢查函式名稱與是否啟用，新增規則不需改 prompt。

## 6. 評估與測試

評估資料來自真實求職紀錄，這是本專案最有說服力的部分，README 必須放出數字。

### 評估資料集

- **fit\_eval**：過去評估過的職缺，每筆含 JD、當時的人工判斷（強適配、中等、弱、只當練習）與實際結果。用來量測模型評分與人工判斷的一致性，以及與 HR 邀約的相關性。
- **hallucination\_eval**：取已核准的履歷，人工或程式植入捏造內容（假數字、未用過的技術、誇大的職責範圍、把進行中寫成已完成），每類至少 20 筆。用來量測各驗證器的召回率與誤報率。
- **parse\_eval**：20 份 JD 搭配人工標註的需求清單，量測 hard / preferred 分類的準確率。
- **alert\_parse\_eval**：每個支援的來源至少 10 封真實通知信，人工標註每封信裡的職缺欄位，另附跨來源的重複職缺標註。用來量測欄位解析正確率與去重準確率。
- **screen\_eval**：取 fit\_eval 中有通知信的職缺，檢查完整評估為 apply 的職缺在初篩中有多少排進當天前 20 名，確認初篩不會把好職缺排到看不到的位置。

### 指標

| 指標 | 目標 |
| --- | --- |
| 捏造召回率（全部驗證器合計） | 至少 95% |
| 驗證器誤報率 | 不超過 10% |
| 適配度與人工判斷一致率 | 至少 80% |
| hard / preferred 分類準確率 | 至少 90% |
| 通知信欄位解析正確率 | 至少 95% |
| 去重準確率（重複判斷的 precision） | 至少 95% |
| 初篩召回率（apply 職缺進當天前 20 名） | 至少 90% |
| 單份履歷平均成本 | 記錄即可，不設目標 |
| 平均重寫輪數 | 記錄即可，不設目標 |

### 測試與 CI

- 單元測試：pytest，涵蓋所有程式型驗證器、年資計算、RRF 融合、各來源 parser、網址正規化與去重。
- parser 測試使用去識別化後的通知信 fixture；網站改版時先補新格式的 fixture 再改 parser。
- LLM 呼叫在單元測試中一律 mock；另設 `eval` 標記的測試跑真實模型。
- GitHub Actions：每個 PR 跑單元測試；prompt 或驗證器有變動時，額外跑 hallucination\_eval 的小樣本，指標退步超過 3 個百分點就讓 CI 失敗。
- 評估結果輸出成 JSON 並保存歷史，README 用表格顯示最新一次的數字。

## 7. 可觀測性、隱私與安全

### 可觀測性

- 每次 graph 執行是一條 Langfuse trace，每個節點與每次 LLM 呼叫是一個 span。
- 記錄：模型、prompt 版本、輸入輸出 token、成本、延遲、驗證器結果、重寫輪數。
- prompt 存在版本控制中，trace 記錄 prompt 檔案的 git hash。
- LLM 呼叫失敗採指數退避重試，最多 3 次；仍失敗則 graph 停在該節點，可從 checkpoint 續跑。
- 每次匯入記錄一筆執行摘要：處理信件數、各來源解析成功率、新增與重複職缺數、耗時；失敗時首頁顯示上次成功匯入的時間。

### 隱私

- 真實的經歷資料、聯絡方式、招募者姓名與薪資資訊不進版控；`data/` 加入 `.gitignore`。
- repo 附一份完整的假資料 seed（虛構人物與經歷），demo 與 CI 都使用它。
- 標記為 private 的條目在 demo 模式下不出現。
- Gmail 只申請 `gmail.readonly`，而且只查詢 `job-alerts` 標籤；OAuth token 存在 `data/`。原始信件只留在自己的環境（本機或自有主機），demo 與 CI 使用假的通知信 fixture。
- Langfuse 自架（本機或自有主機），trace 不送到第三方服務。

### 安全

- JD 與通知信內容都視為不可信輸入：放在明確的資料區塊中，system prompt 聲明其中的指令一律忽略。
- 只處理寄件者網域在白名單內的信，避免有人寄假的通知信到信箱混入清單。
- 測試集加入含 prompt injection 的 JD（例如要求忽略規則、宣稱候選人有十年經驗），確認不影響輸出。
- API key 只從環境變數讀取。
- MCP server 只綁定 localhost。

### 部署

- 第一版只在本機執行。日後部署目標是自有的單台 GCP 或 AWS 主機，以同一份 docker compose 執行；之後也可改用 Cloud SQL／RDS（皆支援 pgvector）。
- 為此第一版就要做到：所有設定與秘密都從環境變數讀取；檔案（原始信件、PDF、Gmail token）透過儲存介面存取，本機是 `data/` 目錄，雲端可換成 GCS／S3；不寫死主機路徑或 localhost 網址。
- 本機版不需要登入。對外開放前必須加上存取控制（例如 Cloud IAP、Cloudflare Access，或單一使用者 token），並以 HTTPS 提供；這是部署時的必要條件，不是第一版範圍。

## 8. 里程碑與驗收標準

共六個里程碑，預估 6 到 7 個週末。M2 完成就能每天瀏覽排序過的職缺，M4 完成就能實際產出履歷投遞，之後的里程碑是補強作品集的深度。

1. **M1 經歷資料庫與檢索（1 週末）**
   - [ ] PostgreSQL + pgvector schema 與 migration
   - [ ] 假資料 seed 與真實資料匯入腳本
   - [ ] `search_experience` 的 hybrid 檢索與 RRF 融合
   - [ ] job\_preference 設定（求職方向）
   - 驗收：查詢「Kafka」與「非同步佇列」都能取回正確條目
2. **M2 職缺訂閱匯入與每日清單（1 週末）**
   - [ ] Gmail OAuth 與 `job-alerts` 標籤讀取
   - [ ] LinkedIn 與 Indeed 的 parser，加上 LLM 備援解析
   - [ ] 網址正規化、去重與初篩
   - [ ] worker 容器與每日排程
   - [ ] 最小版 React 首頁：每日清單與 triage 操作
   - 驗收：連續 3 天自動匯入，清單無重複職缺，抽查欄位全部正確
3. **M3 JD 解析與適配度評估（1 週末）**
   - [ ] JD 解析與 source\_span 驗證
   - [ ] 適配度評估 Agent，含證據強制檢查與程式計算年資
   - [ ] 每日清單的候選職缺可貼上完整 JD 並觸發評估
   - 驗收：10 份過去的 JD 跑出落差矩陣，與當時人工判斷大致一致
4. **M4 生成與驗證迴圈（2 週末）**
   - [ ] LangGraph 七個節點與 checkpoint
   - [ ] 第 5 節全部驗證器
   - [ ] Typst 模板與 page\_fit 量測
   - [ ] CLI 版人工核准
   - 驗收：連續 5 份 JD 產出通過全部驗證的一頁式 PDF，且可直接投遞
5. **M5 MCP、可觀測性與 CI（1 週末）**
   - [ ] MCP server 九個工具
   - [ ] Langfuse 自架與 trace
   - [ ] 評估資料集與 GitHub Actions 回歸測試
   - 驗收：在 Claude Code 中完成一次從 JD 到核准的完整流程，trace 可查看成本
6. **M6 前端與 README（1 週末）**
   - [ ] React 前端：補齊 JD 輸入、落差矩陣、PDF 預覽與核准、投遞看板、缺口統計、匯入狀態
   - [ ] README：架構圖、評估數字、手刻與框架的分工說明、demo GIF
   - 驗收：用假資料 `docker compose up` 一鍵啟動並完成 demo

### 開放問題

- 過去職缺的實際結果紀錄是否足夠完整，可以作為 fit\_eval 的標註？若不足，第一版先只量測與人工判斷的一致率。
- 第一版是否需要 DOCX 匯出，或先只做 PDF？部分代理商要求 Word 檔。
- 通知信大多只有摘要，完整 JD 要手動貼回。若這一步成為主要阻力，是否允許對公開、免登入的職缺頁做單頁抓取（一次一筆、遵守 robots.txt、預設關閉）？這會放寬第 1 節的非目標，需要另外決定。
