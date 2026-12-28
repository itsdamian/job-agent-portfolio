# Progress: portfolio-fork-ready

每個階段完成後，由另一個獨立 agent 驗證，發現的問題修正後才進入下一階段。

## P0a 稽核與防線 — 完成（分支 `task/p0a-gitleaks`）

| Task | 結果 |
|---|---|
| P0a-1 | `.gitleaks.toml`：四條自訂規則；全歷史 0 命中；allowlist 為「單一規則 × 單一檔案」，並以植入假金鑰逐檔驗證 |
| P0a-2 | >3 MB 的 blob 是 jieba 大詞典（584,429 行，格式全數相符） |
| P0a-3 | `docs/audit/history-scan.md`；對私有識別字清單 0 命中 |
| P0a-4 | `scripts/check_staged.sh`＋`.pre-commit-config.yaml`；支援中文路徑、不分大小寫 |
| P0a-5 | `scripts/ci.sh secrets`＋CI job；「commit 後又刪除的假 key」仍被抓到 |
| P0a-6 | demo 模式不外洩 private 條目的評估（見下） |
| P0a-7 | `tests/integration/test_demo_mode_exits.py` 四出口；MCP 出口待 P8-5 |

### 獨立驗證與修正

第一輪驗證（7 項發現）：
- 高：gitleaks 路徑 allowlist 讓整個檔案的所有規則失效 → 改為單一規則 × 單一檔案。
- 高：`check_staged.sh` 無法處理非 ASCII 路徑 → `-z` 加 `core.quotepath=off`。
- 中：路徑大小寫與樣式漏洞 → 轉小寫、逐層檢查、補樣式。
- 中：3 個變異測試抓不到 → 補 3 組測試，變異現在都會失敗。
- 中：private 衍生的分數與文字仍可見 → 使用者選方案 A：migration `0006_assessment_used_private`，demo 模式整份隱藏評估，回應帶 `assessment_withheld`。
- 低：報告數字誤差 → 以實際指令數字更正。
- 低：demo 旗標分散在各 handler → 暫不重構，每個回傳職缺的端點都有測試。

第二輪（複驗 0006）：程式無洩漏路徑；補上 `tables.py` 預設值、「最新為 private、舊的為公開」與「寫入到讀取」的端對端測試。

### 已知限制與後續
- `job_screening.reason` 沒有 `used_private`：目前只有固定不帶 private 的每日流程寫入，舊資料才可能受影響。
- 評估若最新一筆是 private 做的，demo 模式不回頭顯示舊的公開評估（會與目前需求不符）；只顯示「已隱藏」。
- 前端尚無職缺詳情頁；做 UI 時要處理 `assessment_withheld`。
- migration 編號順延：`llm_call`→0007、`embedding_meta`→0008、`resume_snapshot`→0009。
- 實際 GitHub Actions 的執行結果尚未驗證（尚未推送）。

## P1 設定與 LLM 基礎 — 實作完成，待獨立驗證（分支 `task/p1-llm-foundation`，疊在 `task/p0a-gitleaks` 上）

| Task | 結果 |
|---|---|
| P1-1 | migration `0007_llm_call`；新增 `tables.py` 與 migration 的一致性測試（抓到 6 處既有的不一致並修正） |
| P1-2 | `core/pricing.py`：價目對照官方價目頁（2026-12-10），`JOBAGENT_PRICE_OVERRIDES` 可覆寫；未知模型以最貴的已知價計，預算不會少算 |
| P1-3 | 「有計費但答案不可用」的例外帶 `usage`（Anthropic 全部情境；OpenAI 的 content_filter 與 schema 不符因 SDK 丟掉 completion 而拿不到，已在測試註明） |
| P1-4 | `RecordingProvider` 每次呼叫結束就寫 `llm_call`（成功、失敗、重試都記）；接進 `build_runtime` 與 daily；`for_posting` 記到對應職缺 |
| P1-5 | `services/capabilities.py`：七個功能的可用性矩陣 |
| P1-6 | `config check --features / --online`（`--online` 用免費的模型查詢驗證 key）。**調整：** 單純的 `config check` 是 healthcheck，維持 exit 0 不要求 key |
| P1-7 | `GET /api/capabilities`；key 狀態由 `?online=true` 與真實呼叫的 401/403 學得（`KeyWatchingProvider`），10 分鐘內不重複查 |
| P1-8 | migration `0008_budget_reservation`（原計畫沒有，新增以便記錄保留額度）＋ `services/budget.py`；advisory lock 的競態測試（拿掉 lock 會失敗） |
| P1-9 | `GET /api/llm/usage`，含各呼叫點的明細；與 `llm_call` 加總一致 |
| P1-10 | 預設主模型改 `claude-sonnet-5-5`；`test_llm_budgets` 依模型家族記錄。**Sonnet 的數值是暫定（Opus 數值的複本），P5b-1 實測後才算數** |

### 暫定、之後要補的
- Sonnet 的 effort／max_tokens 數值、預算估算的 token 常數、每日預算 3 美元與確認門檻 3 次：都是暫定，P5b 以真實 API 實測後校正。
- 價目表要在發佈前再核對一次。
- `llm_call` 目前只記 input／output tokens；若日後使用 prompt caching、Batch 或 US-only 推論，`core/pricing.py` 的成本需要調整（檔案開頭已註明）。
- `GET /api/capabilities` 與 `/api/llm/usage` 還沒有前端畫面（P7）。

### P1 獨立驗證與修正

驗證 agent 回報 10 類發現，處理如下：

- **高：CI secrets 檢查會失敗** — 我新增的測試假 key 符合自己的 Anthropic 規則（P1 做完後我漏跑 `ci.sh secrets`）。改為只放行那一個字面值 `sk-ant-not-a-real-key-0123456789`，並驗證「差一個字元的同形 key」仍被抓到。
- **高：壞的價目覆寫會讓呼叫壞掉** — `Infinity`、`1e30`、`true` 都被接受，`quantize` 會拋 `InvalidOperation`，在 `RecordingProvider` 裡把已付費的答案弄丟。價目與設定都拒絕非有限、過大、布林；計價失敗改為記 0 並記錄錯誤，不影響答案；失敗呼叫仍拋出原本的 `LLMError`。
- **中：fallback 時被拒絕的那一跳沒被計費** — 依官方文件（`usage.iterations` 是逐次嘗試的依據），`LLMUsage.declined` 帶出被放棄的嘗試，`RecordingProvider` 各記一列 failed，用該模型自己的價格。保守起見一律計入（部分類別的拒絕可能不計費，預算只會偏高，不會偏低）。
- **中：403／429 被誤判** — 只有 401 算 `rejected`；403 為 `forbidden`、429 為 `rate_limited`，都不會關功能；線上檢查不會把真實呼叫得到的 `rejected` 降成 `unreachable`。
- **中：離線顯示「ok」其實只是「有設 key」** — `--features` 在未加 `--online` 時明說「有設 key 不代表可用」。
- **中：預算保留額度可能永遠不放** — 超過 2 小時未釋放的保留視為當機的執行，不再佔用額度；跨午夜的執行保留不受影響。
- **中：一致性測試抓不到數字精度漂移** — 加入 `numeric_precision`／`numeric_scale` 比對；把 `Numeric(12,6)` 改成 `(12,2)` 的變異現在會失敗。
- **小：** 重複的原因文字去重；`config check`（healthcheck）也驗證價目設定，壞值不會等到啟動才崩；每日匯入的 provider 也接上 key 狀態；`_FALLBACK_FAMILIES` 補上 `claude-opus-5`、Fable 5.1／5.2；移除永遠不會失敗的測試；金額在 API 一律是字串並有測試把關；`budget_reservation` 的約束與外鍵補測試。

### 保留的已知限制
- OpenAI 的 content filter／schema 不符沒有 usage（SDK 丟掉 completion），已在程式註明。
- `for_posting` 用 ContextVar：另開的執行緒不會繼承；目前所有呼叫點都在同一執行緒內設定。
- `reserve`／`release` 還沒有呼叫端（P5 的準備投遞才會用）；P5 要在 `finally` 釋放。
- `--features` 在沒有使用 Gmail 的情況下仍因 `alert_import` 不可用而回非零，這是刻意的。
- worker 的 `build_daily_deps` 建立的 engine 沒有 dispose（進程生命週期內共用，影響很小）。
- 同一把鎖的變異測試中，「只剩一筆」那個競態測試是機率性的（3 次中失敗 2 次）；穩定的是「確認次數」那一個。


