# Plan: 公開作品集化：讓他人 fork 後可隨插即用

Status: CONFIRMED

對應規格：[`spec.md`](./spec.md)（R1–R10、驗收 1–35）。原計畫：[`../job-agent/plan.md`](../job-agent/plan.md)（以下簡稱「原 plan」，決策編號 D1–D14 沿用）。

## Approach

**原則：在現有分層上補強，不重寫。** 後端維持 `core → storage/retrieval/llm → agents → services → api/worker/mcp/cli` 的依賴方向（import-linter 16 條 contract 繼續把關）；前端維持 React 19 + Vite，不加 UI 套件。

### 先釐清的現況（影響工作量）

| 發現 | 影響 |
|---|---|
| `resume_version`（含 `typst_source`、`pdf_path`、`validation`、`approved_at`、`graph_thread_id`）與 `application`（`resume_version_id`、`status`、`applied_on`…）**已在 migration 0001 建好**，只是 `storage/tables.py` 沒同步 | 快照與投遞紀錄只需「擴充欄位」，不必新建表；`application.status` 的 `preparing／applied` 直接對應「未投遞／已投遞」 |
| 沒有 LLM 用量的持久化。`LLMUsage` 只隨每次呼叫回傳，Langfuse（Task 47）尚未接 | 成本顯示與每日預算需要**新的 `llm_call` 表**，不能指望「既有呼叫記錄」 |
| `langgraph`、`mcp`、`python-docx` 都不在 `pyproject.toml`；`render/`、`mcp/`、`eval/` 都是空套件 | 履歷圖、MCP、評估、DOCX 都是新增依賴與新模組 |
| embedding 維度寫死在三處：`storage/tables.py`、`retrieval/embedder.py`、`embedder_service/app.py`，且欄位是 `vector(1024)` | R4 要把「維度」改成由設定與資料庫記錄決定 |
| `list_jobs` 已支援 `min_score`，但沒有 `triage` 篩選；沒有 `application`、履歷、快照的 API | 卡片與候選清單需要新增少量 API |
| `claim_supported` 評審的備援是小模型（Haiku），`choose_judge` 已強制評審 ≠ 生成模型 | 改用 Sonnet 生成後不需另外決定評審模型 |
| Gmail 授權用 `run_local_server(port=0)`，必須在有瀏覽器的主機上執行 | 部署腳本要在容器內授權，需新增固定埠與不開瀏覽器的選項 |

### 分階段交付

範圍大，切成可獨立合併、獨立驗收的階段（P0a → P10）。順序依相依性與風險：先做會影響一切的稽核與成本基礎，再做 embedding 與評估，最後做依賴前面成果的介面、MCP、腳本與發佈。**視覺稿（P6）與稽核（P0a）可在最前面並行。**

| 階段 | 內容 | 對應規格 | 依賴 |
|---|---|---|---|
| **P0a 稽核與防線** | git 歷史與文件掃描報告、pre-commit、CI 機密掃描、demo 模式四出口測試 | R8.3、R8.6–R8.8 | — |
| **P1 設定與 LLM 基礎** | 功能可用性矩陣與 `config check`、無 key 提示、`llm_call` 表與成本計算、預算與確認門檻、預設改 Sonnet（數值暫定，全程用假 provider） | R3、R10.10（後端） | — |
| **P2 Embedding 雙模式** | 維度由設定決定、`embedding_meta`、拒絕混用、重算指令、輕量本機模型 | R4 | — |
| **P3 檢索評估** | `core/metrics.py`、評估集、`jobagent eval retrieval`、baseline 與 CI | R5 | P2（兩種模式都要量） |
| **P4 履歷生成與快照** | Typst 模板與 render、LangGraph 履歷圖、DOCX、不可變快照、zip 匯出（原 Task 41–44 加 R10 新增） | R10.4–R10.8、R10.12–R10.13 | P1 |
| **P5 準備投遞流程 API** | 候選清單、準備投遞（非同步、可重試）、預估與實際成本、投遞狀態紀錄 | R10.1–R10.3、R10.9–R10.11 | P1、P4 |
| **P5b 端對端實測** | 流程全部跑通後，才用真實 API 量測 Sonnet 各步驟 token、5 份 JD 端對端、與 Opus 並排、校正預算預設值（需使用者同意並設花費上限） | R3、R10.10、AC32 | P4、P5 |
| **P6 視覺稿** | 卡片、候選清單、履歷預覽與核准的可點擊原型（手機與桌面），等你確認 | R9.14 | — |
| **P7 前端** | 卡片滑動、復原、鍵盤、候選清單、準備投遞與核准畫面、e2e 與無障礙測試 | R9、R10 UI | P5、P6 **（視覺稿未確認不開工）** |
| **P8 MCP** | 九個工具、stdio、副作用標示、設定範例 | R6 | P4、P5 |
| **P9 部署腳本** | 前置檢查、互動與非互動設定、容器內 Gmail 授權、啟動與驗證 | R1 | P1、P2 |
| **P10 文件與發佈** | README 重寫、環境變數表自動比對、LICENSE、第三方授權、SECURITY.md、歷史處理與機密輪替 | R7、R8.1、R8.2、R8.4、R8.5 | 全部 |

