# QA Review：job-agent

每筆紀錄：時間、task、commit、判定（PASS／FAIL／CONCERN）、重點。

## Task 2 Python 專案骨架
- 2026-10-13 · 838b95d · **CONCERN**：`database_url` 接受空字串（compose 未設定變數時會發生）；時區未驗證。
- 2026-10-13 · 9a41cf0 · **PASS**：兩項已修；破壞性嘗試（空白、換行、路徑跳脫、超長值、多錯誤合併、不洩漏秘密）通過。備註：macOS 不分大小寫，`asia/taipei` 在本機通過但容器內會失敗；超長時區值會完整印出。slim image 內已有 zoneinfo，不需另裝 tzdata。

## Task 3 import-linter 規則
- 2026-10-13 · 2923621 · **CONCERN（可合併）**：根套件 `jobagent/__init__.py` 不在任何規則內，可在其中 import 子套件繞過分層 → 排入 Task 3b。資訊：`importlib.import_module` 動態 import 為靜態分析限制，接受。漏抓測試（from-import 根套件、函式內、TYPE_CHECKING、相對、別名、子模組、try/except）全部抓到。

## Task 4 docker compose
- 2026-10-13 · f2d38ea、343d7fe · **CONCERN**：`POSTGRES_PASSWORD` 未 URL 編碼直接嵌入 DATABASE_URL，含 `@ / : #` 時 app 拿到錯誤 URL 但 config check 仍 OK（中）；host 端 URL 需與 POSTGRES_* 同步（低）。資訊：`name: jobagent` 可用 `-p` 覆蓋。
- 2026-10-13 · 386e181 · 僅文件修正（URL 安全字元說明、同步提醒），lead 檢查 diff 後合併；解析檢查由 Task 5 的 settings 驗證負責。

## Task 5 資料庫 schema
- 2026-10-13 · fe47c54 · **PASS**。更正 Task 4 的結論：`abc#def` 這類密碼對 SQLAlchemy／psycopg 連線路徑是正確的，只有 `@`、`/` 會造成解析錯位（已擋下）。低：`db` 指令遇資料庫錯誤印完整 traceback（不含密碼）→ Task 5b；`requirement_match` 證據 `{''}` 會被 CHECK 接受，由 Task 34 程式檢查負責。資訊：CI 中 Docker 不可用時整合測試應失敗 → 併入 Task 49。

## Task 3b 根套件 import 規則
- 2026-10-13 · c62bb79 · **PASS**。資訊：根模組 `import jobagent` 自我 import 也會被判違規，無害。

## Task 5b db 指令一行錯誤
- 2026-10-13 · a1fc1ef · **PASS**。低（待順手修）：`_scrub` 只遮罩解碼後與大寫 hex 編碼的密碼，URL 原文用小寫 hex 或部分編碼時不會被遮罩；目前 driver 錯誤訊息不含 URL，無實際洩漏。資訊：連線中途被中斷也歸類為 cannot connect。

## Task 6 FileStore
- 2026-10-13 · b5b220d · **CONCERN**：symlink TOCTOU 可寫到根目錄外（中，lead 決定只文件化）；macOS 大小寫不同的 key 互相覆寫（中）；Unicode NFC／NFD 命中同一檔（低）；超長 key 拋原始 OSError 並帶主機路徑（低）。
- 2026-10-13 · b4d5173 · **PASS**。中：list 靜默略過不合規檔名，若經歷 YAML 經由 FileStore 讀取會遺失使用者手寫的檔案 → lead 決定經歷 YAML 不經 FileStore，Task 10 的 done-when 已加上「不合規檔名讓 lint／import 失敗」。低：list 遇 symlink 迴圈拋原始 RuntimeError → Task 6b。

## Task 8 Embedder 介面
- 2026-10-13 · 93d2b11 · **CONCERN**：中：FastAPI／pydantic 預設 422 的 detail 含 `input`，錯誤訊息會帶出使用者文字前 200 字元。低：lone surrogate 拋原始 UnicodeEncodeError；batch 上限 256 大於服務端 64；逾時是每次讀取計時而非總時間、回應大小無上限（後兩項接受，服務端為自有）。
- 2026-10-13 · 80ca711 · 修正：detail 只保留 `loc`／`msg`，其他形狀一律 "no detail"；surrogate 擋下並不送出請求；batch 上限 64。lead 審 diff 後合併。

