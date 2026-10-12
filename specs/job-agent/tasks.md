# Tasks：求職 Agent 系統

Status: CONFIRMED（使用者核准，2026-10-13）

> 依據：`spec.md`、`plan.md`（CONFIRMED 2026-10-13）。
>
> **團隊**：team lead（主 session）負責派工、審核、merge 到本機 main、維護 `tasks.md`／`progress.md`／`qa-review.md`。〔Dev〕= `job-developer`、〔DevOps〕= `job-devops`，每個 task 都由 `job-qa` 驗證；〔使用者〕是需要你本人操作的步驟。角色定義在 `.claude/agents/`。
> 每個 task 在分支 `task/<NN>-<slug>` 上開發 → commit → QA 在獨立 worktree 驗證（PASS／FAIL／CONCERN）→ lead merge 並更新 `progress.md`。FAIL 必須先修好才能做下一個 task。偏離 spec／plan、安裝主機系統軟體、push 一律回報使用者。括號內是對應的 spec 章節或 plan 決策。
> 所有 task 的共同完成條件：`uv run pytest`、`uv run ruff check .`、`uv run ruff format --check .` 通過（前端 task 另加 build、test、lint）；測試不連網、不呼叫真實 LLM 或 Gmail；不寫死 localhost 或主機路徑（D14）。

## M1 經歷資料庫與檢索