### 各領域的做法

**設定與降級（P1）。** 新增 `services/capabilities.py`：由 `LLMSettings`、embedder 連線狀態、Gmail token 狀態算出「每個功能目前能不能用、缺什麼」（初篩理由、JD 解析、評估、履歷、評審、檢索、匯入）。`jobagent config check`、`GET /api/capabilities`（首頁「LLM 功能未啟用」橫幅）、MCP 共用這一份結果，不各寫各的。`config check --online` 以一次廉價的 API 呼叫驗證 key 有效，並把「key 失效」回報給 R2.4 的首頁提示。key 仍只讀環境變數、`SecretStr`、不進 log。

**成本與預算（P1）。**
- 新表 `llm_call`：時間、用途標籤（呼叫點）、模型、input／output tokens、估計費用、狀態（ok／failed）、`posting_id`、prompt 標籤。
- 以 `RecordingProvider` 包住現有 `LLMProvider`，在 `services/runtime.build_runtime` 接上，所有呼叫點自動記錄，呼叫端不必改。
- 失敗的呼叫：有回應但被判失敗（`max_tokens` 截斷、schema 不符）時，讓例外帶上 usage 一併記錄；連線失敗沒有計費，記 0 並標 failed（Task 47 已指出「重試時第 1 次 usage 隨例外遺失」，一併修）。
- 費用由 `core/pricing.py` 的價目表計算；**價目數字在實作時以官方價目確認，不在計畫中寫死**，並可由環境變數覆寫。
- **預算守門**：`準備投遞` 開始前，用「各步驟實測 token × 價目」估算，加上今天已花費，與每日預算比較。檢查與保留額度在同一個交易內以 advisory lock 完成，避免兩個請求同時通過。同日超過 N 筆時回傳「需要確認」，前端帶 `confirm=true` 重送。預設值暫定 N=3、每日 3 美元，**P5b 量完整條流程的實際成本後再調整**。

**改用 Sonnet（P1 換預設值，P5b 才實測）。** 把 `JOBAGENT_MAIN_MODEL` 預設值改為 `claude-sonnet-5-5`（解析、評估、履歷生成都用這個變數，單一開關比新增變數對 fork 的人更簡單）。`test_llm_budgets` 鎖住的 effort 與輸出上限依「模型家族」分開記錄。P1 先沿用現有數值並標記為暫定；**等 P1–P5 的流程全部以假 provider 跑通後，P5b 才用真實 API 量測**（沿用 Task 25f 的做法：實際 token、乘以餘裕），因為只有完整流程的數字才能用來訂預算預設值。評審維持現有 `choose_judge`（≠ 生成模型）。若 Sonnet 在 5 份 demo JD 上的驗證通過率明顯低於 Opus（門檻：通過率差距超過 10 個百分點），README 說明並附換回 Opus 的設定。真實 API 實測會花使用者的額度，開跑前先取得同意並設定花費上限。

**Embedding 雙模式（P2）。**
- `embedder_service` 已可由 `JOBAGENT_EMBEDDER_MODEL` 換模型，改為從實際模型讀出維度，`/healthz` 回報 `model、revision、dim`；查詢與文件的前綴（如 e5 系列的 `query:`／`passage:`）以設定指定。
- 新表 `embedding_meta`（單列）：記錄目前向量所屬的 `model、revision、dim`。`experience_item.embedding` 欄位改為不固定維度的 `vector`；HNSW 索引以重算指令建立在確定維度上。
- **拒絕混用**：api／worker／CLI 啟動與每次檢索前，比對 embedder `/healthz` 與 `embedding_meta`；不符就丟出明確錯誤並指出 `jobagent embeddings rebuild`，**不回傳任何結果**。
- `jobagent embeddings rebuild --confirm`：在一個交易內改欄位型別、重建索引、重新嵌入全部條目、更新 `embedding_meta`；失敗整體回滾。
- 輕量模型候選（**我尚未驗證其規格，實作時確認**）：`intfloat/multilingual-e5-small`（約 384 維、MIT）、`paraphrase-multilingual-MiniLM-L12-v2`。**以 P3 的評估集決定**，不憑印象選。輕量模式與完整模式用同一個 embedder 容器映像，只差環境變數與記憶體上限（完整 4g、輕量以實測值訂定，目標 ≤1.5g），所以預設 compose 不會多出容器。
- 驗收門檻（AC6）：輕量模式容器常駐記憶體低於完整模式的 40%；整體 Recall@10 達完整模式的 90% 以上，否則 README 並列兩者差距並把完整模式列為建議。

