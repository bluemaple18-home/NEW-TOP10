# DAILY-DEDUP-SHORT-EXIT-GUARD-RECOVERY

狀態：Owner 已核准正式恢復，組合版已備妥，正式容量准入 NO-GO
原生 thread：`01a23615-7e6d-7873-b399-b73aa78acf48`（host：local）
交接日期：2026-12-02；新對話負責此卡，舊對話不並行實作
專案：TOP10new
Owner 指示：2026-12-02「那開一張票去新的地方開始處理吧」。

## 目標與驗收

修復「當日已有成功送達收據，原排程再次執行時正常去重退出，卻因缺少 live 資源樣本觸發持久停損」的銜接問題，恢復可驗證的日常自動報牌。不得用重送已完成報牌證明修復。

1. 沿正式 wrapper 與 guard 重現本次時序，保存能抓到同一故障的失敗案例：同日 CONFIRMED → 不重建 ETL、不再次發送 → 快速退出 → 原 guard 落 `MISSING_VALID_LIVE_RESOURCE_SAMPLE` denial。
2. 選最小既有接縫修正：可信去重結果能安全結束且不毒化下一輪；不可把任意 exit 2、任意快速退出或缺採樣泛化為成功。真實工作欠缺有效 live 樣本、壞／未決收據、身分錯誤及資源異常仍須 fail closed。
3. 回歸至少覆蓋：有效 CONFIRMED 去重且不 latch；DELIVERY_PENDING／UNKNOWN 不重送；損毀或日期／目標／內容不符的收據不放行；真正執行卻欠有效樣本仍擋；跨日新日期正常執行。收據與 guard 語意需一致，不能捏造量測。
4. activation／rollback／teardown 從 handler 逐副作用驗失敗狀態，按 Owner 規則由兩名盲 Reviewer 獨立執行；固定 diff/hash、容量／監控／停損、原生載入及回退證據齊全。
5. 現役恢復須使用既有同 root 的 operator／activation recovery 入口，先核目前 root invocation、持鎖／程序群靜止、原件備份與新修法版本；不得手刪 marker、force 或放寬資源保護。已完成重現、修復與審驗的候選應先具體備妥，再處理原閘門要求的啟用決策。
6. 結案以正式恢復及下一次真正需要報牌的流程、當日排名與 Discord 遠端逐段全文／ID／SHA 對齊為準。單次測試綠燈、解除 marker、bootstrap 成功或狀態文案均不足。

## 已核事實與證據

2026-12-02 17:12 唯讀查核：

- 11/30 報牌於 12/1 補送成功；12/1 報牌於當日約 19:03 提前送出。遠端仍各有一份、每份 15 段全文，日期／排名／訊息 ID／SHA 一致，沒有重送。
- 12/1 提前流程 `daily-20261201T105817Z-62403`：guard OK、child 0、程序群靜止、restart_denied=false。這是人工提前一輪，非自然週期。
- 12/1 20:05 原 daily 自然再次啟動：`daily-20261201T120505Z-96391`，publish log 顯示「同日既有送達收據；事件恢復結果=0，本次不重建 Daily」，child exit 2。
- 本次 guard elapsed 3.337 秒，`peak_rss_bytes=null`，最後 STOPPED／`MISSING_VALID_LIVE_RESOURCE_SAMPLE`，`restart_denied=true`；原生 label 最後 exit 70。這些是現存實證，根因與最小修法仍需受控重現，不能僅憑時間推論全部細節。
- 持久 marker 存在，`automatic_clear_allowed=false`，root invocation 為上述 20:05 ID。12/2 17:12 尚無今日 send receipt，原 calendar 仍工作日 20:05；目前會被停損擋住。

正式唯讀 runtime：`/Volumes/VibeCode/Development/TOP10-Runtimes/TOP10-runtime-automation-bbd32b4`

重要現役原件（續接必須重新核身分與版本，不沿用舊授權 token）：

- `logs/storage_safety/daily_latest.json`
- `logs/storage_safety/receipts/daily/daily-20261201T120505Z-96391.json`
- `logs/storage_safety/restart_denied/daily.json`
- `logs/daily_publish_20261201.log`
- `artifacts/clawd_send_status_2026-11-30.json`
- `artifacts/clawd_send_status_2026-12-01.json`

專案內證據：