- [x] 1. 〔Lead〕初始化 repo：`git init`、repo-local 身分、`.gitignore`、worker agent 定義與啟動腳本 — done when: 已完成（commit 60317c6）。
- [x] 2. 〔Dev〕Python 專案骨架：uv + Python 3.12、`pyproject.toml`（套件 `jobagent`、ruff、pytest、pytest-randomly）、D1 各層空套件、Typer CLI、pydantic-settings 設定（D14）— done when: `uv run jobagent --help` 可執行；設定只從環境變數讀取，有測試確認缺少必要變數時給出清楚錯誤。
- [x] 3. 〔Dev〕import-linter 規則與 `tests/architecture/`：D1 分層、`langgraph` 只在 `agents/`、`anthropic`／`openai` 只在 `llm/` — done when: 每條規則各故意違反一次都會讓測試失敗，移除後通過。
- [x] 3b. 〔Dev〕（QA 追加）根套件 `jobagent/__init__.py` 納入規則：只能 import 標準庫，不得 import 任何子套件 — done when: 在根 `__init__` 加 `import jobagent.storage` 會讓架構測試失敗。
- [x] 4. 〔DevOps〕docker compose 第一版：`pgvector/pgvector`（pg17，版本釘死）、app image（`python:3.12-slim` + uv）、`.env.example`、healthcheck、連接埠綁定位址用變數 — done when: `docker compose up -d` 後 `docker compose exec app jobagent --help` 成功，資料庫內 `CREATE EXTENSION vector` 成功。
- [x] 5. 〔Dev〕資料庫 schema（Alembic）：spec §3 全部資料表，加上 plan 的補充欄位、`ingest_run`、CHECK 約束；`jobagent db upgrade` — done when: Testcontainers 上 upgrade → downgrade → upgrade 成功；不合法的 enum 值被 CHECK 拒絕（有測試）。
- [x] 5b. 〔Dev〕（QA 追加）`jobagent db` 指令遇到資料庫錯誤（連不到、權限不足、migration 失敗）時印一行錯誤、exit 1，不印 traceback、不含密碼 — done when: 三種錯誤各有測試。
- [x] 5c. 〔Dev〕（GitHub CI 發現）schema 測試寫死 `finished_at` 而 `started_at` 用 `now()`，過了該時間就失敗；測試時間一律明確給定 — done when: 測試不依賴目前時間，pytest ×3 全綠，CI 綠燈。
- [x] 6. 〔Dev〕`FileStore` 介面與本機目錄實作（D14）— done when: 讀寫、列出、刪除有單元測試；`../` 之類的路徑跳脫被拒絕。
- [x] 6b. 〔Dev〕（QA 追加的小修）`FileStore.list` 遇到 symlink 迴圈等錯誤時包成 FileStoreError 或略過該檔，不拋原始例外、不帶主機路徑；`_scrub` 另外遮罩 URL 原文中 `:` 與 `@` 之間的字串（小寫 hex 或部分編碼的密碼）— done when: 兩項各有測試。
- [x] 7. 〔DevOps〕embedder 服務：`Dockerfile.embedder`、`POST /embed`（BGE-M3）、模型放在 volume、healthcheck — done when: compose 啟動後，中文與英文輸入都回傳 1024 維的正規化向量；模型不在 image 內（image 大小記錄在回報中）。
- [x] 7b. 〔DevOps〕（QA 追加）embedder 服務：模型載入失敗後 `/embed` 回 500 並附錯誤（目前回 503 看起來像仍在載入）；自訂 RequestValidationError handler，422 不回傳 `input` — done when: 兩項各有測試。
- [x] 8. 〔Dev〕`Embedder` 介面：HTTP client 與決定性的 `FakeEmbedder` — done when: client 對本機 stub server 的測試通過（含逾時與 5xx 的錯誤訊息）；Fake 對同一輸入永遠回傳同一向量。
- [x] 9. 〔Dev〕經歷 YAML 格式、`jobagent experience lint`、假資料 seed `seed/demo/experience.yaml`（虛構人物，約 40 條，含 Kafka、非同步佇列、進行中的條目、private 條目）（D4、R7）— done when: lint 能抓到 ID 格式、日期、缺欄位、內文長度超過上限、內文有數字但 metrics 沒有，各有測試；demo seed 通過 lint。
- [x] 9b. 〔Dev〕（QA 追加）數字抽取規則收緊（M4 的 `numbers_grounded` 會重用）：四位數只有在前後文像年份時才略過（前面是 in／since／from 等、後面接「年」、或等於該條目 period 的年份），否則要求出現在 metrics；`/` 只排除兩邊都是數字的寫法（24/7、3/4 要檢查）；緊接在條目 tags 中技術名詞後的版本號（如 `Python 3.12`）略過；`.yml` 檔改為 error — done when: `served 2000 requests`、`reduced to 300/s`、`3/4 of services` 在 metrics 為空時都會報錯，`since 2019`、`Python 3.12`（tags 含 python）不會，各有測試。
- [x] 10. 〔Dev〕`jobagent experience import`：經歷 YAML 是使用者手寫的設定檔，直接從設定的目錄讀取（`JOBAGENT_EXPERIENCE_DIR`，預設 `data/experience`），**不經過 FileStore**；upsert、`content_hash` 判斷是否重算 embedding、YAML 移除但被引用的條目設為停用、jieba 斷詞加技術詞典寫入 `search_text`（D3、D4）— done when: Testcontainers 上連續匯入兩次結果相同；只改一條時只重算那一條；`FastAPI`、`pgvector` 不會被斷開（有測試）；目錄中任何無法解析或不合規則的 `.yaml` 檔（含中文、空白、大寫檔名）都會讓 lint 與 import 失敗並列出檔名，不會被靜默略過（有測試）。
- [x] 10b. 〔Dev〕（QA 追加，M1 驗收前必修）繁中斷詞與特殊技術詞：jieba 改用官方繁體大詞典 `dict.txt.big`（放進套件資源並釘 sha256），lexicon 補一份繁中技術詞（排程、後端、前端、微服務等）；`c#`、`c++`、`.NET`、`ASP.NET` 等在存入 search_text 前與查詢時都正規化成 lexicon 別名（csharp、cpp、dotnet…）；embedding 改在資料庫交易外先算好；被 requirement_match 或 job_screening 引用的條目也只停用不刪除 — done when: 12 句繁中技術句、28 個查詢詞的命中率測試 ≥ 26／28（寫進 test_tokenize）；查 C# 不會命中 C++ 或 C 的條目；兩項引用規則各有測試。
- [x] 10c. 〔Dev〕（QA 追加的小修）`tokenize` 與 `index_tokens` 開頭先做 NFKC 正規化（全形「C＃」「c＋＋」「Ｃ#」）；匯入的寫入交易開頭取 advisory lock，消除重新檢查與寫入之間的時間窗 — done when: 全形寫法查 C# 不命中 C++／C；兩個匯入同時執行時第二個被拒絕或排隊，各有測試。
- [x] 10d. 〔Dev〕（QA 追加的小修）`experience lint` 的數字檢查（`numbers_in_text`）先做 NFKC，讓全形數字與全形千分位（「１２，０００」）與 search_text 一致 — done when: 全形「處理１２，０００筆」搭配 metrics 12000 不誤報，全形未登錄數字仍報錯，各有測試。
- [x] 11. 〔Dev〕`search_experience`：全文檢索（`ts_rank_cd`）加 HNSW 向量檢索，RRF 融合，支援 tags 篩選與 `include_private`（D3）— done when: RRF 有單元測試；Testcontainers 搭配 FakeEmbedder 驗證兩路結果都會進入融合、private 條目在 demo 模式不出現；用真實 embedder 對 demo seed 查詢「Kafka」與「非同步佇列」都取回正確條目（M1 驗收，結果記錄在 progress.md）。
- [x] 11b. 〔Dev〕（QA 追加，品質）英文詞形正規化：索引與查詢兩端對英文詞做輕量的複數／詞尾還原（engineers→engineer、queues→queue），lexicon 技術詞與縮寫不受影響；`IT` 在大寫原文時不當停用詞 — done when: 「mentoring junior engineers」能命中含 engineer 的條目、「queues」命中 queue 條目；技術詞（kubernetes、redis、postgres、aws、css）不被改形；「IT support」保留 it；兩端一致有測試。
- [x] 12. 〔Dev〕`job_preference`：YAML 初始化到資料庫、`seed/demo/preference.yaml`（D4）— done when: 資料庫已有資料時不被 YAML 覆蓋；有測試。
- [x] 13. 〔使用者 + Lead〕把你的真實履歷整理成 `data/experience/*.yaml`：lead 先轉成草稿，你逐條確認 — done when: 你確認每一條內容屬實；lint 通過；用真實資料查詢幾個你常用的技術詞都取回正確條目。

