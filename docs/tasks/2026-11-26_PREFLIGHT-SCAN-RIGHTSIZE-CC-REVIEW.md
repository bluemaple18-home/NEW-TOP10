# B：共享快取掃描範圍查清與最小修提案，待 CC／Owner 裁定

**11/27 更新：** 下文候選已建立為 `793bd2cc…`，得 CC 最終 GO、正式 daily 已部署並由原入口解堵；11/26 第2/2次補送exit0，Discord15段全文／排名實收PASS。最新實況見 `2026-11-26_CC-REPORT-NATURAL-CYCLES-DAILY-DISCORD.md`。Owner 已採納 A+B 架構方向；新唯讀設計在 `2026-11-27_DAILY-GUARD-DECOUPLE-DESIGN-FOR-CC.md`，待審才實作。以下未提交／未部署等敘述為歷史，不再是權限阻塞。

任務：`TOP10-DAILY-PREFLIGHT-SCAN-RIGHTSIZE-20261126`；依 [Owner A／B 派工卡](2026-11-26_OWNER-DISPATCH-SHIP-TODAY-AND-RIGHTSIZE-PREFLIGHT-SCAN.md)。
狀態：**四檔未提交候選已備妥；主線74項通過，兩名reviewer各自73項關閉P1，再各自驗過原生Git串接單例。採native checkpoint＋原same-root recovery，不新增版本切換例外。** 自動核准審查拒絕本輪本機commit／ref建立，故未提交、未部署、未解鎖；A僅用1次，今日仍未送達。共享快取縮scope仍待原總量契約裁定。

## 最終收斂：固定四檔、原生Git、原恢復器

- [CC固定審查索引](../../.work/ship-today-rightsize-20261126/native-deployment-candidate/review-request.md)、[四檔freeze](../../.work/ship-today-rightsize-20261126/native-deployment-candidate/source-freeze.json)、[現役工作檔差異](../../.work/ship-today-rightsize-20261126/native-deployment-candidate/runtime-working.diff)。此差異已對D與main工作檔各跑`git apply --check`通過，沒有套用。patch SHA `6647970a82483eb26de846b3e14256ec79b65182ed6a14cf96cd395fe25af0d3`。
- 原恢復器要求已審且clean的真實commit，**沒有規定版本必須由previous_commit交易產生**。先前把此要求想成必須擴充source-transition，造成不必要的橋接設計；native實測已推翻這個假設。既有hold不動，固定修補以Git原生apply/index/commit收成clean新SHA，再走同一same-root recovery即可；不放寬通用dirty、hold、shared aggregate或PG保護。
- 單一整合測試已實際重現：舊dirty→原validator拒絕且未進PG／capacity／launchd；Git checkpoint期間marker bytes／inode、actor、lock、archive不變；clean新SHA→同一原恢復器成功、fresh容量與原生PG檢查仍執行、不kickstart。Mainline含回歸**74 passed、183 deselected**；兩名reviewer各自單例通過，且已確認R1測試prefix原樣未改。這不是兩人各重跑74項，亦不是正式runtime實測。
- **不採用**`overlay-bridge-candidate`的held-overlay flag／正規化／回退引擎草稿，已標`NOT-ADOPTED.md`並停止寫入，保留未刪。正式候選operator仍為`55521b0a…`；最終recovery test為`61981d8e6da4930ea4b56373159721bca906dda0db7e1e8db85171c59be4d989`。舊`integration-candidate`屬中途版本，審查以本節四檔snapshot為準。
- **自動核准拒絕事實：** Mainline嘗試準備本機候選commit／topic ref時，`exec_command`在CreateProcess前被拒，理由為本輪未明確授權持久Git commit/ref；命令未執行。依拒絕要求改交未提交snapshot／diff，沒有透過其他repo、腳本或間接手法產生候選commit。本輪需要Owner明示該本機提交範圍，之後才形成完整commit SHA供CC最終直讀。
- 此處兩名code-only PASS不構成部署／清鎖／出貨GO；正式checkpoint／fresh前提、CC直讀、原恢復器、剩餘第2次daily、當日Discord全文與排名核對均未完成。

## 本輪開工：固定候選、獨立重現與阻塞裁決

