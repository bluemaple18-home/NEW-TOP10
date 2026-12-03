# 同批回收維護候選：固定修後版交 CC 直讀

## 11/30 維護兩項退件已修，本地候選 4deb50dd 待 CC 碼審

本次只審 P1 管線收束與 P2 排程退出碼。兩名獨立 Reviewer 實跑同一個固定版本後均給 GO；正式回收 0／2，部署裁決仍待原卡條件。[三檔固定差異與盲審原件](../../.work/ship-today-rightsize-20261126/full-reclaim-candidate/live-two-cycles-20261127/stop-repair-review-20261130/result.md)。以下為修前退件。

## 11/30 現役差異複審及 OpenClaw 隔離證據

兩名獨立 Reviewer 均退回本次現役差異。P1 為輸出 pipe 收束失敗仍可放行下一軌，P2 為中斷且跳過 memory 時仍可退出 0。容量 gate 的現役差異通過。每位 Reviewer 的重現方式與修後驗收條件在[複審收據](../../.work/ship-today-rightsize-20261126/full-reclaim-candidate/live-two-cycles-20261127/live-diff-verdict-20261130.md)。維護 label 保持停用，待 Owner 決定原卡的下一輪修補。

正式回收 0／2。請依原裁決範圍，核對 `cache_tool.py`、`project_memory_sweep.sh`、`runtime_cache_capacity_gate.py` 自上次裁決後的變化。其餘四檔 SHA 與原裁決吻合。逐檔前後 SHA、diff SHA 與實測 log 索引見[核對收據](../../.work/ship-today-rightsize-20261126/full-reclaim-candidate/live-two-cycles-20261127/openclaw-integrity-and-live-diff-20261130.json)。

OpenClaw 隔離候選在工具 store 與應用 store 分開時通過原生切版、斷網 frozen 安裝與官方 prune。回收前後受保護的 links 與 consumer 指標吻合。[隔離差異](../../.work/ship-today-rightsize-20261126/full-reclaim-candidate/live-two-cycles-20261127/openclaw-isolated-reviewed-inputs.diff) SHA-256 為 `cd9717293819e1f44507e643e63bff470b5ead6dcb8319211a70d00a81c3979d`。其中相對路徑依隔離目錄配置產生。正式 OpenClaw 的工具安裝與 store 對應仍需以實際路徑定案，不能直接套此 diff。正式 uv 持鎖問題仍開啟。部署裁決待原卡兩個完整週期與解耦候選。

## 最新實況：11/27 18:30首輪PARTIAL；18:41維護驗收已停損

**不是部署GO申請，也未結案。** Owner要求的三樣目前為：①已實裝、僅1輪PARTIAL，完整成功0/2；②解耦候選尚未實作；③既有維護固定diff/hash齊全且7檔與43檔快照核對相符，尚無解耦diff。

| 實際軌道 | 首輪結果與缺口 |
|---|---|
| TOP10 daily／FOG自有 | 成功，分別回收84／21個已識別過期檔；原job鎖、allowlist與未知保留路徑未改 |
| pnpm10 | 官方prune成功，1839 files／20 packages；不冒充pnpm11或uv成功 |
| uv | 原輸出cache in-use後逾時；後續lsof見Pantheon uv run持鎖。僅證觀測時競爭，未殺程序／force／放寬12秒 |
| pnpm11 | 原12秒逾時，最後訊息Checking 1 registered project。唯讀相同consumer列舉2603 dirs僅0.245秒；確切後續阻塞呼叫尚未定位，不能說原因已解 |
| 24h／兩週期 | uv、pnpm11沒有last_success，coverage未達標；整輪PARTIAL/exit1，完整成功0/2 |
| 停損／現況 | 原維護label閒置後bootout，print exit113確認卸載；plist與7檔保留，未回滾來源。19:00不會再跑此維護；daily／FOG label與舊鎖未動 |

首輪觀測RSS峰值792,952,832 B；主機swap觀測基線／峰值均8,972,926,976 B（不能歸因本輪）。18:43後觀測外接Foundation可用213,264,551,411 B、內建37,073,046,963 B。pnpm-store邏輯量73,906,891→34,553,584 B、pnpm-cache25,299,530→10,242,494 B；這是有其他工作時的前後觀測，不宣稱全部差值由本actor造成。21個pnpm指標dev/inode/mode/uid/nlink/target完全保留。

