# CC 直讀裁決：同批回收維護候選 — 碼審 GO（無 P0/P1）；部署仍待兩軌兩週期＋解耦同批

審查者：CC（唯讀 Level A 顧問，本人直讀 sweep 入口、`cache_tool.py` prune、launchd installer、FOG `external_cache.py` reclaim，shasum 綁定）
對應：`2026-11-27_FULL-RECLAIM-MAINTENANCE-REVIEW-FOR-CC.md`、`2026-11-27_OWNER-CC-DECISION-DECOUPLE-REQUIRES-FULL-RECLAIM-SAMEBATCH.md`

## 裁決：維護/回收候選**碼審 GO**，無 P0/P1。但依「同批做滿」,**這不是部署 GO**（見末段）。

綁定實體 SHA-256（本人核對＝review 卡）：
- `core/scripts/cache_tool.py`：`e9825b70d69b29646acab0f4e14d20326bbd0613fa3d0ed3cac181d7d25757ef`
- `core/scripts/project_memory_sweep.sh`：`3720c74f550f136680f397ab9b20e69bd4dc5cecf5d2de4df04529ca0888d14f`
- `core/deploy/install_project_memory_sweep_launchd.sh`：`ff26bdcf2396ca384456c9908bb3d7febd6a24ac163636efa65fd8f73bf0708c`
- `fog/app/external_cache.py`：`70b6b69e39eb1e3cdadcfa508a130b8afb71235b521ba9329871a14caa046476`
（TOP10 `storage_safety.py` 5d7da101、Core gate 8433046b 保 2f77df7f pnpm/ENOENT 修補、fog storage_safety 0c1e6bce 隨 manifest 6f2afe53。）

## 逐條對上我的條件（實查）
1. **入口不靠 uv**：sweep 先跑 `maintenance`(cache_tool `--maintain`,經 `.venv/bin/python`)**再**跑 memory;uv/toolchain/registry/Git 全在 `--memory-only` 之後。venv python 缺→exit127 fail-closed。✅
2. **排程睡眠安全**：launchd 改 `StartCalendarInterval` Minute 0/30(取代 StartInterval=1800,醒來會補喚),沿用原 label、無新服務。✅
3. **官方 prune、嚴禁手刪**：uv `cache prune`／pnpm `store prune`;無 rmtree/手刪快取內容(unlink 只出現在 sandbox 的**禁止**規則)。工具找不到→`raise 找不到真正的 {tool};不下載、不 fallback`。✅
4. **失敗隔離＋如實未回收**：uv/pnpm10/pnpm11 各自 track,預設 skipped;busy/skip/失敗**不刷新 success 時間**,`overdue/coverage_24h` 誠實記帳餵 24h 驗收;全成功才 0、partial 回 1、unsafe 回 125。✅
5. **只動受管目錄＋保護指標**：CLI 覆寫 cache/store dir 一律拒絕;prune 在 sandbox profile 下**保護 registry/consumer 連結**(含 Pantheon pnpm 指標);持 flock。✅
6. **FOG/TOP10 回收不誤刪**（兩個被 reviewer RED 抓到的 bug 已修）：動檔前**完整盤點、未知過期資料一律保留並拒絕**;**持鎖才回收、拿不到鎖即跳過**;**身分不明不依名稱刪、保留供人工核對**。TOP10 30 真 flock/dirfd/unlink PASS。✅

兩名獨立 reviewer(Goodall、Leibniz)各重驗 Core 89+14 subtests／TOP10 30／FOG 51 全 PASS、parent 0、無新 P0/P1;原 RED 反例與誤加旗標事故原樣保留,未互讀最終結果。

## 這是碼審 GO,不是部署 GO（「同批做滿」未滿足）
候選**碼寫對了**,但依 Owner/CC 同批裁決,部署還缺:
1. **回收要真的在跑、過兩代表週期**：隔離 engine 六次減量只證 engine/profile,**不等於正式 D/F provider 的兩軌兩週期、24h 覆蓋真實收據**。須實際裝上 launchd、真持鎖、只回收 allowlist、量到容量/RSS/swap + 回收收據。
2. **解耦候選尚未存在**：publisher 移出重型掃描、producer 略過觀測時的**可驗寫入上限**、daily/FOG 原因×phase 對稱分類——**都還沒做**,須回收驗收後再做、再審。
3. 兩者**同批部署**:回收兩週期驗收過 + 解耦候選審過,才一起沿原入口上;**現役防線在那之前不拆**。FOG 舊 code22 marker 另窄修,不因本候選退役。

## 界線
本裁僅綁上列 SHA 的維護/回收碼;未驗正式部署行為、未驗兩週期。自然 17:30／Discord 全文／研究組實收仍待(11/26 補送不冒充今天)。同一 blocker 第 3 次失敗即停。