- [最新交接](../../.work/ship-today-rightsize-20261126/CURRENT-WORK.md)
- [11/30 補送實收](../../.work/ship-today-rightsize-20261126/catchup-20261130-send-20261201/discord-acceptance.json)
- [12/1 提前報牌實收](../../.work/ship-today-rightsize-20261126/early-daily-20261201/discord-acceptance.json)
- [12/1 成功原 guard](../../.work/ship-today-rightsize-20261126/early-daily-20261201/guard-final.json)
- [margin 非必要門檻的真實證據](../../.work/ship-today-rightsize-20261126/early-daily-20261201/optional-margin-proof.json)
- [既有 same-root recovery 與入口交接](2026-11-25_TOP10-GUARD-UNBLOCK-RECEIPT.md)

## 範圍與限制

- 先 CodeGraph 查 `run_daily_publish.sh`、`daily_publish_lock.py`、`scripts/storage_safety.py`、`app/storage_safety.py` 與既有 recovery/activation 接縫，再讀最少原件。
- 開發 checkout 為 `/Users/mattkuo/TOP10new`，HEAD 最近核為 `bd0ddf8ba2afcdd30027b3c4a96e4bddbfcffd43`，已有多條其他工作差異，包括本輪資料備援及其他人的 XBRL／基本面修改；禁止 reset、stash、清理、覆寫或混入本卡。現役與開發來源亦有已部署未提交差異，須逐檔核 baseline。
- 禁移除同日防重送、放寬日期／來源／單位／完整性／容量／程序身分閘門，禁為修本卡重新送 11/30 或 12/1；送達不明只唯讀對帳。
- 保留原 20:05 calendar，除非 Owner 另明示變更；不得新增無人 review 排程、registry、FSM、DB、writer 或第二 runtime。
- 已完成回收 2/2 不重做；解耦／研究組接收、歷史 margin 355 鍵、其他 XBRL 工作均非本卡範圍。
- 新對話單獨承擔本卡 TOP10 修復的 Mainline／實作／審查整合與驗收；本舊對話僅交接，不並行修同一來源。依最新 Owner AGENTS 核原生 Goal 與實際授權，驗收後才完成，不自行設 token budget。
- 本卡不得擴大既有正式部署或對外發送權限；沿原授權與既有閘門推進。若確有新增必要權限，先做完可審查候選及驗證再提出最小缺口。

## 下一步

新對話先核現役停損、卡片證據、原生 Goal 與工作樹差異，建立正式去重短流程的失敗重現，再做最小修復。不要重跑已通過的資料／Discord 驗收，也不要先清 marker 碰運氣。

## 12/2 修復候選與現役阻塞

### 去重與資源守衛

外接重現走真正的 Daily wrapper、送達事件驗證及 guard，讓子程序先於第一筆採樣完成。原版回傳 guard 70、child 2、STOPPED，唯一原因為 `MISSING_VALID_LIVE_RESOURCE_SAMPLE`。現役原件同樣只有 preflight 與 final，elapsed 3.337 秒、peak RSS 未量到。 [RED 測試](/Volumes/VibeCode/Development/TOP10-Checks/TOP10-STORAGE-LIFECYCLE-20261118/evidence/daily-dedup-red-20261202T093219Z/evidence/pytest.log)

候選以現役 HEAD `793bd2c` 開獨立開發分支 `codex/daily-dedup-recovery`。原定 Daily argv 才能傳出持鎖驗證的同日去重結果。驗證綁定現行通知目標、日期、原始訊息與 SHA、payload 來源、送達 ID 及事件，且 ops 明確關閉。原 guard 保留容量、寫入與程序群檢查。短退出收據回報 `ALREADY_CONFIRMED`，peak RSS 保持未量到。原開發 checkout 的逐檔 SHA 已回到開工基線。 [隔離開發 checkout](/Volumes/VibeCode/Development/Codex-Worktrees/daily-dedup-recovery/TOP10new)

### Same-root 恢復與回退

候選沿既有 activation 增加本事故的明示選項，固定 runtime、root invocation `daily-20261201T120505Z-96391`、原 marker 與 archive SHA 及三個修復來源檔 SHA。首次外接故障注入通過 6 個案例，涵蓋接受正確原件、拒絕錯誤 marker／archive／修復來源或容量，以及接管 marker 後失敗並還原原 inode。此組使用真 Git 與程序群及模擬的 launchd。 [恢復測試](/Volumes/VibeCode/Development/TOP10-Checks/TOP10-STORAGE-LIFECYCLE-20261118/evidence/daily-dedup-candidate-recovery-20261202T094104Z/evidence/pytest.log)

### 正式 runtime 與送達