下一步先定位uv競爭與pnpm11實際阻塞，再依既有有界修審約束處理；不得放寬期限、手刪、force或解除links保護。兩完整真週期過後才做解耦，三項收齊才請CC最終部署GO。同blocker第3次停，本輪實跑失敗計數1。未新增派工卡或另一路；本節優先於下方歷史狀態。

直接證據：[首輪收據](../../.work/ship-today-rightsize-20261126/full-reclaim-candidate/live-two-cycles-20261127/cycle-1-maintenance-partial.json)、[資源觀測](../../.work/ship-today-rightsize-20261126/full-reclaim-candidate/live-two-cycles-20261127/cycle-1-after-metrics.json)、[固定來源／diff SHA](../../.work/ship-today-rightsize-20261126/full-reclaim-candidate/live-two-cycles-20261127/cycle-1-fixed-source-check.json)、[停損查核](../../.work/ship-today-rightsize-20261126/full-reclaim-candidate/live-two-cycles-20261127/cycle-1-validation-stop.json)。pnpm11推論限制與唯讀列舉原件在同目錄，沒有捏造成功。

## 固定碼審背景（保留原證據，現況以最新節為準）

## 本次請審什麼

依 Owner/CC [同批裁決](2026-11-27_OWNER-CC-DECISION-DECOUPLE-REQUIRES-FULL-RECLAIM-SAMEBATCH.md)：**「現役防線在兩軌驗收過之前一律不拆。」** 本次只交維護候選碼：復用 project-memory-sweep，入口先於 uv/toolchain/registry/Git；calendar 整點/半點、無新label；TOP10持原job鎖回收自有資料；Core分軌用既有官方uv/pnpm10/11 prune，嚴禁手刪，失敗如實未回收。Publisher／producer解耦碼尚未實作或部署。

[固定修後 manifest](../../.work/ship-today-rightsize-20261126/full-reclaim-candidate/review-ready-02/manifest.json)共43個來源/測試/context快照、7個delivery檔；每檔 before／after／diff、原件引用與SHA都在索引。manifest SHA256：`6f2afe5391161bbc745c1effc2f97ea8d2ec5c266549e4838846e777199baac7`。初版與原finding來源另封存在 `full-reclaim-candidate/static-review-01/`，不是拿舊碼冒充修後版。

| delivery 檔 | 修後 SHA256 |
|---|---|
| top10/scripts/storage_safety.py | `5d7da101d2393eb5a5177daa351ea6aad7f304a32cb9f273d4b5c80ce41b618c` |
| core/scripts/project_memory_sweep.sh | `3720c74f550f136680f397ab9b20e69bd4dc5cecf5d2de4df04529ca0888d14f` |
| core/deploy/install_project_memory_sweep_launchd.sh | `ff26bdcf2396ca384456c9908bb3d7febd6a24ac163636efa65fd8f73bf0708c` |
| core/scripts/cache_tool.py | `e9825b70d69b29646acab0f4e14d20326bbd0613fa3d0ed3cac181d7d25757ef` |
| core/scripts/runtime_cache_capacity_gate.py | `8433046bb285c74bfba1ad550c373e08143b90ff52d54f8a8c07e383c5cc3022` |
| fog/scripts/storage_safety.py | `0c1e6bced33f6162b407c229af8e253f1f6e912f0c5d79222de58adf19a1382a` |
| fog/app/external_cache.py | `70b6b69e39eb1e3cdadcfa508a130b8afb71235b521ba9329871a14caa046476` |

Core cache_tool 以前像 live A d7643614…為delta，保留其有界初始化；gate保留2f77df7f…的pnpm版本/ENOENT修補。D與F版本不同：D只套其CLI，F用自身兩檔backport，不能把M整份app或C舊HEAD覆蓋正式環境。

## 已有實證與適用範圍

| 證據 | 實際結果／限制 |
|---|---|
| TOP10持鎖回收 | 30直接項PASS，真flock/dirfd/unlink；原直接測試證據；另有本次D實裝首輪成功，整輪仍PARTIAL |
| FOG Repair1 | 原busy RED真誤刪、初版TTL RED真誤刪unknown；同一now薄修後51PASS，lifecycle0；child容量/mount仍fixture |
| Core Repair1 | 7個原碼反例RED；修後89PASS＋14subtests；2個已知nested sandbox案例排除，不冒稱全native PASS |
| 官方prune正例 | 原e81候選兩個隔離循環六次真減量；每輪uv減66068B、pnpm10減66498B、pnpm11減65638B，有files/RSS/swap。只證明engine/profile，不是修後全SHA或正式兩週期重跑 |
| 原生拒絕負例 | 修後來源驗stale consumer前置拒絕、官方prune在projects遇EPERM、consumer改寫被拒；指標/store bytes維持 |
| 正式依賴相容 | A有並行env metadata/empty recover差異；9個實際使用process/identity符號AST同，apfs helper全文同，pure source實測7契約完整。保留A修改，不部署C的舊依賴 |