## Task 7 embedder 服務
- 2026-10-13 · 2a86a77 · **PASS**。已知風險實測：一次處理一個請求，8 × 4500 字需 21 秒且同時的小請求被卡 21 秒，64 筆推估 171–226 秒，超過 client 預設逾時 60 秒 → lead 決定調整 client 預設（Task 10 一併處理）。低：載入失敗後 `/embed` 回 503 而非 500 → Task 7b。資訊：FastAPI 預設 422 會回傳 `input` → Task 7b 在服務端拿掉（client 端已於 Task 8 過濾）。

## Task 40 容器內 Typst
- 2026-10-13 · 5e84f86 · **PASS**（因額度用完分兩次驗完）。資訊：`ADD --checksum` 依 checksum 取快取，版本檢查那一行是必要保護。中（影響 Task 41）：image 無 CJK 字型，中文會變缺字且不報錯；`@preview` 套件需執行時連網下載 → 已寫入 Task 41。資訊：舊版 builder 沒有 TARGETARCH 會失敗，Docker 23 起預設 BuildKit。

## Task 9 經歷 YAML 與 lint
- 2026-10-13 · 4f6f947 · **CONCERN（可合併）**：中：1950–2099 的四位數一律當年份略過（`served 2000 requests` 漏抓）；數字後接 `/` 就略過（`300/s`、`3/4` 漏抓）→ Task 9b，並寫入 Task 37。低：負號被忽略；`1e6`、`100 000`、`1.200`、`.5` 解析不理想（接受）；`.yml` 只給 warning 可能靜默漏掉經歷 → Task 9b。已知：`Python 3.12` 誤報 → Task 9b。

## Task 49a CI 腳本與 workflow
- 2026-10-13 · c6f41b7 · **PASS**。低：每次 `ci.sh compose` 留下約 430MB 的 app image 與暫存目錄；資訊：CI 中 typst 永遠 skip；`on: push` 未限定分支會與 PR 重複觸發 → Task 49b。

## Task 10 經歷匯入
- 2026-10-13 · 29f76db · **CONCERN（可合併，M1 驗收前必修）**：高：jieba 內建簡體詞典，繁中技術句斷詞錯誤，28 個查詢詞只命中 18；換成 `dict.txt.big` 加 tech terms 可達 27／28。中：`to_tsvector('simple')` 把 `c#`、`c++` 都變成 `c`，查 C# 命中 C++；`.NET`、`ASP.NET` 同類。低：embedding 在交易內計算；被 requirement_match／job_screening 引用的條目會被刪除留下懸空 ID。全部 → Task 10b。

## Task 46 Langfuse v4
- 2026-10-13 · 7f96616 · **PASS**。中（影響 Task 47）：v4 拒絕舊版 ingestion 與 traces API，必須走 OTel 端點 → 已寫入 Task 47。資訊：錯誤的 public key 搭正確的 secret 仍可通過（上游行為），secret 外洩即完整權限 → 寫入 D14 上雲檢查清單。低：preflight 逐行檢查，含換行的值可通過（接受）。資訊：`LANGFUSE_NEXTAUTH_URL` 上雲需改 → D14 檢查清單。

## Task 10b 繁中斷詞與特殊技術詞
- 2026-10-13 · 0a6a648 · **PASS**。低：全形「C＃」「c＋＋」沒有正規化，又會混成 `c` → Task 10c（NFKC）。低：變動檢查不含 visibility 等欄位，且重新檢查與寫入之間在 READ COMMITTED 下仍有小時間窗 → Task 10c（advisory lock）。資訊：F#、Objective-C 不在 lexicon，用到再補。

## Task 12 求職方向設定
- 2026-10-13 · ca68f27 · **FAIL**：高：0002 有薪資資料時 down→up 違反約束、資料庫卡在 0001。中：空資料庫並行 init 時後者以 UPDATE 靜默覆蓋前者且雙方都回報成功。中低：非互動 pipe 下 `--force` 卡住。低：金額無上限；確認與寫入之間他人改值會被覆蓋。
- 2026-10-13 · b887a7e · **PASS**：5 點皆修正並實測。資訊：0002 把不合規幣別（如 NTD$）補成 TWD，為 lead 接受的假設。