**R1最新：** 兩名獨立reviewer各自重現73項通過，已關閉本節原bootstrap P1。固定operator `55521b0aa0b74705ca1db9af9a3845f5b1eed401049443767948762cb3964468`、test `a5b81b54297ce867110380df0db25069b8b63ff7eb7478e338fe261ceea4ecb5`；Mainline亦先以R0跑6項目標反例全RED，再以R1跑73項GREEN。原件`source-transition-candidate/`實際僅含此P1片；目前另於`overlay-bridge-candidate/`沿原source transition實作版本銜接／保留hold與回退，尚未freeze或驗收。**該片P1關閉不解除整包恢復NO_GO。** 原裁決紀錄如下，僅作歷史保留。

- [恢復候選](../../.work/ship-today-rightsize-20261126/recovery-candidate/recovery.diff)在原operator新增只接本事故的pin，不把cadence加入通用reason白名單；guard SHA、root／invocation／marker／archive、Core gate、原生PG、fresh shared aggregate與rollback保護仍保留。candidate operator SHA `d30a9ba72d702985f0ca5344f7d0fe3a241b8caa8b0d6121bcd1897800feb56d`。
- [原時序測試同步差異](../../.work/ship-today-rightsize-20261126/cadence-candidate/storage-safety-tests.diff)將57秒預期同步成28秒，真正跨60秒的負例仍須STOPPED／持久鎖；最終test SHA `aa6f0d8e15386bc717d012611f055dc87e418d776fdc8b9fc4f0ff958403f525`。首輪7過1失敗為負例結尾wait預期未同步，已保留log，修正後8過；產品guard SHA沒有改動。
- [兩名獨立結果收據](../../.work/ship-today-rightsize-20261126/independent-review-results.json)：A、B各自依固定命令串行跑67恢復＋8取樣，lifecycle／pytest exit0，候選前後SHA不漂移。Reviewer A初判bootstrap source重驗為P2；Reviewer B判P1 NO_GO。Mainline依實體副作用順序接受P1：**不能先載入未知source，再用事後rollback當安全放行**。測試綠燈不抵銷此finding。
- R1正收斂forward／rollback每次bootstrap前重驗及漂移保持停止的反例；尚未宣稱finding關閉，尚無整包GO。Reviewer B另撤回引號P2：JSON解碼後反斜線引號數為0，既有命令原件不需為此重寫。
- [四檔整合候選](../../.work/ship-today-rightsize-20261126/integration-candidate/integration.diff)目前以main `bd0ddf8ba2afcdd30027b3c4a96e4bddbfcffd43`為base，保留前輪已審guard overlay，合成guard／operator／兩份直接tests，尚未commit，將隨R1更新。新target原件對base的`git apply --check`通過。D現役HEAD `54912217bd4c61ac38b0629327d58a7abcc72236`到此base只差3份task文件317行，沒有其他delivery source差異。

### 已實測的版本銜接拒絕，不能再用乾淨fixture略過

正式D仍只有`app/storage_safety.py`一份tracked dirty（前輪已審overlay SHA `dd80e462…`）。直接呼叫既有唯讀`validate_runtime_checkout(M,D,549122…)`，實際得到`RuntimeCheckoutError: runtime checkout 含非 runtime-owned 變更: app/storage_safety.py`；未呼叫operator。原source-transition fingerprint也拒dirty。**只補reason、或只產生乾淨target patch，都不能使目前runtime立刻可恢復。**

本輪正核對既有source transition能否精確備份、正規化與回退這份已知overlay；通用dirty拒絕、未知source保全與原marker不清仍是硬界線。若窄修無法成立，須回NO_GO交Owner／CC裁，不能為讓原恢復器通過而手動清dirty、改HEAD、丟overlay或另開部署路。

### 已回讀的舊Owner決策：shared aggregate是既有契約

`<ai-core>/rules/24-storage-capacity-safety.md:39`、`docs/evidence/cache-tmp-demand-budget-20261029/report.md`與`repair2/stop-ruling-option.md`明示：10/30 Owner採納撤除pure-tmp去耦候選、固定cache aggregate准入／監測；快取與暫存准入耦合是已接受限制。當時撤回是回收／未知狀態保全未通過，不是允許以其他綠燈代替。CodeGraph此次Core廣查先命中歷史snapshot，因此另讀live `scripts/runtime_cache_capacity_gate.py`核對，沒有將donor當live。

