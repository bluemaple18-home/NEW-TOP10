# FOG 原恢復器窄修：CC 解堵前審查入口

狀態：**本輪有界解堵與一輪原排程運行已驗收。** CC 已放行，原入口恢復一次 exit 0；13:40 自然第 27 輪於 13:43 完成，guard OK／child exit 0，程序組已退出、沒有新 denial。連續自然週期計數仍 PENDING，不代表整條研究／daily 流程結案。

## 2026-11-26 CC 放行後執行

- CC 原件：`2026-11-26_CC-DIRECT-VERDICT-FOG-RECOVERY-GO.md`；已保留原 bytes 與 SHA 到 `<package>/cc-owner-card.md`，依卡建立綁定的 `cc-direct-verdict.json`，a/b/cc 均 GO。
- 原 canonical `apply_and_retire.py` 經原件 SHA CAS 替換為已審 control，然後只呼叫該原入口一次；未從候選位置另起恢復流程。
- 恢復完成：**2026-11-26 13:08:24（台北），exit 0**；`apply-success.json` 為 `RESUMED_PENDING_NEXT_NATURAL`，沒有 `apply-failure.json`。執行時間／pid／輸出在 `<package>/execution/attempt-01.*`。
- actual main／FOG／daily source hash 均等於固定候選；保留 FOG 原本其他修改。兩個 runtime 的 Git HEAD 未改，file patch 不冒稱 clean commit。
- 原 marker 與兩個舊 worker lock 都經入口原子移到退役位置，inode／bytes 核對成立，沒有刪除。原生容量 fresh PASS，仍 2 GiB／50000 檔；policy／plist 完全未改。
- 解堵當下 FOG 原 job 保持 loaded／enabled、StartInterval=3600、runs=26；其後自然變為 runs=27，完成後 idle／last exit 0。daily 未動、無人 review 仍 unloaded；沒有 kickstart、重送或 daily 補跑。
- 解堵當下僅接受 recovery；其後取得下節新 guard 原件才將 `<package>/acceptance.json` 更新為 `PASS_RECOVERY_AND_ONE_OBSERVED_SCHEDULED_CYCLE`。舊狀態保存在 `acceptance-before-natural.json`，沒有以舊 STOPPED 或恢復 exit0 冒充自然完成。

## 2026-11-26 自然運行後驗收

- invocation：`fog-research-worker-20261126T054007Z-23757`；台北 **13:40:07** 原排程啟動，**13:43:56** 完成最後程序組核對。原 plist 未動，launchd runs 26→27、supervisor PID 23757 與本輪 claim／回執一致，沒有手動觸發。
- 新 guard：`OK`、`child_spawned=true`、`child_exit_code=0`、`reasons=[]`；8 筆樣本中 6 筆 live。程序組 quiescent，另用正式 FOG 原生核對再讀亦為 true；active denial 與兩個 active worker locks 均不存在。
- terminal evidence `VALID`／verified，artifact_run_date 為 2026-11-26；三份 source hash 仍為已審候選，policy／plist 未改。elapsed 224.439 秒、peak RSS 178339840 bytes、swap delta 0、未知與未計量寫入均為空。
- 原件保存在 `<package>/natural-observation/`：`guard-final.json`、`guard-latest-readback.json`、`terminal-evidence.json`、`quota.json`、`worker-tail.log`，並保留起跑前觀察與 initial invocation claim。guard SHA-256：`77781c5bdd8b75a59128577638c6ee540e8749d808d54aead2fee90e8baadd25`；terminal evidence SHA-256：`444ee551916cd71e5ef284debe56812d9634884421253200084e8772eff118ef`。
- **連續週期尚未驗收**：原回執 `NATURAL_ACCEPTANCE_PENDING`／accepted_natural_cycles=0、natural_trigger_verified=false、cadence_verified=false，原因 `PREVIOUS_RECEIPT_NOT_CADENCE_ANCHOR`。前筆 STOPPED 不能作連續時距錨點；保留機器原值，不把人工觀察到的一次排程成功改寫成內建連續驗收通過。
- 本次自然運行沒有遇到實際 timeout；純 timeout SKIP 與下輪重新准入依已審故障注入正例驗證，沒有宣稱觀察到真實慢窗自復。研究仍 `TOPIC_SUPPLY_EXHAUSTED`，worker `PARTIAL_NO_MORE_WORK`、replay queue empty，沒有新增合格研究成果或 GPT／Gemini 回收。

任務：`TOP10-FOG-METER-PATHS-LATCH-20261126`；承接 Owner 本輪明示授權與 `2026-11-26_CC-ADJUDICATION-FOG-LIVE-SAMPLE-GATE.md`。

