# 報牌與重型容量掃描解耦：唯讀設計提案

狀態：**設計方向已由CC有條件批准；publisher/guard解耦尚未實作或部署。回收候選Repair1已完成兩位獨立重驗，CC已在 `2026-11-27_CC-DIRECT-VERDICT-FULL-RECLAIM-MAINTENANCE-GO.md` 給碼審GO，明定非部署GO；先行維護實機驗收的啟用順序見 `2026-11-27_FULL-RECLAIM-ACTIVATION-SEQUENCE-FOR-OWNER.md`，正式仍未部署。** 裁決以 `2026-11-27_CC-DESIGN-VERDICT-DAILY-GUARD-DECOUPLE.md` 為準：解耦與足頻、有鎖、allowlist 的背景回收必須同批成立；保留零有效樣本／unknown-writer／卷身分保護，producer 略過觀測時仍須有可驗的寫入上限。原提案不等於程式碼或部署 GO。實作前缺口與接續點見 `2026-11-27_DAILY-GUARD-DECOUPLE-IMPLEMENTATION-READINESS.md`。

依 `2026-11-27_CC-GO-SHIP-TODAY-AND-OWNER-DISPATCH-DECOUPLE-GUARD.md`；Part 1 的 11/26 補送另記實際收據，不以本提案宣稱穩定出貨。

## 問題與實測

現行呼叫鏈：同一個 daily launchd → `run_with_storage_guard.sh daily` → `run_daily_publish.sh` → `run_daily.sh`／`scripts.run_automation daily` → 本次業務成功檢查 → `send_clawd_publish_message.py` → 原 OpenClaw gateway → Discord。重型 guard 包住產牌與發布整段，容量觀測失敗有權在送達前終止全部工作並留下持久鎖。

CodeGraph 已查 daily／sender 與恢復入口，並對照現役原碼。`app/external_cache.py` 的 `ManagedCache.from_env()` 預設掃整個共用 cache；`app/storage_safety.py:_wait_with_managed_cache` 在每次最多一秒的 child wait 前又掃。preflight、live、final、retention 也有此依賴。單改一次預掃不夠。

| 實測範圍 | 觀測值 | 能證明的事 |
|---|---|---|
| 共用 cache | 約 7,685 entries／1.02 GB；正常掃描 47.86–96.35 ms；事故兩次約 4.87／4.83 s | 全池與外接 I/O 長尾進入報牌生命週期；不能歸因到某個被刪檔案 |
| daily 自有 job cache | 8 entries／allocated 352,256 B；診斷掃描約 0.14–0.21 ms | 自有範圍很小；這不是正式容量准入 PASS |
| daily project meter | 約 1.745 GB／2,071 files；事故 meter 19.518 s、整筆 sample 20.228 s；完成間距 75.793 s | 不只有共用 cache；project meter 本身也會拖延觀測 |
| 既有 11/23–25 message＋payload | 合計約 80–86 KB／日；send status 約 1.6 KB | 發布基本輸入是固定檔案，不必掃整棵 cache；不包含 Node SDK 可能的其他寫入 |

原始證據索引：`.work/ship-today-rightsize-20261126/b-scope-measurement.json`、同目錄事故收據及 `2026-11-26_PREFLIGHT-SCAN-RIGHTSIZE-CC-REVIEW.md`。容量預算仍分開：daily project 6 GiB／60,000 files，job cache 2 GiB／20,000 files，共用 cache 2 GiB／50,000 files；不是同一個額度。

## 最小改法與呼叫邊界

保留同一 daily label、17:30 時刻、原 producer、原 publisher 與原送達收據。調整原 wrapper 的包覆位置：原容量 guard 只管理需要受管的 producer／storage writer；發布在其外，由既有 `run_daily_publish.sh` 的輕量檔案與送件保護控制。不得再以資源持久 marker 拒絕 publisher。不是新開另一條發布路。

純資源計時失敗必須略過該次**觀測**、記原因並讓當次 daily 業務繼續；只把 persistent latch 改成整輪退出，仍可能每天無產物，不能宣稱已解耦。確定的容量超限／卷身分錯誤仍停止相關 writer；混合了真危險的錯誤不能被純 timeout 規則吞掉。FOG 的純計時情形則略過該輪，後續輪可自行恢復，與 daily 使用相同原因分類原則，不只比對 code22／23。

現行「零有效 live 樣本一律 latch」與本次架構方向存在必須明確處理的邊界：若原因確定只是資源觀測 timeout，不能再藉缺樣本永久鎖 publisher；若卷身分／實際寫入安全未能確認，仍不得放行未知 writer。這屬 Part 2 才能修改的政策，**本次 Part 1 沒改這條**。實作須按錯誤原因與 phase 區分，不能刪掉所有缺樣本／unknown 保護。