**檢索評估（P3）。** 沿用先前的設計：`core/metrics.py`（純函式，手算案例驗證）、`seed/evals/retrieval.yaml`（約 30 題、分級標註、八種題型）、`eval/runners/retrieval.py`、`jobagent eval retrieval`。runner **直接呼叫 `lexical_ids`／`vector_ids` 並用 `core.rrf` 自行融合**，這樣能分別量兩路與掃參數，不必改正式檢索程式。每次評估在同一個 Postgres 伺服器上建立一個拋棄式資料庫、套用 migration、匯入 seed，**不碰使用者的真實資料**。CI 用 FakeEmbedder 只驗證詞彙路徑、管線與篩選洩漏斷言；向量指標與 baseline（`evals/baseline.retrieval.<mode>.json`）只在本機或手動觸發的 workflow（`workflow_dispatch`，快取模型）執行，報告標明 embedder 種類。

**履歷生成與快照（P4）。**
- 沿用原 plan D7–D9：LangGraph 七節點、Postgres checkpointer、revise 最多 3 輪、版面迴圈最多 3 次、approve 以 interrupt 暫停；Typst 模板、`check_pdf_glyphs` 每份輸出必跑。
- **DOCX**：以 `python-docx` 從**同一份已驗證的 `ResumeContent` 型別**產生，Typst 與 DOCX 兩個 renderer 吃同一份資料，內容不會分歧。測試把兩種輸出的 bullet 文字抽出來逐字比對（AC23、30）。DOCX 只指定字型名稱、不嵌字型；「一頁」與缺字檢查以 PDF 為準，畫面與 README 明講。
- **快照**：擴充 `resume_version`（`posting_id`、`pdf_path`、`validation`、`approved_at` 已有；新增 `status`〔draft／approved〕、`source_record`〔使用的條目 id 與內容雜湊、JD 雜湊、模型與 prompt 版本、驗證報告、成本〕、`pdf_key`／`docx_key`／各檔 sha256）。檔案經 `FileStore` 存到 `snapshots/<id>/`。以資料庫 trigger 禁止修改與刪除 `status='approved'` 的列，不可變由資料庫保證，不靠程式自律。重新產生一律新增一列。
- **zip 匯出**：串流壓縮所有 approved 快照的 PDF、DOCX、`source.json`。

**準備投遞流程（P5）。** 沿用 `POST /api/ingest/run` 的模式：`POST /api/jobs/{id}/prepare` 回 202，背景執行，`GET .../prepare` 輪詢；跨行程用 advisory lock。流程狀態存資料庫（步驟、失敗原因、預估與實際成本），失敗時可從失敗的步驟重試，貼上的 JD 一律先落盤（既有 `services/jd.py` 已是此做法）。核准、編輯、要求重寫是獨立的 POST。`application` 表沿用既有欄位，新增 `PUT /api/jobs/{id}/application`（status、applied_on、note、`resume_version_id`）；**看板與缺口統計（原 Task 52、53）不在本規格**，只做 R10.11 要求的紀錄。

**卡片介面（P6、P7）。**
- 手寫 Pointer Events 的 `useSwipe`，加上 reducer 式的 `useDeck`（佇列、復原堆疊、每張卡片的請求依序送出、失敗回滾），不引入手勢或動畫套件。理由：現有前端只依賴 react，且 R9.7、R9.11 的無障礙與一致性要求，需要完整掌握事件與狀態；套件仍要自己補鍵盤與回滾。
- 路由：手寫 hash 路由（`#/deck`、`#/candidates`、`#/job/:id`），不加 router 套件，也不必動 nginx 的 `try_files`。
- 滑動時 `touch-action` 與 iOS Safari 的捲動衝突要在實機驗證。
- 測試：vitest + Testing Library + `vitest-axe`（無障礙）；Playwright（只在 dev 依賴）跑真實瀏覽器的滑動、360／1280 px 截圖與溢出檢查，CI 中獨立 job。
- **視覺稿（P6）**：先做一份可點擊的單檔 HTML 原型（手機與桌面），放在 `docs/design/`，由你確認後在 `docs/design/APPROVAL.md` 記錄日期；P7 的任務以此為驗收依據。