## M2 職缺訂閱匯入與每日清單

- [x] 13b. 〔Dev〕（使用者決定）經歷 YAML 的 role 加選填欄位 `counts_toward_tenure`（預設 true）；Task 33 的 periods_from_items 與 Task 34 的年資計算只計 true 的 role；lint 對非 role 條目設定此欄位報錯 — done when: 設為 false 的 role 不計入總年資與近期年資、仍可被檢索當證據；有單元測試與 assess 整合測試；demo seed 加一條 false 的範例。
- [x] 14. 〔使用者〕在 LinkedIn 與 Indeed 設定職缺通知信；在 Gmail 建立篩選器，把這些信加上 `job-alerts` 標籤；轉寄或匯出幾封通知信給 Dev 做 fixture — done when: Gmail 中 `job-alerts` 標籤下兩個來源都有信。
- [x] 15. 〔Dev〕`LLMProvider` 介面、Anthropic 實作（`messages.parse` + pydantic、Opus／Sonnet 啟用 refusal fallback、先檢查 `stop_reason`、`max_retries=3`）、OpenAI 實作、`FakeProvider`；模型由環境變數設定（D2）— done when: 以模擬的 HTTP 回應測試正常回應、refusal、max\_tokens、429 重試；沒有任何程式碼使用 assistant prefill 或強制 `tool_choice`。
- [x] 16. 〔Dev〕`core/urls`：網址正規化，LinkedIn `/jobs/view/<id>` 與 Indeed `jk`（外層參數與 URL 編碼的內層網址都要解析）的 ID 抽取，不跟隨轉址（D5、R14）— done when: 表格驅動測試涵蓋追蹤參數、多層包裝、抽不到 ID 的情況；測試中沒有網路請求。
- [x] 16b. 〔Dev〕（真實信件發現）Indeed 通知信的連結全是 `https://cts.indeed.com/v3/<token>/<sig>`，沒有查詢參數；token 是 base64url 編碼的 gzip（開頭 H4sI），解開後含 `jk=<16 位 hex>`。core/urls 離線解碼這個 token 取出 jk（不跟隨轉址；限制 token 長度與解壓後大小，防 zip bomb；解不開就退回網址 key）— done when: 用去識別化的真實 token 測試能取出 jk；超大、壞掉、非 gzip 的 token 都安全退回；仍不 import 網路模組。
- [x] 17. 〔Dev〕`core/dedupe`：公司與職稱正規化、跨來源去重鍵（D5）— done when: 測試涵蓋「股份有限公司」「Inc.」、全形與半形、大小寫；職稱不同的同公司職缺不會被判為重複。
- [x] 18. 〔Dev〕通知信 fixture：（原始信件放在 `data/alerts_raw/`（gitignored、0600）；fixture 必須去識別化後才能進 repo：收件人姓名與信箱、追蹤 token、unsubscribe 連結都要換掉）把使用者提供的 LinkedIn 與 Indeed 信件去識別化，另加未知來源與含 prompt injection 的假信件（D13）— done when: fixture 已 commit；QA 搜尋使用者姓名、email、電話都找不到。
- [x] 18b. 〔Dev〕補 LinkedIn 真正職缺快訊（寄件者 jobalerts-noreply@linkedin.com）的去識別化 fixture：原信放在 data/alerts_raw/；去識別化規則同 Task 18（姓名、信箱、個人檔案、追蹤值、公司名一致換成虛構、日期平移 −45 天）；listed_as=alert — done when: 至少 3 封快訊 fixture 與 expected.json，Task 18 的隱私比對測試涵蓋新信。
- [x] 19. 〔Dev〕LinkedIn parser — done when: 每封 fixture 抽出的職稱、公司、地點、連結與人工標註完全相同。
- [x] 19b. 〔Dev〕（QA 追加的小修；併入 Task 20 的兩個低嚴重度項目：Indeed 僅 HTML 時找不到卡片要計 dropped=1 而非 0，View job 連結取最靠近卡片的那個或要求 jk 與 cts／text 一致）LinkedIn 只有 text 時的單字徽章行（Viewed、Verified、Saved、Applied、New、Reposted 等）加入 _EXTRA，或要求沒有逗號的地點必須在城市／國家詞表內；expected.json 標註只在 HTML 出現的薪資（salary_source: html），只有 text 的測試據此略過 — done when: QA 的 Viewed／Verified 兩種寫法被丟卡並標 partial，各有測試。
- [x] 20. 〔Dev〕Indeed parser — done when: 同上。
- [x] 21. 〔Dev〕LLM 備援解析：用 Haiku 抽取，抽出的職稱、公司、連結必須出現在信件原文中（D5）— done when: 用 Fake 測試捏造的欄位會被丟棄、信件標為 partial；injection fixture 不會讓輸出多出職缺或改變欄位。
- [ ] 21b. 〔Dev〕（QA 追加；擴充 Gmail 寄件者白名單之前必做）備援解析的連結主機規則：移除「信裡 ≥2 條連結同主機」的規則，只接受與寄件者同一個 registrable domain 的連結（用 public suffix 判斷，不接受 co.uk 這類公開後綴），或依寄件者設定的職缺連結主機白名單；備援匯入的職缺在 UI 標示「由 LLM 備援解析」；「Message to model risk team」不被當成指令行；QA 的外部連結攻擊寫法加入測試與 Task 48 的 eval — done when: evil.example 兩條路徑的攻擊被擋、co.uk 被擋、合法子網域仍可、各有測試。
- [x] 22. 〔Dev〕Gmail client：只用 `gmail.readonly`、`label:job-alerts newer_than:3d`、寄件網域白名單；`jobagent gmail auth` 桌面版 OAuth 流程，token 透過 FileStore 或環境變數讀取（D5、D14）— done when: 以模擬的 Gmail API 測試查詢條件與分頁；有測試斷言申請的 scope 只有 `gmail.readonly`；token 失效時拋出明確的錯誤型別。
- [x] 23. 〔使用者〕在 Google Cloud 建立專案與桌面版 OAuth client，把 app 發布為正式版（R1），執行 `jobagent gmail auth` — done when: token 已存在，`jobagent ingest --dry-run` 能列出 `job-alerts` 的信件數。
- [x] 24. 〔Dev〕匯入服務：（QA 於 Task 22 的低嚴重度項目：token endpoint 回非 JSON 的 5xx 時，google-auth 的 retryable=False，訊息仍叫使用者重新授權；狀態碼 ≥500 的 refresh 失敗一律改為「稍後再試」，有測試）（Task 22 的建議，lead 採納：只靠 From 網域擋不住偽造寄件者；抓 raw 前檢查 Authentication-Results，要求 dkim=pass 且 header.d 等於白名單網域或其子網域，不符就跳過並記錄網域，有測試）以 message id 判斷是否處理過、原始信件存進 FileStore、去重、寫入 `ingest_run`、advisory lock、單日失敗率超過 20% 時設定警示（spec 4.1、D5）— done when: Testcontainers 上同一批信跑兩次不會產生重複職缺；同時啟動第二次匯入會被拒絕；4 封 fixture 中 1 封解析失敗時統計正確。
- [x] 25. 〔Dev〕初篩：（Task 11 的提醒：RRF 一定會補滿 k 筆，第 4 名以後常是只靠向量路命中的弱相關條目；相關度計算要設最低分數或只計兩路都命中的條目）硬性過濾、相關度、方向分數、權重設定；一句話理由用 Haiku 產生，只能提到命中條目的 tags，不符合時改用模板句（D6）— done when: 每個分數元件都有單元測試；被過濾的職缺仍保留並記錄原因；理由中出現 tags 以外的技術詞時會改用模板句。
- [x] 25b. 〔Dev〕（使用者目前沒有 API key）初篩在沒有設定 LLM key（LLMConfigError）時，仍照常計算分數與硬性過濾，理由改用程式模板（reason_source=template），screening_error 不再因缺 key 而產生；worker 啟動 log 提示「未設定 ANTHROPIC_API_KEY，初篩理由使用模板」 — done when: 無 key 時匯入後每筆新職缺都有 job_screening，有測試。
- [x] 25c. 〔Dev〕地點優先順序：job_preference.locations 依列出順序給方向分數（第一順位 100，之後遞減，至少高於不符合），仍保留硬性過濾 — done when: 同條件下列在前面的地點排在後面的之前，有測試；舊設定不受影響。
- [x] 25d. 〔Dev〕初篩品質：①澳洲州名與縮寫（VIC、NSW、QLD、WA、SA、TAS、ACT、NT 與全名）與主要城市郊區要對應到 Australia，郊區加州名縮寫的寫法不能被當成地點不符；新加坡區域（Jurong、Tampines…）對應 Singapore；②相關度飽和：通過硬性過濾的分數幾乎都相同，無法排序，請用實際分佈重新校準 RELEVANCE_CAP 或改用排名正規化，讓前 10 名與其他明顯拉開；③模板理由挑 tags 時排除證照、教育、單一場域設定這類弱條目（例如證照、單一場域設定），優先用與職缺標題和摘要重疊的技術詞 — done when: 用本機匯入的職缺（不進 repo）回報分數分佈改善前後，州名有測試，模板理由選詞有測試。
- [x] 25e. 〔Dev〕（真實資料發現）初篩理由被 thinking token 截斷：effort=low、MAX_TOKENS 800、prompt 字數上限低於檢查上限 — done when: 模型理由通過率明顯提高。
- [x] 25f. 〔Dev〕（Task 25e 的提醒）稽核其他 LLM 呼叫（parse_jd、fit judge、fit_summary、alert_fallback、claim_judge）的 effort 與 max_tokens：thinking token 會算進 max_tokens，截斷會被靜默降級；每個呼叫都要有「真實長度輸入下不會截斷」的測試或量測紀錄 — done when: 每個呼叫點列出 effort／max_tokens 與理由，必要時調整，有測試。
- [x] 26. 〔Dev〕`worker/main.py`：APScheduler 每天 06:30（時區由設定指定，預設 Asia/Taipei）、`misfire_grace_time`、`coalesce`；啟動時若距離上次成功超過 20 小時就補跑（R3）— done when: 以固定時間的測試驗證排程時間、補跑條件、不重複執行。
- [x] 27. 〔Dev〕FastAPI M2 端點（Task 35 的提醒：貼上 JD 的端點呼叫 services/jd.submit_jd；service 不檢查 triage_status，由 API 決定是否限制；needs_review 時要提供「人工接受目前需求後再評估」的端點，service 需補一個函式）（`/api/jobs`、triage、貼上 JD、`/api/ingest/run`、`/api/ingest/status`、`/api/preference`）與驗證 middleware `JOBAGENT_AUTH_MODE=none|token`（D10）— done when: API 測試涵蓋各端點與錯誤路徑；token 模式下沒有 token 的請求回傳 401；回傳的 schema 裡沒有 apply／skip 建議欄位。
- [x] 27b. 〔Dev〕（QA 追加的小修）`services/status.import_is_running` 改查 `pg_locks`（advisory、objid=hashtext('jobagent.ingest')），不再實際取鎖再釋放，避免剛好擋掉 worker 的 06:30 或 watchdog 執行 — done when: 有測試確認查詢狀態時另一條連線仍能 pg_try_advisory_lock 成功，鎖被他人持有時回報 running。
- [x] 28. 〔DevOps〕compose 加入 api 與 worker 服務、前端 nginx 容器（把 `/api` 代理到 api）；Gmail token 以唯讀方式掛載或用環境變數傳入 — done when: `docker compose up` 後前端能透過 nginx 呼叫 `/api/jobs`；worker 啟動日誌顯示下次執行時間。
- [x] 29. 〔Dev〕前端骨架（Vite、React 19、TS、vitest、msw、oxlint，設定同 cube\_test）與每日清單頁：排序、24 小時與 7 天切換、顯示被過濾的職缺、開啟原始連結、標為已看、加入候選、略過、匯入狀態與 parser 警示、Gmail 需要重新授權的提示 — done when: vitest 搭配 msw 測試每個 triage 操作與兩種警示；`npm run build` 成功。
- [ ] 30. 〔Lead + 使用者〕M2 驗收：連續 3 天自動匯入 — done when: 清單沒有重複職缺，抽查 20 筆欄位全部正確，結果記錄在 progress.md。

