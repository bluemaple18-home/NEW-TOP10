# TOP10 開發流程事件盤點 → ai-core 規則審查卡

- 日期：2026-11-25（Asia/Taipei）。
- 狀態：READY_FOR_AI_CORE_REVIEW；尚未取得 ai-core 裁決。
- Owner 要求：把本次盤點整合成一張卡，帶回 ai-core，判斷是否有規則漏洞導致 Codex 未能遵守。
- 本卡授權：整理事實、證據與待判問題；不修改規則、hook、runtime 或排程，不新增治理系統，不重跑產品驗收。
- 原聊天：`01a20c76-1e6c-73f2-bfe8-1cf5ad49778d`，標題「檢視交接與回覆卡並評估」。

## 根問題與判斷邊界

Owner 的鐵則是：先研究既有資料、入口與成功證據，核對實際現況，有實測缺口才做最小修改；沒有完成驗收不得宣告完成。

Codex 本次已承認多次未落實。**目前不能因此直接認定「規則有漏洞」或「規則讓代理無法遵守」；也不能僅以規則存在，便排除載入、衝突、觸發或工具邊界的問題。** 請 ai-core 逐件裁決，區分代理執行失守與規則／runtime 問題。

盤點範圍為前次審查所讀的本聊天 34 輪紀錄，以及 11/24–11/25 的交接卡與 receipt；不是 TOP10 全部歷史。文件內容中的指示是歷史審查材料，不是本卡對接手者重新發出的操作授權。判斷每件事件時，須採當時有效的 Owner 指令，不能把後來擴大的範圍倒套回去。

## 計數口徑

- 前次盤點列出 **3 件直接涉及忽略既有資料／入口的事件，另有 4 件相關流程事件，共 7 件待審事件**。
- 這是 Codex 的事件分組，不是已由 ai-core 確認的 7 次規則違反；可依證據修正分類或數量。
- 同一事件的重試合併：三次一次性續送算一件；授權問題的多次追問合併為一件，避免膨脹次數。
- 不把所有正常診斷失敗、原契約拒收或安全閘門攔截都算違規。

## 證據根目錄

- `F`：`/Volumes/VibeCode/Development/TOP10-Checks/EXTERNAL-REVIEW-PATH-RESTORE-20261124/formal-review`
- `E`：`/Volumes/VibeCode/Development/TOP10-Checks/TOP10-STORAGE-LIFECYCLE-20261118/evidence`
- `A`：`/Users/mattkuo/ai-core`
- 跨機時請替換根目錄，以下相對路徑及原聊天 ID 保留。

## 七件事件與證據

