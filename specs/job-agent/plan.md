# Plan：求職 Agent 系統

Status: CONFIRMED（使用者核准，2026-10-13）

> 依據：`specs/job-agent/spec.md`（2026-10-13 修訂版）。使用者回饋（2026-10-13）：模型選擇照 D2；第一版來源只做 LinkedIn 與 Indeed，不做 104；先本機開發，日後要能部署到自有 GCP／AWS 主機（D14）。job-agent 目前沒有程式碼；工程慣例沿用 既有的另一個 Python 專案（uv、src layout、Alembic、Testcontainers、import-linter、ruff）與 另一個前端專案（Vite、React 19、vitest、msw、oxlint、nginx）。

## 開放問題的處理（spec §8）

| 問題 | 本 plan 的預設 | 何時再確認 |
| --- | --- | --- |
| 第一版支援哪些來源 | **已定案**：LinkedIn 與 Indeed 寫專屬 parser；其他寄件網域加入白名單後走 LLM 備援解析 | — |
| DOCX 匯出 | 第一版只輸出 PDF；`export` 節點保留格式參數，之後加 DOCX 不必改圖 | M4 驗收時 |
| fit\_eval 標註是否足夠 | 先只量測與人工判斷的一致率；HR 邀約相關性有資料再加 | M5 |
| 完整 JD 要手動貼回 | 第一版維持手動貼回，不抓取職缺頁 | M3 實際使用兩週後 |

## Approach

一個 Python 套件 `jobagent`，分成三種執行入口，共用同一套核心程式與 PostgreSQL：

1. **api**（FastAPI）：給前端用的 REST API，也負責觸發評估與履歷生成。
2. **worker**（APScheduler）：每天 06:30 跑通知信匯入與初篩。
3. **mcp**（官方 MCP SDK，stdio）：給 Claude Code 呼叫的九個工具。

三者都只是薄薄一層，商業邏輯放在 `services/`。判斷規則（驗證器、年資、去重、初篩分數、RRF）寫成不碰 IO 的純函式，放在 `core/`，單元測試不需要資料庫與網路。

流程分三段：

- **每日匯入**：一般批次程式，不用 LangGraph。Gmail → 依來源的 parser → 正規化與去重 → 初篩 → 寫入資料庫。
- **評估**：JD 解析 → 對每條需求由程式呼叫 `search_experience` 取候選證據 → LLM 只在候選範圍內判定 met / partial / gap → 程式檢查證據並計算年資與 career\_window。用一般函式串起來，不是由 LLM 自己決定要不要查。
- **履歷生成**：LangGraph 的七節點圖（spec 4.4），checkpoint 存在 PostgreSQL，approve 節點用 interrupt 暫停，等前端、CLI 或 MCP 回覆後續跑。

Embedding（BGE-M3）獨立成一個 `embedder` 容器，api、worker、mcp 都透過 HTTP 呼叫它，模型只載入一次。

## Alternatives Considered

1. **Gmail 用 IMAP + 應用程式密碼，而不是 Gmail API。** 設定簡單、token 不會過期，但會取得整個信箱的完整權限，違反 spec「Gmail 只用唯讀」。不採用，但若 OAuth token 過期造成困擾，保留為退路（見風險 R1）。
2. **所有通知信都交給 LLM 解析。** 程式最少，但每天都要花錢、結果不穩定，網站改版也不會被測試抓到。改採「已知來源用程式解析，未知來源才用 LLM，且抽出的欄位必須能在原信找到」。
3. **適配度評估讓 LLM 透過 tool use 自己決定查什麼。** 比較像典型 agent，但呼叫次數不固定、成本不可預測，也很難保證每條需求都查過。改由程式對每條需求固定查詢，LLM 只做判定，證據只能從程式給的候選中選。
4. **每個程序各自載入 BGE-M3。** 不用多一個服務，但 api 與 worker 會各吃約 2–3 GB 記憶體，MCP 在主機端執行時還要再載一次。改成一個共用的 embedder 服務。
5. **改用 embedding API（OpenAI 或 Voyage）。** 省掉本機模型，但 spec 選 BGE-M3 是為了中英混合與免成本。保留 `Embedder` 介面，日後可替換。
6. **排程放在 api 程序內。** 少一個容器，但 api 重啟或多個 worker process 時會重複執行。依 spec 獨立成 worker，並用 PostgreSQL advisory lock 防止手動觸發與排程同時執行。