## Task 9b 數字規則收緊
- 2026-10-13 · aa29d48 · **CONCERN**：tag 後的任何整數都被略過（`Kafka 1000 topics`）；條目期間內的年份一律略過（`served 2020 users`）。
- 2026-10-13 · 89c0daf · **CONCERN**：句首、句尾、後接標點的 1950–2099 整數都被當成年份（`2000 users migrated`、`served 2000.`）。
- 2026-10-13 · 501681f · **PASS**（嚴格版）。中低：年份區間後接名詞仍略過（`handled 2000-2048 requests`）→ 寫入 Task 37。資訊：`Kafka 1000.0 topics` 當版本號，接受。

## Task 10c NFKC 與匯入鎖
- 2026-10-14 · 5d7441e · **PASS**。低：`numbers_in_text` 未做 NFKC，全形「１２，０００」誤報 → Task 10d。設計備註：鎖在 embedding 之後取得，兩個匯入都會先算向量，接受。

## Task 11 經歷檢索（重驗）
- 2026-10-14 · 4a72b94 · **PASS**。中：英文沒有詞形還原（engineers≠engineer、queues≠queue）→ Task 11b。低：「IT」被當停用詞 → 併入 11b。合併時 test_tokenize.py 衝突，lead 以聯集解決（914 passed）。

## Task 40b 繁中字型
- 2026-10-14 · 06d4499 · **PASS**。給 Task 41 的提醒（已寫入 tasks.md）：Typst 缺字無警告，每份輸出都要跑 check_pdf_glyphs；字型不含簡體；checker 依賴 font 物件不在 object stream，升級 Typst 時要重驗。

## Task 15 LLM provider
- 2026-10-14 · 31ed807 · **FAIL**。① 實際回答的模型與 fallback_used 判斷錯：輸出前 refusal 沒有 fallback block，要看 usage.iterations 的 fallback_message；串流中途 refusal 時頂層 model 仍是 primary，要取 seam 的 to.model。② 低：`from None` 只是不印出，原始例外仍在 `__context__`。④ system prompt 沒有自動加上忽略資料區塊指令的聲明。⑤ CONCERN：AST 掃描可被變數或字串拼接繞過，改為斷言實際 request body。②～⑤ 都通過基本檢查，與 ① 一起修。
- 2026-10-14 · 7e58926 · **PASS**（重驗）。①～⑤ 全部修正並以實際 request 驗證；極低：DATA_NOTICE 去重以子字串比對，措辭不同時會重複加，無害。

## Task 22 Gmail client
- 2026-10-14 · de07d0f · **FAIL**。① 授權時檢查的是 `credentials.scopes`（要求的範圍），實際授權在 `granted_scopes`，檢查永遠不會失敗；範圍不同時 oauthlib 拋原始 Warning（帶 refresh_token）造成 traceback；測試 fake 的形狀與真實函式庫不同而掩蓋問題。緩解：refresh 時只要求 readonly，執行期的 access token 仍唯讀。④ metadata 格式異常、list 回 404 或非 JSON 會讓整批中斷；重複 nextPageToken 的空頁會無限迴圈。② From 18 種偽造寫法全擋（PASS）；③ token 錯誤處理 PASS；⑤ 無網路 PASS。低：client 未驗證 label；token endpoint 5xx 的訊息誤導使用者重新授權。
- 2026-10-14 · 8c55258 · **PASS**（重驗）。①④ 以真實 oauthlib 流程與異常資料重跑全數通過；低：非 JSON 的 token endpoint 5xx 仍提示重新授權 → 併入 Task 24。

## Task 32 JD 解析
- 2026-10-14 · b4e009c · **CONCERN**。① span 子字串比對沒有字詞邊界（Java 命中 JavaScript）；④ 注入過濾誤殺 AI 職缺的真實需求（as an AI engineer、system prompts、jailbreak testing、you are now joining）；② years_min 接受 span 中任何數字（team of 8、Python 3.11、一起）。重試、DataBlock 回饋、錯誤傳遞、prompt_label 皆 PASS；QA 自擬的注入變體都不比「寫成正常句子」更便宜。lead 決定 ①②④ 與重複需求去重合併前修，usage 遺失記入 Task 47。
- 2026-10-14 · 1777b4f · **PASS**（重驗）。字詞邊界、注入規則收窄（抓到的變體不變、誤殺消除）、年資數字都通過；低至中：Python3 的技術詞比對、3 句新的誤殺 → Task 32b。

