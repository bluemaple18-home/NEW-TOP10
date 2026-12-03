# 報牌解耦：實作前邊界與同批驗收

**最新裁定已到，不再等待入口授權：** Owner交付 `2026-11-27_OWNER-CC-DECISION-DECOUPLE-REQUIRES-FULL-RECLAIM-SAMEBATCH.md`，復用原30分入口、睡眠安全與兩軌同批已定。互動另已確認：入口不靠uv啟動，uv/pnpm各用官方prune，禁止手刪；找不到uv須修。回收候選Repair1已凍結、兩位獨立重驗完成，當前唯一碼審入口見 `2026-11-27_FULL-RECLAIM-MAINTENANCE-REVIEW-FOR-CC.md`；正式未套，解耦候選尚未實作。下文入口待裁敘述保留為唯讀查證歷史，不能當成仍缺Owner授權。

## 目標／權威／現況

目標：沿既有 publisher／producer／guard／cleanup 接縫，把報牌發布移出重型容量掃描與持久資源鎖；同批接上符合既有回收契約的背景維護。權威：`2026-11-27_CC-DESIGN-VERDICT-DAILY-GUARD-DECOUPLE.md`，Owner 已在互動中交付此裁決。

狀態：**回收候選碼完成兩份獨立重驗，CC碼審GO已到但非部署GO、先行維護驗收啟用順序待裁；正式部署/清理/排程未變，publisher/producer解耦未實作。下列為初輪唯讀查證歷史，驗證現況以最新CC卡為準。** 清潔工不是後續待辦；下列必要接線與 producer 寫入上限未證明前，不移除現役防線。這張卡記錄實測缺口，不新增 runtime／registry／部署器。

## 固定基線／不得碰的既有工作

- 現役 daily：`/Volumes/VibeCode/Development/TOP10-Runtimes/TOP10-runtime-automation-bbd32b4`，已部署 `793bd2cc852d2b3251f5d908e1c98a40ffc9c9de`。11/26 第2/2次補送及Discord15段實收已完成，禁止再跑／重送作為本次試驗。
- TOP10 開發工作樹 `main` 仍為 `bd0ddf8…`，有未提交 guard／FOG／研究文件；不能把它當現役793或覆寫其他WIP。候選整合須明確列 parent／diff，防止把先前修補退掉。
- 共用 Core gate 仍 `2f77df7f…`，既有 ai-core worktree 有 pnpm 修補 WIP，保持。FOG第29輪code22舊marker另卡，不自行退役。無人review維持停用，不新增服務。

## 唯讀已核對的缺口

| 邊界 | 現役實體證據 | 對實作的限制 |
|---|---|---|
| job cache 清潔範圍 | D `app/external_cache.py:185` 的 `reclaim_expired_before_child` 要求同inode/uid且已持有job lock；過期候選僅 `cache/matplotlib/fontlist-v*.json`，上限16筆，未知資料拒絕保留。`:211` 前後仍先 `sample(enforce_retention=False)` | 不能把這個API包成排程便聲稱uv／pnpm／整個共用cache已被回收；容量已超限時是否能先盤點／安全回收也須實測，不可默認 |
| 專案 retention CLI | D `scripts/storage_safety.py:258` 的 `reclaim` 直接呼叫 `reclaim_allowlisted(PROJECT_ROOT,rules,execute=...)`；該分支未取得job flock | 背景呼叫前須補足原入口持鎖與同job並行拒絕；不能直接把 `--execute` 丟進cron |
| retention 與回收期限 | D `docs/operations/top10-storage-policy.json`：runtime_workspace retention_seconds=86400、protect_newest=16；daily/FOG各自reclaim_after_seconds=86400，另有14d保留／增長與穩定窗 | 24h TTL、超期後何時回收、清潔執行頻率是不同量；須逐一對應原契約，不得把每天一次或刪字型索引當成全部通過 |
| producer 量測保護 | D `app/storage_safety.py:1167` 保留 `MISSING_VALID_LIVE_RESOURCE_SAMPLE`；runtime上限來自觀測結果，daily project 6GiB／60,000 files | 單憑設定存在不能證明量測失效期間寫入仍受控；不能將純timeout、零有效樣本、混合真危險合併放行 |
| Python tmp hook | Core `scripts/_storage_python/sitecustomize.py` 固定temp目的地／卷身分，沒有每次write的aggregate byte/file扣帳 | hook不是producer的總量quota；不能拿tmp路由證明所有data/artifacts寫入上限 |
| lifecycle量測 | Core `scripts/tmp_artifact_lifecycle.py:2012` 的sample_resource_budget依scan檢查預算；逾時／不完整會停損 | 不能在TOP10只改例外，卻忽略父層仍會停止；也不能為了續跑順手關掉父層保護 |

