# 派工卡：先查 FOG「量測逾時又 latch」根因，再解堵恢復

任務 ID：TOP10-FOG-METER-PATHS-LATCH-20261126
卡片類型：Owner 決定／派工（control artifact，CC 代轉）
派工對象：Codex
請讀：收尾卡六節點裁定、`fog-repair-status-20261123`（no-latch 修補背景）→ 本卡

## 背景（CC 已獨立核對）
FOG 每小時研究 worker（獨立 runtime `…/TOP10-runtime-automation-ec08e84`）自 ~11/24 被 **持久 latch**：
`logs/storage_safety/restart_denied/fog-research-worker.json`，reason `METER_PATHS_PROBE_DEADLINE_EXCEEDED`、`automatic_clear_allowed=false`、root_invocation_id `fog-research-worker-20261123T165601Z-57738`；launchd runs=24、last exit 75、至今未再跑。

## 關鍵疑點（先回答這個）
FOG 之前的唯一修補是 **no-latch**（純逾時只跳過該輪、不該永久 latch）。但這次一個逾時**還是 latch 了**。先查清：
- **(a) no-latch 根本沒蓋到 `METER_PATHS_PROBE` 這條探測路徑**（它與 no-latch 修的那條是不同 gate）？還是
- **(b) no-latch 沒部署到 FOG 這個 runtime（ec08e84）**（daily runtime 有、FOG runtime 沒有）？還是
- **(c) METER_PATHS 逾時本身是真問題**（量測真的卡住，不是純偶發逾時）？

逐項給證據：這條 latch 由哪段碼寫入、no-latch 修補實際覆蓋範圍、FOG runtime 的程式 pin 是否含該修補。

## 順序（這次先查後解，不可顛倒）
FOG 一跳過就 latch，**先解堵會馬上再鎖**，所以：
1. **先唯讀查清** (a)/(b)/(c)，定位為何逾時會 latch。
2. 查清後**才**經**既有恢復入口**解堵、恢復 FOG 排程。
3. 若根因是 no-latch 未覆蓋/未部署 → 最小修法補上（讓這條探測逾時也只跳過不 latch），界定範圍、回報等 Owner 裁；**不自行擴大**。

## 硬界線
- 唯讀查完才動手；**不手動清鎖、不繞保護、不提高量測 deadline 或容量上限**當作修復。
- latch 的解法是「讓純逾時不 latch」，不是「把逾時門檻調鬆到不會觸發」。
- FOG 是研究（第三順位）、不擋報牌；但「整個停住」是 Owner 底線，須恢復。
- 同一 blocker 第 3 次失敗即停；缺關鍵資訊也停。
- 不動 daily／review 排程；不重送、不補跑 daily。

## 驗收
- (a)/(b)/(c) 有證據定論；FOG 經原恢復入口解堵、能再自然跑成一輪（有新 guard 回執）；若補了修補，附純逾時不再 latch 的測試。
- 回報沿用三殘留收尾格式：①17:30 自然 daily 回執（另事）②刪檔歸因（ai-core）③FOG 本卡結果。

## 證據入口
- `…/TOP10-runtime-automation-ec08e84/logs/storage_safety/restart_denied/fog-research-worker.json`
- 同 runtime 的 guard receipts、FOG worker 入口與 METER_PATHS 探測碼
- no-latch 修補所在 commit／檔案（對照 daily runtime `bcc36b8a` 是否含、FOG runtime pin 是否含）
