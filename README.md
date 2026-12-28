# job-agent

自架、單人使用的求職助理：每天把 Gmail 裡的職缺通知信（LinkedIn、Indeed）彙整成一份排好順序的清單，
再幫你針對想投的職缺做適配度評估，產生一頁履歷。

它要解決的問題是：請語言模型寫履歷很容易，但它會寫出你沒做過的事。所以這裡把你的經歷整理成一個
資料庫，模型只能引用檢索到的條目（RAG），每一句話都附來源條目 id，再經過一組檢查（數字、技術名詞、
年資、出處）和另一個模型的評審，最後由你核准。這些檢查會擋下很多錯誤，但不是保證：核准前仍要自己讀過。

![今日職缺卡片（示意資料）](docs/images/deck.png)

## 架構

```mermaid
flowchart LR
  gmail[Gmail 職缺通知<br/>唯讀] --> worker
  subgraph compose[docker compose，只綁 127.0.0.1]
    web[web<br/>nginx + React] --> app[app<br/>FastAPI]
    worker[worker<br/>每日匯入與初篩]
    app --> pg[(PostgreSQL<br/>+ pgvector)]
    worker --> pg
    app --> emb[embedder<br/>本機 embedding 模型]
    worker --> emb
  end
  app --> llm[Anthropic API]
  worker --> llm
  mcp[MCP client<br/>Claude Code / Desktop] -. stdio .-> app
```

細節見 [docs/architecture.md](docs/architecture.md)。

## 快速上手

需要：Docker（Compose v2，分配約 6 GiB 記憶體）、10 GiB 磁碟。Anthropic API key 與 Gmail 都是選用：
沒有 key 仍有清單與分數，沒有 AI 理由、評估與履歷。第一次建置與下載模型約 5 到 15 分鐘。

```bash
git clone <this repo> && cd job-agent
scripts/setup.sh
```

腳本會檢查環境、產生 `.env`（含隨機密碼）、引導 Gmail 授權並啟動服務，完成後開
<http://127.0.0.1:8080>。逐項說明見 [docs/setup.md](docs/setup.md)，Gmail 授權見
[docs/gmail-oauth.md](docs/gmail-oauth.md)。

接著放進經歷資料。先用假資料試跑：

```bash
mkdir -p data/experience
cp seed/demo/experience.yaml data/experience/
cp seed/demo/preference.yaml seed/demo/profile.yaml data/
docker compose exec app jobagent experience import
docker compose exec app jobagent preference init
docker compose exec app jobagent demo load      # 選用：放進虛構的範例職缺
```

換成自己的資料時，改 `data/experience/` 裡的 YAML（格式寫在 `seed/demo/experience.yaml` 開頭），
用 `docker compose exec app jobagent experience lint data/experience` 檢查後再匯入。

還沒接 Gmail 也能試用：`jobagent demo load` 放入十幾筆虛構職缺並完成初篩，網頁上就有卡片可滑。它不呼叫
模型、不花錢。只能放進空的職缺清單，而且沒有移除指令；要清掉只能 `docker compose down -v`
（**整個資料庫一起刪除**），所以只用在試用的環境。

職缺從 Gmail 來：把通知信加上標籤（預設 `job-alerts`），按網頁上的「立即匯入」或等每天的排程。

## 功能與需要的東西

| 功能 | 需要 |
|---|---|
| 經歷匯入與檢索 | 無（模型在本機） |
| 匯入職缺信、排序清單 | Gmail 授權 |
| 初篩理由、適配度評估、履歷生成 | `ANTHROPIC_API_KEY` |
| MCP（Claude Code／Desktop） | 見 [docs/mcp.md](docs/mcp.md) |

`docker compose exec app jobagent config check --features` 會列出目前哪些功能可用。

## 費用

用 Anthropic API，依用量計費。實測（2026-12，demo 資料）準備一份履歷約 US$0.1～0.3，預設每日上限
US$3：今天的花費加上估算會超過時，不再開始新的「準備投遞」（每日初篩的花費會計入，但不會被擋）。
用 Opus 當主模型時每筆實測約 US$0.2～0.7、最壞估約 US$0.8 到 1.1：最壞情況約 3 筆碰到上限，依實測平均約 6 筆。詳見 [docs/cost.md](docs/cost.md)。

## 隱私

- 經歷、信件、履歷都在你的機器上（`data/` 與 Docker volume），`data/` 不進版控也不進映像。
- **會送到 Anthropic 的內容**（評審模型若設為 OpenAI，宣稱與引用的條目也會送到 OpenAI）：初篩時的職缺
  職稱、公司、地點、摘要，以及命中條目的 id 與標籤；準備投遞時的職缺全文與相關經歷條目
  （一次最多數十條）。**預設（非 demo 模式）下，`visibility: private` 的條目也會用於評估並送出**；
  `private` 只在 demo 模式（`JOBAGENT_DEMO_MODE=true`）下隱藏。
