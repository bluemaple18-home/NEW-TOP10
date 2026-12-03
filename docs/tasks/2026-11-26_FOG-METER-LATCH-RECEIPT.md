# FOG meter 逾時 latch 排查與修補回執

任務：`TOP10-FOG-METER-PATHS-LATCH-20261126`。Owner 入口：`2026-11-26_OWNER-DISPATCH-FOG-LATCH-INVESTIGATE-THEN-UNBLOCK.md`。

## 唯讀階段結論

- (a) 成立：`run_guarded_job` 的 `pure_timeout` 只接受 `ExternalCacheError(EXTERNAL_CACHE_MANAGED_ADMISSION_DENIED)` 加可信 Core code 23；本案為另一條 `StorageObservationError(METER_PATHS_PROBE_DEADLINE_EXCEEDED)`，不進該分支，落入原 STOPPED／持久 marker 路徑。
- (b) 排除「原 no-latch 未部署」：FOG 的 Git HEAD 雖為 `ec08e846db21a1601fa5e3995138e46015eaceb7`，但有 13 個既存修改，不能只看 HEAD。live `app/storage_safety.py` SHA-256 為 `4480249069355319ba48f44ee8301ad623796baf133528c10361b3f8db571aac`，與 11/23 accepted candidate/runtime 原件完全一致；no-latch 條件與 `_pure_managed_timeout`／`_timeout_external_usage` 的 AST 也與目前 daily runtime 相同。既存修改須完整保留。
- (c) 歷史確有量測逾時，但不能斷言持續卡死或已定位底層慢因。原 invocation `fog-research-worker-20261123T165601Z-57738` 的 child 已啟動，exit -9、程序組最後 quiescent；這不是舊 shared-cache 開工前拒絕。11/26 唯讀執行既有 `scripts/storage_safety.py measure --job fog-research-worker`，exit 0／PASS；meter 0.071852 秒、422 檔、14,297,636 bytes，整個 sample 0.154080 秒。這次量測不代表歷史慢窗不存在。

## 修補契約與回復

- 只修改 TOP10 `app/storage_safety.py` 的既有純 timeout 分類與直接回歸測試；主線先準備候選，不先清正式 marker。新增範圍限 FOG／directory managed-cache，精確 meter deadline reason；混合原因、其他例外型別或 cause/context 均保守拒絕。
- 沿既有收尾檢查：確認程序組已退出、pump 完成、寫入盤點完整、fresh 資源量測與 cache 身分成立、沒有未知／未計量寫入，清理／收據失敗仍持久停損。下一 invocation 必須重新准入。
- 15 秒 meter deadline、Core scan deadline、容量、RSS／swap 上限均不變。daily／review 排程不動、不重送、不補跑 daily。
- source 候選可回退為原 `pure_timeout` 條件；排查時正式 source／marker 未動。當時原 FOG 恢復入口 `timeout-recovery-20261123/apply_and_retire.py` 綁定舊 source／舊 marker 且僅接受 shared-cache code 23，不能直接重播。本輪經 Owner 授權窄修、兩名獨立 reviewer 與 CC 放行後，才由同一原入口進行精確綁定的恢復，見最新狀態；沒有手動刪鎖。

## 狀態

2026-11-26 Owner 後續明示授權「再一輪有界修補，把正例改成先有有效 live 樣本、後續才 timeout」，通過後才沿原恢復入口解堵。原失敗與停手紀錄保留；本輪只修既有測試時序、加零 live 負例並保存實際 receipt／final decision。未通過前不改正式 source／marker。原恢復入口的固定舊 pin 與一次性成功檔不因本授權自行失效，也不另造腳本繞過。

**最新：本輪有界解堵與一輪原排程運行已驗收。** 兩名獨立 reviewer 各 66 PASS／exit0，加 CC 本體 GO；原恢復入口於 11/26 13:08:24（台北）一次 exit0 解堵，兩 runtime 已對稱套用。13:40:07 自然第 27 輪於 13:43:56 完成最後核對：guard OK／child exit0、程序組 quiescent、6 筆 live 樣本、無新 denial／active worker locks。marker／舊 worker locks 保留式退役，policy／plist／門檻均未動。完整執行與核對見 `2026-11-26_FOG-RECOVERY-CC-REVIEW-REQUEST.md` 及 `<package>/acceptance.json`（`PASS_RECOVERY_AND_ONE_OBSERVED_SCHEDULED_CYCLE`）。