## Architecture / Design Decisions

**D1 套件分層與 import 規則（import-linter 強制）**

| 層 | 內容 | 可以 import |
| --- | --- | --- |
| `core/` | 資料型別（pydantic）、驗證器、年資計算、RRF、網址正規化與去重鍵、初篩分數、規則 | 只有標準函式庫與 pydantic |
| `llm/` | `LLMProvider` 介面、Anthropic、OpenAI、Fake 實作、重試 | `core` |
| `retrieval/` | hybrid 檢索、`Embedder` 介面（HTTP 與 Fake） | `core`、`storage` |
| `ingest/` | Gmail client、各來源 parser、LLM 備援解析 | `core`、`llm`、`storage` |
| `agents/` | JD 解析、適配度評估、LangGraph 履歷圖 | `core`、`llm`、`retrieval`、`storage`、`render` |
| `render/` | Typst 模板與編譯、版面量測 | `core` |
| `storage/` | SQLAlchemy 模型、Alembic migration、repository | `core` |
| `services/` | 用例協調（匯入、評估、生成、投遞） | 以上全部 |
| `api/`、`worker/`、`mcp/`、`cli/` | 入口 | `services`、`core` |

另外強制：`langgraph` 只能在 `agents/` 內 import；`anthropic` 與 `openai` 只能在 `llm/` 內 import。

**D2 LLM 呼叫**

- `LLMProvider.structured(prompt, schema: type[BaseModel], model, effort) -> BaseModel`。Anthropic 實作用 structured outputs（`output_config.format`）；2026-10-13 修正：`messages.parse()` 會在 SDK 內先以 pydantic 驗證，截斷或 refusal 時直接拋出帶有模型輸出的 ValidationError，來不及檢查 `stop_reason`，所以改用 `client.beta.messages.create` 加 `output_config.format`，先檢查 `stop_reason` 再自行以 pydantic 驗證（fallbacks 也只在 beta 端點），不用 assistant prefill 或強制 `tool_choice`，因為新模型不支援。
- 模型由環境變數設定，預設值：
  - 解析、評估、生成：`claude-opus-5-5`。Opus 5.5 不能關閉 thinking，所以用 `effort` 控制成本：解析用 `low`，評估與生成用 `medium`。
  - 大量的小工作（初篩理由、通知信備援解析）：`claude-haiku-5-5`。
  - `claim_supported` 評審：OpenAI 模型（由 `JOBAGENT_JUDGE_MODEL` 指定）。沒有設定 OpenAI key 時，退回與生成不同的 Anthropic 模型（`claude-sonnet-5-5`），並在驗證報告標示。
- Opus 5.5 與 Sonnet 5.5 的請求預設啟用 server-side refusal fallback（`fallbacks: "default"`）。所有呼叫都先檢查 `stop_reason`（refusal、max\_tokens），再讀取內容。
- prompt 存在 `prompts/*.md`。system prompt 固定不變，放在最前面，以利 prompt caching；JD 與信件內容放在 user 訊息中明確標示的資料區塊，並在 system prompt 聲明其中的指令一律忽略。
- SDK 已內建 429、5xx 與連線錯誤的重試；spec 要求的「指數退避最多 3 次」在 provider 層用 `max_retries=3` 設定。仍失敗時拋出型別化錯誤，由 graph 停在該節點。
- 單元測試一律用 `FakeProvider`（依輸入回傳預先錄好的 pydantic 物件）。

**D3 資料庫與檢索**