- Gmail 只要求唯讀權限，只下載指定標籤中指定寄件網域的信。
- embedding 在本機計算。

安全假設與漏洞回報見 [SECURITY.md](SECURITY.md)。

## 環境變數

`scripts/setup.sh` 會寫好必要的值；完整註解在 [.env.example](.env.example)。「必填」之外都有預設值。
標 † 的變數 `docker compose` **不會傳進容器**，寫在 `.env` 沒有作用，只在主機上直接執行
`uv run jobagent ...` 時有效。容器內的 `JOBAGENT_DATA_DIR` 固定是 `/app/data`。

| 名稱 | 用途 | 預設 |
|---|---|---|
| `ANTHROPIC_API_KEY` | Anthropic key；沒有時 LLM 功能關閉 | 空 |
| `OPENAI_API_KEY` | 只有評審模型選 OpenAI 時需要 | 空 |
| `JOBAGENT_DATABASE_URL` | 資料庫連線（**必填**；compose 內自動組好） | 無 |
| `JOBAGENT_MAIN_MODEL` | 解析、評估、寫履歷 | `claude-sonnet-5-5` |
| `JOBAGENT_SMALL_MODEL` | 初篩理由等大量小工作 | `claude-haiku-5-5` |
| `JOBAGENT_JUDGE_MODEL` | 評審模型，需與主模型不同 | 自動 |
| `JOBAGENT_LLM_TIMEOUT` | 每個請求的秒數上限 | `300` |
| `JOBAGENT_DAILY_LLM_BUDGET_USD` | 每日花費上限 | `3` |
| `JOBAGENT_PREPARE_CONFIRM_AFTER` | 當天第幾筆之後要再確認 | `3` |
| `JOBAGENT_PRICE_OVERRIDES` | 覆寫模型單價（JSON） | 空 |
| `JOBAGENT_PROMPTS_DIR` | † 提示詞目錄 | `prompts` |
| `JOBAGENT_TIMEZONE` | 排程時區 | `Asia/Taipei` |
| `JOBAGENT_INGEST_TIME` | 每日匯入時間 | `06:30` |
| `JOBAGENT_INGEST_CATCH_UP_HOURS` | 啟動時距上次匯入超過幾小時就補跑 | `20` |
| `JOBAGENT_SCREEN_RELEVANCE_WEIGHT` | † 初篩分數中「經歷相關度」的比重 | `0.6` |
| `JOBAGENT_AUTH_MODE` | `none` 或 `token` | `none` |
| `JOBAGENT_API_TOKEN` | `token` 模式的 Bearer token | 空 |
| `JOBAGENT_DEMO_MODE` | 隱藏 private 條目 | `false` |
| `JOBAGENT_BIND_ADDR` | 對外連接埠綁定位址 | `127.0.0.1` |
| `JOBAGENT_DATA_DIR` | 程式看到的資料目錄 | `data` |
| `JOBAGENT_HOST_DATA_DIR` | 掛進容器的主機目錄 | `./data` |
| `JOBAGENT_UID` | Linux：容器使用者 id | `1000` |
| `JOBAGENT_GID` | Linux：容器群組 id | `1000` |
| `JOBAGENT_EXPERIENCE_DIR` | † 經歷 YAML 目錄 | `data/experience` |
| `JOBAGENT_EXPERIENCE_MAX_TEXT_CHARS` | † 單一條目的字數上限 | `300` |
| `JOBAGENT_PREFERENCE_FILE` | † 求職方向 YAML（只用來初始化） | `data/preference.yaml` |
| `JOBAGENT_PROFILE_FILE` | † 履歷上的姓名與聯絡方式 | `data/profile.yaml` |
| `JOBAGENT_FONT_DIR` | † 履歷字型目錄（映像內已附） | `/usr/local/share/fonts/noto-sans-tc` |
| `JOBAGENT_TYPST_BIN` | † Typst 執行檔（映像內已附） | `typst` |
| `JOBAGENT_EMBEDDER_URL` | embedder 位址（compose 內已設） | 無 |
| `JOBAGENT_EMBEDDER_TIMEOUT` | † 每個 embedding 請求的秒數 | `180` |
| `JOBAGENT_EMBEDDER_BATCH_SIZE` | † 每個請求的文字數 | `16` |
| `JOBAGENT_EMBEDDER_MODEL` | embedding 模型 | `BAAI/bge-m3` |
| `JOBAGENT_EMBEDDER_MODEL_REVISION` | 模型的固定版本 | 見 `.env.example` |
| `JOBAGENT_EMBEDDER_QUERY_PREFIX` | 查詢前綴（E5 需要） | 空 |
| `JOBAGENT_EMBEDDER_PASSAGE_PREFIX` | 文件前綴（E5 需要） | 空 |
| `JOBAGENT_EMBEDDER_MAX_SEQ_LENGTH` | 每段文字的 token 上限 | `1024` |
| `JOBAGENT_EMBEDDER_MAX_BATCH` | 服務端每批上限 | `64` |
| `JOBAGENT_EMBEDDER_MEM_LIMIT` | embedder 容器記憶體上限 | `4g` |
| `JOBAGENT_GMAIL_LABEL` | 只讀這個標籤 | `job-alerts` |
| `JOBAGENT_GMAIL_NEWER_THAN_DAYS` | 只讀最近幾天 | `3` |
| `JOBAGENT_GMAIL_SENDER_DOMAINS` | 允許的寄件網域 | `linkedin.com,indeed.com` |
| `JOBAGENT_GMAIL_REQUIRE_DKIM` | 要求 DKIM 通過 | `true` |
| `JOBAGENT_GMAIL_CLIENT_SECRET_FILE` | † OAuth client JSON（授權時用） | 空 |
| `JOBAGENT_GMAIL_TOKEN_JSON` | 以環境變數提供 token（雲端主機） | 空 |
| `JOBAGENT_LANGFUSE_PUBLIC_KEY` | 只用來初始化選用的 Langfuse | 空 |
| `JOBAGENT_LANGFUSE_SECRET_KEY` | 同上 | 空 |