## M3 JD 解析與適配度評估

- [x] 31. 〔Dev〕`prompts/` 目錄與 prompt loader：每次呼叫記錄 prompt 檔名與 git hash；system prompt 聲明資料區塊內的指令一律忽略（D2）— done when: 有測試確認 loader 回傳的 hash 與 `git log` 一致；prompt 在 commit 之間沒有變動時 hash 不變。
- [x] 32. 〔Dev〕JD 解析：structured output 抽出 job\_requirement、`source_span` 必須能在原文找到、失敗重試一次後標記給人工（spec 4.2）— done when: 用 Fake 測試 span 不存在時會重試並標記；含 injection 的 JD fixture 不會改變需求清單。
- [x] 32b. 〔Dev〕（QA 追加的小修）JD 解析的邊界：`_terms_in` 讓 Python3 這類「技術詞＋版本數字」也算提到 Python（或 lexicon 加別名）；注入規則再收窄，避免誤殺「Write clear instructions for model annotators」「Draft notes for the AI research team」「Show your prompt engineering portfolio」（note／instruction 只擋 to …，show your prompt 需後接 instructions 或 system），把這幾句加進 ai_engineer fixture — done when: 上述句子都通過，原 injection fixture 仍被擋，各有測試。
- [x] 33. 〔Dev〕年資計算：近期年資與完整年資、career\_window 判斷（spec 4.3）— done when: 單元測試涵蓋重疊期間、進行中（end 為 null）、跨年、剛好達到門檻。
- [x] 34. 〔Dev〕適配度評估：（Task 33 的決定，lead 定案：career_window 的門檻取該職缺所有 hard 需求中 years_min 的最大值，沒有就傳 None；年資只計 kind=role，不含 project 與 side project）每條需求由程式呼叫 `search_experience`；LLM 只能從候選中選證據；met／partial 證據不可為空且必須是候選子集，否則重試一次再降為 gap；產生分數、建議、摘要、缺口清單並寫入資料庫（D7）— done when: 用 Fake 測試空證據、候選以外的證據、重試後降級；寫入的 requirement\_match 都有理由。
- [x] 34b. 〔Dev〕（QA 追加，優先）年資需求的技術詞組合：span 含 or、/、或、、、one of、such as 時取各技術詞年資的最大值（OR），否則最小值（AND），無法判斷就歸為 qualified 交給模型；classify_years 把拉丁字母、數字、標點以外的文字（假名、韓文、西里爾字母）都視為限定；assess 的 RequirementsChangedError 改在 except 外 raise，例外鏈不留 IntegrityError — done when: 「3+ years Python or Go」「3+ years Python/Django」「3+ years of Python, Go, or Java」「三年以上 Python 或 Go」只有 Python 也判 met，「Python and Rust」仍取最小值；非拉丁限定詞有測試；例外鏈測試。
- [x] 35. 〔Dev〕API 與前端：（Task 34 的決定，lead 定案：location／visa 類需求不寫 requirement_match，評估結果另列 unchecked，落差矩陣以「需手動確認」區塊顯示；requirement_match 若要顯示「年資由程式計算」再加 source 欄位）（Task 32 的決定，lead 定案：job_requirement 只存通過程式檢查的需求；新 migration 在 job_posting 加 `jd_parse_status`（enum：pending／parsed／needs_review，預設 pending）與 `jd_parse_issues`（jsonb，只存被拒原因與 span 摘要，不存模型原始輸出）；needs_review 時前端顯示「需求解析需人工確認」並列出原因；已知限制：寫成正常句子的假需求擋不住，只會多一條 gap，由 Task 48 的 injection eval 追蹤）候選職缺貼上完整 JD 後觸發評估，顯示簡易落差矩陣 — done when: API 測試與 vitest 通過；jd\_status 從 snippet\_only 變成 full。
- [ ] 36. 〔Lead + 使用者〕M3 驗收：（分數權重與建議門檻是 Task 34 的第一版常數，集中在 core/fit.py，依這 10 份 JD 的結果調整）10 份過去的 JD — done when: 落差矩陣與當時的人工判斷大致一致，逐筆結果記錄在 progress.md。

