# Tasks: 公開作品集化：讓他人 fork 後可隨插即用

對應：[`spec.md`](./spec.md)、[`plan.md`](./plan.md)（皆 CONFIRMED）。原任務編號（Task 41–45、48 等）指 [`../job-agent/tasks.md`](../job-agent/tasks.md)，該檔不修改。

規則：
- 一個階段（P*）一個可合併單位；階段內依序做，階段間依「依賴」欄。
- 每個任務在獨立 worktree 實作 → QA 獨立驗證 → lead 審查後合併；每任務完成後更新 `progress.md`。
- **P7 不得開工，直到 `docs/design/APPROVAL.md` 記錄使用者核准視覺稿（任務 P6-3）。**
- 公開推送（P10）前一律先取得使用者同意；不推送 `task/*` 分支。

階段依賴：P0a／P1／P2／P6 可並行 → P3（依 P2）→ P4（依 P1）→ P5（依 P1、P4）→ **P5b 真實 API 實測（依 P4、P5）** → P7（依 P5、P6）→ P8（依 P4、P5）→ P9（依 P1、P2）→ P10（依全部）。

---

## P0a 稽核與防線（R8.3、R8.6–R8.8）

- [x] P0a-1. 新增 `.gitleaks.toml`（含自訂規則：Anthropic／OpenAI key 形式、`client_secret*`、token JSON）並以 gitleaks 掃全歷史 — done when: 掃描對全部 ref 跑完，輸出與先前自製掃描一致（只命中測試假值，且已在 allowlist 註明理由）
- [x] P0a-2. 補掃二進位檔與那個 >3 MB 的檔案內容 — done when: 該檔案身分與內容類型已確認並記錄於報告；若含個資則列入 P10 歷史處理清單
- [x] P0a-3. 新增 `docs/audit/history-scan.md`（只記類型、位置、處置，不含任何私有值）— done when: 報告涵蓋 commit 數、檔案數、各類別命中數與處置；對報告 grep 私有識別字清單為 0 命中
- [x] P0a-4. 新增 `.pre-commit-config.yaml` 與 `scripts/check_staged.sh`（擋 `.env`、`data/`、`*token*.json`、`client_secret*`）— done when: 嘗試 stage 上述四類檔案各自被擋下，正常檔案可提交（有測試）
- [x] P0a-5. `ci.yml` 加 gitleaks 全歷史與 PR 掃描 job — done when: CI 上故意放入假 key 的測試分支會失敗，移除後通過
- [x] P0a-6. 檢視 `services/screening.py` 與 API 對 `matched_items` 的讀取是否依可見性過濾（K17）；缺少則補上 — done when: 先以非 demo 模式存了 private 條目的比對，再切 demo 模式讀取，不會出現 private 條目（有測試）
- [x] P0a-7. 新增 `tests/integration/test_demo_mode_exits.py`：檢索、API、MCP（先以 stub，P8 補實）、每日報表四個出口 — done when: demo 模式下四出口對 private／sensitive 條目皆不回傳；MCP 出口的測試標記為待 P8 啟用

## P1 設定與 LLM 基礎（R3、R10.10 後端）