- PostgreSQL 17 + pgvector，image 用 `pgvector/pgvector:0.8.x-pg17`，版本釘死；SQLAlchemy 2 + psycopg 3 + Alembic，migration 放在套件內（同 vf）。
- **中文全文檢索**：PostgreSQL 內建的 parser 不會切中文詞。寫入時先在 Python 用 jieba 斷詞（加上自訂技術詞典，確保 FastAPI、pgvector 這類詞不被切開），結果存成 `search_text`，再建立 `to_tsvector('simple', search_text)` 的 GIN 索引；查詢字串用同一套斷詞。
- 詞彙分數用 `ts_rank_cd`，嚴格說不是 BM25。RRF 只用名次，不受分數尺度影響，所以 README 會寫成「PostgreSQL 全文檢索（ts\_rank\_cd）」，不宣稱 BM25。
- 向量用 HNSW 索引（cosine）。RRF：`score = Σ 1 / (60 + rank)`，兩路各取前 30 筆，回傳前 k 筆。
- `search_experience(query, tags, k, include_private)`：demo 模式強制 `include_private=false`。

**D4 經歷資料的來源格式**

- 真實經歷以 YAML 撰寫，放在 `data/experience/*.yaml`（不進 git），一條一個 experience\_item，欄位對應 spec §3。匯入時做 upsert，ID 以 YAML 為準。內容變更時重算 embedding；某個 ID 從 YAML 消失時，若已被履歷引用就只標記停用，不刪除。
- 假資料 seed：`seed/demo/experience.yaml`（虛構人物），與 `seed/demo/preference.yaml`。
- 求職方向寫在 `data/preference.yaml`，啟動時同步到 job\_preference；前端也能編輯，編輯後寫回資料庫。資料庫為準，YAML 只用於初始化。

**D5 通知信匯入（spec 4.1）**

- Gmail API 使用 OAuth「桌面應用程式」類型，scope 只有 `gmail.readonly`。首次授權用 CLI 指令 `jobagent gmail auth` 在主機上完成，token 存到 `data/gmail_token.json`，容器以唯讀方式掛載。
- 查詢條件：`label:job-alerts newer_than:3d`；以 gmail\_message\_id 判斷是否處理過，所以重疊的查詢範圍不會重複處理。這也能補上筆電睡眠時漏掉的那幾天。
- 寄件者網域白名單寫在設定檔，不在白名單的信直接略過並記錄。
- parser 以 `SourceParser` protocol 註冊：`matches(sender) -> bool`、`parse(html, text) -> list[AlertJob]`，都是純函式。原始信件以 `.eml` 存在 `data/alerts/`。
- LLM 備援解析：用 Haiku 抽取；抽出的職稱、公司與連結都必須能在信件文字中找到（正規化空白後比對），否則丟棄該筆。
- 網址正規化：去掉 `utm_*`、`trackingId`、`refId`、`jobsource` 等追蹤參數；LinkedIn 從 `/jobs/view/<id>` 抽出 ID；Indeed 從查詢參數 `jk` 抽出 ID（Indeed 通知信的連結常包在點擊追蹤網址裡，`jk` 可能在外層參數，也可能在 URL 編碼的內層網址中，兩層都解析）。**不跟隨任何轉址**（那等於抓取網站）；抽不到 ID 時改用正規化後的網址當 key，再靠公司加職稱去重。
- 跨來源去重鍵：公司名稱（NFKC、轉小寫、去掉「股份有限公司」「有限公司」「Inc.」「Ltd.」「台灣」等字樣）加上職稱（NFKC、轉小寫、去掉標點）。只有完全相同才視為重複，寧可漏判也不要誤合併（spec 要求 precision 至少 95%）。
- 每次執行寫一筆 `ingest_run`（spec §7 的執行摘要），並用 `pg_try_advisory_lock` 確保同一時間只有一個匯入在跑。

**D6 初篩（spec 4.1）**

- 硬性過濾、相關度、方向分數都是 `core/` 的純函式，權重寫在設定檔，預設：相關度 0.6、方向 0.4。
- 相關度：用職稱加摘要呼叫 `search_experience(k=10)`，取前 5 名的 RRF 分數總和，再以 seed 資料上的經驗上限正規化到 0–100。
- 一句話理由：每個職缺各用一次 Haiku 呼叫，輸入只有職缺摘要與命中條目的 tags；輸出經程式檢查，只能提到這些 tags 裡的詞，不符合就改用程式產生的模板句。
- 初篩沒有 apply / skip 的建議欄位，這點寫進 API 回傳的 schema，前端也不會顯示。

