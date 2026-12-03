# 維護碼審GO後：先行實機驗收的啟用邊界

狀態：**歷史準備紀錄；Owner最新互動已澄清既有兩卡足夠，不再等待另卡/啟用授權。** 18:23已沿原入口啟用已GO維護，原防線保留；驗兩輪後與解耦候選/diff/hash一次交CC最終部署審。以下為當時準備/回退前像，不是新增治理或待辦卡。

## 為什麼還有這個決策

[CC裁決](2026-11-27_CC-DIRECT-VERDICT-FULL-RECLAIM-MAINTENANCE-GO.md)明寫「這不是部署 GO」，同時要求「須實際裝上 launchd」才能取得正式D/F兩軌兩週期，末段又要求回收與解耦「同批部署」。

不先啟用維護，就不會有正式兩週期；不能把碼審GO自行解讀成允許寫正式來源/排程。因此只需Owner明定：**允許先啟用已審維護作兩週期實機驗收，原報牌防線保持；解耦仍待回收驗收後實作、審過再上。** 原入口、官方prune與allowlist已授權，不重問那些選擇。

## 已準備、可核對的動作

固定碼仍是CC綁定的7檔、43個快照，SHA無漂移。準備包 `.work/ship-today-rightsize-20261126/full-reclaim-candidate/activation-preparation-20261127/manifest.json`：

- Core正式A：僅cache_tool、gate、sweep與原installer四檔，以各自live before SHA作delta；保留既有初始化、env metadata、empty recover及其他WIP。
- daily正式D：只套其原storage_safety CLI一檔。
- FOG正式F：只套其獨立CLI與external_cache兩檔，不覆蓋M整份app。
- 三個現役plist前像已保存；**只擬更新原project-memory-sweep label**。daily/FOG plist不變。候選print-plist已生成/解析，Minute0/30、RunAtLoad=false、沿用原label、PATH補既存.local/bin。
- 正式7檔前像、候選、mode/uid/dev/inode、原plist與差異都已保存；這些只是可回退準備，沒有套用。

## 15:58台北唯讀基線（不是完整准入／部署GO）

| 範圍 | Foundation important-usage 可用 | raw可用 |
|---|---:|---:|
| 外接VibeCode | 217825863151 B | 214893985792 B |
| 內建 | 32757337523 B | 28861677568 B |

外接UUID `30802630-CBA5-404D-8045-7B9952C7658D`、APFS disk5核對相符。swap既有used8856.94M，作基線，不重算本輪增量；memory_pressure query free45%。未誘發壓力、未掃整個共用cache。

maintenance loaded/idle、runs106/last exit1；daily loaded/idle、runs0/未自然執行；FOG loaded/idle、last75。未見已知維護/guard入口活程序，但這不是所有raw writer安全證明，啟用前須fresh再核。原維護plist仍StartInterval1800，未改。記憶分支的實際registry/啟用專案清單保存在準備包，沒有擴增同步目標。

## 若Owner同意此維護先行驗收範圍

1. 首次mutation前再核原容量/卷身分、7個before SHA、actor真實狀態與既有writer。舊gate存活程序不能假當持有新SH鎖；未證明退出/新契約、未知writer或任何原閘門不明即不啟用。容量/期限/停損不改。
2. 沿原工作樹套精確delta、核7個新SHA；用原installer啟用原label的0/30日曆，不新增服務，不手動清鎖。
3. 避開11/27原17:30 daily工作窗，待該輪退出後安排首次維護；不手動補報牌、不碰sender。以兩次真正原label週期取得source SHA、started/finished/per-track結果、容量/files/RSS/swap與stdout/exit證據；不以改plist、run-now或舊成功冒充兩次自然維護。
4. 每軌busy/缺工具/逾時如實未回收，不刷新成功時間；unsafe/stop未證明停止後續writer。沒有新證據不重試，同類兩次無進展/同blocker第三次之前停，不能放任重複失敗自動續跑來湊驗收。
5. 兩軌兩週期全驗過後，才進producer可驗寫入上限、publisher解耦與daily/FOG原因×phase的實作/審查。本授權不等於拆現役防線、解FOG舊code22或宣稱全鏈路完成。

## 回退／失敗狀態

before漂移或writer不明：不套、不啟。部分套檔失敗：只把本次確定仍等於候選SHA的已套項退回其原像，若他人又改即停，不覆蓋。新actor bootstrap失敗：沿原入口恢復原plist/label，再核loaded argv/interval與來源，不只看磁碟檔。活工具/停止未證明時不盲目回套或依名稱殺程序。

官方prune已回收的可重建cache不假稱可逆；consumer/active hardlink/projects/Pantheon指標必須始終保留。FOG舊marker、11/26實收收據與其他owner根不動。完整矩陣見[固定契約](2026-11-27_FULL-RECLAIM-CANDIDATE-CONTRACT.md)。

## 截至本卡

CC碼審GO已收到；兩位獨立審各Core89＋14subtests/TOP1030/FOG51均PASS，不重跑。仍無正式套檔、prune、LaunchAgent變更、commit/push、解鎖或解耦；11/27自然17:30 daily已於17:52送達、17:54遠端全文核PASS；研究實收/正式連續週期仍未驗，維護啟用授權仍未取得。
