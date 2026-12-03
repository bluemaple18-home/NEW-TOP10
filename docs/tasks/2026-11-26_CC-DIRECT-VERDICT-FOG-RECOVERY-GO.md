# CC 直接審查裁決：FOG 原恢復器窄修 — 放行（GO）

審查者：CC（唯讀 Level A 顧問，本人直接讀 diff／候選／測試／恢復入口原始碼，非子代理、非 review runner、未燒額度）
對應：`TOP10-FOG-METER-PATHS-LATCH-20261126`、`2026-11-26_CC-ADJUDICATION-FOG-LIVE-SAMPLE-GATE.md`、`2026-11-26_FOG-RECOVERY-CC-REVIEW-REQUEST.md`
審查方式：讀 `diff/runtime.diff`、`diff/daily.diff`、`diff/main-from-accepted.diff`、候選 `app/storage_safety.py`（raise 現場與分類）、兩支測試、恢復入口 `candidate/control/apply_and_retire.py`；本人 shasum 核對綁定版本。未執行 runtime、未部署。

## 裁決：GO — 放行，可由原恢復入口解堵

五項驗收我逐條查到、全部成立；無 P0／P1；無新增可重現 P2／P3。

## 逐條對照（我裁定卡的五個 gate）

1. **純逾時（含 final／收尾）SKIP、不 latch** ✅
   核心改動只在 `pure_timeout` 分類多一條 OR 分支：`policy.job == FOG_JOB` 且 `type(exc) is StorageObservationError` 且 `reasons == ("METER_PATHS_PROBE_DEADLINE_EXCEEDED",)` 且 `exc.reason` 相符 且 `exc.__cause__ is None and exc.__context__ is None`。這正補到 11/24 真事故那條探測路徑（原 no-latch 只蓋 `ExternalCacheError`，漏了 `METER_PATHS_PROBE` → 所以 latch）。即裁定卡疑點 (a) 成立並已修。

2. **沒有放寬 deadline／容量／RSS／swap／任何門檻** ✅
   diff 不觸碰任何門檻值，只改「已拋出的逾時例外如何分類」。測試註解與時鐘注入亦證實不動正式 deadline。

3. **零有效 live 樣本仍 latch（MISSING_VALID 保護保留）** ✅
   零 live 會讓 `evaluate_runtime` 併入 `MISSING_VALID_LIVE_RESOURCE_SAMPLE`，`reasons` 變多元素 → 單元素 tuple 比對失敗 → 不入純逾時分支 → latch。測試 `zero-live` 案例明確斷言 marker 存在且 reasons 含 MISSING_VALID。**即使 deadline 與零樣本同時發生也照樣 latch。**

4. **正式時序正例真的 SKIP（不只零樣本負例）** ✅
   `test_fog_storage_observation_recovery.py` 參數化涵蓋：
   - `phase=live`：先成功登記 ≥1 筆 live，第 2 次讀才逾時 → 斷言 `result==75`、marker 不存在、`live_count>=1`、`reasons==["METER_PATHS_PROBE_DEADLINE_EXCEEDED"]`、下一輪 `run()==0`（fresh admission 自復）。
   - `phase=final`：健康 live 後在 **收尾** 取樣逾時 → 同樣 SKIP。
   - `cause`／`context`：逾時包了底層例外 → latch（驗證 `__cause__/__context__ is None` 判別）。
   - `other-job`(daily)／`unknown-write`／`capacity`／`worker-lock`／`receipt`／`audit`：全 latch。
   這是真路徑整合測試（走真 `run_guarded_job`＋真 `evaluate_runtime`），不是 mock 掉分類。我另核 production raise 現場 `check_deadline()` 在任何 `except` 之外 → 真例外 `__cause__/__context__` 確為 None，測試時序與正式一致，修法在正式會真的觸發。

5. **對稱、可回退、僅經既有入口解堵** ✅
   runtime(ec08e84)／daily(bbd32b4)／main 三份 source 同一分類改動（行為仍以 `policy.job==FOG_JOB` 鎖 FOG，daily 不變）。恢復入口 `apply_and_retire.py`：mutation 前在鎖內 `approval_gate()` 硬性要求雙 reviewer GO＋**CC 證據 decision==GO 且綁固定 hash**、重跑真正 native 容量 gate 要 PASS、marker 以 quarantine 保留（不刪 inode）、部分失敗一律 NO_GO 保留。無 auto-clear、無繞門檻、狀態誠實標 `RESUMED_PENDING_NEXT_NATURAL`。

## 放行綁定版本（我的 GO 只對這些 bytes 有效）
- baseline：`0dfe0a89…2c85da0`
- control（恢復入口）：`96458731…b0b6d3114e`
- freeze：`888c26bb…1fe9f04bf`
- candidate/runtime：`96500304…2603772e`
- candidate/daily＝main：`dd80e462…84db4b98`
- test（observation）：`f9a7535a…0f1e1e38e`
均與 `review-manifest.json`／`final-verdicts.json` 相符（本人 shasum 核對）。

## 給 Mainline 的放行指令
1. 建 `cc-direct-verdict.json`，`decision:"GO"`，`candidate_files／control_sha256／baseline_sha256／freeze_sha256` 原樣綁上列版本；`final-verdicts.json` 的 `cc` 改 `GO`、`cc_evidence.sha256` 填該檔實際 hash。
2. 僅經原恢復入口（新增 request 參數指向本 package）解堵；**任一版本漂移、native 容量未 PASS、程序組未退出、身分不明即拒絕，不得手清鎖或繞門檻**。
3. 解堵後 **不算完成**：要等 FOG 下一個自然整點真的跑成一輪、有新 guard 回執、且沒有新 denial marker，才是穩定路徑。同一 blocker 第 3 次失敗即停。

## 界線
本裁僅就上列固定版本的 diff／測試／恢復入口；未驗 runtime 實際行為、未部署。解堵後的自然回執仍待觀察。報牌（第一順位）不受本卡影響。