**D7 評估與 LangGraph**

- JD 解析與適配度評估是一般函式（`agents/parse.py`、`agents/fit.py`），由 `services` 呼叫；它們不需要中斷或續跑，用 LangGraph 只會增加複雜度。
- 適配度評估的程式強制檢查：verdict 為 met 或 partial 時，`evidence_item_ids` 不可為空，而且必須是程式給的候選子集；不符合就重試一次，仍不符合就把該條降為 gap，並在理由中註明。
- 履歷圖（`agents/resume_graph.py`）：七個節點，checkpointer 用 `langgraph-checkpoint-postgres`（與應用程式共用資料庫，不同 schema）。approve 節點呼叫 `interrupt()`，回傳 `{action: approve | edit | rewrite, edits}` 後續跑；edit 之後一定再跑一次 validate。
- 迴圈上限：revise 最多 3 輪（spec）；render → select 最多 3 次，超過就帶著版面錯誤進入 approve，避免無限循環。
- 版本固定：langgraph 與 checkpoint 套件的版本寫死在 `uv.lock`，升級要另開 task。

**D8 驗證器（spec §5）**

- 每個驗證器是 `core/validators/` 裡的純函式：`(ResumeDraft, SourceItems, Context) -> list[Finding]`，Finding 包含驗證器名稱、bullet 索引、等級（block / warn）、訊息。
- `rule` 資料表的 `check_fn` 欄位對應 registry 中的名稱；啟動時檢查每個啟用中的規則都有對應的函式，找不到就啟動失敗。
- `numbers_grounded`：抽出阿拉伯數字（含 `1,000`、`30%`、`3x`、`10k`、小數），正規化後與來源條目的 text 及 metrics 的所有數值比對。中文數字（例如「三年」）第一版也轉換後比對。
- `tech_grounded`：技術詞典放在 `src/jobagent/core/lexicon/tech_terms.yaml`（進版控，含別名，例如 k8s 對應 Kubernetes）；bullet 中出現的詞典詞必須出現在來源的 tags 或 text 中。
- `claim_supported`：LLM 評審先把 bullet 拆成陳述，逐條判 YES / NO。評審模型與生成模型不同（D2）。
- 6 個驗證器平行執行（`asyncio.gather`），其中只有 `claim_supported` 會呼叫 LLM。

**D9 Typst 與版面量測**

- 模板放在 `templates/resume.typ`，資料以 JSON 透過 `sys.inputs` 傳入，模板內不寫死任何經歷。
- 頁數與留白：模板在內容結尾放一個 `<resume-end>` 標記，用 `typst query` 取得它的頁碼與 y 座標，算出頁尾留白比例；不必把 PDF 轉成圖片量測。
- `min_font`：字級是模板參數，由程式檢查。版面不符時只能增減條目，不能調整字級或行距（spec 使用者規則）。
- Typst CLI 版本寫死：容器內下載固定版本的執行檔；主機開發需要 `brew install typst`（M4 前請使用者安裝）。

**D10 API 與前端**

- FastAPI 端點（M2 範圍）：`GET /api/jobs`（days、min\_score、include\_filtered）、`PATCH /api/jobs/{id}`（triage）、`PUT /api/jobs/{id}/jd`（貼上完整 JD）、`POST /api/ingest/run`、`GET /api/ingest/status`、`GET/PUT /api/preference`。M3 以後補上 assessments、resumes（含 approve）、applications、gaps。
- 前端放在 `frontend/`，設定與 cube\_test 相同（Vite、React 19、TS、vitest、msw、oxlint），以 nginx 提供靜態檔並把 `/api` 代理到 api。M2 只做每日清單頁；M6 補齊其他頁面。
- 本機單一使用者，不做登入；連接埠預設只綁定 `127.0.0.1`（綁定位址由環境變數設定，見 D14）。
- api 預留一個驗證 middleware，`JOBAGENT_AUTH_MODE=none | token`，本機預設 `none`；上雲時至少改為 `token`，或放在 Cloud IAP／Cloudflare Access 後面。

