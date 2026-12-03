# CC 直讀裁決：pnpm projects 泛版本 gate — 放行（GO）＋FOG 解堵範圍裁定

審查者：CC（唯讀 Level A 顧問，本人直讀 `gate.diff`、候選 gate、直接測試、對照 live gate SHA，非子代理、非 runner、未燒額度）
對應：`AICORE-GATE-PNPM-PROJECTS-VERSION-GENERIC-20261126`、派工卡 `2026-11-26_OWNER-DISPATCH-GATE-PNPM-VERSION-GENERIC-RACE-1730.md`、定位卡 `2026-11-26_CC-FINDING-FOG-DAILY-CODE22-PNPM-V11-SYMLINK.md`

## 裁決：GO — 放行部署
所核 gate 候選 SHA-256：**`2f77df7f5db08efe27678fa7b321c3a7eeec23b8cab440e826e8aa65df87bb78`**（確認）。
before（= live ai-core gate）：`4f51d15be1b5f77359eaa1d03d99409dedc179af24e64b2d1ab6837365e4ba7c`（本人 shasum 核對，未漂移）。
test：`a19519d8a45511aa955e95a041e67a38587bb02f1cc001dc5d6a21595c741382`。

## 我實際查到的（逐條）
1. **行為差異僅 5 行**：pnpm projects 指標特例由硬編 `('pnpm-store','v10','projects')` 改為結構判定 `len(relative)>=3 and relative[-3]=='pnpm-store' and relative[-1]=='projects'` + 名稱 32hex。版本層任意（v10/v11/v12/未來）。`len>=3` 防短路徑 index error。
2. **右正化、不放寬**：其後 `os.readlink`+re-stat 漂移拒絕、`continue`（不跟隨/不計入外部 consumer 內容）、一般非 registry symlink 的 `resolve`+`_relative` root 檢查全保留；容量/檔數/deadline/RSS/swap/volume/跨 device 保護未動。symlink 本身 metadata 仍照原樣計量，只是不跟隨外部 target 內容——無「把已計量資料扣掉」的漏洞。
3. **匹配夠緊、非 path-loose（測試證）**：`test_other_external_links_still_return_contract_code_22` 明確斷言 `…/archives/<hex>`、`other-store/…/projects/<hex>`、`projects/not-a-native-id`、非 hex 名 **全部仍回 code 22**；`test_native_id_directory_is_not_an_opaque_pointer` 斷言「名為 32hex 的目錄」內藏逃逸連結仍 code 22。只有真正 `pnpm-store/<ver>/projects/{32hex}` 的 symlink 被跳過。
4. **泛版本正例**：`test_project_pointer_does_not_follow_external_or_missing_consumer` 參數化 v10/v11/v12/future-store → `decision==PASS`、外部內容不計入、不被跟隨寫入。
5. **漂移保護保留**：`test_project_pointer_replacement_during_scan_is_denied`（v10/v11/v12）掃描中換鏈 → 仍 raise。
6. **真實根驗證**：FOG/daily 以已安裝 plist 原環境對**真實共用根** `--managed-check` → 均 exit0/PASS；Pantheon v11 指標 inode/mtime/target 前後相同（未刪未搬）。兩名獨立 reviewer 各 98 PASS/103 subtests、pytest+lifecycle exit0、GO_CODE_ONLY，RED 精確落在凍結舊 gate 的 code22。

無 P0/P1、無可重現 P2/P3。可部署。

## 部署指令（放行後）
- 單一**實體共用 gate**：FOG、daily 都 `AI_CORE_DIR=/Users/mattkuo/ai-core`、從 `scripts/runtime_cache_capacity_gate.py` 載入，runtime 無副本 → **對稱性由「同一檔」天然保證**，不另複製。
- 套用前重核 live before-SHA `4f51d15b…` 與其他 WIP、policy/plist/Pantheon 身分；僅套 `gate.diff`；套後核新 SHA `2f77df7f…`；逐 actor 以原 live gate／原環境 fresh admission。回退只還原已保存 bytes、先核 SHA、第三版漂移即停。

## FOG 解堵範圍裁定（同意 Codex 的誠實界線，不得偷越）
Gate 放行**先保住共用准入**：daily 目前無 active denial，部署後 17:30 自然報牌掃同一共用根即可過（這就是搶 17:30 的保命動作）。但：

- **現有 FOG code22 denial marker 不因 gate 修補自動清除**。原恢復入口 `…/timeout-recovery-20261123/apply_and_retire.py` 經核**不接受本次 code22**（`validate_marker` 只認 code23/`ManagedCacheTimeoutError`；`configure_request` 只收舊 meter request；綁舊 worker-lock layout）。**不得手動清鎖、改舊 pin、或另起腳本繞過。**
- **FOG 是第三順位、不擋報牌**。清這顆 code22 鎖＝**另一張窄修**：須把恢復入口**精確綁定本輪事故身分**（本次 marker/archive/source/PG/worker-lock 狀態）、經**已修好的** gate 做 fresh admission、保留式退役 marker、沿既有回退；**嚴禁擴成「任意 code22 都能清」**。其固定 diff／測試**須先交 CC/Owner 審**才執行。
- **順序**：① 先部署 gate（保 17:30 報牌）② FOG 窄修恢復入口走審查後再解其 code22 鎖——**不為趕 17:30 而急推 FOG 這步**（17:30 是 daily 的事，不是 FOG）。

## 綁定與界線
本 GO 只對上列三個 SHA 有效；部署若發現 before-SHA 漂移或其他 WIP 衝突即停、重新交審。未驗 runtime 實際部署後行為；17:30 自然 daily／Discord 實收仍待觀察。刪檔歸因仍屬 ai-core。同一 blocker 第 3 次失敗即停。
