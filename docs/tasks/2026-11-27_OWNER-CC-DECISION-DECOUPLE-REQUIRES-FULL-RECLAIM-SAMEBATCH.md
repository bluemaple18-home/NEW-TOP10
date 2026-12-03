# Owner/CC 裁決：報牌解耦「同批做滿」——兩條回收軌都真跑驗收過才部署

裁決：CC 代轉 Owner 決定（control artifact，跨專案：TOP10 + ai-core）
對應：`2026-11-27_CC-DESIGN-VERDICT-DAILY-GUARD-DECOUPLE.md`（條1）、`2026-11-27_DAILY-GUARD-DECOUPLE-IMPLEMENTATION-READINESS.md`
Owner 決定：**同批做滿。** 解耦只有在「TOP10 自有回收 ＋ ai-core 共用 uv/pnpm 快取回收」**兩條都接上、真跑、睡眠安全、符合既有 24h 回收契約、兩代表週期驗收過**之後才部署。今天報牌已出(11/26 補送 CONFIRMED、無新鎖),不急,寧可一次做對。

## 維護入口機制（已定，Codex/ai-core 執行）
1. **復用既有 `project-memory-sweep`**（30 分喚起入口），**不新增 label/常駐服務/清潔 DB**。把**有界、失敗隔離**的回收呼叫接在它**現有 toolchain 載入／uv／registry／Git 網路步驟之前**——使回收在那段(目前因 `找不到 uv` exit 1)壞著時仍能跑;回收**不得依賴 uv**。
2. **排程改睡眠安全**：`StartInterval=1800` 睡眠會漏跑且醒來不補(launchd.plist(5) 明載)。改 `StartCalendarInterval`(整點/半點)或加喚醒補檢,否則不得宣稱 24h 覆蓋。睡眠/關機沒跑就如實記超期,不假報完成。
3. `project-memory-sweep` 的 `uv` 失敗另修(衛生問題),但回收須獨立於它、不被它拖垮。週/月健康報告語意保留不動。

### 澄清「回收不得依賴 uv」（CC 裁,2026-11-27）
意指**入口與非 uv 清潔軌不得被 uv 存在與否卡住**;**不**禁止用官方工具收各自快取:
- **uv 快取**：用官方 `uv cache prune`，**嚴禁手刪**(內容定址 store,手刪會壞)。
- **pnpm 快取**：用官方 `pnpm store prune`，**嚴禁手刪 `pnpm-store`**(手刪＝11/26 v11 symlink code22 的鄰居,禁碰)。
- 條件：uv/pnpm 分軌**失敗隔離**——找不到/不可呼叫即**跳過並如實記「未回收」**(非假 PASS、不下載、不 fallback 手刪、不拖垮其他軌);`找不到 uv` 的 toolchain bug 須修,否則該軌跑不成、過不了兩週期真實回收收據驗收;prune 一律在 job lock 下、有界、只動各自官方快取目錄,未知資料保留。

## 兩條回收軌（同批、各自契約）
- **TOP10 自有**：沿 `app/external_cache.py` `reclaim_expired_before_child`（同 inode/uid、持 job lock、allowlist、未知保留）與 `scripts/storage_safety.py` `reclaim`（背景呼叫前**補足原入口持鎖與同 job 並行拒絕**,不得直接把 `--execute` 丟 cron）。
- **ai-core 共用 uv/pnpm**（真正會漲大的）：**ai-core 負責**定共用 allowlist + 24h 回收契約 + 持鎖 + 未知保留;不得由 TOP10 字型清潔冒領,不得暗延保留期,不得退回「報牌前掃全池」。

## 硬界線（放行前必須成立）
- **現役防線在兩軌驗收過之前一律不拆。**
- producer 在「略過觀測」視窗內的寫入須有**可驗上限**;無上限就不開 producer 盲區續跑。publisher 僅讀固定當日小檔、原 receipt lock 下送件。
- **原因×phase 分類**：純資源 timeout 放行;`MISSING_VALID_LIVE_RESOURCE_SAMPLE`／unknown-writer／卷身分**保留**;「純 preflight timeout 但首次安全准入未完成」須有明確負例。送件 timeout 仍 UNKNOWN、只讀遠端核對、**不盲重送**。
- 不新增 runtime/DB/發送器/治理流程(measured minimum)。FOG 舊 code22 marker 不因新分類自動退役。

## 驗收/放行/回退（同一部署條件）
1. 兩條回收軌**真實持鎖、僅回收 allowlist、兩代表週期容量/RSS/swap + 回收收據到齊**(不以 dry-run 或改 plist 充數)。
2. publisher 真實 syscall/probe **無共用全池或 project 遍歷**;真實固定日期 packet 在共用掃描逾時時仍送達。
3. daily+FOG 計時類對稱不 latch;混合真危險/真容量/錯卷身分仍擋;錯日期/換檔/claim 失敗仍拒、UNKNOWN 不重送。
4. 固定 diff/hash/直接測試/副作用/rollback 交**兩名獨立 reviewer + CC 直讀**,過關才沿原入口部署、可回退。
5. **自然 17:30 + Discord 全文/message_id/SHA 再驗(補送不冒充自然週期)**;研究組實收另核。

## 順序
接兩軌回收 → 兩週期量測驗收 → 切解耦候選 → 審 → 部署。**跨專案排程已裁(同批),可進；但兩軌回收未驗收過,不先部署 TOP10 側解耦。** 同一 blocker 第 3 次失敗即停。