- [x] P1-1. 新增 migration `0007_llm_call` 並在 `storage/tables.py` 加 `llm_call` — done when: migration 升降級通過；表欄位與 plan「資料模型」一致；schema 與 migration 一致性測試通過
- [x] P1-2. 新增 `core/pricing.py`（價目表、依 token 算費用、環境變數覆寫）；價目數字以官方價目確認後填入 — done when: 單元測試以手算案例驗證；檔內註明價目來源與查證日期；覆寫變數生效
- [x] P1-3. 讓 provider 在「有回應但判失敗」時於例外帶上 usage（修 Task 47 提到的重試遺失 usage）— done when: `max_tokens` 截斷與 schema 不符兩種情境的例外都帶 usage；重試時第 1 次 usage 不遺失（測試）
- [x] P1-4. 新增 `llm/recording.py` 的 `RecordingProvider` 並在 `services/runtime.build_runtime` 接上 — done when: 任一呼叫點（解析、評估、評審）呼叫後 `llm_call` 多一列，欄位完整；連線失敗記 0 費用且 status=failed；呼叫端程式未改
- [x] P1-5. 新增 `services/capabilities.py`（各功能可用性矩陣）— done when: 無 key、key 失效、embedder 不通、Gmail 未授權四種組合下，各功能的狀態與缺少的變數皆正確（單元測試）
- [x] P1-6. `jobagent config check --features`／`--online`（`--online` 以免費的模型查詢驗證 key，不花 token）— done when: 無 key 時列出降級與不可用的功能並以非零碼結束；key 有效時 `--online` 通過；輸出不含 key 值。**調整：** 單純的 `config check` 是容器 healthcheck，維持「設定正確即 exit 0」，不要求 key，否則沒有 key 的 fork 會被判不健康
- [x] P1-7. `GET /api/capabilities` 與「key 失效」狀態供 R2.4 首頁提示使用 — done when: API 回傳矩陣；key 失效時狀態可被前端讀到（整合測試）
- [x] P1-8. 新增 migration `0008_budget_reservation` 與 `services/budget.py`：預估、每日預算、確認門檻 N，檢查與保留額度在同一交易以 advisory lock 完成；各步驟 token 估計值先用暫定常數（P5b-3 以實測校正）；設定變數 `JOBAGENT_DAILY_LLM_BUDGET_USD`、`JOBAGENT_PREPARE_CONFIRM_AFTER` — done when: 兩個並行請求在預算只剩一筆時只有一個通過（競態測試）；超過 N 筆回傳「需要確認」；預算設很低時拒絕
- [x] P1-9. `GET /api/llm/usage`（今日用量、預算、門檻）— done when: 回傳值與 `llm_call` 加總一致（整合測試）
- [x] P1-10. `JOBAGENT_MAIN_MODEL` 預設改 `claude-sonnet-5-5`；`test_llm_budgets` 的 effort 與輸出上限改為依模型家族記錄 — done when: 測試依家族分組並通過；`.env.example` 與 settings 預設一致（Sonnet 的數值先沿用現有量測並標記為暫定，真實量測在 P5b-1）

## P2 Embedding 雙模式（R4）

- [x] P2-1. `embedder_service` 從實際模型讀出維度，`/healthz` 回報 `model、revision、dim`，查詢與文件前綴由設定指定 — done when: 換成不同維度的模型，`/healthz` 回報正確值（測試）
- [x] P2-2. 新增 migration `0009_embedding_meta`：新表、`experience_item.embedding` 改不固定維度 `vector`、既有資料以 BGE-M3 設定初始化 — done when: 升降級通過；既有資料檢索結果與升級前一致（以現有檢索整合測試驗證）
- [x] P2-3. 移除三處寫死的 1024（`tables.py`、`retrieval/embedder.py`、`embedder_service/app.py`）改由設定與資料庫決定 — done when: `grep` 不再有寫死的 1024 維度；現有測試全數通過
- [x] P2-4. 新增 `services/embeddings.py`：啟動時與每次檢索前比對 `/healthz` 與 `embedding_meta`，不符即丟出明確錯誤並指向 `jobagent embeddings rebuild` — done when: 以不同維度或模型的 embedder 搭配既有資料，api／worker／CLI 皆拒絕且**不回傳任何結果**（測試）
- [x] P2-5. `jobagent embeddings rebuild --confirm` 與 `embeddings status` — done when: 在單一交易內改欄位型別、重建 HNSW、重新嵌入、更新 `embedding_meta`；人為在中途失敗時整體回滾，資料不變（測試）
- [x] P2-6. 輕量模式：同一個 embedder 映像以環境變數選輕量模型、調整記憶體上限；`.env.example` 與 compose 更新 — done when: 預設 compose 不多出容器；切換輕量模式後 `rebuild` 完成且檢索可用；量測並記錄常駐記憶體

