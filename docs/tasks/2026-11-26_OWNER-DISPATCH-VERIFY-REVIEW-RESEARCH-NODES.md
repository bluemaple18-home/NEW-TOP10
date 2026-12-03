# 派工卡：查清 11/25 review→研究六節點，據實裁定後收尾

任務 ID：TOP10-VERIFY-REVIEW-RESEARCH-NODES-20261126
卡片類型：Owner 決定／派工（control artifact，CC 代轉；唯讀查核）
派工對象：Codex
請讀：`2026-11-25_TOP10-GUARD-UNBLOCK-RECEIPT.md`、`2026-11-25_CC-REVIEW-VERDICT-GUARD-CHANGES.md` → 本卡

## 目的（唯讀）
查清 11/25 rollup 標 degraded、缺事件的**六個節點**真實狀態並據實裁定：
`external_review_harness`、`ai_review_adapter`、`disagreement_next_actions`、`fog_map`、`research_worker`、`pm_research_harness`。

## 要回答的唯一問題
這六節點缺事件，是 **(a) 預期合理**（今天無人 review 停用、且沒跑 attended review／研究接收，所以本來就沒有今日新事件＝正確的 degraded）還是 **(b) 真有管線壞掉**（該跑的東西沒跑成、或接收斷了）？

逐節點給判定與證據：各自應由誰產生、11/25 有沒有被觸發、沒事件是「依設計沒觸發」還是「觸發了但失敗」。

## 硬界線
- **唯讀**：不重送 GPT／Gemini、不重跑 daily、不改排程、**不得為了讓節點變綠而啟用無人 review**。
- **不得拿 11/23 packet 的既有接收冒充今日新接收**（沿收尾卡既定）。
- 若判為 (a) 預期合理：說清楚並收尾；可**附帶**一句判斷「rollup 把『刻意停用的車道』計成 degraded 是否只是噪音」——若是，提最小建議（例如停用車道應標 not-applicable/skipped 而非 missing），但**本卡不授權改碼**。
- 若判為 (b) 真缺陷：界定範圍與最小修法，**不自行擴大**；回報等 Owner 裁。
- 同一 blocker 第 3 次失敗即停；缺關鍵資訊也停。

## 收尾要求
查完把三個殘留的最終狀態一次講清楚，不混成一段：
1. 新版本自然排程回執——仍待今日（平日）17:30 自然週期，不可用手動 11/25 冒充。
2. 刪檔程序歸因——歸 ai-core 既有外接碟/共享快取調查（任務 `AICORE-EXTERNAL-VIBECODE-EPERM-20261125`），非本卡。
3. 本卡六節點裁定（a 或 b，逐節點證據）。

## 證據入口
- `R/artifacts/harness_status/2026-11-25/daily-2026-11-25/`（節點事件與 rollup 原件）
- 收尾卡既列的 `<evidence-root>` 與各 acceptance.json
- 無人 review 停用狀態：`com.new-top10.external-review` disabled／unloaded、preflight OWNER_HOLD
