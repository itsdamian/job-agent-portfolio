# job-agent

個人求職 Agent：每天從 Gmail 的職缺通知信（LinkedIn、Indeed）匯入新職缺並依適配度排序；以經歷資料庫為唯一事實來源（RAG），對職缺做適配度評估，並產出每句話都能追溯到真實經歷的一頁式客製履歷。

- 規格：[specs/job-agent/spec.md](specs/job-agent/spec.md)
- 技術計畫（決策 D1–D14）：[specs/job-agent/plan.md](specs/job-agent/plan.md)
- 任務清單：[specs/job-agent/tasks.md](specs/job-agent/tasks.md)
- 進度與 QA 紀錄：[progress.md](specs/job-agent/progress.md)、[qa-review.md](specs/job-agent/qa-review.md)

真實資料放在 `data/`（已 gitignore）；demo 與 CI 使用 `seed/` 的假資料。

## 目前狀態

開發中，先在本機跑，之後部署到自架的 GCP／AWS 主機（plan D14）。

已完成：
- 資料庫 schema 與 migration（PostgreSQL 17 + pgvector）
- 經歷 YAML 的 lint 與匯入：數字必須有出處、匯入冪等、同時匯入會被鎖擋下
- 繁中斷詞（jieba 繁體大詞典 + 技術詞庫），C#／C++ 等特殊詞與全形字的正規化
- BGE-M3 embedder 服務
- 求職方向設定（`job_preference`）
- 容器內的 Typst
- Langfuse v4（選用的 `observability` profile）
- CI（GitHub Actions）

進行中：經歷檢索（全文 + 向量，RRF 融合）、LLM provider（Anthropic／OpenAI）。

尚未開始：Gmail 職缺信匯入、職缺評估、客製履歷產生、網頁介面。

## 架構

| 元件 | 內容 |
|---|---|
| `app` | Python 3.12 套件 `jobagent`（Typer CLI），SQLAlchemy 2 + Alembic |
| `postgres` | PostgreSQL 17 + pgvector 0.8.7，全文檢索用 `simple` 設定加 jieba 斷詞 |
| `embedder` | 獨立的 FastAPI 容器，跑 BGE-M3（CPU），模型放在 volume |
| Langfuse | `observability` profile 才會啟動，用 OTel 接收 trace |
| LLM | Anthropic（主要 `claude-sonnet-5-5`、小任務 `claude-haiku-5-5`），評審模型可設為 OpenAI |

模組之間的依賴方向由 import-linter 強制檢查（16 條 contract）。

## 本機開發

需要：[uv](https://docs.astral.sh/uv/)、Docker。

```sh
uv sync
cp .env.example .env        # 填入密碼等設定
docker compose up -d --build   # the one-shot `migrate` service upgrades the schema first
```

設定只從環境變數讀取（前綴 `JOBAGENT_`），不會自動載入 `.env` 檔；`.env` 只供 docker compose 內插使用。各變數的說明見 `.env.example`。

### 常用指令

```sh
jobagent experience lint data/experience     # 檢查經歷 YAML，列出所有問題
jobagent experience import                   # 讀 JOBAGENT_EXPERIENCE_DIR，lint 後同步進資料庫（單一交易）
jobagent preference init                     # 從 YAML 初始化求職方向
jobagent preference show
jobagent db upgrade | downgrade | current
jobagent config check                        # 檢查 JOBAGENT_* 環境變數
```

用假資料試跑：`seed/demo/` 有 40 條虛構經歷（`experience.yaml`）與一份求職方向（`preference.yaml`）。

### 測試與檢查

```sh
scripts/ci.sh            # 全部：checks + compose
scripts/ci.sh checks     # uv sync、ruff、import-linter、pytest
```

整合測試用 Testcontainers 起真的 PostgreSQL，需要 Docker；沒有 Docker 時會附理由 skip（`CI=true` 時改為失敗）。

## 已知限制

- 職缺信 parser：文字路徑會接受 DKIM 驗證過的 LinkedIn 信裡偽造的「三行加 View job 連結」卡片（連結必須是 linkedin.com 的職缺連結）。風險低，接受；看不見的元素（display:none 等）不會被讀進來。

- 風格規則（`rule` 資料表）：內建規則只能停用（`enabled = false`），不能刪除；刪掉的話下次啟動會補回來（`ensure_rules`）。`id` 與 `check_fn` 必須是小寫識別字（`^[a-z_][a-z0-9_]{0,63}$`），啟用中的規則找不到對應函式時，api 與 worker 會啟動失敗。

## 開發方式

照 spec → plan → tasks → implement 的流程進行。每個 task 由 developer／devops worker 在獨立的 git worktree 實作，QA worker 驗證，lead 審查後合併。

## 致謝

本專案在 [Claude Code](https://claude.com/claude-code) 協助下開發。