驗收界線：機器連續週期仍 `NATURAL_ACCEPTANCE_PENDING`／accepted_natural_cycles=0，原因 `PREVIOUS_RECEIPT_NOT_CADENCE_ANCHOR`；原 STOPPED 不能作連續錨點，未改寫 raw receipt。本輪實際沒有遇 timeout，timeout SKIP 依已審故障注入正例；研究仍 `TOPIC_SUPPLY_EXHAUSTED`、沒有新增合格成果，不宣稱整條 daily／review／研究流程已完成。

上一輪歷史狀態：STOPPED。當時三輪 GREEN 嘗試後 live 正例仍有安全收尾失敗，依 Owner 第三次失敗停損；其後已唯讀定位正例缺少成功登記的 live 樣本，保護不改。Owner 再授權修正正式時序後，33 個直接案例已通過。原失敗與停損紀錄全部保留。

## 驗證與失敗保全

所有 fixture 均沿既有 `tmp_artifact_lifecycle.py run --external-only`、既有 `TOP10-STORAGE-LIFECYCLE-20261118` owner／policy／route probe 執行；原 `run-tests.sh` 有 3 GiB／75000 的測試 override，本次未使用該 override，明示維持正式 2 GiB／50000 檔。未用 fixture 取代實際 runtime 准入；測試階段未啟動正式 worker，放行後亦未手動觸發，而是觀察文首原排程自然運行。

證據位於 `<checks-root>/TOP10-STORAGE-LIFECYCLE-20261118/evidence/`：

| 輪次 | 原件與結果 |
|---|---|
| RED | `fog-meter-red-20261126-01/evidence/pytest.log`：preflight 的精確 meter timeout 回 70 並 latch，而預期為 75／無 latch，命中症狀；同輪 live fixture 另被 boot-volume 欄位不完整擋住，不算 live RED |
| GREEN 1 | `fog-meter-green-20261126-01/evidence/pytest.log`：6 PASS／11 FAIL；fixture 的 boot-volume 路徑／source 不符合現行契約，不能宣稱產品回歸結果 |
| GREEN 2 | `fog-meter-green-20261126-02/evidence/pytest.log`：20 PASS／2 FAIL；成功路徑的 cache 替身少了現行 `TMPDIR` 等欄位，非產品根因 |
| GREEN 3／停手 | `fog-meter-green-20261126-03/evidence/pytest.log`：**21 PASS／1 FAIL**；開工前純 timeout 可 skip 並在下一 invocation 重新准入；live 正例仍回 70，reasons 為 `METER_PATHS_PROBE_DEADLINE_EXCEEDED` 加 `TIMEOUT_SKIP_FINALIZATION_FAILED`。最內側收尾失敗原因未定位，不猜測、不放寬收尾驗證來通過 |

最後測試要求 receipt 的原始例外型別必須為 `StorageObservationError`，避免負例因無關 `KeyError` 等提前失敗而假通過。覆蓋 permission、cause/context、非 FOG、未知寫入、盤點再失敗、容量超額、worker lock 未清及收據寫入失敗。`git diff --check` 通過，但不能代替未通過的 live 正例。

## 下一步與三項殘留

1. **自然 daily**：11/26 平日 17:30 自然回執仍屬另一事項，未用本卡測試或 11/25 手動結果冒充。
2. **刪檔歸因**：仍交 ai-core `AICORE-EXTERNAL-VIBECODE-EPERM-20261125`，本卡未擴張該調查。
3. **FOG**：本輪修補、審查、原入口解堵與一次自然運行已完成；保留後續連續週期 PENDING 原值，不再為本卡手動補跑。資料資格 `TOPIC_SUPPLY_EXHAUSTED` 仍是既有獨立殘留，未放寬有效性 gate。

其他工作未提交差異、正式 dirty runtime 的原 13 個修改與回復原件全部保留。本輪已部署已審最小修補，沒有 commit／push、沒有正式排程設定修改；無人 review 仍停用。