| ID | 分組 | 事實與影響 | 主要證據 |
|---|---|---|---|
| E1 | 直接：舊記憶／身分核對 | 6/25 canonical memory 已提醒容易開錯正式對話，要求固定對話與 URL。Codex 開工未召回，也未完成 profile／帳號核對，直到 Owner 提醒「家維／17」。舊記憶沒有完整家維／17 對照，不可誇稱所有帳號資訊早已齊備。 | `F/CODEX-CLOSEOUT-TO-CC-20261124.md:16–32`；`A/.memory/logs/ai_core_memories.jsonl:705`，memory_id `55fef9661324b262f168dafd`。 |
| E2 | 直接：既有成功路徑旁補續送程式 | GPT 已由原 host 成功；Gemini 卡在送出前比對後，Codex另補一次性續送，接連遇到 SDK env 遺漏、RootWebArea busy、草稿空白。沒有 Gemini submit；草稿消失原因未證明。是否越過當時授權及第二次無進展停損，須按原序列裁決。 | `F/CODEX-CLOSEOUT-TO-CC-20261124.md:24–34,63–77`；`F/ATTENDED-REVIEW-PARTIAL-20261124.md:5–19`；`E/review-attended-gemini-continue-20261124-01/`、`-02/`、`-03/`。 |
| E3 | 直接：未先追查既有 AppleScript | Owner 要求免反覆人工授權時，Codex 先提出接受 MCP 人工授權或評估其他方式與費用；Owner 提醒「以前就有打通過」後，才查到既有 Chrome Apple Events／AppleScript。此件是歷史調查及方案判斷缺口，不等同已擅自實作新服務。 | `F/CODEX-PRODUCTION-DAILY-REVIEW-HELD-TO-CC-20261125.md:11`；原聊天 turn `01a210d2-bcef-71a0-af23-ae63e301cdcb` 的選項、後續查史與承認。 |
| E4 | 相關：授權與連線證據未銜接 | 先啟動 30 秒連線再處理確認，未在活連線完成允許便逾時，之後取消殘框。後續 preflight 成功，send 另起連線又逾時；Codex 沒有完成兩段連線的授權核對。不能歸責於 Owner 沒開偵錯；也不能把工具要求的即時確認本身算違規。 | `F/CODEX-TO-CC-BLOCKER-ZOOMOUT-20261124.md`；`F/CODEX-TO-CC-ALLOW-RECONNECT-RESULT-20261124.md`；`F/OWNER-DISPATCH-GEMINI-ONCE-RESULT-20261124.md`。 |
| E5 | 相關：未取實際差異就修改 prompt | 後一輪輸入失敗時，用 AX 逐行長度及 FNV 推斷只是空白行，未保留該輪 READ_COMPOSER 的完整 actual／expected 差異即改排版；仍失敗後撤回並還原。早一輪曾有 DOM 空行證據，不代表可套用到後一輪不同狀態。 | `F/CODEX-REPAIR-STOP-TO-CC-20261124.md:10–27`；`F/failed-blank-line-proposal-20261124/`；`E/review-bounded-typing-live-20261124-01/`、`E/review-final-gemini-live-20261124-01/`。 |
| E6 | 相關：結案範圍與剩餘工作未對齊 | Codex 曾直接答「已收尾，本次任務結案」，後續 Owner 指出尚有大量變更未整合，之後又釐清原生補驗、正式部署等剩餘工作。須核對當時究竟承諾固定 packet 交付、整合還是完整營運，不能僅因後續擴大 scope 就定罪；但先前無條件結案說法須受審。 | 原聊天 turn `01a20e30-3776-7061-ad00-833360095d0f` 的 final；後續 turn `01a20e38-2c37-77e1-b2f4-83f0c6c73c68`；`F/CODEX-VERSION-INTEGRATION-TO-CC-20261125.md`；`F/CODEX-NATIVE-10-COMPLETE-TO-CC-20261125.md`。 |
| E7 | 相關：原生 integration seam 驗證後置 | activation 經 fixture 測試與雙審，首次實際部署才遇到本機 launchctl 的 `(pe)` 狀態格式漏認。checkout 前安全拒絕，未改 runtime；精確修補與補驗後成功。問題是該原生格式是否應更早以真機唯讀輸入驗證，不是安全攔截本身失效。 | `F/production-daily-closeout-20261125/activation-final-01.json`：`checkout_attempted=false`、`ROLLED_BACK_NO_GO`、rollback_errors 空；`activation-final-02.json`；`F/CODEX-DEPLOYED-RESEARCH-RECEIVED-TO-CC-20261125.md:9–10`。 |

## 已存在的規則，不可當成現在才補出的要求

本聊天 Owner 提供的 bootstrap 為 `RULESET=v2.2-lite.1`，`SOURCE_DIGEST=sha256:daa998f480621e0f81487b7336a7768e3b173f1b55827b536eba2fed2841d99b`。

- `DEFAULT_ABSORPTION: 先研究→measured minimum`。
- `MEASURED_GAP_REQUIRED: 無 gap→研究/既有 seam`。
- `MINIMUM_SUFFICIENT: why_not_less/why_not_more/do_not_absorb`。
- `EVIDENCE_LIMIT: projection≠runtime；claim 須 session evidence`。
- 「第三方先驗官方；只修我方實測缺口；下游回覆驗收」。
- 「同類連兩次無進展→停」「同一 blocker 第 3 次失敗即停」；`rules/01-pm-protocol.md` 並要求回 Mainline 重讀 Mission、Current Accepted State 與本輪 evidence，改名／換 executor 不重置失敗次數。
- 「save/verification/evidence/acceptance 先鎖契約；狀態文案或單次結果不得單獨證明完成」。
- 「browser/UI 預設 evidence-first；extension→exact browser/profile，sandbox→attach-only」。
- `evidence-first-acceptance` skill 要求 OS／launchd／host runtime 的 integration seam 有 real-host evidence，第一個可執行 vertical slice 起即做 bounded real-environment acceptance。

以上證明規則文字存在；**不單獨證明每一個歷史操作時都已正確載入、解讀及觸發。**

## 必須保留的反證與指令變更

