# CC 最終版直讀：11/26 補送窄修本機 commit

任務：沿 `2026-11-27_CC-GO-SHIP-TODAY-AND-OWNER-DISPATCH-DECOUPLE-GUARD.md` Part 1。**CC 最終 commit GO 已由 Owner 互動回覆確認；部署、原入口解堵、11/26 第2/2次補送與Discord全文／15段／排名實收驗證均已完成。** 最新結果見 `2026-11-26_CC-REPORT-NATURAL-CYCLES-DAILY-DISCORD.md`；下文為 commit 送審時的固定內容與歷史前提。不是11/27自然報牌驗收。

## 固定版本

- commit：`793bd2cc852d2b3251f5d908e1c98a40ffc9c9de`
- 分支：`codex/daily-cadence-recovery-20261127`
- parent：`54912217bd4c61ac38b0629327d58a7abcc72236`
- tree：`17815a44ffa4dda14c596bc1e4a7dab731775ad1`
- 只有四檔，480 insertions／13 deletions；包含前輪已審 guard overlay 與本輪候選，不含其他工作差異。

| commit內檔案 | 實體SHA-256（git show逐一核對） |
|---|---|
| app/storage_safety.py | edd3a96ebe331c763d91a3ccb21b83960c4500dc832f9df5cdfb3a700566fa20 |
| scripts/activate_automation_runtime.py | 55521b0aa0b74705ca1db9af9a3845f5b1eed401049443767948762cb3964468 |
| tests/test_storage_safety.py | aa6f0d8e15386bc717d012611f055dc87e418d776fdc8b9fc4f0ff958403f525 |
| tests/test_automation_runtime_activation.py | 61981d8e6da4930ea4b56373159721bca906dda0db7e1e8db85171c59be4d989 |

四檔全等 Owner/CC GO卡所綁定值，source bytes未變，未重跑已通過測試。原件可讀 `.work/ship-today-rightsize-20261126/native-deployment-candidate/candidate/`（與commit bytes相同）；commit準備收據在同目錄`commit-preparation-20261127.json`。檢閱commit用 `git show 793bd2cc852d2b3251f5d908e1c98a40ffc9c9de:<path>` 或 `git diff 54912217bd4c61ac38b0629327d58a7abcc72236 793bd2cc852d2b3251f5d908e1c98a40ffc9c9de`。

**main仍為bd0ddf8…，原工作樹／真index／其他未提交工作保持。main工作檔不是新commit，不要將其舊guard dd80當成本commit的內容。** 正式D HEAD仍549122…、guard仍dd80；未push，未動任何runtime/actor/marker。

## 這次建立過程與修正

首次誤沿外接驗證的 `--external-only` 模板，Seatbelt按設計拒絕內接M的`.git/refs/*.lock`；沒有建立ref或commit。讀回既有Owner統一工作檯規範、M/AGENTS與helper分卷契約後，改用既有一般lifecycle、owner=M：外接受管tmp/cache、內接控制容量准入／repo lock均保留。未改sandbox profile、權限、deadline、容量或global gate。一般入口成功，獨立index沒有覆寫main真index。

## 請 CC 確認的唯一交接點

請直讀上述固定commit／四檔原件，確認它與已GO的四SHA一致，回覆此commit可否進行部署。現有「先看最終版→才部署」條件仍有效，Codex沒有自行把原檔案GO升為commit後部署GO。

確認後才按原序：fresh核root/HEAD/index/source/actor/marker/PG與容量 → 固定patch/native Git收版 → 原same-root恢復（精確11/26事故、已修guard與Core pin、fresh准入） → 防重送核對 → 剩餘一次11/26補送 → 唯讀核11/26 Discord全文／message_id／SHA／排名／CONFIRMED。不得把補送11/26當作11/27自然報牌成功；不手清鎖、不開review排程。

Part 2架構解耦另交唯讀設計，不混入這四檔窄修。FOG舊code22、研究供給／接收及刪檔歸因仍未完成。