## P6 視覺稿 — 已完成，等使用者確認（分支 `task/p6-design-mockup`，從 `main` 開出，只有文件與圖片）

- `docs/design/prototype.html`（可點擊、手機與桌面）、`docs/design/screens/`（12 張截圖）、`docs/design/README.md`（涵蓋哪些需求、需要確認的 9 件事）。
- P6-1、P6-2 完成。**P6-3 是使用者確認**：確認後才寫 `docs/design/APPROVAL.md`，P7 才能開工。
- 獨立驗證（無障礙審查 agent）找到 28 項，已全部修正並以瀏覽器操作重測：忙碌鎖與按鍵修飾鍵、真正的復原、篩選與清單模式、每輪獨立計數、對話框焦點管理（Tab 陷阱、Escape、焦點還原、背景 inert）、履歷每一句都有來源、深色與淺色對比、手機觸控目標、手機上的履歷可讀性。
- 修正後的第二輪驗證由我自己以瀏覽器操作完成，沒有再請另一個 agent 複驗；若要，可再做一輪。
- 已知限制：真機（iOS Safari）的滑動與捲動衝突未驗證（P7-12）；螢幕閱讀器未實測；真正的履歷編輯器與 demo 模式標示不在稿內。


### P6-3 視覺稿已由使用者確認（2026-12-13）
紀錄在 `docs/design/APPROVAL.md`。P7 解除封鎖，但 **P7 的一部分仍依賴 P5**（候選清單的 `triage` 篩選、準備投遞、核准與快照 API），而 P4／P5 還沒做。P7 因此先做不依賴 P5 的部分：P7-1 ~ P7-5、P7-10、一輪結束的摘要畫面；P7-6 ~ P7-9 等 P5 完成後再做。


## P7 前端（進行中：P7-1 ~ P7-5、P7-10 完成；P7-6 ~ P7-9 等 P5；P7-11、P7-12 未做）

分支 `task/p7-frontend`（疊在 P1 分支上，並合併了 P6 的設計文件）。

- 完成：hash 路由、`useSwipe`、`useDeck`、`SwipeCard`／`Highlights`、鍵盤與螢幕閱讀器、`vitest-axe`、能力與用量橫幅、簡版候選清單、卡片與清單共用篩選。
- 與視覺稿的偏離記在 `docs/design/APPROVAL.md` 的「偏離紀錄」。
- **獨立驗證（Reality Checker）找到 1 個嚴重、3 個高、多個中低的問題，已全部處理：**
  - 嚴重：失敗的請求依「職缺 id」回滾最新的動作，而不是依失敗的那一筆。序列「右滑、復原、再右滑」第一筆失敗時，畫面顯示未決定、後端卻是候選。現在每個動作有 `seq`，記在 `live`；失敗只回滾仍是現行的自己那一筆。過程中另發現「略過」的職缺一旦超出 5 層復原歷史就無法回滾（它不在任何清單裡），因此 `live` 直接存動作本身。AC18 測試原本時好時壞（它真的在抓這個錯），改為由呼叫序號決定的確定性排程，連跑 15 次穩定。
  - 高：換篩選、或匯入完成而換清單時，還在途中的儲存會被新清單蓋過（key 在新資料還沒到時就變了，牌堆停在舊清單）。現在新清單等所有儲存完成才抓，牌堆的 key 綁在「載入完成的那一份資料」；儲存失敗而牌堆即將被換掉時，由頁面層級提示；PATCH 加上 `keepalive`，重新整理或關閉分頁也不會掉。
  - 高：篩選在視窗從窄變寬後被收起且無法操作。改為隨媒體查詢變化。
  - 高：飛行中按的鍵無聲消失。改為排一個。
  - 中低：摘要頁焦點遺失、公告區隨摘要才出現（現在是一個常駐的公告區，焦點移到摘要標題）、頁面標題固定（現在每頁有自己的標題並移動焦點）、「開啟原始連結」觸控目標太小、整張卡不能選取文字、離開頁面時飛行中的動作被丟掉、篩選列與標題順序、兩種空狀態、重新檢查 key 沒有回饋。
- 已知限制與未做：
  - 重新整理時還沒送出的動作（飛行動畫中）仍會遺失，已送出的有 `keepalive` 保護。
  - 離開「今日職缺」頁會重設復原歷史。
  - 真機（iOS Safari）、Playwright e2e（P7-11）還沒做。


## P4 履歷生成與快照（分支 `task/p4-p5-resume-flow`）

- P4-1 spike：最小圖在 `interrupt()` 後，由另一個 Python 程序從 Postgres checkpointer 恢復，成功（K8 可行，不需要替代方案 3）。正式測試 `tests/integration/test_resume_graph_postgres.py` 以真的子程序重現，並確認恢復時沒有重新呼叫模型。
- P4-2 依賴：`langgraph 1.3.3`、`langgraph-checkpoint-postgres 3.3.0`、`python-docx 1.2.0`（dev：`pypdf`，只用於測試比對 PDF 文字）。Dockerfile 以 `uv sync --frozen` 安裝，不需改動。**映像 767 MB → 858 MB（+91 MB），快取下 build 約 26 秒。**
- P4-3 `core/resume.py`：`ResumeContent` 是 PDF、DOCX 與驗證器共同的唯一內容來源（`to_draft()`、`printed_text()`、`content_hash()`）。
- P4-4 migration：**編號是 `0009_resume_snapshot`，不是計畫裡的 `0010`**（`0009_embedding_meta` 還沒做，跳號會讓 P2 之後出現兩個 head；P2 改用下一個編號）。`application.note` **不需新增**：既有欄位 `notes`。approved 列的 UPDATE／DELETE 由 trigger 拒絕（含直接 SQL、含刪除 posting 的連鎖刪除），並有 CHECK 要求 approved 列帶齊內容、檔案與雜湊。
- P4-5 `render/typst.py` + `templates/resume.typ`：每份輸出必過字型、缺字、一頁與頁尾留白（≤12%）檢查；字級低於 10 pt 直接拒絕。`scripts/check_pdf_glyphs.py` 的邏輯搬到 `render/pdf_glyphs.py`（腳本保留為薄包裝）。**主機開發需要 `brew install typst` 與字型**（測試會在缺少時跳過，CI 缺少時失敗）。
- P4-6 `render/docx.py`：與 PDF 同一份內容；測試以 pypdf 抽出 PDF 文字，逐條比對 bullet 與 DOCX（中英文各一）。
- P4-7 `agents/resume.py`：七個節點（select、draft、validate、revise、render、layout、approve）；revise ≤3、版面 ≤3；達上限為 `failed`，不會有 approved 列。approve 以 `interrupt` 暫停；edit 一定重新驗證與重新排版，未通過不能核准，也不會被自動裁剪；rewrite 重新產生。測試：20 個路徑。
- P4-8 `services/resume_validation.py`：程式驗證器、使用者的風格規則（rule 表）與 `claim_supported` 組成單一驗證函式；植入捏造數字、技術、遺失來源、em dash、未完成專案冒充完成、評審判 NO，全部被擋下並指名原因。
- P4-9 / P4-11 `services/snapshots.py`：核准時寫 `snapshots/<id>/{resume.pdf,resume.docx,source.json}`（暫存檔再改名；資料庫更新失敗會移除檔案），來源紀錄含條目 id 與雜湊、JD 雜湊、模型與 prompt 版本、驗證報告、成本。讀取一律核對雜湊。zip 匯出在送出第一個位元組前先驗證每個檔案。
- P4-10 `services/resume.py` + CLI `resume generate|show|approve|edit|rewrite`：整合測試用真的資料庫、demo 種子、真的 Typst 與腳本化模型，從草稿走到快照（含另一條連線核准、CLI 全流程）。
- 已知限制：(1) 產出品質與 token 數尚未以真實模型量測（P5b）；(2) `prompts/resume_draft.md` 還沒有任何真實模型的輸出調校；(3) 履歷的姓名與聯絡方式來自 `data/profile.yaml`（demo 模式退回 `seed/demo/profile.yaml`），這是計畫沒寫到、為此新增的設定；(4) 圖的 checkpoint 表由 `PostgresSaver.setup()` 在第一次使用時建立，不在 Alembic migration 裡。

