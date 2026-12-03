# CC 裁定：live 樣本保護留著是對的，但這還沒解釋到正式 FOG 事故

裁定者：CC（唯讀 Level A 顧問，本人讀 storage_safety.py:1160-1185、2990-3030 與引用行）
對應：Codex 的 FOG live-sample 查核摘要（`test_fog_storage_observation_recovery.py:237`、`storage_safety.py:3005`/`:1167`）

## 裁定一：同意他的自我糾錯與最小建議
- `storage_safety.py:1166-1167` 的契約確實要求**至少一筆有效 live 樣本**（rss，必要時含 swap）才算數；首次帶 PID 取樣就 timeout → 例外發生在 `samples.append(... phase="live")`（:3005 區）**之前** → 零 live 樣本 → `MISSING_VALID_LIVE_RESOURCE_SAMPLE`。
- 這是**正確的 fail-closed**：連一筆健康讀數都沒有，就不能宣稱「良性、可安全跳過」。**保護留著，對。**
- 他把「上一輪誤設為成功正例」的 fixture **改列為負例（本該擋）**，方向正確，我認可。

## 裁定二（關鍵）：這條不是正式事故 latch 的原因，不得混為一談
- 正式事故回執是 **1 筆 preflight + 6 筆 live**，所以 `has_valid_live_sample` 為真 → 正式 latch 的原因**不是** `MISSING_VALID_LIVE`。
- 正式 denial marker 的 reason 是 `METER_PATHS_PROBE_DEADLINE_EXCEEDED`，且收尾捕捉器只留統一的 `TIMEOUT_SKIP_FINALIZATION_FAILED`。**真正的問題是：有 6 筆健康 live 讀數之後、後續（很可能是 final 收尾）取樣逾時，卻仍 latch。那正是 no-latch 本該跳過的情境。**
- Codex 自己也標了「當次最先拋出的次級例外無法從現存紀錄唯一還原」。所以：**他定位到的是一條合法保護，不是正式事故的根因。根因仍未重現、未解釋。**

## 裁定三：FOG 解堵的真正 gate＝重現正式時序的正例
必須建這個正例才算查清（也是 FOG 修法的驗收）：
- **先成功登記 ≥1 筆有效 live 樣本，再於後續／收尾取樣逾時** → 斷言結果是 **SKIP（不 latch）**、reason 為良性跳過碼，**不是**持久 denial。
- 若這個情境**仍 latch** → no-latch 對「健康讀數後才逾時（含 final/收尾逾時）」這條路**覆蓋不全**，那就是正式事故的真缺口，要補（讓這條純逾時也只跳過不 latch）。
- 若這個情境**正確 SKIP** → 那正式 latch 來自另一條有別於純逾時的收尾失敗路徑，須單獨定位那條。
- 兩者都要先重現正式時序（live 在前、timeout 在後）才能定論；不得拿「零 live 樣本」那條負例冒充。

## 裁定四：接受測試覆蓋被高估的誠實下修
- 若前導的 live-sample gate 會把那些 live worker-lock／receipt 負例一起擋掉，則「21 PASS」**不能**各自宣稱該保護已驗。接受此下修，先前 FOG 測試 PASS 不當成保護已驗證之證明。見 [[no-root-cause-claim-without-controlled-comparison]]。

## 界線
- 本輪唯讀；測試重構方向我批（負例改列、另建正式時序正例）。
- 但**正式 FOG 解堵仍 gated**：在「6 live + 後續逾時」正例跑出並確定會 SKIP-不-latch（或補到會）之前，不解鎖、不調鬆 deadline／容量。
- 修法是「讓純逾時（含收尾逾時）不 latch」，不是放寬門檻。
