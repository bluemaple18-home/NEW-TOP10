# CC 定位：FOG 第 29 輪 code 22 根因＝pnpm v11 良性指標 × gate 只認 v10（威脅今晚報牌）

定位者：CC（唯讀 Level A 顧問，本人直讀新 denial marker、receipt internal_error 堆疊、現役 Core gate source、實際掃出兇手 symlink）
對應：`2026-11-26_CC-REPORT-NATURAL-CYCLES-DAILY-DISCORD.md`（新 blocker）、`TOP10-FOG-METER-PATHS-LATCH-20261126`

## 一句話
FOG 第 29 輪的 code 22 **不是逾時**，是容量 gate 掃到一條 **pnpm v11 的良性專案指標**，而 gate 只硬編認得 **v10** → 當成逃出受管區的連結 → 永久鎖。daily 共用同一快取，**今晚 17:30 報牌會中同一招**。

## 證據（本人查到）
- 新 active denial：`…/ec08e84/logs/storage_safety/restart_denied/fog-research-worker.json`，reasons `EXTERNAL_CACHE_MANAGED_ADMISSION_DENIED`、`automatic_clear_allowed=false`、root invocation `fog-research-worker-20261126T074746Z-99219`（第 29 輪）。
- internal_error：`ManagedCacheError code 22` ← `ValueError`，堆疊 `runtime_cache_capacity_gate.py:360 visit → :377 → _relative:221/224`。單次 sampling 0.89s 即 FAIL（預算 5s）＝**非逾時**；scan 階段 status=`partial`。7 樣本 6 live，非零 live 負例。
- 受管快取根：`/Volumes/VibeCode/Development/Managed-Caches/ai-core`（FOG 與 daily **共用**；FOG 子範圍 `…/top10/9a5aca…/fog-research-worker`、daily `…/top10/25a16131…/daily`，但 gate 掃的是整個根，含根層 `pnpm-store`）。
- 兇手 symlink：`…/Managed-Caches/ai-core/pnpm-store/v11/projects/95b5c074fc8544da0dbcba0d2186fc49` → `/Users/mattkuo/Documents/Pantheon/.work/continuous-recovery-20261123/raise-cap-ship-20261126/guard-publish-source`。
- 建立時間 **2026-11-26 15:51:49**，正是第 29 輪掃描窗（15:47–15:51）；`v11/projects/` 這層也是 15:51 全新建立（本機首次出現 v11）。研判 Pantheon 的 ship 工作當下跑 pnpm(v11) 在共用快取建了 consumer 指標。

## gate 現役邏輯（為何良性卻 latch）
`runtime_cache_capacity_gate.py` visit() 遇 symlink：
- 特例跳過：`relative[-3:] == ('pnpm-store', 'v10', 'projects')` 且名稱為 32hex → 認定是 consumer 指標，不跟隨、不計入（註解明寫「pnpm v10 原生 project registry 只存 consumer 指標，不是 cache 寫入根」）。
- 否則：當成「合法 uv archive 連結」，`resolve(strict=True)` 後 `_relative(target)` 要求 target 在受管 root 內；本案 target 在內接碟 Pantheon 目錄 → `_relative` 丟 code 22（EXIT_CONTRACT）。
→ **v11 的 projects 指標語義與 v10 完全相同，只是 store 版本號跳了；gate 硬編 v10 沒跟上，於是把它誤判成逃逸連結。** 這是 gate 假設過時，不是真危險連結。守門員過度 latch 的第五種口味。

## 風險評級
- 🔴 **報牌（第一順位）**：daily 17:30 掃同一共用根、同一 gate，v11 指標仍在 → 高機率同樣 code 22 latch，今晚報牌發不出。
- 🟠 FOG：已 latch、連續驗收中斷（counter 歸 0）。
- 任何「借 pnpm/Pantheon 的機器」只要用到 v11 store，都會踩同一雷（共用 Core gate）。

## 建議修法（ai-core Core gate，右正化不放寬）
把 pnpm projects 指標特例從硬編 `v10` 改為**任意 store 版本**：匹配 `pnpm-store/<version>/projects/{32hex}`（結構＝grandparent 為 `pnpm-store`、parent 為 `projects`、名稱 32hex），比照 v10 既有處理（不跟隨、不計入、保留 mid-scan 變動偵測 `os.readlink`+re-stat）。其餘 uv archive 連結仍照常跟隨＋`_relative` 檢查。
- **不放寬**任何 deadline/容量/身分/跨 device 保護；只擴充「已知良性 pnpm 消費端指標」的辨識範圍。
- 共用 Core gate → 同時服務 Codex/Claude、FOG、daily，須對稱部署到會掃此快取的所有 runtime，可回退。
- Owner 已拍板「右正化守門員（分辨良性 vs 危險、不弱化保護）」，本修正屬該範疇。

## 解堵順序（沿既有紀律）
1. 先修 gate（審過、對稱、可回退）。
2. 經**既有恢復入口** fresh admission 解 FOG 的 code 22 鎖；daily 若已被鎖一併同法解。
3. 不手動刪那條 symlink 當唯一解（它是 Pantheon pnpm 正常產物，下次 pnpm 還會再建；且動 Pantheon 指標有風險）。若要臨時擋 17:30，見下方 Owner 決定點。
4. 同一 blocker 第 3 次失敗即停。

## 待 Owner 決定
趕 17:30 前保住報牌的作法（見對話問句）。本卡唯讀定位，未改碼、未解鎖、未動 symlink。
