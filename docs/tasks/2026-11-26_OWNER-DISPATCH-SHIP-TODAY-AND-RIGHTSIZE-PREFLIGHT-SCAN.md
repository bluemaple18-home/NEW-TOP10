# 派工卡：先把今天報牌送出 ＋ 右正化「開工前容量預掃」範圍

任務 ID：TOP10-DAILY-PREFLIGHT-SCAN-RIGHTSIZE-20261126
卡片類型：Owner 決定／派工（control artifact，CC 代轉）
派工對象：Codex（Mainline）
請讀：`2026-11-26_CC-REPORT-NATURAL-CYCLES-DAILY-DISCORD.md`、`daily-discord-real-blocker-cache-retention`(記憶) → 本卡
Owner 定調：**先出今天報牌，同時治根。**

## 今晚實況（CC 已獨立核對）
- pnpm code22 gate 修補**已上線**（live `runtime_cache_capacity_gate.py` = `2f77df7f…`），今晚**無新永久鎖**（no-latch 有效）。
- 17:30 daily 有跑，17:48 死在 **掃描逾時 code 23**（`ManagedCacheTimeoutError`）：身分/容量/卷資訊各數十 ms 過，**卡在 `scan` 階段兩次各 ~4.87s 未完成**（attempt 預算 5s）→ 整輪 TIMEOUT_SKIPPED → 報牌未出。Discord 18:19 回讀 0 則。
- 根讀：daily 開工前的容量預掃掃的是**整個共用大快取** `/Volumes/VibeCode/Development/Managed-Caches/ai-core`（含別專案 pnpm-store 等數千檔）、在偶發慢窗的外接碟上 → 掃不完 → 報牌被自己的守門員擋掉。報牌資料/邏輯本身是好的。

## A. 先出今天報牌（第一順位）
- 以**既有**手動入口送出今天 11/26 報牌；若因掃描慢窗再次逾時，**最多再試一次**即停，不無限重試、不放寬門檻、不手動清鎖。
- 送達後**唯讀驗證**：`clawd_send_status_2026-11-26.json` `delivery_outcome=CONFIRMED`、message_id、訊息 SHA 與排名一致；回報實收。
- 這是把今天內容送出，不等於穩定路徑結案。

## B. 治根：右正化預掃範圍（唯讀查清 → 最小修 → 等審）
查清並回報：
1. daily（及 FOG）開工前容量預掃的 `root` 到底是「整個共用 managed cache」還是「本 job 自己的 metered 子範圍」？若是前者，**為何報牌預掃需要掃別專案的 pnpm-store/uv archives**？
2. 能否**右正化成只掃 daily 自己該計量的範圍**（讓這道預掃從數千檔→自己的小範圍，掃描 ms 級完成），而**不放寬** deadline/容量/身分/跨 device 任何保護？
3. 或「把會被計量的熱路徑收斂/快取結構調整」使掃描恆定快（見記憶 [[unified-storage-standard-workbench-warehouse]]：外接=倉庫大冷、別讓報牌開工卡在掃倉庫）。
- 界定最小範圍、附前後掃描耗時證據，**回報等 Owner/CC 裁**；不自行擴大、不改碼未審先上。共用 Core gate 改動須對稱（[[shared-rule-fixes-must-be-symmetric]]）、可回退、兩人審 + CC 直讀放行。

## 硬界線
- 不放寬 deadline/容量/門檻當修復；不手動清鎖、不繞保護；不動 review 排程、不重送 GPT/Gemini。
- 同一 blocker 第 3 次失敗即停；缺關鍵資訊也停。

## 三殘留（沿既有格式回報）
1. 今天報牌手動送達 + Discord 實收（A 的結果）。
2. 預掃右正化查清與最小修提案（B，等審）。
3. FOG 第 29 輪 code22 舊鎖仍待另張窄修卡（gate 已修但舊 marker 不自動清）；刪檔歸因仍屬 ai-core `AICORE-EXTERNAL-VIBECODE-EPERM-20261125`。