### P4 獨立驗證後的修正

驗證 agent 判定 NEEDS WORK（2 High、3 Medium、數個 Low），已全部處理並補測試：
- H1 `TRUNCATE resume_version CASCADE`／`TRUNCATE job_posting CASCADE` 能刪掉 approved 快照 → 新增 `BEFORE TRUNCATE` 語句觸發器（有 approved 列就拒絕）；草稿變 approved 時 trigger 要求內容、來源紀錄、檔案路徑與雜湊齊全。測試 fixture 改為先 `DISABLE TRIGGER USER` 再清表。
- H2 編輯可竄改學歷（含捏造 bullet）、姓名、聯絡方式與職涯視窗 → 編輯時這四項一律釘回 profile／資料庫的值並提示。
- M1 凍結失敗後草稿卡死、狀態顯示 approved → 凍結改成圖裡的 `freeze` 節點（失敗時停在該步，再按核准即重試；其間不能編輯或重寫）；`current_run` 顯示 `approving`。
- M2 殘留資料夾擋住核准 → 草稿列的殘留資料夾視為垃圾並覆蓋。M3 並行核准 → 每個草稿一把 advisory lock；輸家得到 `SnapshotError`，不再是 `FileExistsError`。
- L1/L2 與未抓到的變異：補測試（最小字級 10 pt、demo 模式只向資料庫要 public 條目、核准時版面不合就拒絕、殘留資料夾）。
- 仍未被測試抓到：`freeze` 節點比對 `approved_hash` 的守衛（內部不變式，目前沒有路徑能讓兩者不同）。
- 成本上限（驗證 agent 指出）：一次 generate 最壞約 32 次主模型呼叫加上評審；P4 沒有呼叫預算守門，**P5 必須在外層用 `budget.reserve` 包住**。


## P5 準備投遞流程 API

- P5-1 migration **`0010_prepare_run`**：每個步驟一列（`run_id` 分組；parse、assess、resume；狀態 pending／running／ok／skipped／failed／needs_input）。計畫寫的是單列欄位，改為「一步一列」才能記錄各步驟錯誤與略過。
- P5-2 `GET /api/jobs?triage=…`（可重複；明確要求才含 dismissed；`min_score` 與預設行為不變）。
- P5-3 `PUT /api/jobs/{id}/application`（已投遞／未投遞、日期不可是未來、備註、快照必須是該職缺的 approved 快照；單一列更新，不會重複新增）。
- P5-4 `services/prepare.py`：貼上的 JD 先存起來（即使之後因預算被拒也不會遺失）；每個職缺一把 advisory lock，並行請求只有一個能開始；已完成的步驟在重試時記為 `skipped`，估算與保留額度也只算剩下的步驟；保留的額度在 `finally` 一律釋放；超過 2 小時沒結束的執行回報為 failed（interrupted）。
- P5-5 `POST /api/jobs/{id}/prepare`（202，背景執行）、`GET …/prepare`；回傳預估成本；超過預算 402 `over_budget`、超過確認門檻 409 `needs_confirmation`（兩者都帶 `estimate_usd`），`?confirm=true` 後繼續；沒有可用金鑰時 409 `feature_unavailable`，不花任何錢。
- P5-6 `POST …/resume/{rid}/approve|edit|rewrite`、`GET …/resume/{rid}`、`…/preview.pdf`。**rewrite 是同步的**（請求會等模型），但同樣經過預算檢查；已知限制：耗時可能超過反向代理逾時。edit 呼叫評審模型（有紀錄但不經預算保留）。
- P5-7 `GET /api/jobs/{id}/snapshots`、`GET /api/snapshots/{sid}/{pdf|docx|source}`、`GET /api/snapshots.zip`；檔名只含文字、數字、`-`、`_`（公司、職稱、日期），用 RFC 5987 編碼；每次下載核對雜湊；沒有快照時 404 `no_snapshots`；全部沿用既有 token 認證（有測試）。
- P5-8 `tests/integration/test_prepare_api.py`：候選 → 準備 → 預覽 → 核准 → 下載 → 標記已投遞全程，另走過失敗重試、成本確認、超預算、無金鑰、跨職缺存取、編輯後不能核准、安全檔名、認證。
- 其他：`langgraph` 改為延遲載入（否則 `import jobagent.api.app` 會連帶載入 `requests`，違反既有的延遲載入測試）。

### P5 獨立驗證後的修正

驗證 agent 判定 NEEDS WORK（1 Critical、4 High、數個 Medium），已處理並補測試：
- Critical：正式環境的 `ApiDeps.today` 是 `None`，`PUT …/application` 必定 500（測試都注入了時鐘所以沒發現）→ 改用 `as_of()`，新增「不注入時鐘」的測試。
- 花費控制：`edit`（會呼叫評審模型）、`PUT …/jd`、`POST …/accept-requirements` 原本都沒經過預算 → 全部經過 `prepare.reserved`（預估、確認門檻、超額 402、結束一律釋放）；`rewrite`／`edit` 在保留額度**之前**先檢查版本是否可操作，被拒絕的請求不再佔用「今天第 N 次」。
- 估算不是真正的上限 → 加上**執行期硬上限**：每次模型呼叫（草稿、驗證）前檢查這次動作已花的錢是否超過保留額度，超過就停止（`failed`；編輯時則保留草稿、標示 budget 阻擋、不能核准）。這比把最壞情況估到數十次呼叫更貼近實際；估算數字本身仍是暫定值，P5b-3 以實測校正。CLI 的 `resume generate` 不受此限（使用者自己在終端機執行），這點已知。
- 執行中的準備被第二個 `POST prepare` 貼了新 JD 而被改掉 → 先檢查「執行中」再寫入 JD。
- `get_embedder()` 失敗留下卡住的執行與保留額度 → 先取得 embedder 再開始。
- 補上兩個未被抓到的變異（rewrite 釋放額度、rewrite 需要確認）的測試。
- 已知限制：重複貼同一份 JD（不花錢）也會佔用一次「今天第 N 次」的計數。


## 投遞紀錄（Applied history）

起因：使用者想回頭查「當初投這個職缺時，AI 給了幾分？」。分數會隨重新評估而改變，所以標記「已投遞」的當下把分數**凍結**成一份副本。
- migration `0011_application_score`：`application.score_at_apply`（初篩分數、適配度評估的分數／建議／模型／評估時間、是否用到私人條目）。重新標記（改回未投遞再投遞）會重新凍結；只改日期或備註不會。標記已投遞時若沒指定履歷，預設連到該職缺最新的 approved 快照。
- API：`GET /api/applications`（投遞紀錄，新到舊）、`GET /api/jobs/{id}/application`；demo 模式下，以私人條目產生的評估分數不顯示（`assessment_withheld`）。
- 前端：導覽新增「投遞紀錄」（`#/applied`），每筆顯示當時的適配度評估與初篩分數、建議、模型、評估日期、使用的履歷快照與備註；候選清單新增「標記已投遞／改回未投遞」與已投遞標記。
- 尚未做：履歷快照的下載連結（P7-8）；投遞紀錄裡目前只顯示快照編號。


## P7-6 ~ P7-9 前端（接上 P4、P5 的 API）

