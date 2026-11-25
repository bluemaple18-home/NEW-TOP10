# TOP10 11/25 解堵與守門員修補回執

## 狀態與驗收

- 任務：承接 `2026-11-25_OWNER-DECISION-UNBLOCK-AND-FIX-GUARD.md` 的 §A／§B。
- 狀態：**§A 報牌實收 PASS、§B2 已部署並驗本次狀態；§B1 根修補已交付，但實際 writer 歸因仍未完成。整條流程不標結案。**
- 驗收：今天 daily 真實完成且有當日 Discord `CONFIRMED`；再碰 guard stop 就停，沒有第二次補跑。
- 本輪手動補跑：**1 次**，2026-11-25 19:56（台北），原 `launchctl kickstart gui/501/com.new-top10.daily`。
- 發布完成：20:17:48（台北）；`CONFIRMED`，末段 message ID `1575123335761891374`。原 Discord read 入口回讀 15 段，共 4,788 字元，與 canonical 全文依序比對，只容許分段間空白差異。
- 當次 guard：`daily-20261125T115618Z-23083`，`OK`／child exit 0／PG quiescent，沒有新 denial。這是手動補跑，不冒稱新版本自然週期已驗。
- 無人 review 維持 disabled／unloaded；未重送 GPT／Gemini、未新增常駐服務。

## 已接受狀態

| 項目 | 結果 |
|---|---|
| 孤兒測試區 | 原 recover 原生 execute exit 0；原 active root／隔離 marker 已消失，原 inode 完整移入外接 evidence quarantine；正式 daily marker 當時完全未動 |
| 正式 daily 解堵 | 原 activation 的明示 same-root recovery exit 0；原 denial／receipt 有 durable 備份，live daily 載入但未啟動；另有實際 readback acceptance |
| TOP10 runtime | 原 same-root source-transition 部署 `54912217bd4c61ac38b0629327d58a7abcc72236`，runtime 乾淨；程式檔與 accepted commit 一致 |
| 容量／排程 | 容量上限、installed plist、其他 denial 均未變；無人 review 仍禁用 |
| ai-core 共用工具 | 本機提交 `62943892dfef23d66c5e9cde5bc2cd4523cdb4c1`；只含共用 cache／recover 與直接測試，沒有 Codex-only 分支 |
| 其他工作 | TOP10／ai-core 其他 WIP 保留；本輪沒有 remote push |

## §B 修補與證據

- B1：只容忍已證明為普通非關鍵 leaf 的 mid-scan ENOENT；重新核對原 root／parent inode、卷與名稱仍消失。root、目錄、symlink、關鍵 metadata、替換、容量與 deadline 仍拒絕。良性案例 PASS，不產生持久鎖。
- B1 診斷：保留有界相對檔名、完整 path hash、observer；沒有原始操作事件時，實際刪除者明記 `UNKNOWN`，**沒有完成「確知是哪個 writer 刪檔」**，不能以 observer 冒充。
- B2：wrapper 在單一 writer lock 內記錄本次高精度起始時間與 exit code；recorder 拒絕跨日、過期／不合理時間及失敗 runner 的舊成功輸入。已部署至正式 runtime。
- 今日原始 STOPPED receipt、denial、舊 status、8 個誤報節點與 rollup 已逐 bytes 備份，沒有用新結果冒充原件。

| 測試／觀測 | 結果與界線 |
|---|---|
| 共用 cache＋empty recover 最終 fixture | 95 PASS、132 subtests；3 個 host／browser 案例排除，沒有宣稱通過 |
| daily recovery 真 Git／PG fixture | 37 PASS；沿既有 `validation-libproc` 模式；181 個未改動 activation 案例未重跑 |
| TOP10 狀態／診斷 | 151 PASS、13 subtests |
| 原生 empty recover | 活 FD 主人拒絕、無主人 dry-run 接受、execute 與檔案身分 readback PASS |
| 原生正式 recovery／source deployment | CLI exit、live launchd、runtime pinning、原 marker 備份與禁用 review readback PASS；不是 daily 完成證據 |
| 基本檢查 | `bash -n`、`git diff --check` PASS |

本次 pipeline 起訖為 11:56:25.641955–12:17:32.859688 UTC；9 個當日事件皆有本輪起訖時間，原 16 件備份逐 hash 復驗通過。Guard 共 132 個 sample，RSS 峰值 3.76 GiB、上限 4 GiB；swap 峰值增量約 2.36 GiB，未修改門檻，原 guard 最終無 warning／stop。

總 rollup 仍 `degraded`：今日有 6 個節點缺事件，沒有 validation error 或 failed 節點。缺項為 `external_review_harness`、`ai_review_adapter`、`disagreement_next_actions`、`fog_map`、`research_worker`、`pm_research_harness`。**今日 review→研究實收未驗；不以先前固定 11/23 packet 的兩方回收／研究接收冒充今天的新接收，也不為變綠而啟用無人 review。**

## 本輪失敗與審查裁決