所以整池掃描有可查的既有決策，**不能把它當作意外bug直接切volume-only／小root**。今日派工B允許研究rightsizing，未取消共享總量保護。A的出貨修復可先維持此原保護；B縮scope仍需裁清等價責任，不因準備取樣／恢復片而宣稱B完成。今晚未增加容量或deadline。

## Zoom out 後的共同範圍與執行順序

交付契約：既有daily入口 → 資料準備 → 當日ranking／payload → Discord送出 → 遠端全文／SHA／排名核對；review回收與研究接收各自驗，不能拿FOG恢復或單篇測試綠燈代替報牌實收。

1. **先固定兩個失敗情境一起審。** 17:30為shared-cache scan超時、TIMEOUT_SKIPPED；18:46手動輪為project-meter耗時及cadence餘裕不足、STOPPED＋新鎖。前者需要釐清shared總量責任與job scope，後者已有提前取樣候選；任何單一候選通過都不代表整條已修復。
2. **產品修補與恢復審查要接起來。** 原daily恢復器不接受本次cadence reason。若CC／Owner裁定修復後恢復，須在同一範圍納入原入口對本事故marker／archive／已審source的精確綁定及負例；先驗審，再依原入口恢復。本輪尚未修改恢復器，不自動增加通用reason白名單。
3. **審過才部署與消耗剩下的出貨重試。** 維持既有容量／deadline／身分／PG／防重送保護；先fresh admission與身分／送達狀態核對，再經原恢復入口及既有daily入口。失敗照原停損，不因新症狀重置次數，不以排程已載入當成功。
4. **驗到當日真實接收才結案。** 要有本輪成功ranking／canonical／payload、`delivery_outcome=CONFIRMED`、message_id、遠端全文SHA／排名一致。若結果不明只查收、不盲重送；研究組另需實際回收／接收證據，不能由報牌成功推定。

### 301日重抓的查證與界線

- 正式config `config/automation.yaml:18` 設`pipeline_lookback_days:420`，註解明示保留250日指標所需歷史。`app/automation/pipeline_policy.py:50–64` 以當日減420個日曆日決定起點。兩次實際log均記錄`2025-10-02 ~ 2026-11-26 (301 天)`。
- `FetchStage`使用`DataFetcherOrchestrator.fetch_historical_data`；`app/data_fetcher.py:490–501`對完整`pd.date_range(...,freq='B')`建立每日期抓取任務，這段沒有先判斷已有歷史並略過下載。`freq='B'`代表平日，包含部分休市日，不能把301稱為已證實的301個交易日。預設單日序列化且延遲3秒，單是301次延遲就約903秒，另加網路／解析時間。
- 此完整日期取資料行為不等於`--backfill`操作模式；該模式另有禁止送達契約，不能為出今天報牌任意切換。上述四份main／正式runtime檔案SHA已逐一比對相同，並與當輪log交叉核對。
- 大量重抓使每輪更長、增加暴露於慢窗的時間；**尚未證明它就是19.52秒meter慢窗的直接I/O原因**。本次直接停損仍是75.79秒完成間距超過60秒。
- 先保留原420日歷史契約；直接改成只抓今天會改變指標輸入。後續若沿既有snapshot／資料儲存入口減少下載，須先證明既有歷史完整性、雙市場覆蓋、資料身分／修訂與缺日補齊；這部分尚未形成可部署候選，不併入本輪擴寫ETL。

本節是同一派工卡下的範圍收斂，**沒有新增deployment／解鎖授權**。沿Owner原卡「回報等Owner/CC裁」與兩人審＋CC直讀條件；不把本次zoom out當作可直接解新鎖的GO。

## A 實跑新增的關鍵反例：19:05 daily cadence latch

