# Git 歷史與文件稽核報告

本報告只記錄**類型、位置、處置**，不含任何機密或私有識別字的值。

## 範圍

| 項目 | 數量 |
|---|---|
| ref | 71：`main` 1、`task/*` 68、`origin/*` 2（全部掃描） |
| commit | 270，其中 merge commit 66、非 merge 204（掃描時，基準為 `bc18a40` 之後尚未加入本階段的 commit） |
| 不重複檔案內容（blob） | 841（掃描時） |
| 作者／committer | 皆為 `itsdamian` |

## 方法

1. **自製掃描器**（階段一）：逐一掃描所有 blob 與全部 commit 訊息，比對機密形式、電話，以及從本機 `data/` 建立的 12 個私有識別字（對照表放在 repo 外，不入庫）。
2. **gitleaks**（正式防線，`.gitleaks.toml`）：內建規則加四條自訂規則（Anthropic key、OpenAI key、Google OAuth `client_secret`、含 refresh token 的 token JSON）。以 `--log-opts="--all"` 掃所有 ref。
3. **規則有效性驗證**：在拋棄式 clone 對每個 allowlist 檔案植入四種假金鑰（Anthropic、OpenAI、OAuth client secret、refresh token）逐一 commit 後掃描。Allowlist 只針對「單一規則 × 單一檔案」，其餘規則仍會抓到；僅 `generic-api-key` 在三個 fixture／測試檔中被放行，且 `.env.example` 不在 allowlist 內。
4. **二進位與大檔檢查**：列出歷史中最大的 blob 與所有副檔名分布。

> 本階段新增的 commit 會使目前的總數大於上表；上表是掃描當時的數字，公開前（P10-9）會以最終 HEAD 重跑並更新。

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

- gitleaks 回報掃描了 204 個 commit，與「270 個 commit − 66 個 merge commit」一致：它不掃描 merge commit（沒有自己的 diff）。merge 帶進來的內容都已出現在被合併的各個 commit 中，所以不影響結果；blob 與內容掃描（自製掃描器）則是以物件為單位，涵蓋全部 841 個 blob。
- 本報告為初篩加正式規則；**公開前（P10-9）會重跑全部掃描並更新本報告**。
- 開發期的 API key 曾交給多個 worker session 使用，公開前一律輪替（P10-10），不因掃描乾淨而省略。

## 公開前最終稽核（P10-9，2026-12-28）

公開的歷史是另外產生的鏡像：只有 `main`，沒有 `task/*`。上面各節是早期掃描當時的數字，下面是公開版本的結果。

做法：替換私有字串與 commit 訊息、作者信箱改為 GitHub noreply；`specs/`、agent 設定、告警信 fixture 與引用它們的
測試，歷史上每個版本都換成目前的清理版，之後移除因此變成空的 commit。因此舊 commit 的測試不保證能通過，文件也
不反映當時的版本。本機保留的原始歷史沒有改寫。

| 檢查 | 結果 |
|---|---|
| gitleaks（`.gitleaks.toml`，全部歷史） | 0 |
| 私有識別字清單（repo 外） | 剩餘命中皆為誤報（套件名、二進位內容、虛構範例） |
| `.env`、`data/`、token 與 `client_secret` JSON | 歷史中沒有 |
| 作者／committer | 只有 noreply 位址 |
| 二進位檔 | 只有 PNG（介面與設計截圖，虛構資料，無 EXIF 或文字中繼資料） |

另一個模型獨立稽核時抓到兩項先前清單漏掉的內容：解析器測試中的一個真實職缺編號，以及文件中可推出求職地區的
實跑紀錄。兩者都已在全部歷史中移除。已知保留：地名字典支援台灣、澳洲、新加坡，這是產品功能。