## M4 履歷生成與驗證迴圈

- [x] 37. 〔Dev〕程式型驗證器：`source_exists`、`numbers_grounded`（含中文數字）、`tech_grounded` 與技術詞典、`in_progress_marked`、`keyword_coverage`（D8）— done when: 每個驗證器都有會通過與不會通過的測試案例；`numbers_grounded` 涵蓋 `1,000`、`30%`、`3x`、`10k`、小數與「三年」，並重用 Task 9b 收緊後的數字抽取（`2000 users` 這類捏造不可被當成年份略過；QA 於 9b 指出年份區間後接名詞仍會略過，如 `handled 2000-2048 requests`、`grew from 2000 to 2048 users`，這裡要收緊：區間只有後接標點／句尾／「年」或前面是年份介系詞時才算年份，並補測試）。
- [x] 37b. 〔Dev〕（QA 追加，高優先）驗證器擋捏造的強度：numbers_grounded 依單位分類（百分比、時間 ms/s、倍數 x/倍、年資 years/年、人數 人/engineers/team of、一般數量），值與單位類別都要相同；讀英文數字詞 one～twenty 與 doubled／tripled／halved、十分之三；tech_grounded 改為開放詞彙：bullet 中像技術名稱的 token（CamelCase、含 . + # 或數字、lexicon 詞、公開技術清單）必須出現在引用條目的 text 或 tags，lexicon 只負責別名；未知的大寫單字先 warn，lexicon 詞與 CamelCase／特殊字元 token 才 block；句首大寫的 Go（Go live、Go-live）不當成語言；in_progress_marked 的「目前」需更精確（目前為止不算） — done when: QA 於 Task 37 列出的捏造案例（team of 3→3 years、30 ms→30%、twelve engineers、tripled、Angular／Spark／Kotlin）都被擋，原本通過的正確 bullet 不變，各有測試。
- [x] 38. 〔Dev〕`style_rules`：spec §5 中可以用程式判斷的使用者規則；`rule` 資料表與 registry、啟動時檢查（D8）— done when: 每條規則都有測試；資料表中啟用的規則找不到對應函式時啟動失敗。
- [x] 39. 〔Dev〕`claim_supported` 評審：拆成陳述逐條判 YES／NO，評審模型必須與生成模型不同（D2、D8）— done when: 用 Fake 測試；設定成相同模型時拒絕執行或在報告中標示。
- [ ] 39b. 〔Dev〕（QA 追加的小修）claim_supported 的範圍／程度詞強制涵蓋：company-wide、org-wide、global、all、every、sole、single-handedly、led、owned、全公司、全球、所有、獨立、主導、負責 等，與數字、技術一樣，評審陳述漏掉任一個就 block — done when: QA 列出的三個 70% 涵蓋率殘餘案例被擋，正常改寫仍通過，有測試。
- [x] 40. 〔DevOps〕Typst：容器內安裝固定版本的執行檔；主機開發說明（需要使用者 `brew install typst`）（D9、R13）— done when: `docker compose exec app typst --version` 輸出固定版本。
- [x] 40b. 〔DevOps〕（履歷以英文為主、少量中文）在 image 內加入繁體中文字型（Noto Sans TC 或 Noto Serif TC，OFL 授權，釘版本與 sha256，只放需要的字重），typst 能找到；字型檔不進 git 或放進 git 由 DevOps 評估大小後提出 — done when: 容器內編譯含中文姓名與一段中文的 .typ，PDF 內嵌該字型且沒有缺字（用 pdffonts 或同等工具驗證）；app image 增加的大小記錄在回報。
- [ ] 41. 〔Dev〕Typst 模板與 render：（QA 於 Task 40b 的提醒：Typst 遇到缺字不會警告也不會失敗，每份輸出都必須跑 `check_pdf_glyphs`，不能只看 exit code；字型不含簡體與擴充 B 以外的罕用字，履歷文字含簡體時檢查會失敗，這是預期行為，應該修改經歷文字，不要自動轉換；升級 Typst 時要重新驗證 checker，因為 font 物件若改放進 object stream，檢查會以失敗收場。）（QA 於 Task 40 的提醒：不在執行時下載 `@preview` 套件，需要的套件 vendored 進 repo；image 只有拉丁字型，若履歷含中文需加入 CJK 字型並在版面測試涵蓋；Dockerfile 中 `typst --version` 的版本檢查是必要保護，不能刪）（DevOps 於 40b 的提醒：Noto Sans TC 缺部分簡體字，例如「测试」，履歷中文必須用繁體；`scripts/check_pdf_glyphs.py` 可當成缺字驗證器，因為 typst 遇到缺字仍然 exit 0）資料以 `sys.inputs` 傳入、`typst query` 取得 `<resume-end>` 位置以計算頁數與頁尾留白、`min_font` 檢查（D9）— done when: 用假資料測試剛好一頁、超過一頁、留白過多三種情況都能正確判斷。
- [ ] 42. 〔Dev〕LangGraph 履歷圖：七個節點、Postgres checkpointer、revise 最多 3 輪、render → select 最多 3 次、approve interrupt（approve／edit／rewrite）、edit 後重新驗證、export 寫入 resume\_version（D7）— done when: 用 Fake 測試一次通過、修正 3 輪後進入核准、版面迴圈達上限、編輯後重新驗證、中途停止後從 checkpoint 續跑等路徑。
- [ ] 43. 〔Dev〕CLI 核准流程：`jobagent resume generate` 與 `jobagent resume approve` — done when: 整合測試跑完從 JD 到匯出 PDF 的流程。
- [ ] 44. 〔Lead + 使用者〕M4 驗收：連續 5 份 JD — done when: 都產出通過全部驗證、可以直接投遞的一頁式 PDF。