**MCP（P8）。** 用官方 `mcp` Python SDK 的 stdio 傳輸（沿用原 plan D11）。stdio 不開任何網路埠，天然滿足「只綁本機」，AC8「非本機無法連線」改以測試證明「程序沒有監聽任何 socket」。Claude Code／Desktop 以 `docker compose run --rm -T app jobagent mcp` 或 `uv run jobagent mcp` 啟動。九個工具全部呼叫 `services`（import-linter 已限制 `mcp` 只能依賴 services 與 core）；有副作用者在描述與 annotation 標明寫入的表。`gap_report` 需要缺口統計的最小實作（由 `requirement_match` 聚合），完整頁面仍是原 Task 53。

**部署腳本（P9）。** `scripts/setup.sh`：只依賴 Docker 與 POSIX 工具，**相容 macOS 內建的 bash 3.2**（不用關聯陣列）。原因：fork 的人此時還沒有 Python 或 uv，也不該為了回答幾個問題先 build 數 GB 的映像。
- 前置檢查：Docker／Compose v2 版本、Docker 可用記憶體與磁碟、連接埠占用。
- `.env`：只補缺少的鍵、不覆寫既有值、`chmod 600`；秘密以 `/dev/urandom` 產生；API key 用不回顯輸入讀取。非互動模式讀 `JOBAGENT_SETUP_*` 環境變數。
- Gmail：`gmail auth` 新增 `--host 0.0.0.0 --port <固定> --no-browser`，腳本以 `docker compose run --rm -p 127.0.0.1:<port>:<port> app jobagent gmail auth` 啟動；使用者在主機瀏覽器開網址，重新導向的 `localhost` 經連接埠轉發回容器。授權後驗證 token 只有 `gmail.readonly`（沿用既有檢查）。
- 啟動 `docker compose up -d --build`，等待健康檢查，印出網址與管理指令；任何一步失敗都不留下半套 `.env`（寫入先寫暫存檔再改名）。

**稽核與發佈（P0a、P10）。**
- **完整掃描結果（已執行，使用者已確認處理方式）**：自製掃描器涵蓋所有 ref、270 個 commit、841 個不重複檔案內容與全部 commit 訊息，另以本機 `data/` 建立 12 個私有識別字比對（對照表僅存在 repo 外）。結果：高信心機密 0（唯一命中是測試假值 `client-secret`）；`.env`、token、`client_secret*` 檔從未被 commit；電話 0；私有識別字 0 命中；作者與 committer 皆為 `itsdamian`。**歷史中沒有真實機密。** 這是初篩，P0a 仍以 gitleaks 加自訂規則建立正式防線，並補掃二進位檔與一個超過 3 MB 的檔案（尚未確認內容）。
- **唯一需處理的內容（使用者決定：改寫歷史）**：`specs/job-agent/progress.md` 的 Task 13 那一列描述真實職涯內容（使用者整理自己經歷的過程），且只存在於 1 個 commit；`plan.md` 第 5 行另提及個人專案名稱。處理方式：在**新的鏡像 clone** 上以 `git filter-repo` 把這些內容替換成泛化描述，其餘 commit 的內容與作者不變；**絕不改寫本機 `main`**；推送前把改寫後的鏡像與原歷史做差異比對（只應有被替換的那幾處不同），再取得使用者同意才推送。
- **開發紀錄在公開 repo 中的定位**：`progress.md`、`qa-review.md` 是給開發者看的工程過程紀錄（每個 task 的 commit、QA 結果、學到的教訓），保留作為作品集證據，但**不是 README 的內容**。README 放兩樣東西：給使用者看的「目前狀態」與「已知限制」摘要，以及獨立的「開發方式與開發紀錄」一節（說明 spec → plan → tasks → implement 流程、developer／QA／lead 分工、這些紀錄記錄什麼、為什麼重要，並挑一兩個 task 當範例連結過去）；README 不複製紀錄內容。P10 前再審閱這兩份文件是否還有其他個人資訊。
- 只發佈 `main` 與標籤；`task/*` 工作分支不推送。
- 機密輪替：即使掃描乾淨，**公開前仍換一組新的 Anthropic API key**（開發期的 key 曾交給多個 worker session 使用）；OAuth client 若掃描有命中才重建。
- 授權盤點：Python 用 `pip-licenses`、npm 用 `license-checker`、容器映像逐一列出。**需特別核對**：選配 `observability` profile 會拉取的第三方映像（Redis 7.4 的授權、MinIO、ClickHouse）、映像內附的 Noto CJK 字型（OFL，需保留授權文字）、jieba 大詞典。這些映像由 fork 的人自行拉取，不由本 repo 再散佈，但仍要在 `THIRD_PARTY_NOTICES` 說明。

## Alternatives Considered