- **候選清單**：每列依狀態顯示下一步（準備投遞／重試準備／預覽並核准／看快照與下載）與進度標記；沒有可用 key 時「準備投遞」停用並說明原因（讀 `resume_generation` 的能力狀態）；「匯出全部（zip）」（沒有快照時明確說明）；已投遞標記與標記表單（見上一節）。
- **PrepareDrawer（P7-7）**：貼完整 JD、步驟進度輪詢、超過確認門檻時顯示預估成本並要求勾選確認、超過每日上限時說明沒有開始（沒有繞過的按鈕）、失敗時顯示失敗步驟與原因並「從失敗的那一步重試」、需求待審時「確認需求並繼續」；對話框有焦點管理（進入、Tab 循環、Esc、關閉後還原）。**開始前看不到預估**：後端只在被擋或開始後回傳預估，沒有「試算」端點；設計稿在開始前就顯示預估，這是與視覺稿的偏離，若要與稿一致需要新增試算端點。
- **ResumeReview（P7-8）**：PDF 預覽（以 `fetch`＋`Authorization` 取得 blob 再顯示）、驗證報告（阻擋與提醒）、每一句與其來源條目 id、編輯表單（標語、技能、每一句；儲存後重新檢查）、要求重寫（含確認門檻）、核准並產生快照（有阻擋時停用）、核准後下載 PDF／DOCX／來源紀錄（blob 下載，檔名取自 `Content-Disposition`）、版本列表。測試確認 token 只在 header，不在網址或連結。
- **Token（F16）**：API 回 401 時顯示輸入欄；token 只存在 `sessionStorage`（分頁關閉即消失）。
- 與視覺稿的偏離／簡化：履歷上的「點句子看來源、點來源看句子」互動改為「每一句下方列出來源 id」（API 目前不回傳條目內文）；沒有逐句高亮的 HTML 預覽，預覽就是實際的 PDF。
- 驗證：187 個前端測試、真實瀏覽器在 1280 與 390 px 無水平溢出。
- 仍未做：P7-11（Playwright e2e 與 CI job）、P7-12（iOS Safari 真機）。


### P7-6 ~ P7-9 獨立驗證後的修正

驗證 agent 判定 NEEDS WORK（無 Critical、3 High、多個 Medium），已處理並補測試：
- High：輪詢在一次失敗後永遠停止 → 失敗後以退避方式（最多 8 倍間隔）重試，成功後清除錯誤；關閉抽屜即停止。
- High：標記已投遞的「今天」用 UTC 日期（台北凌晨 00:00 到 08:00 會是昨天，西半球傍晚則會被伺服器拒絕為未來日期）→ 改用本機日期；伺服器的 422 原因顯示在表單裡。
- High：測試缺口 → 補上編輯確認、需求確認、重試不帶確認、日期送出內容、焦點循環與還原、`approving` 橫幅、blob 釋放、輪詢失敗與卸載、時區的測試；對 11 個變異全部能抓到 10 個，剩下的「同意狀態沿用」是多餘的第二道防線（成功後本來就會清除）。
- Medium：關閉抽屜後原按鈕已被「預覽並核准」取代，焦點掉到 body → 退回主內容區；需求待審時被要求確認的是「確認需求」卻去呼叫「開始」→ 確認按鈕依被拒絕的動作重做，且同意勾選每次被擋都重置；`already_running` 後讀取進度失敗會無聲 → 顯示錯誤；`working`／無內容的履歷頁沒有任何說明 → 加說明；核准成功後版本列表讀取失敗被誤報為核准失敗 → 分開處理；核准頁的 key 加入職缺編號。
- P7-6 驗收的「依分數篩選」原本沒做 → 候選清單加「最低分數」。
- 設計偏離：`docs/design/APPROVAL.md` 的偏離紀錄已更新（候選清單沒有詳情面板與今天／全部切換、導覽、抽屜沒有開始前的預估、核准頁的來源互動）。
- 驗證 agent 沒有做真實瀏覽器的版面、觸控目標、深色模式與減少動態檢查；我另外用真實瀏覽器看過核准頁在 1280 與 390 px 無水平溢出，其餘（觸控目標、深色模式、減少動態）仍未檢查，待 P7-11 與 P7-12。


### 試算端點（開始前就看到預估）

- 後端：`GET /api/jobs/{id}/prepare/estimate`（唯讀，不保留額度、不加鎖）回傳會執行的步驟、預估金額與 token、「若現在開始會得到什麼答案」（ok／needs_confirmation／over_budget）、今天第幾筆、今日已用與上限。數字與 `POST …/prepare` 實際保留的完全相同（測試比對）；重試時只算剩下的步驟。新增 `budget.check`（`reserve` 的唯讀預測）與 `budget.estimate_tokens`。
- 前端：抽屜在開始前顯示金額、token、今日已用條；已達確認門檻時開始前就要勾選「這是第 N 筆」；預估超過上限時按鈕停用並說明剩多少；試算失敗時退回原本的「被後端擋下才顯示」流程。
- 這只是預測：兩次請求之間若有別的執行開始，真正開始時後端仍會重新決定（保留與上限的檢查沒有改變）。
- 估算的 token 與金額仍是暫定值，P5b-3 以實測校正。


## P5b 真實 API 實測（2026-12-15；使用者同意，上限 US$5，實際花費 US$4.35）

方法：`scripts/measure_flow.py`。拋棄式資料庫、**只用 demo 經歷（seed/demo）與虛構的 JD**（demo 模式，沒有任何私人資料送出）、真實 embedder、真實 Typst；腳本代替「人」按核准。每次呼叫都記入 `llm_call`，達上限即停。5 份 JD：`backend_en`、`backend_zh`、`ai_engineer`、`platform_en`（本次新增）、`injection`。key 只從環境變數讀取，沒有寫入任何檔案或輸出。評審必須是另一個模型；使用者只有 Anthropic key，所以評審也是 Anthropic 的另一個型號，系統會在每份驗證報告註明「與生成模型同一家」。

### 量測先找到的問題（都已修，各有測試）
1. **模型看不到自己上一版草稿**：修訂與版面重試每次都是重新生成，「再加 11 行」毫無意義 → 重試時把 `previous_draft` 放進輸入。
2. **版面回饋太空泛**：現在告訴模型實際留白比例、約差幾行、**還沒用到的條目 id**；原本只給前 24 條，現在給全部（最多 60 條，約多幾千輸入 token）。
3. **修訂回合思考到爆**：medium effort 的修訂把 8,000 個輸出 token 全花在數行數 → 修訂與版面重試改 `low` effort，上限 12,000；新增 `resume_draft` 到 `test_llm_budgets`（它原本不在清單裡，正是這個缺口造成截斷）。
4. **語言混用**：英文職缺、部分中文條目 → 模型寫了中文句子，評審用英文改寫而被「陳述涵蓋度」擋下 → 提示詞規定「依職缺語言寫」，評審提示詞規定「陳述用該句的語言」。
5. **草稿超出內容限制**（8 句／27 個技能／7 個條目）：限制只在後處理才檢查 → 草稿 schema 與 `ResumeContent` 限制一致，並寫進提示詞；格式錯誤的原因會回饋給模型。
6. **驗證器誤判**：「從 30 分鐘降到 5 分鐘」被擋，因為來源句「from 30 to 5 minutes」只在 5 後面寫單位，而 metric 名稱 `mttd_minutes` 的單位提示在文字找得到該數字時被忽略 → 兩種說法都算（方向是更寬但仍要求同數值同單位，有測試：小時、錯誤數值仍被擋）。

### 結果（誠實版：分成修正前後，不是同一版程式的通過率）
**Sonnet 寫、Haiku 評審**
| 階段 | JD | 結果 | 修訂／版面重試 | 成本 |
|---|---|---|---|---|
| 第一次跑滿 5 份（修正前） | 5 份 | **1/5 通過**（只有 injection） | — | $0.21 到 $0.34 一份 |
| 修正後重跑 4 份 | backend_en | 通過並核准 | 1／2 | $0.246 |
| | ai_engineer | 通過並核准 | 0／2 | $0.172 |
| | platform_en | 通過並核准 | 0／2 | $0.189 |
| | backend_zh | **失敗**（`numbers_grounded` 擋下「從 30 分鐘降到 5 分鐘」） | 3／0 | $0.180 |

- **修正後的流程：3/4（75%）**；injection 只在修正前跑過（通過，$0.212），**修正後沒有重跑**。最終版本（驗證器修正、最後的提示詞調整）**沒有在任何 JD 上端對端跑過**。上一版寫的「4/5 = 80%」混合了不同版本的程式，已撤回。
- backend_zh 的失敗原因：用真實資料重現的驗證器誤判（來源寫「from 30 to 5 minutes」，單位只在 5 後面）。**修法在量測之後才做，沒有用真實模型重跑確認**。這次失敗中四次草稿的 token 數完全相同（輸出 1,424 × 4），三次修訂花了 $0.18 卻沒有任何改變：草稿本身沒錯、驗證器擋錯了，模型的回饋機制無從修起。也就是說 `previous_draft` 在這個案例沒有幫助，只是因為問題不在草稿。

