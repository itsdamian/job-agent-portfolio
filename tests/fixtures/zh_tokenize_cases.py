"""Traditional Chinese technical sentences and the query terms each must be findable by.

Used by tests/unit/test_tokenize.py to measure segmentation quality. A query term hits when
tokenize(term) yields no single-character CJK token (matching single characters says nothing)
and every token is among the sentence's index tokens. Threshold agreed with QA: >= 26 / 28.
"""

CASES: list[tuple[str, list[str]]] = [
    ("負責後端排程系統的設計，以 Celery 定時執行報表產生。", ["後端", "排程", "報表"]),
    ("將單體應用拆分為微服務，並以訊息佇列串接各服務。", ["微服務", "訊息佇列"]),
    ("導入權限驗證機制，整合單一登入與角色權限管理。", ["權限", "驗證"]),
    ("維護前端元件庫，使用 React 與 TypeScript 開發管理後台。", ["前端", "元件"]),
    ("規劃雲端架構，將服務部署到容器平台並設定自動擴展。", ["雲端", "容器"]),
    ("優化資料庫查詢效能，建立索引並改寫慢查詢。", ["資料庫", "索引", "慢查詢"]),
    ("建置持續整合與持續部署流程，縮短上線時間。", ["持續整合", "持續部署"]),
    ("設計非同步佇列處理大量訂單通知。", ["非同步", "佇列", "訂單"]),
    ("撰寫單元測試與整合測試，提升程式碼品質。", ["單元測試", "整合測試"]),
    ("建立監控告警與日誌收集，提升系統可觀測性。", ["監控", "日誌", "可觀測性"]),
    ("串接第三方金流與物流介面。", ["金流"]),
    ("以全文檢索與向量檢索實作語意搜尋功能。", ["全文檢索", "向量檢索", "語意搜尋"]),
]