CodeGraph已先查 Core維護／managed cache及TOP10 guard。Core廣查命中多個docs/evidence快照，沒有將快照當現役；以上以實體live source／已部署D核對，沒有掃描／刪除外接資料。

## 必須先鎖的接線契約

1. **清什麼**：分清TOP10專案allowlist、job cache、uv/pnpm等共用cache。各自列所有者、原API、TTL、持鎖、保護中／未知項與可實際回收的候選；沒有原allowlist的資料不因本卡變成可刪。共用總量責任仍須由ai-core承接，不能默默去掉。
2. **何時清**：由ai-core／Owner裁最小的既有維護入口與足頻調整；保留週／月健康報告原有語意。忙碌skip、睡眠／關機／喚醒、上次失敗如何影響24h狀態要誠實記錄；排程存在不是實際成功回收。
3. **未確認容量時能寫多少**：publisher僅固定小檔與原durable receipt／locks；producer須列出哪個既有機制仍對實際寫入範圍、bytes、files與首次安全准入生效。若沒有可驗上限，不開啟producer盲區續跑，也不假稱已符合設計。
4. **原因×phase**：純資源timeout與混合危險分開。零有效樣本／錯卷／unknown-writer照CC裁決保留；送件timeout仍UNKNOWN且只收不重送。對「純preflight timeout但首次安全准入未完成」須有明確負例，不藉分類把未確認當安全。

## 驗收／放行／回退

- 清潔與解耦是**同一部署放行條件**；足頻維護真實持鎖、僅回收allowlist、兩個代表週期容量／RSS／swap與回收收據到齊，不以dry-run或改plist充數。
- producer受限寫入及daily/FOG原因×phase正反例通過；publisher真實syscall／probe無共用全池或project遍歷；錯日期／換檔／claim失敗仍拒絕，UNKNOWN不重送。
- 固定diff、版本hash、直接測試與副作用／rollback狀態交兩名獨立reviewer與CC直讀；過關後才沿原入口部署。不以本張設計裁決直接動production。
- 自然17:30與Discord全文／message_id／SHA須再驗，11/26已完成補送不冒充自然週期；研究組實收另核。activation／rollback保留新送達收據、新事故證據與所有其他WIP。

## 接續點

### 既有維護入口查證與最小候選（12:07台北，唯讀）

原生 `launchctl print` 已核以下label實際loaded，不只讀plist。證據：`.work/ship-today-rightsize-20261126/decouple-maintenance-native-readonly-20261127.json`。

| 入口 | 實際頻率／狀態 | 適用性 |
|---|---|---|
| context-health.weekly | 週一09:00，runs2／last exit0 | 健康週報，沒有TOP10清潔；不可直接改daily而偷改週報序列化／歷史語意。原提案與CC引用的「週日」是我的前文誤寫，不修改CC原裁決 |
| context-health.monthly | 每月1日09:15，runs0／never exited | 月報，不是足頻維護證據 |
| daily-evolution | 每日04:30，runs2／last exit1 | Git更新／sync／audit，不是現成清潔工，且每日一次加skip不能證明原回收時限 |
| project-memory-sweep | StartInterval=1800，RunAtLoad=false，runs98／last exit1 | **候選喚起入口**，沒有清潔接線。原stderr末段持續 `CACHE_TOOL_DENIED: 找不到真正的 uv；不下載、不 fallback`；source先載toolchain，再可能因registry不存在退出，後續還有preflight與Git網路工作 |

最小候選交Owner／ai-core裁：保留週／月報；復用既有 `project-memory-sweep` 的30分鐘喚起，在**toolchain載入、registry提前退出、Git／網路工作之前**接一個有界、失敗隔離的原清潔呼叫，仍使用原TOP10 reclaim／job lock／allowlist接縫，不新增label、常駐服務或清潔資料庫。先前主線API查證表明，共用uv/pnpm責任不能由TOP10字型清潔冒領；ai-core需先核具體shared allowlist與原回收契約，未知保留。

本機 `/usr/share/man/man5/launchd.plist.5:458–487` 明確說明：StartInterval遇睡眠／該job仍在跑會錯過；StartCalendarInterval才會在醒來合併喚起。因此不能宣稱現有1800秒設定已保障24h。若需改成同label的calendar分鐘0／30或其他喚醒補檢接點，屬本次須裁的最小排程調整，未實施。睡眠／關機期間沒有執行就不假報回收完成，仍須記實際超期與醒後結果。

Owner已被詢問是否採上述30分鐘既有入口備候選，或由ai-core裁其他既有入口；這個問題來自CC裁決第1條的明文，不是重新索取已完成Part1的授權。**等待此跨專案決策，不動現役。** Producer受限寫入、原因×phase、shared allowlist與兩週期驗收尚未取得PASS。

補齊上述具體契約後再切固定候選實作。跨專案排程尚未裁定時，不先部署TOP10側解耦，不自行擴成通用清潔系統。