- A 18:46:33 手動啟動的 `daily-20261126T104633Z-17932`，於 **19:05:49 STOPPED**，唯一 reason **`LIVE_SAMPLE_CADENCE_EXCEEDED`**，新增 `automatic_clear_allowed=false` daily marker。不是前一輪 `ManagedCacheTimeoutError/code23`。
- 最後兩筆容量 sample 的紀錄時間差 **75.793146 秒**，現行 hard cadence 是 **60 秒**。注意這是容量／live cadence，不是另一個 15 秒 memory cadence 門檻。
- 最後一筆 `probe_timings`：**TOP10 `meter_paths` 19.518277 秒**、base `sample_total` 20.228261 秒；同次 shared cache **scan 0.423272 秒、整個 cache sample 0.572456 秒，PASS**。因此不能把本次失敗也歸咎於 shared-cache code23，或以「只掃8個 cache 項目」宣稱能修這條反例。
- TOP10 project meter 本次約 **1744524647 bytes／2071 個 regular files**，政策 scope 為 **logs／artifacts／data／models**。這個自己的 project meter 與自己的8項 cache、整池7685項 cache，是三個不同計量邊界。
- 目前沒有逐一 meter path／entry 的耗時，所以不知道 19.52 秒具體花在哪個檔／目錄；也不能從這次樣本反推外接 I/O 唯一肇因者。**不把 dataset 名稱或他人 writer 猜成根因。**
- 實作已有可復用的調度接縫：`run_guarded_job` 對 FOG 用 hard interval 的 **70%** 提前開始，註解記載曾有 DuckDB I/O 競爭下 `sample_total=14.79s`；**daily 仍用95%，60秒只留3秒**。已知本輪 base＋cache 約 **20.801秒**，3秒餘裕不足。hard deadline 是完成間距，不能只看「開始取樣時還沒過60秒」。

### 新反例的最小修提案（僅隔離候選，未部署）

1. **先沿既有 sampling schedule 提前啟動 daily 取樣，hard 60秒完全不變。** 本輪固定候選為 `min(原95%目標, 28秒)`：觀測 base 20.228秒，加原 Core cache operation 最多10秒，保留約32秒取樣餘裕及少量調度餘裕。28秒是待審的保守目標，不是證明所有 I/O 長尾都能成功；超過原60秒仍停損。這是更早取樣，不是把60秒往後推、刪 cadence 檢查或把所有 cadence 錯誤改 skip。FOG原70%與其他job原95%維持，較小interval仍取原較早目標。
2. 增補既有 `probe_timings` 的分 path 診斷，讓下一次能知道 logs／artifacts／data／models 哪段慢；不可只輸出一個 meter_paths 總時間後再次猜原因。是否能把倉庫中不變的輸入與本輪實際寫入熱路徑分開，須以原 registered-write／容量契約驗證，不能直接把 data/models 排除。
3. 與下文 shared-cache scope 提案一起驗收，不能以提前調度掩蓋全池掃描，也不能只縮 cache scope 而漏掉此已觀測 project-meter 反例。
4. 回歸必含同一 guard 真正執行時序：先有有效 live 樣本、sampler 耗時20.801秒；原95%調度會違反60秒，新候選須在不改60秒下完成；真正超過60秒／容量／記憶體／身分問題仍拒絕。測 source 真路徑，不只測乘法或改 mock 時鐘讓 assertion 過。

這個 cadence 候選已有 diff／隔離自驗，**不是完整 shared-cache rightsizing 修補或上線 GO**；不能取代兩人審＋CC直讀。原 daily 恢復器也不收本次 cadence reason，故 A 的剩餘1次尚未使用，詳見最後的恢復界線。

### 19:34 固定候選與自驗證據

- 原件：[候選 diff](../../.work/ship-today-rightsize-20261126/cadence-candidate/storage-safety.diff)、[測試](../../.work/ship-today-rightsize-20261126/cadence-candidate/test_recorded_daily_cadence.py)、[凍結雜湊](../../.work/ship-today-rightsize-20261126/cadence-candidate/source-freeze.json)、[自驗 receipt](../../.work/ship-today-rightsize-20261126/b-candidate-acceptance.json)。位於工作區，尚未 commit／push。
- source before `dd80e46222ebc959ff567a743ecc5ff3d623a67346e2910eef80350184db4b98` → candidate `edd3a96ebe331c763d91a3ccb21b83960c4500dc832f9df5cdfb3a700566fa20`；diff SHA `1dea75e019e6ec946440e4dbc11402f185dd44d066ab89192cb0bd45c21d676e`。只有 daily soft target 四行與一行註解，沒有修改 Core gate、policy、marker 或恢復器。
- 原 guard RED：同一20.800717秒 sampler 耗時重播，確實 `LIVE_SAMPLE_CADENCE_EXCEEDED`，exit70；測試如期1 failed。候選 GREEN：6 passed。再加既有容量／記憶體／symlink／未知刪除保護選測，**合計23 passed、123 deselected**；不是全套回歸或兩名獨立 reviewer 結論。

