# CC 放行今天報牌窄修 ＋ Owner 治根定向：A 解耦為主、B 反轉為輔

審查/裁決者：CC（唯讀 Level A 顧問，本人直讀 `runtime-working.diff` 四檔與測試、shasum 綁定）
對應：`2026-11-26_...GATE-PNPM-GENERIC-...`（gate 已上線）、今晚 daily 兩次失敗（17:48 掃描逾時 code23 skip、19:05 取樣節奏 code22? → `LIVE_SAMPLE_CADENCE_EXCEEDED` latch）、拉高視角對話。
Owner 高度決定：**報牌是第一順位,不該被儲存守門員永久停掉 → A 解耦為主、B 反轉為輔。**

---

## PART 1｜今天先出：窄修包 GO（有條件）

### 裁決：GO — 可建本機 commit、審定後經原恢復入口解今天的鎖並送出今天報牌
綁定四檔實體 SHA-256（本人核對＝review-request）：
- `app/storage_safety.py`：`edd3a96ebe331c763d91a3ccb21b83960c4500dc832f9df5cdfb3a700566fa20`
- `scripts/activate_automation_runtime.py`：`55521b0aa0b74705ca1db9af9a3845f5b1eed401049443767948762cb3964468`
- `tests/test_storage_safety.py`：`aa6f0d8e15386bc717d012611f055dc87e418d776fdc8b9fc4f0ff958403f525`
- `tests/test_automation_runtime_activation.py`：`61981d8e6da4930ea4b56373159721bca906dda0db7e1e8db85171c59be4d989`
base `54912217…`；唯一既有 dirty 為前輪已審 guard dd80。

### 我實際查到的
- **cadence 修法不放寬門檻**：daily 取樣提前到最多 28 秒（原 ~57s）、多留餘裕；**硬 60 秒上限與真失明停損不動**；測試有「真跨 60 秒→仍 latch」負例（`completion_gap 60.005 → LIVE_SAMPLE_CADENCE_EXCEEDED`）。是加餘裕,不是偷鬆。
- **恢復入口綁死本事故**：只認 root `…bbd32b4`、invocation `daily-20261126T104633Z-17932`、marker/archive SHA；且**必須先部署修復 guard（SHA edd3a9）才准解**、Core gate SHA 重驗、fresh 容量准入、forward/rollback 每步重驗 source，20 條 fail-closed + rollback 保全測試齊。不是「任意 cadence 都能清」,不手清鎖。
- 74 項相關測試 + 兩名獨立 reviewer（找到 bootstrap 前 source 漂移 P1，R1 修復後各 73 關閉）。無 P0/P1。

### 授權與順序
1. **授權**在 TOP10new 建**本機 commit/分支**供審（若在預設分支先開分支）；**不含推送/部署/解鎖**以外動作。
2. commit 後四檔 SHA 須等於上列；Codex 重核 root/HEAD/index 未混其他 staged 工作 → 交 CC 最終直讀確認 → 才部署 guard。
3. 部署後經**原恢復入口**解今天的 cadence 鎖 → 消耗當天剩餘那次 daily（最多 2 次、不因新 source 重置額度）→ 送出今天報牌。
4. **唯讀驗 Discord 實收**：`clawd_send_status_2026-11-26.json` `delivery_outcome=CONFIRMED`、message_id、訊息 SHA/排名一致,才算今天出貨。

### 誠實界線（這包能做/不能做）
能把**今天這顆鎖解開、把今天報牌擠出去**；**不能**讓報牌從此穩定自動出——它只治「取樣節奏」一種,**沒碰「掃描逾時」那種**（慢窗仍會跳過該輪、當天可能不出）,也**不是**治根。治根見 Part 2。同一 blocker 第 3 次失敗即停。

---

## PART 2｜治根定向（Owner 已拍板：A 解耦為主、B 反轉為輔）

**原則**：報牌發布**移出重型外接容量掃描的關鍵路徑**;儲存守門員**不得有權永久 latch 報牌**。

- **A 解耦（主）**：daily 發布路徑只做**輕量/免外接容量全掃**的檢查；容量與 trim 顧慮交**背景清潔工**,它可以失敗/跳過但**永不停掉發布**。所有**計時類**條件對發布**完全放行**。
- **B 反轉（輔）**：殘留的任何 guard,只有**真容量/身分危險**才永久 latch;**計時類（掃描逾時、取樣節奏、探測 deadline）一律只跳過、絕不鎖**,對稱 daily+FOG。
- **不做**：不弱化真容量保護;不新增第二套 guard/runtime/ledger/部署器;measured minimum（見 CLAUDE.md PRODUCT_FIT）。

**流程（架構/子系統級 → 先設計後改碼）**：
1. 先出**唯讀設計提案**：到底哪一段從報牌關鍵路徑解耦、輕量檢查是什麼、背景清潔工落點、blast radius、可回退性;量測現況（報牌發布實際需要掃什麼 vs 現在掃什麼）。
2. 設計交 **Owner/CC 審**後才改碼。不先擴成大工程。
3. 改碼走原紀律：對稱、可回退、兩名獨立 reviewer + CC 直讀放行、經既有入口。

**順位**：A/B 是報牌穩定的治根（緊接今天先出）。C（把熱路徑/快取搬回內接碟、消外接慢窗）另評,屬儲存架構([[unified-storage-standard-workbench-warehouse]]),可排後。

## 殘留（不混進本包成果）
今天 Discord 實收（Part 1 做）；FOG 第 29 輪 code22 舊鎖（gate 已修、舊 marker 另窄修清）；刪檔歸因屬 ai-core `AICORE-EXTERNAL-VIBECODE-EPERM-20261125`；研究題材 `TOPIC_SUPPLY_EXHAUSTED`。