**Opus 寫、Sonnet 評審**（注意：評審是 Sonnet，Sonnet 組的評審是 Haiku，**兩組不是同條件比較**）
| JD | 結果 | 修訂／版面重試 | 成本 |
|---|---|---|---|
| backend_en | 通過並核准 | 1／1 | $0.527 |
| ai_engineer | 通過並核准 | 0／1 | $0.378 |

- Opus 只跑了 2 份（額度），平均 $0.45；在這兩份上成本是 Sonnet 組的 2.14 與 2.20 倍。
- **這個樣本無法回答「Sonnet 是否比 Opus 差超過 10 個百分點」**：共同的 2 份兩邊都通過，其餘 3 份 Opus 沒有資料，且 Sonnet 組的 3/4 對 Opus 的 2/2 又是不同評審。AC32 的完整並排比較**沒有完成**，README 的「換回 Opus」待辦因此既不成立也不否定。
- 每個成功的案例都需要 1 到 2 次版面重試（demo 資料只有約 41 筆條目，要把條目寫成完整句子才填得滿一頁）。
- 每個成功的案例共呼叫模型 **15 到 22 次**（Sonnet 組：22、15、18；injection 17；Opus 組：14 與 10）。上一版寫的「11 到 14 次」是只看到較早探測的數字，已更正。
- 單次呼叫平均：解析 輸入 2.2k／輸出 0.6k；逐條評估 輸入 6.1k 到 7.6k／輸出 0.7k 到 1.0k（Opus 1.5k）；摘要 1.7k／0.3k；草稿 輸入 8.2k 到 9.7k／輸出 1.2k 到 2.2k（修正前一次失敗的草稿達 4.5k）；評審 輸入 3.4k／輸出 1.7k。

### 預算校正（P5b-3）
- `services/budget.py` 的步驟估算由「暫定」改為實測（解析輸入因真實 JD 較長而取較大值）；最壞情況估算：Sonnet 寫＋Haiku 評審 **US$0.41**（實際約 0.2），Opus 寫＋Sonnet 評審 **US$1.11**（實際約 0.45）。估算約為實際的 2 倍（Sonnet 組）與 2.5 倍（Opus 組），且每次執行用到保留額度即停止，所以是「會被執行的上限」；注意 `resume_draft` 的 `max_calls=6` 沒有計入每個節點內的格式重試（最多再 2 倍），真正的上限靠執行期的花費檢查。
- `test_llm_budgets`：Sonnet 的數字改為實測（parse_jd 62、fit_judge 105、fit_summary 360、resume_draft 120 token／單位），不再是 Opus 的複本。
- **預設值維持** `JOBAGENT_DAILY_LLM_BUDGET_USD=3`、`JOBAGENT_PREPARE_CONFIRM_AFTER=3`：以預設的 Sonnet 組合，每筆最壞估 $0.41，$3 約可準備 7 筆；實際約 $0.2，約 14 筆；第 4 筆起需要確認。使用 Opus 的人每筆最壞估 $1.11，約 2 到 3 筆就會碰到上限，README 要寫（P10）。
- 評審與生成同一家（都是 Anthropic）時，所有報告會附一則提醒；建議有其他廠商 key 的人設定 `JOBAGENT_JUDGE_MODEL` 為另一家的模型。

### 未完成／已知
- backend_zh 修正後、以及 injection、platform、zh 在 Opus 組都沒有重新或補跑（額度）。
- 沒有量測「同一份 JD 重複執行」的變異；單次結果受模型隨機性影響。
- 草稿品質（文筆、是否切題）沒有人工評分，只量了「通過所有檢查」。


### P5b 獨立驗證後的修正

驗證 agent 判定 NEEDS WORK，已處理：
- **High：驗證器放寬過頭。** 我加的「metric 名稱的單位提示」在文字已寫出該數字時，會讓名為 `latency_p99` 的 metric 為「30 小時／30 秒／30 ms」作保，讓 `cost_usd` 為「$12」作保（原本都會被擋）。現在只在這個形狀才借用單位：metric 的單位是有明確秒數的時間單位、文字把該數字寫成沒有單位的數字、且同一個 metric 的另一個值在文字裡寫了那個單位（即「from 30 to 5 minutes」配 `mttd_minutes: [30, 5]`）。新測試涵蓋小時、秒、毫秒、貨幣、沒有同伴的單值 metric，並確認原本的中文寫法仍可通過。
- **Medium：「要求重寫」也被降成 low effort 並看到舊草稿。** 現在重寫是完整思考（狀態旗標 `rewriting`），仍會看到上一版（讓「請以績效開頭」這類備註可用）；有測試固定「首稿 medium、版面重試 low、人要求的重寫 medium」。
- **Medium：測量腳本的安全邊際。** 原本固定 $0.4，Opus 一份的保留額度約 $1.1 可能超出上限；現在邊際取「該組合最壞估算 × 0.6」；腳本結束時刪除自己建立的 `p5b_` 資料庫（`--keep-db` 可保留）。
- 預算測試原本只檢查「上限 ≥ 每單位 × 單位數 × 餘裕」，數字可以隨便調小：新增「不得低於實測值」的下限測試與 `FLOW_STEPS` 的下限與總額範圍測試；補上「未使用條目回饋」、「格式錯誤回饋」、「effort 規則」的測試。
- 驗證 agent 指出仍未被測試抓到的：提示詞裡的語言規則（沒有任何測試讀提示詞；要驗證只能用真實模型）、`MAX_ITEMS_SHOWN`、`MAX_TOKENS` 上限值本身。這些在這一輪沒有處理。
- 已知：`MAX_ITEMS_SHOWN` 由 24 提高到 60，非 demo 模式下每次呼叫會送出更多（公開與私人）條目給 API；這是設計上的取捨，README 要寫明（P10）。
- tasks.md 的 P5b-2、P5b-3 改為未完成並註明缺什麼。P5b-1 維持完成：量測紀錄存在、Sonnet 數字進了測試、最終版本的執行沒有被截斷的呼叫（探測中有一次被截斷，已是修正的原因）、總花費在上限內。


## P8 MCP（分支 `task/p8-mcp`）

- P8-1：官方 SDK `mcp 2.3.0`（v2 的 API 是 `MCPServer`，不是 v1 的 `FastMCP`）；`mcp/server.py`（只有 stdio）、`mcp/tools.py`、指令 `jobagent mcp`。SDK 只允許在 `jobagent.mcp` 匯入（新的 import-linter 契約），指令延遲載入它（`import jobagent.cli.main` 不會載入 `mcp`，有測試）。
- P8-2：`services/gaps.py`：以每個職缺最新的評估聚合 `requirement_match`（各判定與各類別的數量、被最多職缺漏掉的需求）；location 與 visa 不計分；demo 模式排除以私人條目做的評估。純函式 `aggregate` 的單元測試用已知資料，SQL 另有整合測試。
- P8-3：九個工具，全部經 `services`；有副作用的在描述裡以 `WRITES:` 列出寫入的表，並帶 MCP annotation（讀取類 `readOnlyHint`，其餘 `destructiveHint=false`）；會花 token 的另標 `SPENDS model tokens`。每個工具有輸入與輸出 JSON schema。
  - 會呼叫模型的工具（`parse_job`、`evaluate_fit`、`generate_resume`）走和網頁一樣的每日預算：需要確認時回傳預估金額並要求以 `confirm=true` 再呼叫；超額直接拒絕；執行期花費不會超過保留額度。
  - 錯誤一律轉成簡短訊息（沒有金鑰、路徑、主機名；未預期的錯誤只報型別）。