**D11 MCP**

- 用官方 Python MCP SDK（FastMCP），以 stdio 執行：`uv run jobagent mcp`。由 Claude Code 啟動，天生只在本機，不開任何連接埠（滿足「只綁 localhost」）。上雲後若要遠端使用，再加 streamable HTTP 傳輸並放在同一層存取控制後面，不在第一版範圍。
- 九個工具都呼叫 `services/`；有副作用的工具在描述開頭標示 `[writes]`，並設定 MCP 的 `destructiveHint` / `readOnlyHint` annotation。
- `generate_resume` 執行到 interrupt 就回傳 thread\_id、草稿與驗證報告；`approve_resume` 以 thread\_id 續跑。

**D12 可觀測性**

- Langfuse 自架（2026-10-13 改用 v4：v3 只剩修補版，新專案直接用 v4 免日後大版本升級；版本選發布滿兩週的最新版並釘死）需要 PostgreSQL、ClickHouse、Redis 與 MinIO，比較重。放在 compose 的 `observability` profile，預設不啟動；沒啟動時 tracing 自動變成 no-op。
- LangGraph 用 Langfuse 的 callback handler；圖以外的 LLM 呼叫由 provider 層建立 span。每個 span 記錄模型、prompt 檔名與 git hash、token、成本、延遲。

**D13 評估與 CI**

- `jobagent eval <fit|hallucination|parse|alert_parse|screen>`：結果寫成 JSON 存到 `evals/results/<日期>-<名稱>.json`。只記錄指標，不記錄個資，可以進版控。
- 真實資料的評估集放在 `data/evals/`；CI 使用從假資料產生的小樣本（`seed/evals/`）。
- `hallucination_eval` 的植入器是程式（假數字、未出現的技術、把進行中改成已完成），誇大職責那一類則手寫。
- GitHub Actions：每個 PR 跑 ruff、pytest（含 Testcontainers）、import-linter、前端 build 與 test。`prompts/`、`core/validators/`、`agents/` 有變動時，額外跑 hallucination 小樣本，與 `evals/baseline.json` 比較，退步超過 3 個百分點就失敗。這個步驟需要 API key，因此只在本 repo 的 PR 執行。

**D14 可攜性：先本機，日後部署到自有 GCP／AWS 主機**

- 目標形態：一台 VM（GCE 或 EC2）跑同一份 docker compose，前面加 HTTPS 反向代理（Caddy）與存取控制；資料庫日後可換成 Cloud SQL 或 RDS（兩者都支援 pgvector），只需要改連線字串。
- 第一版就遵守的規則：
  - 所有設定與秘密都從環境變數讀取（pydantic-settings），程式中不出現 `localhost` 或主機路徑；compose 的連接埠綁定位址也用變數。
  - 檔案一律透過 `FileStore` 介面存取（原始信件、PDF、Typst 產物、Gmail token）。第一版只實作本機目錄；GCS／S3 實作留到部署時再加。
  - 容器不依賴主機上的工具：Typst 與 BGE-M3 模型都在容器內或 volume 中。
  - Gmail OAuth 在本機完成授權後，token 以秘密（環境變數或 secret manager）方式交給雲端主機，不需要在伺服器上開瀏覽器。
  - 排程以 worker 容器內的 APScheduler 為準，時區由設定指定（預設 Asia/Taipei），不依賴主機的 cron 或時區。
- 上雲前的檢查清單（實作過程中累積）：`LANGFUSE_NEXTAUTH_URL` 改成實際的對外網址；`JOBAGENT_AUTH_MODE` 至少為 `token`；Langfuse 的 secret key 等同完整權限（Langfuse 只以 secret 驗證），放進 secret manager。
- 不在第一版做：Terraform、雲端帳號設定、GCS／S3 實作、正式的登入系統。

## Affected Files & Modules

全部都是新檔案（repo 目前只有 spec、README、.gitignore、`.claude/`）。

