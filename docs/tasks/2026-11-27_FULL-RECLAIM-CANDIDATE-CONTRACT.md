# 同批回收候選：固定契約、驗證與回退

## 權威／當前狀態

Owner卡：[同批兩軌裁決](2026-11-27_OWNER-CC-DECISION-DECOUPLE-REQUIRES-FULL-RECLAIM-SAMEBATCH.md)。Owner互動已確認：入口不靠uv啟動；uv/pnpm分軌用既有官方prune，嚴禁手刪；失敗如實未回收；缺uv的PATH必修。不再重問。

實作、Repair1與兩位獨立重驗已完成；[CC碼審GO](2026-11-27_CC-DIRECT-VERDICT-FULL-RECLAIM-MAINTENANCE-GO.md)已到，明定非部署GO。當前[先行維護驗收順序](2026-11-27_FULL-RECLAIM-ACTIVATION-SEQUENCE-FOR-OWNER.md)待Owner裁定；原入口/官方prune授權不重問。來源/反例歷史保存在 `.work/ship-today-rightsize-20261126/full-reclaim-candidate/static-review-01/`；修後43檔索引在 `review-ready-02/manifest.json`。此卡不以舊版23／67測試數代表新候選，不放行部署。

## 已定最小實作

1. 復用原project-memory-sweep label與入口，不加服務/registry/DB。先source既有pure env，再用既有venv Python呼叫原cache_tool --maintain；維護在toolchain／uv初始化／registry／Git之前，記憶工作之後沿原流程。PATH補已存在的.local/bin。原30分StartInterval改calendar整點/半點，RunAtLoad=false；睡眠醒來合併、關機漏跑等如實記超期，不宣稱永不漏跑。
2. 原cache_tool增加固定維護verb與固定最新收據；先durable pending，分軌保存真正完成時間與86400秒超期。busy/timeout/缺工具/失敗不刷新成功時間，遲到成功不洗掉本輪開始時的24h缺口。
3. TOP10沿原reclaim --execute持原穩定job lock，不建立第二個lockfile，不改marker；include external沿原ExternalCache字型allowlist/TTL/dirfdAPI，未知保留。daily M CLI對應D；F較舊，只有其獨立兩檔backport，不能全份M app覆蓋F。FG preview/execute沿原now參數固定同一時間。
4. Core共用allowlist僅原managed root的uv、已支援pnpm-store版本與pnpm-cache，不碰未知root/唯一資料/models/history/downloads/Playwright。原root inode：正常managed run/cache sample持SH、維護EX；維護另外持D/F原job locks，TOP10子回收先完成後才重新取得兩鎖，避免父子死鎖。保留原10秒採樣總期限、原exact timeout型別、原門檻與pnpm/ENOENT修補；volume sensor不冒當一般writer准入。
5. 官方工具固定既存uv0.9.25、pnpm10.28.2、pnpm11.3.0，不下載/升版/force/手刪/改SQLite。先驗對應store path；projects/Pantheon指標與consumer事前唯讀保護。v10無links時不追失效consumer但保留指標；links存在且consumer stale則前置拒絕；links出現/漂移也拒。原生profile事前禁止修改projects/links/consumer，不用事後hash假裝防護。
6. 維護90秒內層、原喚起110秒外層；工具輸出有界，沿原run_child程序組停止。CLI非零danger/unknown、清理TimeoutExpired、stop未證明以125阻後續writer並傳至sweep，memory零啟動；普通busy/已知缺工具/已證明停妥的單軌逾時仍隔離。固定receipt tmp核原目錄/檔案lock、private uid/nlink/inode後才可恢復；未知或活writer拒絕保留，不堆unique tmp。

## 精確驗證範圍

作者修後Core89項＋14subtests、TOP10 30項、FOG51項；每位獨立reviewer的實際命令/結果另在CC卡，不以作者結果代替。原碼7個Core反例、FG busy與TTL誤刪有RED，修後GREEN。

六次官方prune真減量屬初版e81的兩隔離循環engine/profile；每輪uv減66068B、pnpm10減66498B、pnpm11減65638B，含files/RSS/swap。Repair1未變的相關函式body已逐一比對；stale consumer前置拒絕/官方EPERM/consumer禁止改寫的原生負例是修後來源。這是組合證據，**不是修後整包native重跑、不是現役full-maintain、不是正式兩週期**。

Core兩個已知nested sandbox案例維持排除，不再硬跑。原process-group seam不保證daemonized逃逸後代；同步VFS可能不可取消，晚回仍拒。限制必須留在review與CC裁決。

精確重現補充 `full-reclaim-candidate/reproduction-supplement-01/manifest.json`：Core作者原成功命令只有原lifecycle --external-only、原fixture policy與預算，不含主線曾誤加的owned-root-writes-only；host require_escalated，原lifecycle身份/監控/停損/清理與候選GC profile保持。錯誤recipe的FAIL保留，不能歸成已證實碼壞或抹成PASS。M原30=新26＋原4；各自source SHA已固定。

正式A與C有並行依賴差異：`live-dependency-closure-01/manifest.json`保存比對；九個實際使用process/identity符號AST同，apfs/host capacity sensor一致，A pure source實測7個directory契約完整。A的env metadata/empty recover既有修改保持，不能部署C舊依賴覆蓋。

## 放行順序

固定碼＋兩位獨立重驗＋CC直讀 → 依原容量/上線閘門補足實際啟用證據 → 原維護入口兩軌正式兩代表週期 → producer可驗寫入上限/publisher與guard解耦候選 → 審 → 部署 → 自然17:30、Discord全文與研究實收驗收。正式兩軌未過，現役報牌guard不拆。

Source-only碼審不是部署GO。首次啟用還須重核所有before-SHA、卷/資源實測、label實際loaded狀態及writer身分；**新root SH/EX協作不涵蓋已載入舊gate的存活程序，啟用GC前須證明這些既有writer已正常退出或已使用新契約，未知則停，不殺其他工作。** 不能只更新檔案就假設舊程序已持新鎖。

## 副作用／回退矩陣（尚未執行）

原維護label com.mattkuo.ai-core.project-memory-sweep，原plist SHA131ea0a457595c6d63ebc60eddf5e2be3059ab34d7b6359c611eacf81a485566、StartInterval1800、RunAtLoad=false。daily/FOG原argv、Python與job lock已唯讀核對；這不是排程已改。

| 失敗狀態 | 必要處置與回退證據 |
|---|---|
| before-SHA漂移／舊writer仍活／未知writer | 不套/不啟GC；保留差異與程序證據，不停別人的工作 |
| 部分Core/D/F來源套用失敗 | 只還原實際已套項的精確前像，保留他人WIP；逐檔核SHA與原guard |
| 新plist已寫、bootout/bootstrap未完 | 還原原plist bytes，另核真正loaded actor；磁碟檔相同不等於actor已回退 |
| bootstrap新calendar失敗／actor不符 | 只退本次actor，還原原plist，沿原入口bootstrap原label；核狀態/argv/interval，保留原始錯誤 |
| 某軌普通失敗／unsafe／stop不明 | 普通失敗記未回收；unsafe停止後續writer，保留pending/final；不為湊兩週期重試 |
| 官方prune成功後回退source/排程 | 可重建cache已回收不宣稱可復原；consumer/active hardlink/projects完整性須有實證 |

FOG舊code22不自動退役；11/26補送已實收且2/2用滿，不再送也不冒稱今天自然成功；無人review保持停用。刪檔歸因交ai-core。同類兩次無進展／同blocker第三次失敗停，不自行開Repair2。