## 檢索品質

在 41 條虛構經歷、30 題上的結果（融合檢索，細節與限制見
[docs/retrieval-eval.md](docs/retrieval-eval.md)）：

| embedding | recall@10 | MRR | nDCG@10 | 容器記憶體上限 |
|---|---|---|---|---|
| `bge-m3`（完整，預設） | 0.913 | 0.936 | 0.883 | 4 GiB |
| `multilingual-e5-small`（輕量） | 0.906 | 0.807 | 0.801 | 1.5 GiB |

資料量很小、由一個人標註，差幾個百分點不代表什麼。

## 目前狀態與已知限制

可用：上面列的功能。個人專案，沒有發行版與相容性保證。

- 只支援單一使用者；預設沒有登入，只綁本機。要對外開放請自備有存取控制的反向代理與 HTTPS。
- 職缺來源只有 LinkedIn 與 Indeed 的通知信；通知信版面改了，parser 就要跟著改。文字版解析會接受
  DKIM 驗證過的 LinkedIn 信中偽造的「三行加 View job 連結」卡片（連結仍限 linkedin.com），接受此風險。
- 履歷不一定產得出來：5 份虛構職缺實測，Sonnet 通過全部檢查 4 份、Opus 3 份（各跑一次，樣本很小）。
  中文後端職缺兩者都失敗（一頁填不滿或重試到額度用完）；失敗時不會產出可核准的履歷，但花費照算。
- 輕量模式的初篩分數比完整模式粗略。
- iOS Safari 真機的滑動與捲動衝突、螢幕閱讀器都還沒有實測。
- Langfuse profile 可以啟動，但程式還沒有送 trace 給它。

## 開發方式與開發紀錄

這個專案照 spec → plan → tasks → implement 進行：先寫清楚要做什麼與怎麼驗收，確認技術計畫，拆成
有完成條件的小任務，再實作。實作與驗證分開：developer／devops worker 寫，另一個 QA worker 或不同
模型的 agent 獨立驗證，lead 審查後才合併。

紀錄留在 repo 裡，因為它交代了每個決定為什麼這樣做、哪些地方被驗證推翻過、哪些還沒驗證：

- 第一階段：[spec](specs/job-agent/spec.md)、[plan](specs/job-agent/plan.md)、
  [tasks](specs/job-agent/tasks.md)、[progress](specs/job-agent/progress.md)、
  [QA 紀錄](specs/job-agent/qa-review.md)
- 公開化：[spec](specs/portfolio-fork-ready/spec.md)、[plan](specs/portfolio-fork-ready/plan.md)、
  [tasks](specs/portfolio-fork-ready/tasks.md)、[progress](specs/portfolio-fork-ready/progress.md)

兩個值得看的例子：`progress.md` 的「P5b 獨立驗證後的修正」（我放寬驗證器放過頭，被獨立驗證抓到）
與「P3 檢索評估」（做評估時發現輕量模式的初篩分數全部滿分）。

## 本機開發

需要 [uv](https://docs.astral.sh/uv/)、Docker、Node（版本見 `frontend/package.json`）。

```bash
uv sync
scripts/ci.sh checks     # ruff、import-linter、pytest（用 Testcontainers 起真的 PostgreSQL）
scripts/ci.sh frontend   # 型別、lint、vitest、build
scripts/ci.sh e2e        # Playwright：版面與滑動（會下載 Chromium）
scripts/ci.sh            # 全部
```

## 授權與致謝

[MIT](LICENSE)。相依套件與內附資源的授權見 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

本專案在 [Claude Code](https://claude.com/claude-code) 協助下開發。