| 固定時序案例 | 候選實測結果 | 持久鎖 |
|---|---|---|
| daily 已觀測20.800717秒取樣 | exit0／OK；最大完成間距47.761988秒 | 無 |
| daily 40秒取樣 | exit70／cadence；完成間距66.961271秒 | 保留 |
| daily runtime20秒先到 | exit70／HARD_RUNTIME_EXCEEDED | 保留 |
| FOG 原14.793616秒正例 | exit0／OK；最大間距55.754887秒 | 無 |
| FOG 20秒反例 | exit70／cadence；間距60.961271秒 | 保留 |
| reference 原95%＋20.800717秒 | exit70／cadence；間距76.761988秒 | 保留 |

測試經既有 `tmp_artifact_lifecycle run --external-only` 於真外接卷隔離 root 執行，使用真正 child／PG 與候選 `run_guarded_job`，**sampler與monotonic clock為注入重播，不是真阻塞I/O、正式daily、Discord或研究接收驗收**。完整逐案 receipt／時序在既有 owner evidence 的 `daily-cadence-red-20261126-02`、`daily-cadence-green-20261126-02`、`daily-cadence-protections-20261126-01` 的 `evidence/`。

最初 `green-01` 為2 failed／4 passed：測試 fixture 移除 cache環境，但 Python child仍載入相依sitecustomize，child自行exit78；不是cadence通過就可宣稱全綠。改用原生shell child後重做同一RED／GREEN，未停用產品保護；舊失敗log保留。尚無候選的獨立review或CC GO，也沒有把之前pnpm那輪的審查沿用到此候選。

限制與風險：提前至28秒會增加取樣次數；shared全池仍未縮scope，增加的掃描可能提高I/O負載。此候選只證明已觀測耗時在既有完成期限內可被調度，不保證共享掃描長尾或下一次未知I/O不再失敗；不能單獨作為恢復送貨的充分驗收。

## 可證實的根讀與一個時序更正

1. daily／FOG 都透過既有 `ExternalCache` 載入同一 live Core gate。daily `app/external_cache.py:96` 的 `ManagedCache.from_env()` 沒傳 scope，預設 `cache`；Core `scripts/runtime_cache_capacity_gate.py:180` 把 root 固定為整個 `/Volumes/VibeCode/Development/Managed-Caches/ai-core`，`:192` 在建構時即取樣。
2. Core `sample → _sample_attempt → _scan`；`:588` 在 cache scope 執行全根 `_scan(deadline)`，`:264` 開的是 `self.root`。因此其他專案 `pnpm-store`／uv archive 等會一起計量。**這不是 TOP10 自己的 job 子根。**
3. daily `ExternalCache.sample:108` 先做 `_managed.sample()` 全根掃描，再用原 os.walk 計量自己的 job root，後者只供 job bytes／files 與 retention 契約。FOG 同一實質路徑在 `app/external_cache.py:98`，兩邊皆受影響。
4. **17:48 事故發生在運行中，不是 child 尚未啟動的開工前拒絕。** 17:30 已有 child、110 筆 sample／109 live；錯誤堆疊落在 `app/storage_safety.py:_wait_with_managed_cache`。該函式 `:2531` 每次 child 最多 wait 1 秒前都呼叫 `cache.sample()`，因此等待期間也反覆全根掃描；guard 的 `take_external` 另會量測同一全根。僅修改一次「開工前預掃」不會蓋到這個 live 等待路徑與 final／retention 取樣。
5. 此 broad dependency 已確認；但**具體哪個 filesystem entry／外接 I/O 事件造成那兩次長尾仍 UNKNOWN**。不能僅憑正常時段變快，就說慢窗根因已完整重現或消失。