現役原 PG 已以同一檢查確認靜止，原 daily label 已載入且閒置，工作日 20:05。原生唯讀容量與受管快取量測為 PASS，內建 Foundation 可用 29,392,403,468 bytes，外接可用 206,574,752,650 bytes，原 guard 範圍 1,843,785,379 bytes／2,104 檔。正式版本檢查仍回 `RUNTIME_CHECKOUT_NO_GO`，現役 checkout 有 8 個已追蹤既有變更及 1 個未追蹤來源檔。需取得將現役既有差異獨立固定成基線和切換候選的正式操作授權；檢查不放寬。12/2 仍無送達收據，正式 Discord 全文驗收待後續有效 invocation。

## 12/2 盲審修正候選

候選 `2d23a8d495c5df1fdb5fc2b9af9ed9cdc45035ca` 以現役 `793bd2cc852d2b3251f5d908e1c98a40ffc9c9de` 為基底。三個 pinned 修復檔實體內容驗證一致。現役 9 項既有差異與候選檔案無交集，逐檔 SHA 與原 plist／marker／archive 已唯讀封存。原生 Goal 查無現成項目，本次交接只有開卡與開始處理的明示授權。 [完整 diff](/Users/mattkuo/.codex/visualizations/2026/12/02/01a23615-7e6d-7873-b399-b73aa78acf48/daily-dedup-candidate-2d23a8d.patch) · [現役基線雜湊](/Users/mattkuo/.codex/visualizations/2026/12/02/01a23615-7e6d-7873-b399-b73aa78acf48/daily-production-prestate.json)

### 去重信任、容量與收據

矛盾的 sender exit／errors／retry 欄位會拒絕。去重已結束時，保留原 sample phase 並檢查實際收到的末次 RSS／swap。外接資源須先關閉，latest 寫入失敗則沿原 claim 封存 STOPPED。18 個外接回歸案例通過，包含跨日、真工作缺採樣、壞收據、原容量停損及收據投影失敗。 [去重與壞收據](/Volumes/VibeCode/Development/TOP10-Checks/TOP10-STORAGE-LIFECYCLE-20261118/evidence/daily-dedup-repair-dedup-2-20261202T095629Z/evidence/pytest.log) · [資源與跨日](/Volumes/VibeCode/Development/TOP10-Checks/TOP10-STORAGE-LIFECYCLE-20261118/evidence/daily-dedup-repair-dedup-3-20261202T095629Z/evidence/pytest.log)

### 啟用

原 marker 保留到重載、固定來源和鎖讀回、receipt 持久化、訊號收尾與 fresh 容量都完成。接管前再核原 invocation、marker、archive、PG 及排他鎖。只在同一已備份目錄接管。 [啟用與原件驗證](/Volumes/VibeCode/Development/TOP10-Checks/TOP10-STORAGE-LIFECYCLE-20261118/evidence/daily-dedup-deferred-recovery-1-20261202T095840Z/evidence/pytest.log)

### 回退

回退第一個 readback 失敗時，marker 尚在原路徑。最後接管後若發生來源或鎖漂移，回復原 marker inode，嘗試卸載 Daily 並讀回。既有 same-root 備份與 fsync 5 案通過。 [回退驗證](/Volumes/VibeCode/Development/TOP10-Checks/TOP10-STORAGE-LIFECYCLE-20261118/evidence/daily-dedup-deferred-legacy-20261202T095840Z/evidence/pytest.log)

### 收尾

訊號 mask 尚未恢復時，原 marker 保留。若解鎖失敗而 close 仍釋放鎖，先補回同一 marker，再完整釋放資源並回報 NO-GO。鎖漂移、來源漂移、回退讀回、mask 與 unlock 共 5 案通過。 [收尾與故障注入](/Volumes/VibeCode/Development/TOP10-Checks/TOP10-STORAGE-LIFECYCLE-20261118/evidence/daily-dedup-deferred-recovery-2-20261202T095840Z/evidence/pytest.log)

### 複審裁決

兩名原審查者對同一修正 SHA 都判 NO-GO。先前的版本／鎖重驗、回退 readback、訊號 mask、矛盾收據、末次 RSS／swap、投影與外接 close 案例均已複驗。兩個最後接管時序仍阻塞正式啟用。 [審查者 C 的收尾測試](/Volumes/VibeCode/Development/TOP10-Checks/TOP10-STORAGE-LIFECYCLE-20261118/evidence/daily-dedup-independent-c-rereview-20261202-targeted/evidence/pytest.log) · [審查者 B 的故障驗證](/Volumes/VibeCode/Development/TOP10-Checks/TOP10-STORAGE-LIFECYCLE-20261118/evidence/daily-dedup-blind-b-rereview-20261202-r4/evidence/pytest.log)

