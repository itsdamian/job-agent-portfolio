# job-agent

個人求職 Agent：每天從 Gmail 的職缺通知信匯入新職缺並依適配度排序；以經歷資料庫為唯一事實來源（RAG），對職缺做適配度評估，並產出每句話都能追溯到真實經歷的一頁式客製履歷。

- 規格：[specs/job-agent/spec.md](specs/job-agent/spec.md)
- 真實資料放在 `data/`（已 gitignore）；demo 與 CI 使用假資料 seed。