1. **部署腳本用 Python／容器內精靈（`jobagent setup`）。** 優點是可重用現有 Typer 與設定驗證。拒絕：使用者得先 build 映像（含 torch，數分鐘到數十分鐘）才能開始回答問題，且第一步就可能失敗。改採輕量 bash，只在需要的時候（Gmail 授權、`config check`）呼叫容器。
2. **卡片手勢用現成套件（framer-motion、react-tinder-card、@use-gesture）。** 省時間，但新增依賴，仍須自行處理鍵盤、螢幕閱讀器、復原、請求排序與失敗回滾；現有前端只依賴 react。拒絕，改為手寫並把風險集中在一個 hook，用 Playwright 在真實瀏覽器驗證。
3. **履歷流程不用 LangGraph，改成普通函式加資料表狀態機。** 更簡單、更好測。拒絕的原因：原 plan D7 已決定履歷圖（revise／版面兩個迴圈加 interrupt 核准）是 LangGraph 的合理用途，也是作品集要展示的設計，`resume_version.graph_thread_id` 與 import-linter 規則都已預留。若 P4 初期證明整合成本過高，再退回此方案並回報你。
4. **DOCX 由 PDF 轉換，或在映像內裝 LibreOffice／pandoc。** 轉換出的版面與文字順序不可靠；LibreOffice 使映像增加數百 MB。拒絕，改用 `python-docx` 從同一份驗證過的內容直接產生。
5. **歷史一律以全新單一 commit 發佈。** 最簡單、最安全，但丟掉 270 個 commit 的設計與修正過程。保留為「掃描命中範圍廣時」的備案，不作為預設。
6. **embedding 維度維持 1024，輕量模型用補零或投影對齊。** 避免欄位改動，但補零會扭曲相似度、投影需要訓練。拒絕，改為維度由設定決定並以 `embedding_meta` 守門。
7. **MCP 同時提供 HTTP 傳輸。** 方便遠端使用，但需處理認證與綁定，與「只綁本機」衝突。拒絕，stdio 已涵蓋 Claude Code 與 Claude Desktop。

## Architecture / Design Decisions

| # | 決策 | 理由 |
|---|---|---|
| F1 | 一個階段一個可合併單位（P0a–P10），每階段有獨立驗收 | 範圍大；沿用既有「每個 task 在獨立 worktree、QA 驗證、lead 審後合併」的流程 |
| F2 | 成本資料來源是新表 `llm_call`，由 `RecordingProvider` 統一寫入；Langfuse 維持選配 | 預算與畫面顯示不能依賴選配元件；也讓 fork 的人不必啟動 Langfuse 就看得到成本 |
| F3 | 預算檢查與保留額度在同一交易、以 advisory lock 完成 | 避免兩個「準備投遞」同時通過上限 |
| F4 | `JOBAGENT_MAIN_MODEL` 預設改為 Sonnet；效能數字以家族為單位重新量測並由測試鎖住 | 單一變數最簡單；沿用 Task 25f 的量測方法 |
| F5 | 維度由設定決定，`embedding_meta` 記錄向量所屬模型，不符即拒絕服務 | 符合 R4.3「不得靜默回傳錯誤結果」 |
| F6 | 輕量模型以 P3 評估結果選定，不預先指定 | 避免憑印象選；評估本來就是這個專案要展示的能力 |
| F7 | 評估 runner 直接呼叫兩路檢索並自行融合，且在拋棄式資料庫上跑 | 能分路量測與掃參數；不影響使用者資料與正式程式碼 |
| F8 | 兩個 renderer（Typst、python-docx）共用同一份 `ResumeContent` | 單一內容來源，才能保證 PDF 與 DOCX 逐字一致 |
| F9 | 快照不可變由資料庫 trigger 保證；重新產生新增一列 | 規格 AC25 的核心；程式碼 bug 也不會破壞它 |
| F10 | 準備投遞沿用「202 + 輪詢 + advisory lock」，狀態存資料庫、可從失敗步驟重試 | 與現有匯入一致，行為與測試方式已知 |
| F11 | 前端不引入手勢／路由套件；`useSwipe`＋`useDeck`＋hash 路由 | 依賴最小，行為完全可控 |
| F12 | 視覺稿先行，未確認不開始 P7 | 規格 R9.14 |
| F13 | MCP 只用 stdio | 不開網路埠，滿足「只綁本機」 |
| F14 | 部署腳本為 bash 3.2 相容的輕量腳本，Gmail 授權在容器內以固定埠轉發 | fork 的人尚未有 Python 環境 |
| F15 | 掃描已完成，決定以 `git filter-repo` 在新鏡像上只替換 Task 13 那一列等少數內容；本機 `main` 不動，推送前先比對差異並取得同意 | 歷史無機密、只有 1 個 commit 含職涯資訊，改寫成本低；保留 270 個 commit 的工程過程 |
| F16 | 下載連結在 token 模式下以 fetch 加 `Authorization` 取得 blob，不使用裸連結 | 沿用現有 API 的認證方式，避免把 token 放進網址 |
| F17 | 不新增原規格以外的對外送出路徑；以測試掃描網路呼叫目標 | 規格 AC26 |