## P3 檢索評估（R5）

- [x] P3-1. 新增 `core/metrics.py`（Recall@k、MRR、nDCG@10、no-answer 誤召回率）與 `tests/unit/test_metrics.py` — done when: 以手算案例逐一驗證每個指標，含空結果與全部相關等邊界
- [x] P3-2. 設計並寫 `seed/evals/retrieval.yaml`（約 30 題，八種題型，分級標註 2／1／0，含 hold-out 分割）— done when: 檔案通過 schema 驗證；每種題型至少 3 題；標註所引用的條目 id 全部存在於 seed
- [x] P3-3. 新增 `eval/runners/retrieval.py`：直接呼叫 `lexical_ids`／`vector_ids` 並以 `core.rrf` 自行融合，分路與融合各自算指標與延遲 p50／p95 — done when: 對 seed 跑出三種路徑（詞彙、向量、融合）的指標；不修改正式檢索程式
- [x] P3-4. 拋棄式資料庫機制：同一個 Postgres 伺服器建立臨時資料庫、套 migration、匯入 seed、結束後刪除 — done when: 執行評估前後，使用者資料庫內容不變（測試）；失敗時臨時資料庫也被清除
- [x] P3-5. `jobagent eval retrieval`（含 `--mode`、報告輸出到 `docs/retrieval-eval.md`、標明 embedder 種類、paired 比較）— done when: 指令跑完產出報告；報告含各題型的分項結果
- [x] P3-6. 篩選洩漏斷言與 CI 版本（FakeEmbedder 只驗證詞彙路徑、管線、篩選洩漏）— done when: CI 上通過；故意讓 private 條目可被檢索時此測試失敗
- [x] P3-7. 以完整與輕量兩種模式各跑一次，存 `evals/baseline.retrieval.<mode>.json`，並依結果選定輕量模型（K4、F6）— done when: baseline 檔入庫；輕量模型選擇理由與 Recall@10 比值記錄；若未達完整模式 90%，已列入 P10 README 待辦
- [x] P3-8. 新增 `.github/workflows/eval.yml`（`workflow_dispatch`、快取模型）並更新 import-linter 邊界 — done when: 手動觸發可跑完並產出報告；import-linter 全數 contract 通過

## P4 履歷生成與快照（原 Task 41–44、R10.4–R10.8、R10.12–R10.13）

- [x] P4-1. 小型 spike：LangGraph interrupt／resume 搭配 Postgres checkpointer（K8）— done when: 一個最小圖能在 interrupt 後跨程序恢復；若不可行，回報使用者並改用替代方案 3
- [x] P4-2. 新增依賴 `langgraph`、`langgraph-checkpoint-postgres`、`python-docx`，更新 `Dockerfile`；量測映像大小與 build 時間（K15）— done when: 映像可 build；大小與時間記錄於 `progress.md`
- [x] P4-3. 新增 `core/resume.py`：`ResumeContent` 型別（單一內容來源）— done when: 型別含驗證；單元測試涵蓋必填欄位與長度限制
- [x] P4-4. 新增 migration `0010_resume_snapshot`：擴充 `resume_version`（status、source_record、docx_key、pdf_sha256、docx_sha256、cost_usd）、`application.note`，並建立 approved 列不可修改／刪除的 trigger；同步 `storage/tables.py` — done when: 升降級通過；對 approved 列做 UPDATE 與 DELETE 都被資料庫拒絕（測試，含繞過應用層直接 SQL）；schema 與 migration 一致性測試通過
- [x] P4-5. 新增 `render/templates/resume.typ` 與 `render/typst.py`，每份輸出必跑 `check_pdf_glyphs` 與一頁檢查 — done when: 以範例內容產出恰好一頁、無缺字的 PDF；超過一頁時回報並進入版面迴圈
- [x] P4-6. 新增 `render/docx.py`（python-docx，吃同一份 `ResumeContent`）— done when: 產出可被 Word 類軟體開啟的 DOCX；抽出 bullet 文字與 PDF 逐字比對一致（測試）
- [x] P4-7. 新增 `agents/resume.py` 的 LangGraph 履歷圖：七節點、revise 最多 3 輪、版面迴圈最多 3 次、approve 以 interrupt 暫停，所有 LLM 呼叫經 `RecordingProvider` — done when: 各路徑（一次通過、revise、版面重試、達上限失敗）皆有測試；失敗時不產生 approved 列
- [x] P4-8. 驗證整合：數字、技術、進行中標記、`claim_supported` 評審與風格規則套用在履歷內容 — done when: 刻意植入捏造的數字或技術時被擋下並回報原因（測試，沿用既有驗證器）
- [x] P4-9. 新增 `services/snapshots.py`：核准時寫入 `snapshots/<id>/` 的 PDF、DOCX、`source.json`（條目 id 與內容雜湊、JD 雜湊、模型與 prompt 版本、驗證報告、成本）；重新產生一律新增一列 — done when: 核准後三個檔案與資料列齊備且雜湊相符；重新產生不覆蓋舊快照
- [x] P4-10. 新增 `services/resume.py` 與 CLI `resume generate`／`resume approve` — done when: 以 demo JD 從 CLI 完整跑完到核准，產出快照
- [x] P4-11. `services/snapshots.py` 的 zip 匯出（串流、含全部 approved 快照的 PDF、DOCX、`source.json`）— done when: 匯出檔內容與資料庫一致；沒有快照時回傳明確的空結果