CodeGraph 已對 live Core 查詢呼叫路徑，命中 `scripts/runtime_cache_capacity_gate.py`；與現役 TOP10 caller 逐行 `rg`／讀碼對照。資料來源是 live source 與今日本輪 receipt，沒有用 donor snapshot 推定 runtime。

## 前後範圍／耗時證據

證據：`<repo-root>/.work/ship-today-rightsize-20261126/b-scope-measurement.json`。

| 對象 | 項目／容量 | 實測 |
|---|---|---|
| 17:30 正式全根取樣 | 首筆 7685 項，allocated 約 1.02 GB | 110 筆成功 scan：47.86–96.35 ms，中位 53.04 ms |
| 同輪最後失敗的全根 scan | partial，沒有完成計量 | 4871.80／4827.17 ms；含原生身分等階段後兩次各超過原 5 秒 attempt deadline，code23 |
| daily 自己的 job root，18:50 診斷盤點 | **8 項，logical 350262／allocated 352256 bytes** | 三次 nofollow／同 device／root inode 重核盤點：**0.208／0.141／0.136 ms** |

daily 子根精確為 `…/Managed-Caches/ai-core/top10/25a16131a72c5b9d421d2761/daily`。只走這 8 個項目，未解析或遍歷外部 symlink；沒有刪除或搬移內容。

**證據界線：** 這是不同時段的實測，job 小範圍盤點是診斷 walk，不是修改後正式 gate；不含 Foundation／APFS identity 完整階段，也不是慢窗同時對照。因此可證明掃描範圍差距與小根盤點成本，**不能標「修後完整准入 ms 級 PASS」或「長尾已解」**。

## 為何現役要掃別人：原共享預算契約

這道 Core gate 同時負責 **整個 shared cache 的 2 GiB／50000 aggregate 上限**、Rule24 原生卷／container 餘裕與 remaining-budget 保留，不只是查 TOP10 job 的大小。

- `_scan.check` 同時驗 logical、allocated、files，超額優先於 deadline 拒絕。
- `_sample_attempt` 將 aggregate 用於 `remaining=max(0,max_bytes-allocated)`，再加進原 admission headroom。
- daily job 本身另有 **2 GiB／20000 項**上限，與 shared 根的 **2 GiB／50000** 是兩個不同計量契約。不能只保留數字 2 GiB 卻悄悄改它涵蓋的資料。
- 既有 `scope='volume'` 只做 native capacity，不做 aggregate；`confinement_command:683`／`run:711` 明確拒絕把 volume scope 當 cache writer 准入。**不能直接切 volume scope 當修法。**

具體反例：若別的子樹已使 shared aggregate 超過 2 GiB，而 daily 自己仍只有 352256 bytes，單掃 daily 會通過，原 shared gate 應拒絕。沒有補上原總量責任的等價保障，這就是放掉保護，即使 threshold 常數一個字都沒改。

## 最小修方向與待裁定的唯一契約點

**方向：將「job 自己的熱路徑計量」與「共享池總量責任」在既有 seam 分清，不新增常駐服務／ledger／registry。**

1. 若採 Owner 指定的 job 小範圍路徑，修改點應在原 `ExternalCache`／Core sample 接縫，一次涵蓋建構、開工前、live wait、resource take、final／retention；明示 job root，逐層 nofollow／UUID／device／root inode 不變，仍驗 logical＋allocated＋files、job budget、symlink、retention，5 秒／10 秒期限不動。FOG／daily 與兩平台共用同一實作，不做 Codex 特判。
2. **在把這個 fast result 接成正式准入之前，須先指定原 shared 2 GiB／50000 由誰完整持續保護。** 可以先盤清既有 cache writer／guard 的覆蓋，若原寫入入口已能完整守住，就復用它；未證明前不能用「應該由別人管」或舊 snapshot 取代 fresh aggregate。現有資料尚不足以證明所有 writer 都封閉於同一入口，因此目前不推薦直接刪掉全根檢查。
3. 若無法在現有 writer seam 保持原總量責任，採派工卡 B(3) 的較小結構方案：沿既有 retention／lifecycle，先產出可驗身分的熱／冷、現役／可再生內容清單，把不需進 daily 熱路徑的冷內容另交 ai-core 儲存線裁定。**不手刪、不搬 Pantheon 指標、不自行遷移 cache root**；是否能長期避免跨專案掃描仍須驗證，不能將一次清理當根治。