## Affected Files & Modules

> 路徑為 `src/jobagent/` 底下，除非另有標示。

**P0a 稽核與防線**
- 新增 `.pre-commit-config.yaml`、`scripts/check_staged.sh`（擋 `.env`、`data/`、`*token*.json`、`client_secret*`）、`.gitleaks.toml`
- 修改 `.github/workflows/ci.yml`（gitleaks 全歷史、PR 掃描）
- 新增 `docs/audit/history-scan.md`（報告，只記類型、位置、處置）
- 新增 `tests/integration/test_demo_mode_exits.py`（檢索、API、MCP、每日報表四出口）；檢視 `services/screening.py` 與 `api` 的 `matched_items` 在讀取時是否依可見性過濾

**P1 設定與 LLM**
- 新增 `services/capabilities.py`、`services/budget.py`、`core/pricing.py`、`llm/recording.py`
- 修改 `llm/base.py`、`llm/anthropic_provider.py`、`llm/openai_provider.py`（例外帶 usage）、`services/runtime.py`、`settings.py`（模型預設、預算與門檻變數）、`cli/main.py`（`config check --online`）、`api/app.py`（`GET /api/capabilities`、`GET /api/llm/usage`）
- 修改 `tests/unit/test_llm_budgets.py`、`prompts/*`（Sonnet 量測後調整）
- 新增 migration `0007_llm_call.py`

**P2 Embedding**
- 修改 `storage/tables.py`、`retrieval/embedder.py`、`embedder_service/app.py`、`services/experience.py`、`cli/main.py`（`embeddings rebuild`、`embeddings status`）、`Dockerfile.embedder`、`docker-compose.yml`、`.env.example`
- 新增 migration `0009_embedding_meta.py`（欄位改不固定維度、索引改為重算時建立）、`services/embeddings.py`

**P3 檢索評估**
- 新增 `core/metrics.py`、`eval/runners/retrieval.py`、`seed/evals/retrieval.yaml`、`evals/baseline.retrieval.*.json`、`docs/retrieval-eval.md`（產生）
- 修改 `cli/main.py`（`eval retrieval`）、`.github/workflows/`（`eval.yml`）、`pyproject.toml`（import-linter 加 eval 的邊界）
- 新增 `tests/unit/test_metrics.py`、`tests/integration/test_eval_retrieval.py`

**P4 履歷生成與快照**
- 新增 `agents/resume.py`（LangGraph 圖）、`render/typst.py`、`render/docx.py`、`render/templates/resume.typ`、`core/resume.py`（`ResumeContent`）、`services/resume.py`、`services/snapshots.py`
- 修改 `pyproject.toml`（`langgraph`、`langgraph-checkpoint-postgres`、`python-docx`）、`Dockerfile`、`cli/main.py`（`resume generate`、`resume approve`）
- 新增 migration `0010_resume_snapshot.py`（擴充 `resume_version`、不可變 trigger）；同步 `storage/tables.py` 的 `resume_version`、`application`
- 新增 `tests/`：圖的各路徑、版面迴圈、DOCX 與 PDF 文字比對、不可變 trigger、`check_pdf_glyphs`

**P5 準備投遞流程**
- 新增 `services/prepare.py`、`services/applications.py`
- 修改 `api/app.py`、`api/schemas.py`（prepare、resume、snapshots、application 端點）、`services/jobs.py`（`triage` 篩選）、`worker/main.py`（若需背景執行）

**P6／P7 視覺稿與前端**
- 新增 `docs/design/`（原型與 `APPROVAL.md`）
- 新增 `frontend/src/hooks/useSwipe.ts`、`useDeck.ts`、`useHashRoute.ts`
- 新增 `frontend/src/components/SwipeCard.tsx`、`Highlights.tsx`、`CandidateList.tsx`、`PrepareDrawer.tsx`、`ResumeReview.tsx`、`CostBanner.tsx`、`CapabilityBanner.tsx`
- 新增 `frontend/src/pages/DeckPage.tsx`、`CandidatesPage.tsx`；修改 `DailyListPage.tsx`、`App.tsx`、`api/client.ts`、`api/types.ts`、`index.css`
- 新增 `frontend/e2e/*.spec.ts`、`playwright.config.ts`；修改 `frontend/package.json`（`vitest-axe`、`@playwright/test`）、`scripts/ci.sh`、`ci.yml`