## P5 準備投遞流程 API（R10.1–R10.3、R10.9–R10.11）

- [x] P5-1. 新增 `prepare_run` 資料表 migration — done when: 升降級通過；欄位與 plan 一致
- [x] P5-2. `services/jobs.py` 加 `triage` 篩選與 `GET /api/jobs?triage=…` — done when: 既有 `min_score` 行為不變；新篩選的整合測試通過；既有 triage 語意不變
- [x] P5-3. 新增 `services/applications.py` 與 `PUT /api/jobs/{id}/application`（status、applied_on、note、resume_version_id）— done when: 可標記已投遞／未投遞並可改回；對不存在的快照 id 回 4xx（測試）
- [x] P5-4. 新增 `services/prepare.py`：步驟狀態存 `prepare_run`、advisory lock、從失敗步驟重試；貼上的 JD 先落盤 — done when: 在中途失敗後重試只重做失敗的步驟；同一職缺兩個並行請求只有一個執行（測試）
- [x] P5-5. `POST /api/jobs/{id}/prepare`（202）、`GET …/prepare`（輪詢）、預估成本與 `confirm=true` 流程，串接 P1 預算守門 — done when: 回傳預估成本；超過門檻或預算時回「需要確認」；確認後可繼續（整合測試）
- [x] P5-6. `POST …/resume/{rid}/approve|edit|rewrite` — done when: edit 後重新驗證且未通過不能核准；rewrite 產生新草稿；approve 建立快照
- [x] P5-7. 快照列表與下載端點（`/api/jobs/{id}/snapshots`、`/api/snapshots/{sid}/{pdf|docx|source}`、`/api/snapshots.zip`），沿用現有認證 — done when: 未帶 token 被拒；下載內容雜湊與資料庫相符
- [x] P5-8. 以 curl 或整合測試走完「候選 → 準備 → 核准 → 下載 → 標記已投遞」並在 `progress.md` 記錄 — done when: 全流程可重現，且失敗與重試路徑都走過一次

## P5b 端對端實測（真實 API；依賴 P4、P5；P1–P5 全程只用假 provider 與 FakeEmbedder）

> 為什麼在這裡才用真實 API：履歷生成、準備投遞流程都還沒做出來時，量到的 token 與成本只是局部數字，預算預設值也只能憑空估。先用假 provider 把流程全部跑通，再一次量完整流程。
> **開跑前先取得使用者同意並設定本次實測的花費上限**（會用到使用者的 Anthropic API 額度）；每次呼叫都記入 `llm_call`，達上限即停止。