- 一次測試收集漏了 `ai-core/scripts` 搜尋路徑；補正環境後通過，未改產品碼。
- 誤併舊 generic recovery fixture；它刻意建立非白名單 symlink，原 lifecycle 停止並正常回收。該組未驗，未放寬政策。
- 一次 fixture 被 Seatbelt 禁執行 `/bin/ps`；改用專案既有原生 libproc 模式後 37 PASS，未繞過程序觀測。
- 真正 P1（marker→root 補償順序、INT／TERM、unlink 後 fsync 失敗、備份目錄持久化）已修且有兩名獨立審查。
- 審查過程曾提前共享另一人的 GO，不能宣稱全程嚴格盲審；preflight 的 review-count 與實際兩名 Reviewer 也須裁決。已補入給 ai-core 的 `2026-11-25_TOP10-DEVELOPMENT-WORKFLOW-AUDIT-TO-AI-CORE.md` T4／T5，不以最後 GO 抹去程序偏離。
- 最後一項「commit 完成後 release 回 False」經主線對照 Owner invariant 裁決為 P2：exact 空 root 留 quarantine，沒有未知 active root 被釋放；code 2 不接受為成功。Reviewer 撤回自行加入的「任何收尾失敗都必須完整回退」契約，兩份 verdict 均 GO。未啟動 Repair 2。

## 證據入口

`<evidence-root>`：`/Volumes/VibeCode/Development/TOP10-Checks/EXTERNAL-REVIEW-PATH-RESTORE-20261124/formal-review/unblock-and-fix-guard-20261125`

- `progress.json`：最新狀態、commit、未驗限制。
- `preimage/manifest.json`：原件備份 manifest。
- `empty-recovery-execute/acceptance.json`：孤兒測試區原生恢復。
- `production-same-root-recovery/acceptance.json`：正式解堵 readback；原 transaction receipt 自稱 ATTEMPTED，未單獨當成功。
- `production-runtime-deployment/acceptance.json`：正式部署 readback。
- `manual-daily-attempt.json`：唯一一次啟動與停損約束。
- `daily-acceptance.json`：當次 guard、fresh status／9 個事件、原件復驗與整體尚未完成的明確界線。
- `discord-readback/acceptance.json`：15 段 message ID、時間與全文順序比對；原始 read response 同目錄保留。
- `review-adjudication.json`、`fixture-limitations.json`：審查裁決與失敗／未驗限制。
- `verification-reproduction.json`：已執行的離線入口、精確參數與原生 libproc 環境；不得重播 production 恢復或報牌。

## 後續

本次 daily 已完成實收驗收，不再補跑或重送。B1 實際 writer attribution 與今日 review／研究 6 節點留待原範圍裁決，不自行擴成新 packet 的外部送出。已查共用 cache gate、native cache router 與 host sensor：既有 APFS attribution 是容量差值，不是刪除者事件；不拿它冒充 writer，也不在本輪加 OS watcher 或服務。其他未提交差異及回復材料保留，無人 review 維持禁用。

## Owner 詢問 CC review 後的實況

- **CC 審查未完成：`NOT_REVIEWED_TIMEOUT`，沒有有效 verdict／findings，不能標 GO。** 前面的兩名獨立審查都是 Codex 子代理，不是 CC。
- 已查既有 `claude_review_runner.py`，原生 binary／auth preflight PASS：Claude Code 2.1.332、first-party Claude.ai Pro；沒有保存帳號或 credential。
- Mainline 起初選錯 product root，canonical schema 被原 runner 以 `MISSING_SCHEMA_FILE` 擋下；另自行多加的 external-only 包裝使原生 PTY／auth preflight 失敗。兩者均未呼叫審查模型，不歸咎候選程式。
- 保留原 ai-core WIP，透過 native 工具在外接建立乾淨臨時 worktree，固定 ai-core `62943892` 與 TOP10 `5491221` 的 11 個 source／test 變更。資料包未含其他 Reviewer verdict、Discord 原文、credential 或其他 WIP。
- 沿原 runner 的零工具／plan／safe-mode／restricted 設定執行一輪 `maximum_intensity / opus / xhigh`，上限 US$4／300 秒。用原 lifecycle 一般模式管理外接暫存，沒有改動正式守門員設定。
- 真實結果為 `fail_closed: TIMEOUT`、`TIMEOUT_SIGTERM_REAPED`、`process_group_residual=false`；正規化輸出 0 bytes。無法確認模型已收到完整 prompt，也不知道實際模型費用；逾時根因 UNKNOWN，不逕稱 CC 只是太慢。沒有自動加時或第二輪。
- runner 的 `worktree_unchanged` 為 null，不能補造為 true；Mainline 另觀測當時同 pin 的 Git status 乾淨，兩者分開保存。
- 已將全部必要 ignored 審查資料匯出至 `<evidence-root>/cc-review-20261125/`。native archive 回 `The task's primary checkout cannot be removed`；原始 TOP10 checkout 也不適用 linked-worktree attach。臨時外接 worktree 暫留，未用 raw Git／刪目錄繞過平台保護；無存活審查程序。路徑為 `/Volumes/VibeCode/Development/Codex-Worktrees/top10-guard-cc-review/ai-core`。
- 本次沒有重跑 daily、重送 GPT／Gemini、部署新程式或 push。CC failure 回執為 `cc-review-20261125/runner-failure.json`，界線與保存 hash 為同目錄 `status.json`。