**P8 MCP**
- 新增 `mcp/server.py`、`mcp/tools.py`、`services/gaps.py`
- 修改 `pyproject.toml`（`mcp`）、`cli/main.py`（`mcp` 指令）
- 新增 `docs/mcp.md`（Claude Code 與 Desktop 設定範例）、`tests/integration/test_mcp.py`

**P9 部署腳本**
- 新增 `scripts/setup.sh`、`scripts/lib/*.sh`、`tests/scripts/`（以 shell 測試框架在乾淨容器驗證冪等與錯誤路徑）
- 修改 `ingest/gmail.py`（`run_auth_flow` 加 host／port／no-browser）、`cli/main.py`（`gmail auth` 選項）、`docker-compose.yml`、`.env.example`

**P10 文件與發佈**
- 重寫 `README.md`；新增 `docs/architecture.md`、`docs/gmail-oauth.md`、`docs/cost.md`、`LICENSE`、`THIRD_PARTY_NOTICES`、`SECURITY.md`
- 新增 `scripts/check_env_table.py`（比對 README 環境變數表與 `settings.py`）
- 編修或排除 `specs/job-agent/progress.md`、`qa-review.md` 中的個人資訊

## Data Model / API Changes

**資料表**

| Migration | 變更 |
|---|---|
| `0006_assessment_used_private`（P0a 驗證後新增，已實作） | `fit_assessment.used_private`（既有列預設 true）；demo 模式隱藏 `used_private` 的評估，回應帶 `assessment_withheld` |
| `0007_llm_call` | 新表 `llm_call(id, at, purpose, model, input_tokens, output_tokens, cost_usd, status, posting_id NULL, prompt_label)`；索引 `(at)` |
| `0008_budget_reservation`（P1-8 新增） | 新表 `budget_reservation(id, at, posting_id NULL, amount_usd, confirmed, released_at NULL)`：準備投遞時保留的額度，檢查與保留在同一交易以 advisory lock 完成 |
| `0009_embedding_meta` | 新表 `embedding_meta(model, revision, dim, updated_at)`（單列）；`experience_item.embedding` 改為不固定維度；既有資料以目前的 BGE-M3 設定初始化 `embedding_meta` |
| `0010_resume_snapshot` | `resume_version` 新增 `status`（draft／approved）、`source_record JSONB`、`docx_key`、`pdf_sha256`、`docx_sha256`、`cost_usd`；trigger 禁止修改或刪除 approved 列；`application` 新增 `note` |
| （`prepare_run` 狀態） | 新表 `prepare_run(id, posting_id, step, status, error, estimate_usd, started_at, finished_at)`，記錄準備投遞各步驟，支援從失敗步驟重試 |

`storage/tables.py` 需補上 `resume_version` 與 `application` 的完整欄位（目前只有部分），並加入測試確認與 migration 一致。

**API（皆走既有的 token 認證）**

| 方法與路徑 | 用途 |
|---|---|
| `GET /api/capabilities` | 各功能可用性與缺少的變數 |
| `GET /api/llm/usage` | 今日用量、預算、確認門檻 |
| `GET /api/jobs?triage=…` | 新增 `triage` 篩選（`min_score` 已存在） |
| `POST /api/jobs/{id}/prepare`（202）、`GET …/prepare` | 準備投遞（含預估成本、`confirm`）與進度 |
| `POST /api/jobs/{id}/resume/{rid}/approve`、`…/edit`、`…/rewrite` | 核准、編輯（重新驗證）、要求重寫 |
| `GET /api/jobs/{id}/snapshots`、`GET /api/snapshots/{sid}/{pdf｜docx｜source}` | 版本列表與下載 |
| `GET /api/snapshots.zip` | 匯出全部 |
| `PUT /api/jobs/{id}/application` | 手動標記已投遞／未投遞、日期、備註、所用快照 |

既有端點的行為與 triage 狀態語意不變。

**新增的環境變數**（皆需出現在 README 環境變數表）：`JOBAGENT_DAILY_LLM_BUDGET_USD`、`JOBAGENT_PREPARE_CONFIRM_AFTER`、`JOBAGENT_EMBEDDER_MODE`（或直接 `JOBAGENT_EMBEDDER_MODEL`／`…_QUERY_PREFIX`／`…_PASSAGE_PREFIX`，P2 定案）、`JOBAGENT_MCP_ENABLED`（選配）、價目覆寫變數。

## Risks & Mitigations