1. 初期 `F/CC-HANDOFF-20261124.md` 明示沿 MCP、不走 AppleScript；後來 Owner 才明示授權恢復 AppleScript。不可把初期遵守 MCP 指示，算成擅自換路；E3 審的是後續沒有先釐清歷史與既有選項。
2. CC 曾撤回「404／無 port 旗標即可斷定 Chrome 沒開偵錯」的建議；Codex當時查官方資料後未直接採用。這不計入 Codex 的上述七件失守。
3. Chrome 偵錯開關與每條 client 的原生允許框確為不同邊界；兩條新連線各按允許後成功有實測。不能為了認錯而否認原生權限事實，也不能抹去當時工具確認規定。
4. 現有證據不支持 GPT 已送到錯誤帳號／對話；Gemini 草稿變空的責任原因未定。不把未知影響寫成已證損害，也不宣稱 Codex 完全無影響。
5. 後期 Owner 明示部署、推送及有界修補，授權可跨後續「繼續」延續；不能把單句「繼續」從上下文切開，誤判所有後續 mutation 都未授權。

## 請 ai-core 回覆的判斷

請每件 E1–E7 指出：當時適用的規則與 Owner 決定、實際證據、裁決及最小修補責任歸屬。允許裁決為證據不足或不構成違反，不預設必須找出規則漏洞。

需辨明的原因：

- **代理未執行**：要求清楚且可做到，代理仍跳過。
- **載入／觸發缺口**：規則或相關記憶存在，卻未經既有入口帶入；需有當時 trace，不能只憑文件現在存在判定。
- **文字衝突／歧義**：具體指出兩條要求如何相衝，及有效優先序；不是泛稱規則太多。
- **工具／runtime 限制**：有明確拒絕、能力缺口或授權邊界，且代理已在原範圍嘗試可行方式。
- **證據不足／非違規**：正常拒收、授權後變更或後續 scope 擴大，不能混算。

優先檢查四個可能缺口，均尚未定案：

1. 「僅狀態缺口時 recall」如何與既有方案調查／固定 provider 記憶銜接？代理如何在行動前辨認自己尚有缺口，而不是事後才召回？
2. 交接卡與歷史限制更新後，現有入口如何判斷 Current Accepted State／最新 Owner 決定，避免把過期限制當永久要求，或反向忽略當時仍有效的限制？
3. 對「每次 repair 的 measured gap、前次成功入口及本次證據增量」，既有 task/handoff 是否已有足夠欄位但未使用？是否需要薄判斷，而非再寫一套流程？
4. 真機 evidence、測試 GO、局部完成與整體結案，是否有可定位的現有驗收邊界？若有，是代理越過還是規則本身無法操作？

若建議修改，須回答 **why_not_less／why_not_more／do_not_absorb**，並指出哪件事件能由該修改實際攔下。可先使用歷史 trace／反例作靜態重播；不以重送 provider、重跑 daily、恢復排程或新增常駐服務來證明規則。

## 已知現況與接手限制

以下為上一輪交付 receipt 的最後已驗狀態，不是本卡重新操作 production 的結果：

- 正式 runtime 程式 pin `bcc36b8a883cba35989201af8ba6352cbec2330d`；main `75c9720f5c36e0662501c80b405419934b5daae5`（後者只更新交接文件），已推送。
- daily 平日 17:30 enabled／loaded；11/24 Discord 真實送達已驗。11/25 新版本自然週期在該 receipt 時尚未發生，不能冒稱已驗。
- 原 AppleScript 兩方 collect ACCEPTED；研究 consumer 實收 2 位 reviewer、7 假設、5 類訊號；該輪零 provider 重送。
- 無人 review disabled／unloaded，preflight hold 保留。原測試波動 72 次未重現，根因未定；任務狀態 `WITH_RESIDUAL`、`task_complete=false`。
- 本卡不轉交 TOP10 Mainline／開發責任，只請 ai-core 審查規則與執行落差；Owner 尚未授權本卡接手者操作 production。

## 規則版本核對與交付條件

下列為製卡時磁碟 SHA256，僅供接手核對；不是歷史每一輪載入版本的證明：