發布只讀指定日期 message、payload、既有業務 status，並檢查 target、日期、READY、同次成功、固定檔案身分與內容。只在原 receipt lock 下 durable claim／送出／finalize；輸入或收據 I/O 失敗就拒絕當次，絕不回報成功，也不建立永久資源鎖。既有 `daily_publish_lock` 與 protected delivery receipt 保留。

既有 payload 的 artifacts 只有 message／payload，沒有可信的 producer invocation／ranking hash；不能把任意舊 READY 當同次成功。若目前 status 與 payload 無法直接關聯，僅將現有 invocation／既有產物 SHA 薄映射到**既有** payload／status，走原 validator；不新增 manifest／ledger。以 implementation 前一次實際序列化 I/O 核對決定最少欄位。

「計時放行」限資源觀測；**gateway 送件 timeout 仍是 UNKNOWN**，保護收據、只讀遠端核對，禁止盲重送。沒有有效當日產物也不能用昨日成功冒充；301 個交易日的取得與指標計算仍是業務耗時，本提案不縮歷史、不改排名。

## 背景清潔工落點與未接線項

沿用 `reclaim_allowlisted`／`ExternalCache.reclaim_expired_before_child` 的 exact-owned、持 job lock、期限與候選身分檢查。把重型掃描／清潔移出 publisher 的開始、送達與成功回傳鏈；清潔失敗不更改 delivery outcome。models、data、歷史、受保護送件收據、未知 root、Pantheon 連結不列為清除候選。

已查到的 ai-core 維護排程是 `com.mattkuo.ai-core.context-health.weekly`（**週一 09:00**；原提案誤寫週日，已依實體plist的Weekday=1及本機launchd手冊更正），它現在做健康報告，**並沒有 TOP10 cache 清潔接線**。單靠每週一次也不能證明符合既有 24 小時回收契約。背景執行落點應由 ai-core 在既有維護入口接上這些原清潔 API，確認足夠頻率與 job lock，無須新增服務；這是跨ai-core仍待裁定的依賴，尚未承諾某個不存在的 daily cleaner 已可用。

若既有維護機會無法達到原回收期限，先由 ai-core／Owner 裁定現有維護排程的最小調整，**不能暗中延長保留期，也不能退回報牌前掃全池**。本提案不自行安裝／改動 ai-core 維護排程。

## 影響、回退與驗收

影響範圍限 daily plist／原 wrapper 的 guard 邊界、`app/storage_safety.py` 的資源計時分類、必要既有 payload/status 薄映射、原清潔入口的背景接線及直接測試。FOG／daily 皆覆蓋計時分類；其他專案與共享 gate 的真容量／身分門檻維持。熱路徑搬內接的 C 另議；當前檔案仍在外接卷，本提案不保證外接硬體 I/O 永不失敗。

回退保存原 plist／受影響 source 的 commit 與 hash，沿原部署／交易入口回復；不得覆蓋發布期間新產生的 pending、UNKNOWN、CONFIRMED 或新事故證據。舊 FOG code22 marker 不因新分類自動退役，另依原窄修卡處理。

實作後必須證明：

1. 真實固定日期 packet 在共用掃描逾時時仍經原 publisher 送達；publisher 的 probe／syscall 證據無全池／project 遍歷，實際 child tmp/cache 去向有界。
2. daily 純 preflight／live／final timeout、cadence 超時只略過觀測，FOG 對稱跳輪；無持久 publisher latch。混合錯誤、真容量超限、錯卷身分仍阻擋相關 writer。
3. 沒有當日成功、錯日期／target／hash、輸入換檔、claim durability 失敗仍拒絕；送件 UNKNOWN 不重送；既有成功不被重建覆寫。provider 真實序列化與 consumer fixture 使用同一契約。
4. 背景清潔工真實持鎖、只清 allowlist，可回收且不等待／佔用 publisher lock；清潔失敗不改已完成送達。量測兩個代表週期容量／RSS／swap 與原期限，不以設計文件代替。
5. 兩名獨立 reviewer、CC 直讀、原入口部署後，驗自然 17:30 與 Discord 全文／message_id／SHA；補送不算自然成功。研究組接收另核下游真實回覆，不能由 Discord 成功推導。

為何不更少：只加 timeout 或只去 latch 留下整輪退出，都保留無貨可出的因果鏈。為何不更多：既有 producer／sender／receipt／locks／cleanup 已提供接縫，不新增 runtime、資料庫、發送器或治理流程。