## Task 34 適配度評估
- 2026-10-14 · d7c8e59 · **FAIL**。③ 帶 years_min 的需求一律用日期計算，沒有技術詞時算進全部 role，「5+ years in payments」「3+ years leading teams」等領域／軟技能限定被忽略而判 met；多技術詞用 OR。lead 決定：一般年資才純日期；技術詞各自計算取最小；領域／軟技能交給模型判斷，再以引用證據所屬 role 的日期限制等級。①②④⑤⑥⑦ 全部 PASS；低：並行刪除需求時拋原始 IntegrityError。

## Task 35 貼上 JD（migration＋service）
- 2026-10-14 · 0f19306 · **CONCERN**。7 項全 PASS（migration 往返與 CHECK、JD 先落盤、重新貼上整批替換與回滾、JDChangedError、issues 只存原因、needs_review 不評估、輸入檢查）。中（設計）：重新貼上後 parse 失敗，舊 JD 的需求與評估留著，assess_posting 不檢查狀態，會用舊需求評估新職缺。lead 決定：save_jd 在 JD 變動時同交易刪除舊需求與評估，assess_posting 要求 parsed。低：只有零寬字元的輸入未被擋。
- 2026-10-14 · 0773211 · **PASS**（重驗）。3 個重現案例與 AND 案例正確；24 種寫法的分類只有非拉丁限定詞會漏；低至中：同時引用不相關舊 role 可湊滿年資（交給 eval）；高優先 follow-up：「Python or Go」等替代寫法誤用 AND → Task 34b。
- 2026-10-15 · 9eabb72 · **FAIL**（重驗）。Rust 重現情境、JDNotParsedError、不可見輸入都 PASS；但文字相同的重貼仍會重新呼叫模型並替換需求 id 與評估（services/jd.py 忽略 save_jd 的回傳值）。低：U+3164、U+2800、單獨組合字元不是 Cf，仍會呼叫模型 → 改為至少要有 L／N 類字元。

## Task 24 匯入服務
- 2026-10-15 · a8fafdb · **FAIL**。① DKIM 解析以「;」切分、不處理 quoted string，SPF 的 smtp.mailfrom 可塞入假的 dkim=pass header.d=linkedin.com 而通過；低：x-dkim=pass 也被當成 dkim。⑦ parser 回傳欄位型別錯誤時 _prepare 在 try 外，整個 run 失敗、同批正常信也沒寫入。② token 錯誤分類 17 種、③ advisory lock、④ 冪等與去重、⑤ 單日失敗率邊界與時區、⑥ 不存內容 皆 PASS。
- 2026-10-15 · baf641f · **FAIL**（重驗）。⑦ 與多數 DKIM 案例修正；但 Gmail 把攻擊者可控的 envelope local-part 原樣放進 SPF 註解，註解內的 `"` 依 RFC 只是 ctext，任何合規 tokenizer 都會被騙而讀到假的 dkim=pass。lead 以真實信件確認 Gmail 的 AR 一律 dkim 段落在前、只有 header.i；決定只讀 authserv-id 之後連續的 dkim 段落，遇到其他 method 就停。
- 2026-10-15 · e94bda7 · **PASS**（Task 35 重驗）。相同文字重貼 0 次模型呼叫、id 不變；pending 重新 parse；只補評估的路徑；不可見字元判斷改為至少一個 L／N 字元。

## Task 25 初篩
- 2026-10-15 · 0066949 · **FAIL**。① 地點只做子字串比對，臺北／台北／Taipei 互不相認，同城職缺被排除；remote 判斷沒有處理否定（not remote、非遠端被讀成 remote）。② 薪資在多期間、多幣別、401k、6pm 等情形會讀出錯誤數字（影響僅限顯示與方向分數）。③ RRF 尾端不計、④ 理由檢查、⑤⑥ 被過濾仍保留與重篩 皆 PASS。lead 決定地點加台／臺正規化與城市別名表（Taipei 不命中 New Taipei），否定一律視為未知，薪資有歧義就回傳 None，三者一起修。
- 2026-10-15 · 8689b20 · **PASS**（第二次重驗）。注入寫法全擋、真實格式通過、i／d 一致性檢查；殘餘風險（低）：dkim 結果本身被完全信任。