Core精確收據：[Repair1 receipt](../../.work/ship-today-rightsize-20261126/full-reclaim-candidate/review-ready-02/evidence/core-repair1-receipt.json)。FOG精確收據：[manifest](../../.work/ship-today-rightsize-20261126/full-reclaim-candidate/fog/manifest.json)。[正式依賴補充](../../.work/ship-today-rightsize-20261126/full-reclaim-candidate/live-dependency-closure-01/manifest.json)是唯讀context，非deploy清單。

本輪修掉的邊界：非零CLI danger/unknown也必須停止後續writer；原run_child清理TimeoutExpired歸stop未證明；inner unsafe以125傳至外層，memory零啟動；固定tmp中斷後可在核身分/鎖後恢復，活writer/未知身分仍拒絕；FG preview/execute使用原API同一now。普通busy/缺工具/已證明停妥的單軌逾時仍隔離。

## 兩份獨立重驗（均完成）

- Goodall：獨立重驗完畢，Core89＋14subtests／TOP10 26＋4＝30／FOG51全PASS，各parent0，無新P0/P1；[完整收據](../../.work/ship-today-rightsize-20261126/full-reclaim-candidate/review-ready-02/review-goodall/receipt.md)。原命令誤加旗標的FAIL與控制語法事故保留；原恢復入口留1個retired quarantine（manifest＋空tmp），active roots0／無marker，未手刪。
- Leibniz：三輪各一次、無重試；Core89＋14subtests／TOP10 30／FOG51全PASS，各parent0，原兩finding修補反例通過，無新P0/P1；[完整收據與原命令](../../.work/ship-today-rightsize-20261126/full-reclaim-candidate/review-ready-02/review-leibniz/receipt.json)。工具退出、active roots0、無marker，slot已釋，其他owner過期root保留。
- [重現命令補充](../../.work/ship-today-rightsize-20261126/full-reclaim-candidate/reproduction-supplement-01/manifest.json)明列原受管入口、host執行條件、exports/unsets與缺少的4個既有案例；不改候選碼、GC profile或容量門檻。兩人各自核43/43快照、測試引用與七份delivery實體無漂移，不互讀對方最終結果；source未改、未開Repair2。最終writer/測試slot皆已釋放。

## 哪些仍未完成

1. 兩位獨立執行與**CC碼審GO已齊**；CC明定非部署GO，待[維護先行驗收的啟用順序](2026-11-27_FULL-RECLAIM-ACTIVATION-SEQUENCE-FOR-OWNER.md)裁定。正式A/D/F、LaunchAgents、快取都未套本候選；FOG舊code22 marker保持。
2. full-maintain經實際D/F provider、正式兩軌兩週期／24h覆蓋仍未驗。隔離engine證據不代替它；原18:23啟用已另存容量／SHA／閒置查核；後續恢復仍須原容量安全與上線閘門、精確before-SHA、停止/回退證據；新root互斥契約不覆蓋已載入舊gate的存活writer，須先核正常退出/新契約，未知則停。
3. Producer略過觀測時的可驗寫入上限、publisher移出重型掃描、daily/FOG對稱分類均未進入解耦候選。這些須在回收驗收後續做、審過才部署。
4. 11/27原17:30自然daily已完成，17:52:19～17:52:30送達Discord15段，17:54遠端4934字/ID/SHA/排名核對PASS，未補跑。見[今天驗收收據](../../.work/ship-today-rightsize-20261126/natural-daily-20261127/final-acceptance.json)。研究實收/正式連續週期仍未驗；17:52:08影子研究仍因7/22 append-only歷史檔缺失FAILED，promotion=false、production ranking未變，另列未完成。不是以11/26補送冒稱今天。

Owner/CC完整邊界、各副作用與回退矩陣見[固定契約](2026-11-27_FULL-RECLAIM-CANDIDATE-CONTRACT.md)。刪檔歸因仍交ai-core。原11/26補送額度2/2已用滿，未再次送件；無人review維持停用。
