# Owner 決定：解堵補跑今天 + 治根治「儲存守門員連三犯」

任務 ID：TOP10-DAILY-UNBLOCK-AND-GUARD-RIGHTSIZE-20261125
卡片類型：Owner 決定／派工（control artifact，CC 代轉 Owner 口頭決定；不含實作碼）
派工對象：Codex（§B1 的 ai-core 部分屬 fleet／ai-core 範圍）
請讀：`2026-11-25_TOP10-DAILY-STOP-AND-STALE-STATUS-TRIAGE.md`（本次排查）→ 本卡

## 背景（CC 已獨立核對屬實）
今日 11/25 17:30 自動排程**有啟動**，但 ~17:42 被 **ai-core shared cache 掃描的 mid-scan ENOENT**(掃到一半某檔消失)絆倒：守門員 fail-close 終止 process group 並**上持久鎖**(`automatic_clear_allowed=false`)。**非容量/RSS/swap 問題**(餘量 219GB、RSS 311MB)。另：失敗後狀態紀錄器把 11/24 的成功貼上 11/25 日期，吐 **8 個假綠燈**(整體 rollup 仍 degraded)。CC 核對：無 `clawd_send_status_2026-11-25.json`、無 `ranking_2026-11-25.csv`、鎖在、`automation_status` 仍 11/24。**報牌今天沒出。**

此為兩週內第三次 daily 被**儲存守門員**(非 daily 本身)絆停：retention 鎖 → 容量差 0.6G → 今天掃描 race。共同根＝守門員對**暫時/良性狀況**過度 fail-close + hard-lock。

## Owner 決定
**先安全解堵、補跑今天把報牌擠出去；同時把「守門員碰到暫時/良性狀況就 hard-lock」當成這次的根因修則治掉。** 出貨與治根並行。

---

## §A 解堵補跑今天（即時、有界）
1. **走既有恢復入口**處理 denial(`R/logs/storage_safety/restart_denied/daily.json`)，**不手動清鎖、不繞 isolation、不 /tmp fallback、不提高容量**。
2. 補跑前先唯讀確認**無未決送達**(今日無 send status＝無 pending，安全)；**不得拿 11/24 訊息冒充今日**。
3. **手動補跑一次**今日 daily publish。完成 OK → 今日真實 Discord 送達，記真實結果與回執。
4. **停損線**：若又踩同一 scan race(或任何 guard 停止)→ **停手回報，不 loop、不重試第二第三次、不為了推過去而弱化守門員**。轉 §B 處理後再議補跑。

## §B 治根（這才是連三犯的根；可與 §A 並行排，但不為趕 §A 而走捷徑）

### B1 — ai-core shared cache 掃描（fleet 範圍，非 TOP10-only）
- 讓掃描**容忍 mid-scan entry 漂移**(列舉後、stat 前檔案消失 = 正常共享快取行為，應**跳過該筆**而非致命)，並正確處理 root/symlink/跨卷漂移反例。
- **分辨良性 vs 真危險**：良性(非關鍵快取檔瞬間消失)→ 跳過/有界重試；真危險(cache root 不見、損壞、真容量不足)→ 才停。
- 守門員對**已消失的暫時/良性狀況不應留持久鎖**，應允許自我恢復；持久鎖保留給真容量風險。
- **不得** blanket-ignore 所有 FileNotFoundError、不得提高容量、不得移除保護。先查既有處理與測試，不另建服務。
- **補強 attribution**：下次發生時 receipt 要能記下**消失的檔名與 writer identity**(本次查不出就是因為沒存)，以後才追得到是誰在動快取。
- 此改動服務全 fleet(Codex＋Claude 都吃同一 gate)，須對稱、不得改成單專案特例；與既有儲存標準一致。

### B2 — TOP10 跨日假綠燈
- recorder/wrapper 補**輸入日期/當次身分/started_at 的拒絕邊界**：失敗的 run **絕不可**用昨日 status 產出今日 ok/pass;停止時記真實失敗。
- 保留今日 8 個誤報節點原件供驗證，不得只改畫面狀態。

## 驗收
- §A：今日(或解堵後最近一次)daily 真實完成並有 **11/25 送達回執 CONFIRMED**；或若再踩 race 則如實停止回報(不假綠、不冒充)。
- §B1：對 mid-scan 漂移/root/symlink/跨卷反例有測試覆蓋，良性跳過、危險才停、良性不留持久鎖；保護未被弱化。
- §B2：失敗 run 不再產今日假成功節點，有測試覆蓋。
- 三者真實邊界驗證過後，才按既有恢復入口決定是否需再正式補跑。

## 邊界
- 不弱化安全保護、不提高容量上限、不繞 isolation/lifecycle、不手動清鎖、不盲重送。
- 守門員「右尺寸化」= 分辨良性 vs 危險 + 可自我恢復，**不是**關掉保護。
- 同一 blocker 第 3 次失敗即停(AGENTS.md)；§A 補跑踩 race 不重試疊卡。

## §A-附 授權：recover 入口窄修（Owner 2026-11-25 授權）
Codex 回報：§A 走既有 recover 時，一個**本輪留下、僅含 manifest／空 tmp、無存活使用者**的孤兒**測試 root** 因缺 session 檔被原 recover 拒絕；Codex 未手動刪(遵「不繞保護」)，回問授權。
**Owner 授權窄修**原 recover 入口：經**身分 + 程序核對確認無活著主人**後，才能安全釋放此類孤兒 root。與本卡「安全機制右尺寸化(分辨良性 vs 危險、不弱化保護)」同精神。
**邊界(硬)**：範圍限原 recover + 直接測試；**不碰正式 daily marker**、不新增服務、不放寬成「缺 session 即可清任意 root」——必須先驗證無活主人才釋放；補測試覆蓋(有主人/活程序時仍拒)。此屬 lifecycle/ai-core fleet 工具，改動須對稱、可回退。

## 證據
- 排查：本目錄 `2026-11-25_TOP10-DAILY-STOP-AND-STALE-STATUS-TRIAGE.md`
- denial/receipt：`R/logs/storage_safety/restart_denied/daily.json`、`R/logs/storage_safety/receipts/daily/daily-20261125T093003Z-88618.json`
- ai-core gate：`A/scripts/runtime_cache_capacity_gate.py:281-288`
- recorder：`R/scripts/run_daily.sh:166`、`R/scripts/record_top10_daily_status_events.py:40-54`