## Task 26 worker
- 2026-10-15 · a75e84c · **CONCERN**。時區、misfire、補跑邊界、行程內與跨行程防重、失敗後存活與鎖釋放、token 失效寫 failed run、初篩失敗不影響匯入 皆 PASS。中（設計）：補跑只在啟動時檢查，筆電睡過 06:30 且超過 6 小時寬限才醒時當天不匯入（R3）→ lead 決定加每 30 分鐘的補跑檢查。低：EmbedderError 訊息可能帶職缺內容進 log。
- 2026-10-15 · 4a3729c · **FAIL**（重驗）。地點（台／臺、中英別名、Taipei≠New Taipei 雙向）與否定（前置否定，未見肯定被誤判為否定）PASS；薪資回歸：「年終」的年被當單位、「每年調薪」「review yearly」被當第二個期間，原本正確的讀法變成 None。低：竹北、內湖等區名；否定在關鍵字後面（Remote: no）未處理。
- 2026-10-15 · 7272e45 · lead 抽查（年終、每年調薪、review yearly、US$60-80k、5-8萬、多期間仍 None）後合併，不另跑 QA。
- 2026-10-15 · 62b12d8 · **PASS**（Task 26 重驗）。watchdog 醒來補跑、不重複、3 小時退避、與 06:30 不重疊；低：watchdog 遇到忙碌時也記為已嘗試，最壞延後 3 小時重試，接受。

## Task 27 FastAPI M2 端點
- 2026-10-15 · e8cc834 · **PASS**。認證、錯誤格式、狀態規則、匯入 202／409、參數邊界、列表欄位皆通過；低：import_is_running 以取鎖再釋放的方式檢查，可能剛好擋掉 worker → Task 27b。

## Task 29 前端骨架與每日清單
- 2026-10-15 · 9e2e658 · **CONCERN**。safeHttpUrl 23 種寫法、noopener、無 apply／skip、msw 範例由後端 schema 驗證、npm test／build／lint 皆通過。中低：IngestPanel 在兩次輪詢之間完成的匯入不會重新載入清單；run 從未出現時面板永遠停在「匯入進行中」。

## Task 37 程式型驗證器
- 2026-10-15 · 31b1d97 · **退回**（QA 發現 commit 刪除整個 Task 26；原因是 `git reset --soft main` 時本機 main 已前進）→ 重建為 4b765e6。
- 2026-10-15 · 4b765e6 · **CONCERN**。每條 bullet 只看引用條目 PASS；中文數字讀取正確。③ 年份區間收緊後 9b 的「Worked there 2015 to 2018」被移除，最自然的年份寫法變成需要 grounding → lead 決定合併前修。② 只比值不比單位、不讀英文數字詞；④ tech_grounded 只認 92 個詞典詞，20/33 常見技術看不到 → Task 37b（高優先）。
- 2026-10-15 · 1d721a3 · ③ 修正由 lead 抽查（9b 案例、QA 的 3 種年份寫法、數量名詞後仍算數字）後合併；②④ 留待 Task 37b。

## Task 18 通知信 fixture
- 2026-10-15 · 3febe4e · **FAIL**（隱私）。收件人姓名、信箱、電話、追蹤值都已清除；但 ① 一封儲存職缺提醒留有真實第三方的姓名（照片 alt）；② 兩封 logo alt 留有真實組織名稱；③ 真實的 LinkedIn job id、Indeed jk、圖片 id 讓虛構公司名失效；④ fixture 的信件類型分布不均。lead 決定：id 與圖片 id 全換假值、alt 只能是虛構名或空、某一類信件只留 3 封、加雜湊比對的掃描測試；18b 同樣處理。
- 2026-10-15 · 761b35b／8a50b24 · **CONCERN**（18／18b 重驗）。真實 id 0、alt 全空、確認信 3 封、搜尋連結假值化皆 PASS；original_id_hashes.json 含 10 位數 id 的雜湊，約 4 分鐘可暴力反推 → lead 決定不 commit，改在 data/ 本機產生、測試缺檔時 skip。NBSP 正規化寫入 README；LinkedIn 快訊的工作型態只在 HTML，需確認進得到初篩。