**請 CC／Owner 裁定：** 原 shared aggregate 上限保持既有計量責任不變時，允許哪個既有責任點承接它，才可將 TOP10 live／preflight 改成只量 job root？這不是請求提高容量或增加 deadline；是把「不放掉總量保護」寫清楚，避免同樣數字換了計量對象而假通過。

目前 shared-cache rightsizing 交付是**查清＋具體修補接縫與安全反例**，還沒有該 scope 修補 diff。上方已有的 diff 僅修 daily 取樣提前，不能混作 shared總量責任已解。兩者都沒有宣稱兩人審或 CC GO，也不沿用 pnpm 泛版本那輪 GO 代審；scope裁定與完整驗審通過後才部署。

## 必須保留的修補驗收

- own-root 小範圍與旁邊巨量／慢／churn 子樹隔離，實測完整 native 准入與 live／final 時序，不能只有 diagnostic walk；記錄前後階段耗時與 source SHA。
- 別的 writer 使 shared aggregate 超額仍須被既有責任點確實擋住；不得假 mock 一個 global_ok bool。
- 自身 bytes／allocated／files 超額、跨 device、UUID／root／parent 更換、未知 symlink／特殊檔、retention 到期、未知寫入仍拒絕；deadline／容量／RSS／swap 不變。
- current known timeout 沿 no-latch skip 語意，不因 rightsizing 又把純逾時變永久鎖；零有效 live 與收尾真失敗保護不撤。
- Core／TOP10 兩實際變體、Codex／Claude 直接入口對稱驗證，可回退；FOG code22 marker 不屬本 B 修補解鎖範圍。

## A 新鎖的恢復界線，不能因剩一次額度而越過

- 新 daily marker SHA：`bb3da87e710e1a97942893682c5395a9bdec389849ec31d25a083365102d9dd9`；root invocation `daily-20261126T104633Z-17932`，archive SHA：`7a6422bc9ae1fc81d8dae509da3824ac9ff26f33d5151a09bed4ea3c11cbfbd6`。原生 PG 再讀已 quiescent，source／policy／plist 無漂移，未清 marker。
- 已有 daily 同根恢復入口 `scripts/activate_automation_runtime.py` 的 `SAME_ROOT_RECOVERABLE_REASONS` **只接受 `EXTERNAL_CACHE_MANAGED_ADMISSION_DENIED`**；`_validate_recovery` 精確驗 denial／archive reasons，因此不接受本次 `LIVE_SAMPLE_CADENCE_EXCEEDED`。
- 本輪沒有呼叫恢復器去撞已知拒絕，也不直接修改白名單、改舊 pin、移走 marker 或新造腳本。若後續裁定修補後解堵，仍須把這次事故身分、已審 source、原 actor／PG／guard lock、fresh admission 與可回退退役精確綁定原入口；不能擴成任意 cadence marker 都可清。
- A 原本最多2次手動，目前只用了1次。新持久鎖與不同 reason 不符合原純逾時重試前提，第二次保留未用；**今天仍未送達，不標結案**。

## 指定記憶核對

原本地 recall wrapper 對兩個精確 slug 沒命中（gbrain 不可用），未偽稱 recall 成功；以檔名找到並讀到 `~/.claude/projects/-Users-mattkuo/memory/` 的三份實體記憶：`daily-discord-real-blocker-cache-retention.md`、`unified-storage-standard-workbench-warehouse.md`、`shared-rule-fixes-must-be-symmetric.md`。

已採用其界線：daily 送達不依賴 FOG 新供給；歷史 retention／掃描 race／v11 事件不可混作此次 code23 的同一證據；工作檯／倉庫區分熱與冷；共用修正不可只讓單一平台可用。記憶只供找既有決策，現役根路徑、預算、時序仍由 source／runtime receipt 核對，沒有在本輪新增全域記憶或服務。