```
job-agent/
├── pyproject.toml, uv.lock, .python-version, .env.example
├── Dockerfile                      # api / worker / mcp 共用 image
├── Dockerfile.embedder             # BGE-M3 服務
├── docker-compose.yml              # postgres, embedder, api, worker, frontend；profile observability: langfuse 全套
├── .github/workflows/ci.yml, eval.yml
├── prompts/                        # parse_jd.md, fit.md, draft.md, revise.md, judge.md, screen_reason.md, alert_fallback.md
├── templates/resume.typ
├── seed/demo/                      # experience.yaml, preference.yaml
├── seed/evals/                     # CI 用小樣本
├── evals/baseline.json, evals/results/
├── src/jobagent/
│   ├── core/          models.py, years.py, rrf.py, urls.py, dedupe.py, screening.py, rules.py,
│   │                  validators/{source_exists,numbers,tech,in_progress,style,layout,keywords}.py,
│   │                  lexicon/tech_terms.yaml
│   ├── llm/           base.py, anthropic_provider.py, openai_provider.py, fake.py
│   ├── retrieval/     embedder.py, search.py, tokenize.py (jieba)
│   ├── ingest/        gmail.py, parsers/{base,linkedin,indeed,fallback}.py
│   ├── agents/        parse.py, fit.py, resume_graph.py, judge.py
│   ├── render/        typst.py
│   ├── storage/       db.py, tables.py, repos/*.py, migrations/, files.py（FileStore：本機目錄，日後 GCS／S3）
│   ├── services/      experience.py, ingest.py, assess.py, resume.py, applications.py, gaps.py
│   ├── api/           app.py, routes/*.py
│   ├── worker/        main.py
│   ├── mcp/           server.py
│   ├── embedder_service/ app.py
│   ├── eval/          runners/*.py
│   └── cli/           main.py  (Typer：db, seed, import-experience, gmail auth, ingest, assess, resume, eval, mcp)
├── tests/
│   ├── unit/, integration/ (Testcontainers), architecture/ (import-linter)
│   └── fixtures/      alerts/{linkedin,indeed,unknown,injection}/*.eml（去識別化）, jds/*.txt
└── frontend/          package.json, vite.config.ts, src/{pages,components,api}/...
```

## Data Model / API Changes

照 spec §3 建表，另外補充以下內容：

- **experience\_item** 加 `search_text`（jieba 斷詞結果）與其 GIN 索引、`embedding` 的 HNSW 索引、`active`（YAML 移除但仍被引用時設為 false）、`content_hash`（判斷是否需要重算 embedding）。
- **job\_posting** 對 `(source, source_job_id)` 建唯一索引，`dedupe_key` 建一般索引；`jd_text` 可為空。
- **新增 `ingest_run`**：id、開始與結束時間、狀態、處理信件數、各來源解析統計（jsonb）、新增與重複職缺數、錯誤訊息。spec §7 要求記錄執行摘要，§3 沒有列出這張表。
- **resume\_version** 加 `graph_thread_id`，對應 LangGraph checkpoint。
- LangGraph checkpoint 的資料表由 `langgraph-checkpoint-postgres` 管理，放在獨立 schema `lg`。
- 所有 enum 用 PostgreSQL 的 CHECK 約束，不用 native enum，方便日後新增值。

API 見 D10，MCP 見 D11。

## Risks & Mitigations