## Task 19 LinkedIn parser
- 2026-10-15 · 4a51aab · **FAIL**（初步）。雙本文 12/12、僅文字 12/12；僅 HTML 10/12（相鄰重複職缺被合併導致整封丟棄、未讀薪資）；HTML 未移除隱藏元素，隱藏假卡片可注入或讓整封被丟棄。低：僅文字遇到未知額外行會默默位移 → 改為丟卡並標 partial。
- 2026-10-16 · 2cac399 · **PASS**（Task 19 重驗）。僅 HTML 的相鄰重複與薪資修正；80 組隱藏元素攻擊全擋；未知額外行丟卡標 partial；低：Viewed／Verified 單字徽章仍會位移 → Task 19b。

## Task 37b 驗證器強化
- 2026-10-16 · 1596216 · **CONCERN**。37 的捏造案例全擋；真實經歷 53 條自我引用 0 finding，地名與公司名不產生 warn。漏洞：時間單位不換算（30 個月→30 年、30 ms→30 s、per second→per minute）；量級（10 customers 墊 10M／10 billion）；金額與數量混用（30k users 墊 $30k）。lead 決定三項合併前修。

## Task 21 LLM 備援解析
- 2026-10-16 · 7321f18 · **CONCERN**。捏造檢查正確、隱藏元素剪除、失敗分類正確；「≥2 條同主機連結」規則讓攻擊者外部連結通過、registrable domain 未判斷公開後綴；指令行誤剪 1/9（model risk）。lead 決定合併（白名單只有 LinkedIn／Indeed，不會觸發），修正列為擴充白名單的前提（Task 21b）。
- 2026-10-16 · 7415a13 · **FAIL**（37b 重驗）。時間、量級、金額漏洞都補上；但 1.5 倍容差連同單位也套用，100 ms→140 ms、10 days→14 days 從擋變成通過（退步）。另外 years↔months 等值被過度阻擋、NT$ 與 US$ 互墊。lead 決定：同單位完全相等、跨單位換算後容差 ≤2%、年月 12 倍數等值、金額依幣別細分。

## Task 38 style_rules
- 2026-10-16 · 684d523 · **CONCERN**。registry（缺函式時 api／worker 啟動失敗、停用不算、sync 不覆蓋）PASS；規則比 spec §5 窄：破折號漏掉 ⸺／﹘／--；PHP 只擋第一個字是 PHP 的 bullet、PHP8 與 Laravel 未涵蓋；職稱後技術只看括號。lead 決定全部合併前修，另加 rule 表 id／check_fn 的 CHECK 與 README 說明。

## Task 39 claim_supported 評審
- 2026-10-16 · 2e2d5d7 · **FAIL**。證據必須是 bullet 自己引用的條目、注入只當資料 PASS；涵蓋檢查以子字串比對（3 被 30% 蓋過、Go 被 Google 蓋過）、範圍與所有權類陳述可被漏答、同一 bullet 重複回答只取第一個、第 41 條以後的 bullet 默默通過；模型比對未正規化（日期 snapshot、provider 前綴）。lead 決定全部合併前修，並加 covers_full_bullet 與內容詞涵蓋率檢查。
- 2026-10-16 · 9367ecc · **PASS**（Task 38 重驗；規則部分）。所有反例修正、無新誤報。migration 0005：新舊 id 碰撞時刪掉帶有使用者停用設定的舊列（中低）→ 合併前改為保留舊列的 enabled／description；自訂規則 id 不合格時整個升級失敗且不說是哪一列 → 改為列出不合格的 id。
- 2026-10-16 · aeabb08 · **PASS**（Task 39 重驗）。所有繞過寫法皆擋、停用詞或同義詞灌水擋、正常改寫與中文 bullet 不誤擋；殘餘：company-wide、全公司等範圍詞可在 70% 容忍內漏掉 → Task 39b。