## 已鎖定契約

- 純 meter timeout（含後續／final 取樣）只結束該輪、不 latch，沿原清理、盤點、收據與 fresh admission；deadline／容量／RSS／swap／任何門檻不放寬。
- 零有效 live 樣本仍須拒絕；已有有效 live 後再逾時才是正例。33 個直接案例已實跑通過，證據見 `TOP10-STORAGE-LIFECYCLE-20261118/evidence/fog-meter-owner-round2-20261126-03/evidence/`。
- 對稱準備 main、FOG runtime、daily runtime 的最小候選；保留各自其他修改，不整檔用 main 蓋掉 dirty FOG。
- 只窄修原 `FOG-LIVE-REPAIR-20261119/post-reboot/timeout-recovery-20261123/apply_and_retire.py`。暫存的同名檔只是該入口的待審候選，不是另設恢復執行路徑；11/23 原腳本與所有歷史控制檔保留。
- 入口須精確綁定本次 marker bytes／inode／root receipt、程式候選、回復原件、原 guard 鎖、Core、policy、plist；先持原鎖確認 loaded idle、程序組已退出、fresh 原生容量准入，才可套用來源及保留式退役 marker。
- 本次兩個 worker 鎖也須固定 layout／內容／inode、原 PID 已退出才能原子移入同父目錄保留位置；不刪除。任何身分不明、活程序、第三版、重複成功、既有退役目標或回退失敗均拒絕／安全停線。
- 原恢復器負責 source／worker locks／marker 的部分失敗及 signal 補償；不得只驗固定 diff。
- 兩名 native clean reviewer 各自審查／執行隔離測試，不分享另一名 verdict；完成後再整合。每個 review dispatch 各一個 context preflight，整體實際為兩名，不把每次 gate 的 review-count=1 冒稱整體只有一名。
- 原生 runtime 目前沒有 GPT-5.5 override；native delegate 保留 runtime 預設模型，不暗自降級或改用 CC CLI。
- 所有審查與測試完成後，固定 diff／hash／證據交 CC 本體直接讀；**CC 明確放行前，不部署、不退役 marker、不啟動 FOG**。不用額度 runner 代替 CC。

## Scope 與回退

預備候選：`.work/fog-meter-recovery-20261126/apply_and_retire.py`；原入口位置如上。直接測試與 request metadata 仍沿既有外接 lifecycle，維持 2 GiB／50000 檔 cache 及 8 個 fixture symlink 上限。候選／回復檔／diff／來源身分將一併凍結，舊原件不覆寫。

恢復器原命令仍使用原入口；新增明示 request 參數只接受本次固定 package。無 CC 放行檔時應在任何 mutation 前拒絕。審查準備階段未聲稱已部署；後續實際部署與一輪自然回執依文首證據接受，研究新成果不在本卡完成宣稱內。

## 固定審查資料與主線驗證

`<package>`：`/Volumes/VibeCode/Development/TOP10-Checks/FOG-LIVE-REPAIR-20261119/post-reboot/timeout-recovery-20261123/meter-recovery-20261126`；直接入口為該目錄 `review-request.md`。