## M5 MCP、可觀測性與 CI

- [ ] 45. 〔Dev〕MCP server（stdio）九個工具、有副作用的工具加上標示與 annotation（D11）— done when: 用 MCP client 在測試中呼叫每個工具；README 寫明如何在 Claude Code 註冊。
- [x] 46. 〔DevOps〕Langfuse v4 放在 compose 的 `observability` profile，版本釘死（D12、R10）— done when: `docker compose --profile observability up` 後可以登入 Langfuse；預設 profile 不啟動它。
- [ ] 47. 〔Dev〕tracing：（QA 於 Task 32 的提醒：重試的第 2 次呼叫拋錯時，第 1 次的 usage 會隨例外遺失；trace 要在每次呼叫完成時就記錄成本，不能等整個流程回傳）（DevOps 於 Task 46 的提醒：Langfuse v4 為 events_only 模式，舊的 `/api/public/ingestion` 與 `/api/public/traces` 不能用，SDK 必須是支援 v4 的 OpenTelemetry 版本，送到 `/api/public/otel`，讀取用 v2 Observations API）LangGraph callback、provider 層的 span、成本、prompt git hash；Langfuse 沒啟動時為 no-op（D12）— done when: 測試確認關閉時不會連線也不報錯；開啟時 span 帶有模型、token 與 prompt hash。
- [ ] 48. 〔Dev〕評估：（QA 於 Task 34 的提醒：qualified 年資需求由引用證據所屬 role 的日期限制等級，程式無法判斷引用的 role 是否與領域相關；fit eval 要有「同時引用不相關舊 role 湊滿年資」的案例）五個 eval runner、JSON 結果、`evals/baseline.json`、hallucination 植入器、`seed/evals/` 小樣本（spec §6、D13）— done when: 每種植入器都有測試；`jobagent eval hallucination --sample` 在假資料上產出 JSON。
- [x] 49a. 〔DevOps〕（提前）`ci.yml` 與 `scripts/ci.sh`：ruff、pytest（含 Testcontainers，CI 中 Docker 不可用時失敗而非 skip）、import-linter、只用環境變數在乾淨環境啟動 compose 並跑 config check（R15）；前端部分等 Task 29 再加 — done when: `scripts/ci.sh` 在本機跑過；workflow 語法檢查通過。
- [x] 49b. 〔DevOps〕（QA 追加）`ci.sh compose` 清理時加 `--rmi local` 並刪除 mktemp 資料目錄；compose 階段加跑 `scripts/smoke-typst.sh`；`on: push` 限定 main — done when: 連跑兩次後沒有殘留的 `jobagent-ci-*` image 與暫存目錄；CI 中 typst 有被驗證。
- [ ] 49. 〔DevOps〕GitHub Actions：`ci.yml`（ruff、pytest 含 Testcontainers、import-linter、前端）、`eval.yml`（路徑篩選、退步超過 3 個百分點就失敗）、只用環境變數在乾淨環境啟動整套 compose 的檢查（R15）；CI 中 Docker 不可用時整合測試要失敗而不是 skip（QA 建議）— done when: 同樣的步驟用 `scripts/ci.sh` 在本機跑過；實際在 GitHub 上執行要等你決定 push 之後。
- [ ] 50. 〔Lead + 使用者〕M5 驗收 — done when: 在 Claude Code 中完成一次從 JD 到核准的完整流程，trace 可以看到成本。