- **量測 MCP 時發現並修正的預算計數問題**：「第 N 筆」原本是數保留額度的次數，但一個職缺在 MCP 要走解析、評估、履歷三個工具，一筆被算成三筆。改為數「不同的職缺」，且對今天已計入的職缺做更多事（編輯、重寫、MCP 的下一個工具）不再要求新的確認（仍受每日上限約束）。這也修掉網頁端重複貼 JD、編輯、重寫會灌水計數的舊問題（P5 驗證曾指出）。取捨：同一個職缺上的連續重寫不再逐次要求確認，只受每日上限限制。
- P8-4：測試啟動真實的 `jobagent mcp` 程序（stdio），確認它可以列出九個工具、呼叫 `gap_report`，且沒有任何 LISTEN 的 socket，唯一的連線是連到資料庫。
- P8-5：啟用 P0a-7 預留的跳過測試；demo 模式下所有工具的回答都不含 `sal-private-review`，同一查詢在非 demo 模式找得到它（所以測試不會因為沒資料而通過）。
- P8-6：`docs/mcp.md`（Claude Code、Claude Desktop、`docker compose run --rm -T app jobagent mcp` 的設定，工具表、預算、隱私、錯誤）；`docker compose` 指令已實測可連線並列出九個工具；附真實的 stdio 對話紀錄（只用 demo 資料）。**未完成：Claude Code 實際呼叫兩個工具的截圖**（需要使用者自己的 Claude Code 工作階段）。
- 取捨：計畫提到選配的 `JOBAGENT_MCP_ENABLED`，沒有做：啟動這個指令本身就是明確的啟用，且 stdio 沒有對外的面。
- 已知：`ingest_job_alerts` 的整合測試用替身（真實匯入需要 Gmail 權杖）；`generate_resume` 與 `approve_resume` 的端對端測試用腳本化模型與真實 Typst。


### P8 獨立驗證後的修正

驗證 agent 判定 NEEDS WORK（0 Critical、5 High、數個 Medium），已處理並補測試（對 10 個變異全部能抓到）：
- **High：`parse_job` 悄悄覆蓋既有職缺的 JD**（以公司與職稱模糊比對到既有的職缺，連已被略過的都會被重解）→ 有不同的 JD 時必須傳 `replace_jd=true` 才會覆蓋；已略過（dismissed）的職缺拒絕。
- **High：MCP 略過網頁流程的「須先加入候選」** → `evaluate_fit`、`generate_resume` 要求已是候選（`parse_job` 把你指名的職缺變成候選；略過的不會自動復原）。
- **High：被拒絕的 `parse_job` 仍留下空職缺** → 建立後若被拒絕（預算、確認、其他錯誤）就刪除自己剛建立的空職缺；並用 advisory lock 修掉同時建立的競態（原本 8 個併發出現 3 個不同 id）。
- 前置條件失敗（未解析就評估、沒有評估就產生履歷）會在**保留額度之前**被拒絕，不再把一個什麼都沒做的職缺算成「今天已準備」。
- **High：`ingest_job_alerts` 沒有預算也沒有併發保護** → 與網頁相同的鎖（同一時間只有一個匯入，與排程、網頁按鈕共用），今天預算用完即拒絕；仍不是逐次保留（篩選理由用小模型，約幾分錢），文件明說。Gmail 的錯誤改回報安全的原因而不是 `unexpected error (GmailError)`。
- 單一職缺上的重複工作只受每日上限限制（取捨，已記錄）。
- Medium：`approve_resume` 對不能核准的草稿原本回傳「成功形狀」的結果 → 改為錯誤並附原因；資料庫拒絕某個值（過大的 id、NUL 字元）不再被說成「資料庫無法使用」；`jobagent mcp` 在資料庫連不上或設定錯誤時只印一行 `Error:`（沒有 traceback，沒有連線字串）；描述補上實際寫入的 `llm_call`、`budget_reservation`、checkpoint 表、檔案、覆蓋 JD 與需求、`log_application` 回到 `preparing` 會清除日期與凍結的分數，`approve_resume` 標示 `IRREVERSIBLE`。
- 文件更正：`.env` 的說法（程式不會自己載入 `.env`；用客戶端的 `env` 或 `uv run --env-file .env`）、Docker 指令需要先啟動 embedder、錯誤訊息的承諾（SDK 自己的參數驗證訊息會引用客戶端送來的值）、ingest 不是逐次預算。
- 驗證 agent 指出但原本測試抓不到的變異現在都抓得到：缺口統計的 demo／私人評估過濾、每個職缺只取最新評估、`evaluate_fit` 的預算、`generate_resume` 的花費上限、`safe` 的包裝、描述裡的表名、`idempotentHint`、`list_daily_jobs` 的 `include_filtered` 與「不寫入」、手動職缺的候選狀態。「P8-5 只涵蓋搜尋」的缺口補上：缺口統計在 demo 模式排除以私人條目做的評估（有植入私人評估的測試）。
- 缺口統計 SQL 的整合測試原本只有單一評估與 `used_private=false`，與 progress 裡「另有整合測試」的說法不符，已補上多筆評估與私人評估。

## P9 部署腳本（分支 `task/p9-deploy`，已驗證並併入 `main`）

- P9-1：`scripts/setup.sh` 與 `scripts/lib/{common,preflight,env,gmail,start}.sh`；macOS 內建 bash 3.2 可執行（測試參數化 `/bin/bash` 與 PATH 上的 bash；這台機器的 PATH bash 就是 `/bin/bash` 3.2，所以**較新版 bash 未實際測過**）；前置檢查：Docker 是否安裝與運行、Compose v2、Docker 記憶體（< 5 GiB 停止、< 6 GiB 警告）、磁碟（< 10 GiB 停止）、三個埠（該專案自己的容器占用不算）。shellcheck 通過，`ci.sh` 的 lint 納入 `scripts/lib/*.sh`。
- P9-2：`.env` 只補缺少或空白的鍵、不覆寫（包含使用者手改的值）、密碼與 token 用 `/dev/urandom` 產生、API key 以隱藏輸入、先寫暫存檔再以一次 `mv` 取代、`chmod 600`；沒有新內容時連檔案都不重寫（時間戳不變）；Ctrl-C 與中途失敗不留暫存檔（有 pty 測試）。
- P9-3（P9 當時部分完成，P2 已補齊）：非互動模式（`--yes`、無終端機時自動、`JOBAGENT_SETUP_*`）已完成。**輕量／完整 embedding 模式的選擇還沒做**：它依賴 P2（embedding 雙模式），P2 完成後在 `env_configure` 加一題。
- P9-4：`jobagent gmail auth --host --port --no-browser`（`run_auth_flow` 對應；Google 一律導回 `localhost`，容器內用 `0.0.0.0` 加固定埠）；新增 `jobagent gmail check` 檢查 token 只有 `gmail.readonly`（授權後與腳本都會執行）。
- P9-5：腳本串接 Gmail、`docker compose up -d --build --wait`、`config check`、印出網址與管理指令（真實執行紀錄見本節最後）。
- P9-6：授權失敗（埠被占用、容器內登入沒完成）時印出三種備援（容器重試、主機上授權、在別台授權後把 token 放進 `data/`），並有測試走過「token 後來放進 `data/` 再重跑」。注意：這台開發機的 8765 埠剛好被另一個專案的程序占用，所以「埠被占用就改走備援」這條路徑在真實環境也被觸發過。
- P9-7：`tests/scripts/`（38 個測試；偏離計畫：不是「乾淨容器」，而是主機上假的 `docker` 記錄指令，真實 Docker 只在下面的端對端執行用到）：全新、重跑不變、手改值保留且只補缺口、`data/` 不被動、缺 Docker／沒執行／Compose 太舊／記憶體不足（可覆寫）／埠被占用（環境變數與 `.env` 兩處）／健康檢查失敗、Ctrl-C（乾淨與重跑兩種）、隱藏輸入不回顯、秘密不出現在輸出與 docker 指令、特殊字元的 key 原樣保存、Gmail 的四種情況。
- `docs/setup.md`：使用說明、變數、Gmail 步驟與備援、清理、疑難排解。
- 發現並修掉的問題：`env_get` 在 `.env` 被換上之後還去讀已不存在的暫存檔，導致換上後的埠設定讀不到（測試抓到）。
- P9-5/P9-8 真實執行（隔離：`COMPOSE_PROJECT_NAME=p9trial`、自己的 volume 與埠，無 Gmail、無 Anthropic key）：乾淨複本（無 `.env`、無 `data/`）→ `scripts/setup.sh --yes` 160 秒全部服務 healthy、`config check` 通過、網頁 `/api/healthz` 200；再跑一次 6 秒、`.env` 不變。映像層有快取，**首次在全新機器要另加映像與 2.3 GB 模型下載時間（未實測，文件寫 5–15 分鐘為估計）**。Gmail 真實授權路徑未實測（需使用者的 OAuth 用戶端）；只有假 docker 的測試涵蓋。
- 事故：第一次端對端誤用寫死的專案名 `jobagent`，換掉了使用者本機執行中的容器（資料未遺失，已備份、已還原、資料庫自動升到 0011）。已加 `preflight_project_clash` 與測試，並存入記憶。