- `review-manifest.json` SHA-256：`6832fa3aba2d0a046aab00fe9a36eae3725847cc78f3c95091d3eb9369d38827`。
- 恢復器候選 SHA-256：`96458731a862e3af1f483592694504c3cb09a5a02be0d4b2f7233cb0b6d3114e`；審查時原 canonical 未改，放行後才依文首 CAS 更新；原件在 package/preimages/control。
- baseline SHA-256：`0dfe0a898ccbd05d49b81160b47e855feb4bf4ab14848f4f4b11c618b2c85da0`。baseline／freeze／三份 guard candidate 仍未漂移。
- 直接正式時序：原 33 PASS；整組恢復器／雙 runtime 契約 **62 PASS**（`fog-recover-controller-20261126-03/evidence/pytest.log`），另新增 handler 未知第三版／新 marker、重新取鎖失敗安全停線、no-op source 身分 **4 PASS**（`fog-recover-rollback-20261126-01/evidence/pytest.log`）。兩份 evidence 均在既有 `TOP10-STORAGE-LIFECYCLE-20261118/evidence/`。
- 受管整組前兩次失敗各自為舊 FOG fixture 缺 boot 欄位、舊 FOG 在 Seatbelt 呼叫 ps 被拒絕；均保留原日誌。第三次只把測試接回現有 native libproc，不 mock quiescent，整組通過。沒有更改 production process observation 或放寬 sandbox。
- `<package>/native-readonly-preflight.json`：真實舊程序組退出核對 PASS（0.047455 秒）；原生容量 PASS（0.416753 秒），仍 2 GiB／50000 檔、原 UUID／device；待審 gate 拒絕，marker 未變、未呼叫 apply。
- 恢復器隔離測試的假審查／假 native capacity 僅限 owned fixture，不是 production readiness 證明。source／worker locks／marker 的 rename 與 rollback 實際在外接 owned 目錄執行。
- 無法重取 guard 鎖時，fail-safe 會停用／卸載同一 FOG，保留未知與回復材料並回 NO_GO；不宣稱完整回復。該情境保留先前 success 與後來 failure 原件，**非零 exit 或存在 apply-failure 即不得接受，不能單讀 success 檔當綠燈**。
- Native Worker `01a215f1-1829-7730-8a84-7cea2a33e01a` 只產生同名待審候選，未碰正式 actor。Reviewer A 為 clean native task `01a21605-2390-76b0-91f5-aca68dcdb203`，Reviewer B 為 `01a2160b-3757-7c53-af5b-9e1da41336a1`；兩者均 GO_CODE_ONLY，未分享另一名 verdict。
- A 獨立重驗：**66 PASS／4.85 秒／lifecycle exit 0**；log 為 `fog-recovery-review-a-20261126-03/evidence/pytest.log`，SHA-256 `13192ed2463a2e04560d3171bba7c345bcf38532ec70c866f2689a51b771294c`。
- B 獨立重驗：**66 PASS／4.59 秒／lifecycle exit 0**；log 為 `fog-recovery-review-b-20261126-01/evidence/pytest.log`，SHA-256 `f25ad51411d4148c50db7e9b50a0363eb58d2e4925777dc2b0b2cf7fddd6f178`。兩個 owned root 均由原 lifecycle 清除，fixture symlink 各 6/8；沒有更改 policy。
- A 前兩次審查命令 NO_GO 原樣保留：第一次自行追加的 after-snapshot heredoc 被擋（66 PASS，但 wrapper exit 1）；第二次 child 缺 cd 造成相對路徑找不到（no tests ran／exit 4）。主線提供含 child 內 cd 的原樣命令後，第 3 次才完整成功，沒有把前兩次塗成 GO；沒有第四次。
- 兩名 reviewer 均未發現已證實的 P0/P1 或可重現 P2/P3；都確認第三版／新 marker 不覆蓋及補償失敗只停同一 FOG。完整界線／log refs 在 `<package>/reviews/a.json`、`reviews/b.json`。

## 解堵前 CC 直接審查資料（歷史，已依文首裁決放行）

先看 `<package>/review-request.md`，再核 `review-manifest.json` 與以下差異：

1. `diff/recovery.diff`＋`candidate/control/apply_and_retire.py`：原恢復入口本次窄修；profile 固定本次三個 source，marker／archive／worker locks／Core／policy／plist 精確綁定，保留式退役與回退。
2. `diff/runtime.diff`、`diff/daily.diff`、`diff/main-from-accepted.diff`：同一 meter timeout 分類；沒有修改 deadline／容量／RSS／swap 門檻，保留原 WIP。
3. `candidate/tests/test_fog_storage_observation_recovery.py`：live 先成功登記後逾時、final 逾時都 SKIP、不 latch；零 live 樣本依然 `MISSING_VALID_LIVE_RESOURCE_SAMPLE`／latch。
4. `candidate/tests/test_fog_meter_recovery_entry.py`：兩個實際凍結 runtime 版本都跑上述契約；交易、副作用失敗、signal、活 PID、未知 stage、第三版 source／新 marker及重取鎖失敗均有案例。

解堵前 `final-verdicts.json` 只有 a/b=GO、cc=PENDING，恢復器曾實際拒絕該狀態。其後收到文首 CC 固定版本 GO 才建立 `cc-direct-verdict.json` 並由原入口執行；未把當時的測試 PASS 直接升成解堵授權。

解堵前最後唯讀後核曾得到 `CC 尚未放行` 拒絕，並確認前態與 hash 相符。該次一般 sandbox shell 另出現 `CACHE_TOOL_DENIED: capacity values must be positive`，未算新原生容量通過，未調整工具鏈／門檻。其後正式原入口已重新 fresh admission PASS，見 apply-preflight；歷史 sandbox 訊息保留，不用後來 PASS 冒充當時成功。

本卡有界解堵驗收完成；連續自然週期仍 PENDING、研究題材供給仍耗盡。11/26 17:30 自然 daily 回執另事；刪檔歸因仍屬 ai-core。未提交其他工作與正式 dirty FOG runtime 的原差異保留，未新增 commit／push。