- [x] P5b-1. 以真實 API 在 Sonnet 上量測整條流程各步驟（解析、評估、評審、履歷生成與修訂、版面迴圈）的實際 token 與 effort，調整 `prompts/*` 與輸出上限，並把 `test_llm_budgets` 的 Sonnet 數值由暫定改為實測（沿用 Task 25f 方法）— done when: 量測紀錄（模型、各步驟 token、餘裕）寫入 `progress.md`；整條流程沒有被截斷的呼叫；總花費未超過上限
- [x] P5b-2. 在 5 份 demo JD 上以 Sonnet 從「準備投遞」端對端跑到核准，記錄驗證通過率、重試次數與每份實際成本（AC32）— done when: 結果寫入 `progress.md`；失敗案例附原因
- [x] P5b-3. 同樣的 5 份 JD 以 Opus 跑一次並排比較；用實測成本校正 `services/budget.py` 的各步驟 token 估計，並決定 `JOBAGENT_DAILY_LLM_BUDGET_USD` 與 `JOBAGENT_PREPARE_CONFIRM_AFTER` 的預設值 — done when: 預估與實際成本的差距已記錄且在可接受範圍內；預設值與理由記錄在案；若 Sonnet 通過率比 Opus 低超過 10 個百分點，已列入 P10 README 待辦（含換回 Opus 的設定）

## P6 視覺稿（R9.14；可與其他階段並行）

- [x] P6-1. 在 `docs/design/` 做可點擊的單檔 HTML 原型：卡片（含亮點）、滑動與按鈕、候選清單、準備投遞（含成本與確認）、履歷預覽與核准、投遞標記，手機與桌面兩種版面 — done when: 用瀏覽器開啟即可完整點過上述流程；截圖存檔
- [x] P6-2. 原型補上空狀態、載入、錯誤、無 key 降級橫幅 — done when: 每個狀態在原型中都能被觸發看到
- [x] P6-3. **使用者確認視覺稿**，在 `docs/design/APPROVAL.md` 記錄日期與確認範圍 — done when: 檔案存在且記載使用者的明確核准；未核准則 P7 全部任務保持封鎖

## P7 前端（R9、R10 UI；依賴 P5、P6-3）

- [x] P7-1. 新增 `useHashRoute`（`#/deck`、`#/candidates`、`#/job/:id`）— done when: 直接開網址與重新整理都停在正確頁面（測試）；不需改 nginx 設定
- [x] P7-2. 新增 `useSwipe`（Pointer Events、`touch-action` 設計）— done when: 單元測試涵蓋門檻、方向、取消、多指；Playwright 真瀏覽器可拖曳
- [x] P7-3. 新增 `useDeck` reducer：佇列、復原堆疊、每張卡片請求依序送出、失敗回滾、上滑「稍後看」下一輪再出現 — done when: 連滑 20 次後畫面與後端狀態一致（AC18 測試）；網路失敗時回滾並提示
- [x] P7-4. `SwipeCard` 與 `Highlights`（只用現有欄位）— done when: 依視覺稿呈現；缺資料時有退路顯示；不新增任何 LLM 呼叫
- [x] P7-5. 鍵盤與螢幕閱讀器等價操作（按鈕、方向鍵、aria-live）— done when: `vitest-axe` 無違規；僅用鍵盤可完成整個 deck 流程（測試）
- [x] P7-6. `DeckPage`、`CandidatesPage` 與 `CandidateList` — done when: 滑完當日推薦後進入候選清單；可依分數篩選；顯示已投遞標記
- [x] P7-7. `PrepareDrawer`：預估成本、確認門檻、進度輪詢、失敗重試 — done when: 對應 P5 各狀態皆有畫面；模擬失敗可重試
- [x] P7-8. `ResumeReview`：預覽、編輯、要求重寫、核准、PDF／DOCX 下載（以 fetch＋Authorization 取 blob，F16）— done when: 核准後可下載兩種檔案；token 不出現在網址
- [x] P7-9. 手動標記已投遞／未投遞與備註 UI、匯出全部 zip 按鈕 — done when: 標記後重新整理仍保留；zip 可下載
- [x] P7-10. `CostBanner` 與 `CapabilityBanner`（無 key、key 失效提示與指引）— done when: 無 key 時橫幅顯示且 LLM 相關按鈕停用並說明原因
- [x] P7-11. Playwright e2e：滑動、360／1280 px 截圖與水平溢出檢查，納入 `scripts/ci.sh` 與 `ci.yml` 獨立 job — done when: CI 通過；溢出時測試失敗（以故意破壞驗證）
- [ ] P7-12. 在 iOS Safari 真機驗證捲動與滑動衝突（K10），結果與修正記錄於 `progress.md` — done when: 真機驗證結果記錄在案；若有問題已修正或列為已知限制