### P9 獨立驗證（Opus，提交前）與處理

驗證者（不同模型）回報後我修正：
- 專案衝突守衛會抓到「最後一個」專案而不是名稱完全相符者（`--filter` 是子字串比對）→ 改為逐筆解析、比對 `"Name":"<name>"`；名稱也讀 `.env` 的 `COMPOSE_PROJECT_NAME`；建議的處置改為寫進該資料夾自己的 `.env`（一次性環境變數會讓後續 `docker compose down` 落到原專案）。有測試（完全相符、`.env` 名稱、列表失敗不擋）。
- 以 `JOBAGENT_SETUP_GMAIL_CLIENT_SECRET` 給 `data/` 之外的路徑容器看不到 → 複製進資料夾；`JOBAGENT_HOST_DATA_DIR` 不是 `./data` 時也跟著走。
- 「不改既有值」的例外（`change-me` 佔位字串）寫進文件，且若同名資料庫 volume 已存在就停下來（新密碼會把 app 鎖在外面）。
- `gmail check` 失敗不再一律說「token 無效、請刪除」；顯示原因、說明何時才該刪。
- 記憶體門檻改以 Docker 實際回報值（約設定的 97%）：5 GiB 設定通過並警告、4 GiB 設定停止；有邊界測試。
- Ctrl-C 的訊息依 `.env` 是否已寫入而不同；`.env.setup.*` 加進 `.gitignore`；`umask` 在寫完 `.env` 後還原；`token_scopes` 文件字串更正。
- 文件更正：埠檢查在 `.env` 寫入之後；腳本會在 `data/` 寫入 token（及複製的客戶端檔）；補上專案名稱守衛的說明。
- 第二輪驗證（Opus）再提出的 4 項已修：volume 守衛訊息補上「可能是第二份複本」與 `change-me` 視同未設定、`data/` 內非 `client_secret*.json` 命名的客戶端檔也會複製、小於 1 GiB 的顯示補零。**未處理**：部分提示文字固定寫 `data/`（`JOBAGENT_HOST_DATA_DIR` 改掉時略有出入）。
- 已知未處理：匯出空的埠變數（`WEB_HOST_PORT=`）時 Compose 用預設 8080、腳本改讀 `.env`（僅影響完成訊息與埠預檢，極端情況）；Ctrl-C 於 Gmail 登入中的路徑只有手動推理、沒有 pty 測試。

## P2 Embedding 雙模式（分支 `task/p2-embedding`）

- P2-1：`embedder_service` 在載入時以一次探測讀出維度；`/healthz` 回報 `model、revision、dim、passage_prefix`；`/embed` 依 `kind`（query／document）加上設定的前綴；`max_seq_length` 不超過模型本身上限（e5-small 為 512，原本寫死 1024 會讓長文字回 500，由真實模型實測抓到）。
- P2-2：migration **`0012_embedding_meta`**（計畫寫 0009，編號順延）。欄位改為不固定維度的 `vector`，HNSW 建在 `embedding::vector(N)` 表達式上，查詢用同樣的轉型。`embedding_meta` 比計畫多記 `passage_prefix`（前綴改了，向量也不相容）。有「0011 有資料 → 升級後排序不變 → 降版」的測試。
- P2-3、P2-4：`retrieval/compat.py` 在每次檢索與寫入前比對；不符丟 `EmbeddingMismatchError`，API 回 503 `embedding_mismatch`、MCP 回 ToolError、CLI 非零結束，都指向 rebuild 指令；api／worker／mcp 啟動時記錄 log。沒有任何向量時自動採用當前模型。
- P2-5：`jobagent embeddings status`／`rebuild --confirm`，單一交易；建索引前以 `ALTER COLUMN ... USING NULL` 重寫表（原因見下）。
- P2-6：輕量模式為 `intfloat/multilingual-e5-small`（固定 commit、MIT、384 維），記憶體上限 1536m。**模型選擇是暫定的**：計畫要由 P3 的評估集決定，兩種模式的檢索品質尚未比較。
- P9-3：`env_configure` 加入 full／light 選項（`JOBAGENT_SETUP_EMBEDDING_MODE`），輕量模式另有較低的記憶體門檻。
- 真實模型端對端（隔離專案 `p2trial`，60 筆）：完整匯入 → 換輕量（拒絕）→ 重算 → 換回完整 → 重算，皆成功。記憶體（Apple Silicon、Docker Desktop 單機量測）：輕量閒置約 0.9 GiB，最大批次峰值 1.43 GiB（上限 1.5 GiB，連跑 6 輪未成長、未 OOM，**餘裕不大**）；完整模式閒置 1～2.1 GiB，峰值未量。

### P2 獨立驗證（Opus，提交前）與處理

- **阻擋性缺陷（已修）**：資料超過 3 筆時，換維度的 rebuild 一定失敗（同一交易內建索引會對被取代的舊列版本做轉型）。原測試與第一次真實試跑都只用 2 筆，所以沒抓到。已補 4 筆與 60 筆、雙向的測試。
- 其他已修：`.env.example` 照抄會載到 BGE 的 revision、搜尋時跨 HTTP 呼叫持有表鎖、匯入與搜尋中途換模型未擋下、超過 2000 維丟原始例外、缺 API／MCP／CLI 出口測試。複查結論：可提交。
- 未處理：只剩產履歷步驟時 API 仍做模型檢查；`config check --features` 與首頁不顯示模型不符；每次搜尋多幾次 `/healthz`；worker 路徑只有程式閱讀、無測試；rebuild 沒有 `lock_timeout`（閒置交易會讓它一直等）；Docker 記憶體小於約 5 GiB 時腳本在提問前就停下（需用環境變數指定 light）。


### P2 後續修正（分支 `task/p2-followup`）

- **流程缺失**：P2（`5878557`）推上 `main` 前只驗了後端；前端只跑自動化檢查，沒有瀏覽器操作，也沒有請獨立 agent 看。之後每階段提交前，前後端都要驗。
- 前端：模型不符時準備投遞面板只顯示「請稍後再試」→ 改為指出 `embeddings rebuild --confirm`（瀏覽器重現與複驗、單元測試）。
- CI：`test_ctrl_c_during_a_rerun_keeps_the_old_env_file_whole` 在 runner 上卡住。推測是訊號落在提示印出與 `read` 之間（本機與驗證者都無法重現），測試改為稍等再送。
- 驗證（Opus，含前端）：可提交。未處理：背景步驟中途發生模型不符或 embedder 中斷時，面板顯示 `unexpected error (類別名)`；`index.html` 沒有 `Cache-Control`，升級後瀏覽器可能沿用舊前端（P2 之前就如此）；accept-requirements 的不符路徑無前端測試；履歷預覽與核准頁未在瀏覽器測（需付費產生履歷）。

## P3 檢索評估

- `core/metrics.py`、`seed/evals/retrieval.yaml`（30 題、8 題型、含 hold-out）、`eval/runners/retrieval.py`、
  `jobagent eval retrieval`、`docs/retrieval-eval.md`、兩份 baseline、`.github/workflows/eval.yml`。
- 拋棄式資料庫與單路查詢放在 `services/evaluation.py`（eval 依 import-linter 只能依賴 services 與 core）。
- 輕量模型維持 `multilingual-e5-small`（比較與理由見 `docs/retrieval-eval.md`）。
- **評估抓到的缺陷：** 初篩的相似度上下限是照 BGE-M3 定的；E5 的相似度都在 0.8 以上，輕量模式下每個職缺的
  相關度都會是滿分。改為依模型取值（`core/screening.py`）。E5 的值由 16 個職稱在 demo 資料上與 BGE-M3
  線性對應得出（那 16 題 r = 0.95；驗證者另找 16 個職稱只有 r = 0.66，中文更差），沒有用真實資料校正。
  沒有重新初篩的指令。已在輕量模式下做過的初篩不會自動重算。