- 接管原 marker 後、最後提交前，SIGINT 會中斷補償。我另在 fixture 子程序實測 SIGTERM，原 marker 缺席、fixture Daily 保持已載入、鎖可重新取得。 [SIGTERM 原生重現](/Volumes/VibeCode/Development/TOP10-Checks/TOP10-STORAGE-LIFECYCLE-20261118/evidence/daily-dedup-signal-repro-20261202T100331Z/evidence/pytest.log)
- 先解鎖後 close 才報錯時，競爭 FD 能同時取得鎖並看見 marker 缺席。補回原 inode 發生在錯誤回傳後，晚於新一輪可能的准入。 [競爭鎖重現](/Volumes/VibeCode/Development/TOP10-Checks/TOP10-STORAGE-LIFECYCLE-20261118/evidence/daily-dedup-blind-b-rereview-20261202-r4/evidence/pytest.log)

第一輪 Repair 已使用。依 Owner AGENTS 與 `rules/18`，第二輪 Repair 與兩名原審查者的針對性複審需先取得成本核准。正式版本固定及啟用授權仍獨立待處理。

### Zoom-out 全鏈路核對

- **位置**：launchd 透過 storage guard 啟動 Daily。guard 取得 `daily.lock` 後檢查 `restart_denied/daily.json`，通過才啟動 wrapper。wrapper 持有發布鎖，在收據驗證確定同日已送達後回傳去重結果。另一路是 operator activation，在同一把 guard lock 下處理已封存的事故 marker。 [下一輪准入](/Volumes/VibeCode/Development/Codex-Worktrees/daily-dedup-recovery/TOP10new/app/storage_safety.py:2749) · [同日去重](/Volumes/VibeCode/Development/Codex-Worktrees/daily-dedup-recovery/TOP10new/scripts/run_daily_publish.sh:109)
- **影響**：Daily 去重、容量與真實工作採樣已通過隔離驗證。剩餘缺口落在 activation 與下一輪 guard 共用的准入邊界。候選先還原訊號控制，後移走 marker。顯式解鎖後又有可能失敗的 close，兩處都晚於保護仍需維持的時間。 [恢復收尾](/Volumes/VibeCode/Development/Codex-Worktrees/daily-dedup-recovery/TOP10new/scripts/activate_automation_runtime.py:2197)
- **失敗與恢復**：同一個提交界線前，錯誤與訊號都必須能保留原 marker，或持久回復原 inode，並讓競爭的 guard 仍不能進入。下一輪可取得鎖且看不到 marker 時，必須已完成全部可能要求回退的步驟。驗收須覆蓋真實 SIGINT／SIGTERM，以及解鎖副作用已發生才報錯的競爭 FD。正式 launchd 重載與新日 Discord 實收仍待。 [真實訊號](/Volumes/VibeCode/Development/TOP10-Checks/TOP10-STORAGE-LIFECYCLE-20261118/evidence/daily-dedup-signal-repro-20261202T100331Z/evidence/pytest.log) · [競爭鎖](/Volumes/VibeCode/Development/TOP10-Checks/TOP10-STORAGE-LIFECYCLE-20261118/evidence/daily-dedup-blind-b-rereview-20261202-r4/evidence/pytest.log)

### 第二輪 Repair 與複驗

Owner 於本對話回覆「對啊。然後zoom out為啥沒觸發。不是有新規則了嗎」，確認第二輪修復與原兩名審查者複驗。前次將修補視為單點問題，漏判跨模組與正式副作用已達 expanded zoom-out 的觸發條件。第二輪候選為 `60990758401f0add3db04a19bf0bebb971eb5fa7`。 [固定候選 diff](/Users/mattkuo/.codex/visualizations/2026/12/02/01a23615-7e6d-7873-b399-b73aa78acf48/daily-dedup-candidate-6099075.patch)

原 marker 在關閉原 descriptor 時仍在位，dup 持續保有同一 flock。從 marker 接管到提交決定期間暫時阻擋 SIGINT／SIGTERM。最後一次查待處理訊號、持久化與來源及鎖讀回都通過後才提交，並由最後一個 descriptor 的單一 close 交還 guard 准入。最後 close 若已生效才回報錯誤，保留已提交結果並回報釋放未確認。 [提交與釋放](/Volumes/VibeCode/Development/Codex-Worktrees/daily-dedup-recovery/TOP10new/scripts/activate_automation_runtime.py:2192)