## P8 MCP（原 Task 45、R6）

- [x] P8-1. 新增依賴 `mcp`，建立 `mcp/server.py`（stdio）與 `jobagent mcp` 指令 — done when: 以 MCP 客戶端可連線並列出工具
- [x] P8-2. 新增 `services/gaps.py`（由 `requirement_match` 聚合的最小缺口統計）— done when: 單元測試以已知資料驗證聚合結果
- [x] P8-3. 實作九個工具於 `mcp/tools.py`，全部經 `services`，有副作用者在描述與 annotation 標明寫入的表 — done when: 九個工具各有整合測試；import-linter 通過（`mcp` 只依賴 services 與 core）
- [x] P8-4. 證明 stdio 不開網路埠（AC8）— done when: 測試確認 MCP 程序沒有任何監聽 socket
- [x] P8-5. 啟用 P0a-7 的 MCP 出口測試 — done when: demo 模式下 MCP 不回傳 private／sensitive 條目
- [ ] P8-6.（文件與真實 stdio 對話紀錄已完成；Claude Code 實際呼叫的截圖需要使用者的 Claude Code 工作階段） 新增 `docs/mcp.md`（Claude Code 與 Desktop 設定範例，`docker compose run --rm -T app jobagent mcp` 與 `uv run jobagent mcp`）— done when: 照文件設定後可在 Claude Code 實際呼叫至少兩個工具並截圖

## P9 部署腳本（R1）

- [x] P9-1. `scripts/setup.sh` 骨架與 `scripts/lib/*.sh`：bash 3.2 相容、前置檢查（Docker／Compose v2、記憶體、磁碟、埠占用）— done when: 在 macOS 內建 bash 3.2 下執行通過；缺少條件時給明確錯誤與處置
- [x] P9-2. `.env` 處理：只補缺少的鍵、不覆寫、`chmod 600`、秘密以 `/dev/urandom` 產生、API key 不回顯輸入、先寫暫存檔再改名 — done when: 重跑不改變既有值（冪等）；中途 Ctrl-C 不留半套 `.env`
- [x] P9-3. 非互動模式（`JOBAGENT_SETUP_*`）與輕量／完整 embedding 模式選擇 — done when: 全部以環境變數提供時完全不提問即完成
- [x] P9-4. `gmail auth` 新增 `--host --port --no-browser`，`ingest/gmail.py` 的 `run_auth_flow` 對應修改 — done when: 容器內授權可經固定埠轉發完成；授權後驗證 token 只有 `gmail.readonly`
- [x] P9-5. 腳本串接 Gmail 授權、`docker compose up -d --build`、等待健康檢查、`config check`、印出網址與管理指令 — done when: 在乾淨環境從 clone 到可開啟首頁全程成功
- [x] P9-6. 失敗路徑與手動備援（K6）：授權失敗時印出明確步驟，支援在主機授權後放入 token — done when: 模擬埠轉發失敗，腳本指引的備援流程可走通
- [x] P9-7. `tests/scripts/`：乾淨容器驗證冪等與錯誤路徑 — done when: 測試涵蓋全新、重跑、缺 Docker、埠被占用四種情境並通過
- [x] P9-8. 由全新 clone 的人（或乾淨使用者帳號）照腳本實際走一遍並計時 — done when: 結果與耗時記錄於 `progress.md`；發現的問題已修