| # | 風險 | 影響 | 緩解 |
|---|---|---|---|
| K1 | **範圍過大**：履歷生成整條線（原 Task 41–44、51）尚未完成，R10 全部依賴它 | 排程失控 | 嚴格分階段；P4 完成前不啟動 P5／P7／P8 的實作（P6 視覺稿可先行）；每階段獨立驗收 |
| K2 | Sonnet 的輸出品質或 token 行為與 Opus 不同 | 驗證通過率下降、輸出被截斷 | P1–P5 先以假 provider 跑通，P5b 才以真實 API 量測並以測試鎖住；AC32 並排比較；可換回 Opus |
| K3 | 價目與預估不準 | 預算形同虛設 | 價目以官方資料實作時確認並可覆寫；預估用實測 token；畫面同時顯示預估與實際，差距大時調整 |
| K4 | 輕量模型的中英跨語言品質不足 | 檢索變差 | 以 P3 評估決定模型；達不到門檻時 README 並列差距並建議完整模式 |
| K5 | 改欄位維度與重建索引在資料多時耗時，失敗會留下半套向量 | 資料不一致 | 重算在單一交易內；失敗整體回滾；先備份提示；每次檢索前有 `embedding_meta` 守門 |
| K6 | 容器內 Gmail 授權的連接埠轉發在某些環境失敗（防火牆、Docker Desktop 差異） | fork 的人卡在授權 | 提供手動備援：在主機授權後把 token 放進 `data/`；腳本偵測失敗時印出該步驟；文件寫明 |
| K7 | Gmail「測試中」模式 refresh token 約 7 天失效 | 每週需重新授權 | 已接受為已知限制（規格）；首頁提示加一鍵指引；文件說明改為正式發佈的取捨 |
| K8 | LangGraph 與 Postgres checkpointer 的版本與整合成本 | 延誤 P4 | 以小型 spike 先驗證 interrupt／resume；若不可行，退回資料表狀態機並回報（替代方案 3） |
| K9 | python-docx 的排版與 Word／Pages／Google Docs 的呈現不一致 | DOCX 看起來與 PDF 不同 | 只承諾內容一致；畫面與文件說明；測試比對文字而非版面 |
| K10 | iOS Safari 的捲動與滑動手勢衝突、輸入法與焦點問題 | 手機上卡片不好用 | `touch-action` 設計、在真機驗證；按鈕與鍵盤是等價的備援操作 |
| K11 | 快速連續滑動造成請求亂序或重複 | 畫面與後端不一致 | `useDeck` 對每張卡片的請求依序送出、冪等；AC18 以 20 次連滑測試 |
| K12 | 公開 repo 的開發紀錄含真實個資 | 隱私外洩 | P0a 掃描加人工審閱；P10 編修或排除；歷史改寫需你同意；公開前換新 API key |
| K13 | 掃描漏掉用「改寫過」形式出現的個資（例如拆開的信箱） | 漏網 | 自訂規則加人工抽查；私有清單放 repo 外；發佈前由你最後確認 |
| K14 | 第三方映像授權（Redis、MinIO 等）與 MIT 發佈的關係 | 授權疑慮 | 這些映像為選配、由使用者自行拉取，不再散佈；仍在 `THIRD_PARTY_NOTICES` 列明，並在 P10 逐一核對 |
| K15 | 映像因 LangGraph、python-docx、mcp 變大，build 變慢 | fork 體驗變差 | 量測映像大小與 build 時間，納入驗收；使用 BuildKit 快取 |
| K16 | 預算檢查有競態或被繞過 | 超支 | F3 的 advisory lock；失敗與重試也計入；測試把預算設得很低驗證 |
| K17 | demo 模式下，已存的 `matched_items` 可能指向 private 條目（若先前非 demo 模式時計算過） | 洩漏 | 讀取時依可見性過濾；P0a 的四出口測試涵蓋此情境 |
| K18 | 規格 R10.11 寫「既有的看板」，但看板與 API 不存在（只有表） | 預期落差 | 只做紀錄端點與列表；看板留給原 Task 52；已在此明列 |

## Non-Goals Reaffirmed

延續規格，計畫期間若出現下列想法，一律視為範圍蔓延，需另立規格：

- 多使用者、註冊登入、託管的線上 demo。
- IMAP 或其他信箱來源；Ollama 等任意 LLM provider；雲端 embedding API。
- 爬蟲、登入職缺網站、**自動送出應徵**（日後的「按鈕自動投遞」另立規格）。
- 改變適配度評估、履歷生成、驗證器的規則與行為（本計畫只換模型、加記錄與包裝）。
- 卡片介面新增資料來源、評分邏輯或額外 LLM 呼叫（亮點只用現有欄位；小模型抽亮點標籤是後續工作）。
- 改變 triage 狀態語意與既有 API 行為。
- 原生手機 App；Windows 驗收。
- 投遞看板與缺口統計頁（原 Task 52、53），除 MCP `gap_report` 所需的最小聚合與 R10.11 的紀錄端點。