主線第一輪外接批次通過 14 個事故恢復案例與 5 個既有 same-root 回歸。兩名原審查者在固定 SHA 上各自複驗，沿 expanded zoom-out 回報位置、影響與失敗／恢復。 [最後交接故障](/Volumes/VibeCode/Development/TOP10-Checks/TOP10-STORAGE-LIFECYCLE-20261118/evidence/daily-dedup-second-review-boundary-20261202T101730Z/evidence/pytest.log) · [既有回歸](/Volumes/VibeCode/Development/TOP10-Checks/TOP10-STORAGE-LIFECYCLE-20261118/evidence/daily-dedup-second-review-legacy-20261202T101730Z/evidence/pytest.log)

審查者 C 對固定 SHA 判 GO，外接獨立執行 5 個最後交接案例與 8 個回歸。以原路徑、捕獲 inode、持久收據與 CLI 結果互相核對，並實測下一輪 guard 取鎖後查到 marker 時回 75、未啟動 child。 [交接複驗](/Volumes/VibeCode/Development/TOP10-Checks/TOP10-STORAGE-LIFECYCLE-20261118/evidence/daily-operation2-blind-c-6099075-targeted/evidence/persisted-state.json) · [准入回歸](/Volumes/VibeCode/Development/TOP10-Checks/TOP10-STORAGE-LIFECYCLE-20261118/evidence/daily-operation2-blind-c-6099075-regressions/evidence/pytest.log)

審查者 B 同 SHA 判 GO，外接獨立執行 23 案。真實 process-directed SIGINT／SIGTERM、原 FD／最後 FD close、競爭取鎖及 guard 的先取鎖後讀 marker 均驗證通過。最初 CLI harness 漏旗標的批次已補齊重跑。兩份複驗都有 expanded zoom-out。本輪已關閉兩個最後接管阻塞。 [原生訊號與競爭 FD](/Volumes/VibeCode/Development/TOP10-Checks/TOP10-STORAGE-LIFECYCLE-20261118/evidence/daily-operation2-blind-b-20261202-r4/evidence/pytest.log) · [持久性回歸](/Volumes/VibeCode/Development/TOP10-Checks/TOP10-STORAGE-LIFECYCLE-20261118/evidence/daily-operation2-blind-b-20261202-r5/evidence/pytest.log)

正式 runtime 原 marker SHA 仍為 `195b27494337fbbba962364c46b562f4e01a91b8297378c4ad4680e0b26185f3`，原 actor 閒置，12/2 送達收據仍缺。正式 checkout 仍有 9 項原樣的既有差異。下一個授權是把它們原樣固定成獨立現役基線並沿既有 same-root release gate 恢復，隨後須以新日期正式 Discord 全文、訊息 ID 與 SHA 結案。

### 正式核准後的預檢

Owner 已回覆「核准」。透過獨立暫存 Git index 將現役 9 項原樣固定成基線 `ae8d3230804c8270e6665652ce27677bcc21a975`，並建立本地組合候選 `6e8b6547480ab756282f423c7fe78df659996741`。逐檔核對證明既有 9 項與原封存一致，6 個修復與測試檔則與已複驗的 `6099075` 完全一致。正式 HEAD、實際 index、排程及 marker 維持原狀。 [版本組合收據](/Users/mattkuo/.codex/visualizations/2026/12/02/01a23615-7e6d-7873-b399-b73aa78acf48/daily-release-package.json)

同一組合候選的外接有限案例共 18 案通過。覆蓋去重、跨日、容量停損、訊號、競爭取鎖及既有回退。代表性實際週期的容量證據與正式 Discord 實收仍待。 [去重與跨日](/Volumes/VibeCode/Development/TOP10-Checks/TOP10-STORAGE-LIFECYCLE-20261118/evidence/daily-dedup-release-6e8b654-dedup-20261202T104603Z/evidence/pytest.log) · [恢復交接](/Volumes/VibeCode/Development/TOP10-Checks/TOP10-STORAGE-LIFECYCLE-20261118/evidence/daily-dedup-release-6e8b654-operator-20261202T104603Z/evidence/pytest.log)

兩次現役原生唯讀量測都回 `BOOT_VOLUME_START_HEADROOM_INSUFFICIENT`。內建 Foundation admission 第一次 27,875,224,588 bytes，第二次 27,867,184,140 bytes。正式門檻為最低 24 GiB 加 2 GiB 啟動 swap 預留，共 27,917,287,424 bytes，第二次短缺 50,103,284 bytes。第二次 raw free 為 23,098,925,056 bytes，外接 Foundation 可用 206,541,431,690 bytes，受管快取 PASS。18:47 台北查正式 HEAD 仍為 `793bd2c`，原事故 marker SHA 一致，原 Daily 已載入且閒置，12/2 尚無送達收據。依原容量閘門暫停正式切換，後續需取得新鮮原生 PASS 再續。