## M6 前端與 README

- [ ] 51. 〔Dev〕前端：完整落差矩陣、PDF 預覽與核准（每條 bullet 的來源條目、驗證報告、編輯、要求重寫）— done when: vitest 測試核准、編輯、重寫三條路徑。
- [ ] 52. 〔Dev〕投遞追蹤（spec 4.5）：application API 與看板、下次追蹤日、到期時首頁提醒 — done when: API 測試與 vitest 通過。
- [ ] 53. 〔Dev〕缺口統計與結果分析（spec 4.5）：API 與頁面 — done when: 以假資料測試排序與「其中幾次為 hard」的計算。
- [ ] 54. 〔Dev〕求職方向設定頁 — done when: 編輯後寫回資料庫，下一次初篩使用新設定（有測試）。
- [ ] 55. 〔Dev + DevOps〕README：（Task 29 的決定：上雲前加前端的 token 輸入畫面，token 只存在 sessionStorage，401 時顯示；本機維持 AUTH_MODE=none；屬 plan D14 上雲前檢查清單）架構圖、評估數字、手刻與框架的分工、demo GIF；demo 模式（假資料、隱藏 private 條目）— done when: 在乾淨 clone 上照 README 用假資料 `docker compose up` 完成 demo。
- [ ] 56. 〔Lead + 使用者〕M6 驗收 — done when: 你在前端完成一次完整流程：每日清單 → 候選 → 評估 → 履歷核准 → 記錄投遞。