- 輕量對完整的 Recall@10 比值 0.906／0.913 = 99%（門檻 90%）。
- `jobagent eval retrieval` 沒有 `--mode`：模型由執行中的 embedder 決定，報告會標明。
- 與 plan 的差異：`eval.yml` 沒有快取模型（每次下載）；workflow 尚未在 GitHub 上實際執行過。
- 驗證者的其他建議（未做）：洩漏斷言只檢查四題指定的 id；被強制結束時可能留下 `jobagent_eval_*` 資料庫。
  `tests/scripts/test_setup.py` 的 Ctrl-C 測試在本機仍偶爾失敗。

## P7-11 瀏覽器端對端測試

- `frontend/e2e/`（Playwright，api 以假資料回應）：卡片、清單、候選、投遞紀錄四個畫面在 360／1280 px 檢查
  左右溢出與標題被裁切；三個滑動方向與短拖曳（手機用真實觸控事件）；手機導覽列一排。
  `scripts/ci.sh e2e` 與 `ci.yml` 獨立 job。
- **抓到並修正：** 很長且無空格的公司名／職稱，在四個畫面都會撐寬版面或被裁掉（`body` 加
  `overflow-wrap: anywhere`）；手機底部導覽列有三個分頁卻只排兩欄，「投遞紀錄」掉到第二排。
- 不在範圍：履歷核准頁與準備投遞抽屜沒有 e2e；截圖只附在報告裡，不做像素比對。

## P10-1～P10-6 文件

- README 重寫；`docs/architecture.md`、`gmail-oauth.md`、`cost.md`、`images/deck.png`（示意資料、api 為假資料）；
  `LICENSE`、`THIRD_PARTY_NOTICES.md`、`SECURITY.md`；`scripts/check_env_table.py` 併入 `ci.sh checks`。
- 需要使用者確認：`SECURITY.md` 寫的回報管道是 GitHub 的私下回報，公開 repo 時要在設定中開啟；
  英文停用字表抄自 PostgreSQL 的 `english.stop`（`terms.py` 有記載，內容與固定版本映像中的原檔
  逐字相同）；先前寫的「沒有紀錄」是寫授權清單時沒有查程式造成的錯誤，已更正。
- P3-8：`eval.yml` 已於 2026-12-28 在 GitHub 上跑過，完整與輕量兩個 job 都通過（run 52213837918）。
- 驗證者發現約 12 個環境變數不會由 compose 傳進容器；README 已標示，沒有改 compose。
- 仍待使用者：P10-10（換 API key）、P10-11（公開推送）。P10-7～P10-9（歷史中的個資處理與最終稽核）未做。

## P5b-2／P5b-3 最終版本完整重跑（2026-12-28；使用者核准上限 US$6，實際 US$2.86）

同一版程式、同一個 embedder（`bge-m3`）、**兩組用同一個評審（Haiku）**，5 份虛構 JD 各跑一次，只用 demo 經歷。

| JD | Sonnet：結果／成本／呼叫數 | Opus：結果／成本／呼叫數 |
|---|---|---|
| backend_en | 核准／$0.120／11 | 核准／$0.350／15 |
| backend_zh | 失敗（版面）／$0.282／26 | 失敗（保留額度用完）／$0.687／25 |
| ai_engineer | 核准／$0.133／12 | 核准／$0.414／16 |
| platform_en | 核准／$0.185／17 | 核准／$0.232／10 |
| injection | 核准／$0.098／11 | 失敗（評審涵蓋度）／$0.364／15 |
| 合計 | **4/5，$0.82** | **3/5，$2.05** |

- `backend_zh` 兩組都沒過：Sonnet 重試 3 次後頁面下方仍留白 30%（上限 12%）；Opus 在版面重試中把「履歷步驟」的額度（約 $0.56，整筆估 $0.80 的一部分）用完；整筆花費 $0.69。
  上次的驗證器誤判沒有再出現。中文職缺填不滿一頁是目前最明顯的弱點，demo 經歷量少是可能原因，沒有驗證。
- Opus 的 injection：修訂 3 次後，評審拆出的陳述仍沒有涵蓋整句條目（涵蓋度檢查擋下）。
- 核准的履歷只代表通過所有檢查，文筆與切題程度沒有人工評分；injection 那份的內容也沒有人工檢視。
- 「Sonnet 通過率比 Opus 低超過 10 個百分點」：**沒有**（這個樣本 Sonnet 較高；每組只有 5 份、各跑一次，不能說 Sonnet 比較好）。
  預設維持 Sonnet。
- 預估與實際：Sonnet 每筆最壞估 $0.41，實際 $0.10～0.28；Opus 最壞估 $0.80（評審 Haiku），實際 $0.23～0.69。
  Sonnet 的差距可接受；Opus 的估算偏緊，**已擋掉一筆正常執行**（backend_zh）。常數與預設 `3`／`3` 先不改
  （只跑一次，`budget.py` 的註解已記錄）。腳本把每日上限與確認門檻設得很高，這兩項沒有在本次實測中驗到。
- 重試（修訂／版面嘗試次數）：Sonnet 依表列順序 0/1、2/3、0/1、0/2、0/1；Opus 1/1、0/2、0/1、0/1、3/0。
- 「核准」是腳本在 `can_approve` 時代替人按的，不是人看過。

## P10-7／P10-8 個資清理與公開用歷史

- 目前檔案：移除整理經歷的細節、個人專案名稱、署名、偏好順序；告警信 fixture 的職稱、搜尋字、地點、日期、校友數改為虛構。
- 公開用歷史在 repo 外的鏡像（只有 `main`），由 repo 外的腳本產生，可重複執行；本機 `main` 不改寫。作者信箱換成
  GitHub noreply；fixture 與引用它的測試，歷史上每個版本都換成目前的匿名版，所以舊 commit 的測試不保證能通過。
- 驗證者另外指出：地名字典與範例仍看得出這個工具最初是為哪個地區做的，是否算個資由使用者決定。
- P10-9（公開前最終稽核）仍要在公開當下重跑。

## P8-6／P7-12 驗證（2026-12-28）

環境：公開 repo 的全新 clone，`scripts/setup.sh --yes --skip-gmail`（light 模式、demo 模式、不放 API key），
虛構告警信 fixture 經正式匯入與初篩流程灌入 64 筆。

**P8-6 完成。** Claude Code（Haiku）以 `uv run` 啟動的 MCP server 列出 9 個工具，實際呼叫
`search_experience` 與 `list_daily_jobs`；文件的 Docker 版啟動指令另呼叫 `search_experience` 成功。
截圖為互動畫面文字轉成的圖（`docs/images/mcp-claude-code.png`）。

**P7-12 未完成。** 這台機器沒有 Xcode（沒有 iOS 模擬器），也沒有真機。改用 Playwright WebKit 的 iPhone 14
設定連真實 demo 服務：三個分頁沒有橫向溢出；卡片 `touch-action: pan-y`、分數區 `none`；右滑 6 次、左滑、
上滑、短拖結果正確（用滑鼠指標事件）。另有 1 次右滑沒有送出請求，原因未查明，之後沒有重現。
**捲動與滑動的觸控衝突（K10）沒有驗到**，仍需真機。

其他觀察：
- 全新安裝時 `setup.sh`（light 模式）印出「embedding 模型已變更」的警告，實際上沒有資料需要重建。
- README 說接上 Gmail 前首頁是空的；沒有內建指令可以灌入範例職缺（本次用暫時腳本）。
- iPhone 14 尺寸、沒有 API key 時，提示框與匯入狀態佔掉大部分首屏，卡片下半部要捲動才看得到。

## demo load

`jobagent demo load` 把 `seed/demo/postings.yaml`（虛構）放進空的職缺清單並初篩，不呼叫模型；解決上面「沒有指令可灌範例職缺」。

## P7-12 真機驗證（2026-12-28）

使用者以手機連區網上的假資料 demo 測試滑動與捲動，回報沒有問題。測試說明指定用 iPhone 的 Safari；實際機型、系統與
瀏覽器版本未另行確認。同一次測試另外發現並
修正：卡片的薪資欄被投遞紀錄的同名樣式擠壓（兩者原本共用 `.dk-facts`）；命中標籤過多把地點與薪資推出首屏，改為
顯示 6 個、其餘點「+N」展開。