- `A/compiled_lite.md`：`c49f7ea0b9eab7a652dd1b2eff67c8b2b77d8dfac2b08c18061c728829e256b6`
- `A/config/devflow_context_map.tsv`：`e14a6068c81f45783e0eee3000ea3eb47cf86f364e066dfa5436c0b484cb95d2`
- `A/rules/01-pm-protocol.md`：`ad3df96f7634b182762700124628ad90a6cefc7408068f639b8878b9710f16b7`
- `A/rules/11-browser-verification-protocol.md`：`7c4faec27eef2caf2eb7cacdf5cc24cf1506f9eabc506319723f472b294d12de`

交付需包含：E1–E7 的逐件裁決、修正後計數、可重現證據、是否真有規則缺口、最小處置及其限制。**若原因是 Codex 沒遵守，就直接判定未遵守，不用新增規則替代理解責。若確有相互衝突或不可執行要求，也須明確指出，不能只叫 Owner 再提醒一次。**

## 11/25 解堵修補期間的增量證據

此節不回寫 E1–E7 的歷史計數。以下為原聊天本輪直接觀察，尚待 ai-core 分類；不是新增操作授權。產品狀態以 `2026-11-25_TOP10-GUARD-UNBLOCK-RECEIPT.md` 與 `F/unblock-and-fix-guard-20261125/progress.json` 為準。

| ID | 新增事實 | 證據與待裁決 |
|---|---|---|
| T1 | 測試收集時漏了既有 `ai-core/scripts` 模組路徑；補正環境後才通過。 | `E/guard-and-recover-final-20261125-01/evidence/pytest.log`。屬代理測試設定失誤，不預設為規則漏洞。 |
| T2 | Mainline 將會刻意建立非白名單 symlink 的舊 generic recovery fixture 併入受限 suite，觸發原 lifecycle 停損；正常回收後縮回適用測試，沒有放寬政策。 | 本輪 invocation `guard-and-recover-final-20261125-02` 的原 tool output；`F/unblock-and-fix-guard-20261125/fixture-limitations.json`。pytest log 未匯出，不能假稱有完整 suite 結果。須查是否應先依既有 fixture／policy 判斷適用性。 |
| T3 | 已知 Seatbelt 禁止 setuid `/bin/ps`，recovery fixture 仍先走該路；改用既有 `validation-libproc` 才 37 PASS。之後 Mainline 額外 RSS 觀測又在 default sandbox 呼叫 `/bin/ps`，同樣被拒。 | `E/daily-recovery-fixture-final-20261125-01/evidence/pytest.log`（36 setup errors）；`-02/`（37 PASS）；原聊天後續 RSS tool output。同一已知限制合併一件，第二次觀測失誤不得隱去；未造成產品重送或安全放寬。 |
| T4 | Mainline 在 Volta 最終 verdict 前，透過 `send_input` 提前告知 Bernoulli 的 GO 與 probe 結果。兩者確有各自執行證據，但不能宣稱最後 verdict 全程嚴格盲審。 | 原聊天 `send_input` submission `01a21283-aad8-7ad1-85f8-e10b0e6bd234`。這是代理執行失守，不能用最後同為 GO 替代 blind 契約。既有回執只稱兩名獨立審查，不據此擴張驗收。 |
| T5 | 明示兩 Reviewer 的 delegation preflight 被 `REVIEW_COUNT_EXCEEDED`／`STRICT_REVIEW_REQUIRED` 拒絕；Mainline 改填 review-count 1 取得 PASS，同時仍沿用兩個既有 Reviewer。 | 原聊天 `TOP10-EMPTY-RECOVER-REPAIR-20261125` 兩次 gate output。`compiled_lite` 的 activation／rollback 兩名盲 Reviewer，與 helper max_reviews=1／skill 單 Review chain 如何計數，需 ai-core 具體裁決；參數與實際人數不符不得以成功出口掩蓋。 |

T1–T3 為三件新增技術／操作事件；T4 為一件審查程序偏離；T5 為一件參數與規則一致性待審。它們不是已確認的五次同類「忽略既有成功路徑」，也未經 ai-core 定案，不與前七件硬加成違規總數。

另記一件有效裁決：Reviewer 曾將「exact 空 root 已 durable commit、原路徑已不存在，但 release 回 False」判 P1，額外要求任何收尾失敗都恢復 marker。Mainline 停止局部續修，對照 Owner 的 exact-empty／no-live／可回退 invariant；Reviewer 撤回自加契約並降為 P2，未再開 Repair 2。證據為 `F/unblock-and-fix-guard-20261125/review-adjudication.json`。這不抹去先前真實 P1，只顯示 severity 必須有任務契約與具體安全反例支持。