## P10 文件與發佈（R7、R8.1、R8.2、R8.4、R8.5）

- [x] P10-1. 重寫 `README.md`：定位、快速開始（以 `setup.sh`）、環境變數表、功能可用性、已知限制、目前狀態 — done when: 全新使用者只看 README 即可跑起來；若 P5b-3／P3-7 有未達門檻，並列差距與建議
- [x] P10-2. README「開發方式與開發紀錄」獨立一節（spec → plan → tasks → implement、developer／QA／lead 分工、`progress.md` 與 `qa-review.md` 記錄什麼與為什麼重要、挑一兩個 task 當範例連結，不複製內容）— done when: 該節存在且連結有效
- [x] P10-3. 新增 `scripts/check_env_table.py`（比對 README 環境變數表與 `settings.py`）並納入 CI — done when: 故意漏列一個變數時 CI 失敗
- [x] P10-4. 新增 `docs/architecture.md`、`docs/gmail-oauth.md`、`docs/cost.md` — done when: 內容與實作一致（成本數字取自 P1／P4 實測）；README 連結有效
- [x] P10-5. 新增 `LICENSE`（MIT、`itsdamian`）與 `THIRD_PARTY_NOTICES`（pip-licenses、license-checker、容器映像、Noto CJK 的 OFL、jieba 詞典、選配 observability 映像）— done when: 清單涵蓋所有直接依賴與映像；無授權不明項目
- [x] P10-6. 新增 `SECURITY.md` — done when: 含回報管道與支援範圍；README 連結有效
- [x] P10-7. 審閱並編修 `specs/job-agent/progress.md`、`qa-review.md` 中的個人資訊（含 `plan.md` 第 5 行提及的個人專案名稱）— done when: 以私有識別字清單與人工抽查，這些文件 0 命中
- [x] P10-8. 在**新的鏡像 clone** 以 `git filter-repo` 替換 Task 13 那一列等內容；本機 `main` 不動 — done when: 鏡像與原歷史的差異比對只出現被替換的幾處；作者與 commit 數不變
- [x] P10-9. 公開前最終稽核：重跑 gitleaks 與私有識別字掃描、確認 `main` 與標籤以外的 ref 不推送 — done when: 掃描 0 命中；報告更新
- [ ] P10-10. 輪替 Anthropic API key（換新並停用舊的）— done when: 使用者確認舊 key 已失效、新 key 只存在本機 `.env`
- [ ] P10-11. **取得使用者同意後**推送鏡像到公開 repo、設為公開、建立 release 標籤 — done when: 使用者明確同意；遠端只有 `main` 與標籤；從公開 URL 全新 clone 後依 README 可成功執行

---

## 驗收對照（規格 AC 的主要落點）

| 區塊 | 任務 |
|---|---|
| R1 部署腳本 | P9-1 ~ P9-8 |
| R2 每日報表／降級提示 | P1-5 ~ P1-7、P7-10 |
| R3 LLM 設定 | P1-1 ~ P1-10、P5b-1 ~ P5b-3 |
| R4 Embedding | P2-1 ~ P2-6 |
| R5 檢索評估 | P3-1 ~ P3-8 |
| R6 MCP | P8-1 ~ P8-6 |
| R7 README | P10-1 ~ P10-4 |
| R8 授權與隱私 | P0a-1 ~ P0a-7、P10-5 ~ P10-11 |
| R9 卡片介面 | P6-1 ~ P6-3、P7-1 ~ P7-12 |
| R10 候選清單／履歷／快照／成本 | P1-8 ~ P1-9、P4-1 ~ P4-11、P5-1 ~ P5-8、P5b-1 ~ P5b-3、P7-6 ~ P7-9 |