| # | 風險 | 緩解 |
| --- | --- | --- |
| R1 | Google OAuth app 在「測試中」狀態時，refresh token 7 天就會過期；`gmail.readonly` 屬於受限 scope | 個人使用時把 app 發布為「正式版」（未驗證，會跳警告但 token 不會 7 天過期）。偵測到 token 失效時，首頁顯示「需要重新授權」，不默默失敗。IMAP 保留為退路 |
| R2 | 網站改版造成 parser 失效 | 單日失敗率超過 20% 時警示（spec）；備援的 LLM 解析仍有欄位檢查；fixture 測試讓修 parser 有依據 |
| R3 | 筆電在 06:30 睡眠，排程沒跑 | APScheduler 設 `misfire_grace_time` 與 `coalesce`；worker 啟動時若距上次成功超過 20 小時就補跑一次；查詢範圍 3 天 |
| R4 | 中文全文檢索效果差 | jieba 加技術詞典；M1 驗收同時涵蓋中英查詢；即使詞彙檢索失敗，向量那一路仍能補上 |
| R5 | BGE-M3 映像檔大（模型約 2.3 GB）、CPU 推論慢 | 模型放在 volume 不放進 image；只有 embedder 容器載入；每天職缺數十筆，CPU 速度足夠 |
| R6 | 通知信只有摘要，初篩不準 | 初篩只用來排序、不給建議；用 screen\_eval 量測召回率，不達標再調整權重 |
| R7 | 經歷資料庫的品質決定一切，而且要使用者自己整理 | M1 提供 YAML 範本與檢查指令（`jobagent experience lint`：ID 格式、日期、每條只描述一件事的長度上限、數字是否放進 metrics）；team lead 可協助把現有履歷轉成 YAML 草稿，由使用者逐條確認 |
| R8 | 個資外流（trace、git、CI） | `data/` 不進 git；Langfuse 自架；CI 只用假資料；QA 每個 task 都檢查 |
| R9 | prompt injection（JD、通知信） | 資料區塊隔離加 system 聲明；驗證器是程式判斷，不受 prompt 影響；測試集包含 injection 樣本 |
| R10 | Langfuse 太重，拖慢開發 | 放在選用的 profile；沒啟動時 tracing 為 no-op |
| R11 | LangGraph API 變動 | 版本寫死；圖的邏輯集中在 `agents/resume_graph.py`；節點本身是一般函式，可以不靠 LangGraph 單獨測試 |
| R12 | LLM 成本失控（例如迴圈） | revise 與 render 迴圈都有上限；每次執行記錄成本；初篩只用 Haiku |
| R13 | 主機沒有 Typst | M4 前請使用者 `brew install typst`；容器內自帶 |
| R14 | Indeed 通知信的連結經過多層追蹤轉址，抽不到 `jk` | 兩層參數都解析；抽不到時用正規化網址與公司加職稱去重；alert\_parse\_eval 量測 ID 抽取率，太低再處理 |
| R15 | 日後上雲時才發現有寫死本機的地方 | D14 的規則由 QA 每個 task 檢查；M5 加一個 CI 步驟，在乾淨環境只用環境變數啟動整套 compose |
| R16 | 上雲時 BGE-M3 需要較大記憶體的主機 | embedder 是獨立服務且有 `Embedder` 介面；主機太小時可換成 embedding API，或把 embedder 留在另一台機器 |

## Non-Goals Reaffirmed

- 不寫爬蟲搜尋或批次抓取職缺網站，不登入任何職缺網站；職缺來源只有使用者訂閱的通知信與手動貼上的 JD。**解析通知信時也不跟隨轉址連結。**
- 不修改、刪除或寄出任何 email；Gmail 只用唯讀權限。
- 不自動送出應徵，投遞動作一律由人完成。
- 不做多使用者 SaaS；本機版不做登入。
- 第一版不實際部署到雲端，也不寫 Terraform 或雲端專屬程式；只確保 D14 的可攜性。
- 第一版不做 104 等其他來源的專屬 parser。
- 不訓練或微調模型。
- 第一版不做 DOCX 匯出（待確認），也不做 PDF 以外的履歷格式。

## 里程碑對應

| 里程碑 | 主要模組 | 角色分工 |
| --- | --- | --- |
| M1 經歷資料庫與檢索 | storage、retrieval、embedder\_service、core/rrf、cli | DevOps：uv、compose、pgvector、embedder 容器；Developer：schema、匯入、檢索 |
| M2 匯入與每日清單 | ingest、core/urls、dedupe、screening、worker、api、frontend 骨架 | DevOps：worker 容器、前端 nginx；Developer：其餘 |
| M3 解析與評估 | agents/parse、fit、services/assess | Developer |
| M4 生成與驗證 | agents/resume\_graph、core/validators、render | DevOps：Typst；Developer：其餘 |
| M5 MCP、可觀測性、CI | mcp、Langfuse、eval、GitHub Actions | DevOps：Langfuse、CI；Developer：MCP、eval |
| M6 前端與 README | frontend | Developer |

每個 task 交付後都由 QA 驗證，team lead 合併到 main。
