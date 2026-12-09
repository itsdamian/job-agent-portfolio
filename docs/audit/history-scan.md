# Git 歷史與文件稽核報告

本報告只記錄**類型、位置、處置**，不含任何機密或私有識別字的值。

## 範圍

| 項目 | 數量 |
|---|---|
| ref（`main` 與 `task/*`） | 全部 |
| commit | 270（掃描時；不含本報告所屬的 commit） |
| 不重複檔案內容（blob） | 841（掃描時） |
| 作者／committer | 皆為 `itsdamian` |

## 方法

1. **自製掃描器**（階段一）：逐一掃描所有 blob 與全部 commit 訊息，比對機密形式、電話，以及從本機 `data/` 建立的 12 個私有識別字（對照表放在 repo 外，不入庫）。
2. **gitleaks**（正式防線，`.gitleaks.toml`）：內建規則加四條自訂規則（Anthropic key、OpenAI key、Google OAuth `client_secret`、含 refresh token 的 token JSON）。以 `--log-opts="--all"` 掃所有 ref。
3. **二進位與大檔檢查**：列出歷史中最大的 blob 與所有副檔名分布。

## 結果

| 類別 | 結果 | 處置 |
|---|---|---|
| 真實 API key／OAuth 機密 | 0 | — |
| `.env`、token JSON、`client_secret*` 檔曾被 commit | 從未 | — |
| 電話號碼 | 0 | — |
| 私有識別字（12 個） | 0 命中 | — |
| gitleaks 首次掃描 | 558 筆，全為誤報（見下） | 以路徑 allowlist 排除，理由寫在 `.gitleaks.toml`；重掃 0 筆 |
| 含個人職涯內容的文件 | 1 處：`specs/job-agent/progress.md` 的 Task 13 列（僅存在 1 個 commit）；`specs/job-agent/plan.md` 第 5 行另有個人專案名稱 | 列入 P10：在新的鏡像 clone 以 `git filter-repo` 替換；本機 `main` 不動；推送前比對差異並取得同意 |

### gitleaks 誤報明細

| 規則 | 位置 | 筆數 | 判定 |
|---|---|---|---|
| `generic-api-key` | `tests/fixtures/alerts/*.eml`、`expected.json` | 約 550 | 已去識別化的告警信，追蹤 token 為同長度假值（該目錄 README 說明）。 |
| `generic-api-key` | `tests/fixtures/llm_http.py`、`tests/integration/test_api.py` | 2 | 測試用的短字面值假金鑰。 |
| `google-oauth-token-json` | `tests/unit/test_gmail_settings.py` | 1 | 測試假值。 |
| `openai-api-key` | `tests/fixtures/alerts/linkedin_alert_04.eml` | 1 | 假 token 中偶然符合 `sk-` 形式。 |

另有測試假值 `"client_secret": "client-secret"`（`tests/unit/test_gmail.py`，長度 13），由自訂規則的 regex allowlist 排除。

## 大檔與二進位檔

- 歷史中沒有圖片、PDF、壓縮檔等二進位副檔名；全部為文字（py、md、eml、json、toml、yml、lock、ts／tsx 等）。
- 唯一超過 3 MB 的 blob 是 `src/jobagent/retrieval/resources/jieba_dict.txt.big`（約 8.5 MB，只出現在 1 個 commit）。內容確認為 jieba「大詞典」：584,429 行，**每行皆為 `詞 詞頻 [詞性]` 格式，0 行不符**，與私有識別字比對 0 命中。來源與 MIT 授權已記於同目錄的 `JIEBA_LICENSE.txt`，並將列入 `THIRD_PARTY_NOTICES`（P10-5）。

## 限制與後續

- gitleaks 回報掃描了約 204 個 commit（與 270 個不同），推測是略過了沒有 diff 的 merge commit；本報告的 blob 與內容掃描不受影響，因為是以物件而非 commit 差異為單位。
- 本報告為初篩加正式規則；**公開前（P10-9）會重跑全部掃描並更新本報告**。
- 開發期的 API key 曾交給多個 worker session 使用，公開前一律輪替（P10-10），不因掃描乾淨而省略。
