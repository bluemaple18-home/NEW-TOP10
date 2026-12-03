# 派工卡：最小修 Core gate 認得任意版本 pnpm 指標，趕 17:30 前保報牌＋解 FOG

任務 ID：AICORE-GATE-PNPM-PROJECTS-VERSION-GENERIC-20261126
卡片類型：Owner 決定／派工（control artifact，CC 代轉）
派工對象：Codex（Mainline）
請讀：`2026-11-26_CC-FINDING-FOG-DAILY-CODE22-PNPM-V11-SYMLINK.md`（根因與證據）→ 本卡
Owner 定調：**搶在 2026-11-26 台北 17:30 前**完成，保住今晚自然報牌並解 FOG 鎖。

## 根因（CC 已定位，勿重查）
容量 gate `runtime_cache_capacity_gate.py` visit() 對 symlink 的特例只認 `('pnpm-store','v10','projects')`+32hex；本機今天首次出現 **pnpm v11** store，`pnpm-store/v11/projects/{32hex}` 的良性 consumer 指標未被認得 → 當成 uv archive 連結 → `_relative(target)` 因 target 在受管 root 外丟 **code 22** 永久鎖。FOG 第 29 輪已中；daily 共用同一快取同一 gate，**17:30 高機率同樣中**。

## 修法（最小、右正化、不放寬）
1. 把 pnpm projects 指標特例從硬編 `v10` 改為**任意 store 版本**：結構判定＝`relative[-3] == 'pnpm-store'` 且 `relative[-2]` 為 projects 版本層、`relative[-1]=='projects'`、entry 名為 32hex（即 `pnpm-store/<version>/projects/{32hex}`）。比照 v10 既有處理：**不跟隨、不計入**，保留既有 mid-scan 變動偵測（`os.readlink`+re-stat，變動即 raise）。
2. **其餘一律不動**：非 pnpm-projects 的 symlink 仍照常 `resolve`+`_relative` 檢查，逃出受管 root 仍回 code 22；deadline／容量／RSS／swap／跨 device／volume 身分保護全部不變。
3. **不得**以刪除／搬移那條 Pantheon v11 symlink 當修法（它是 pnpm 正常產物、會再生、動它有風險）。

## 對稱與回退
- 共用 Core gate：同步部署到會掃此共用快取的所有 runtime——至少 FOG `…/ec08e84`、daily `…/bbd32b4`、ai-core live（`/Users/mattkuo/ai-core/scripts/runtime_cache_capacity_gate.py`）。保留各 runtime 既有其他修改，不用 main 整檔蓋 dirty。
- 可回退；固定 diff／hash／前後態凍結。

## 驗收（修補）
- **正例**：`pnpm-store/v11/projects/{32hex}`（以及泛版本如 v10/v12）target 在 root 外 → gate **SKIP**（不跟隨、不計入）、scan 完成、准入 PASS。以本案真實連結或等價 fixture 重現。
- **保護保留**：一條非 pnpm-projects、target 逃出 root 的 symlink → 仍 **code 22** 拒絕。
- **mid-scan 變動**：pnpm 指標在掃描中被換掉 → 仍 raise（偵測未被弱化）。
- 兩名獨立 reviewer（盲 verdict）＋ **CC 本體直讀 diff** 放行，再動 production。

## 解堵順序
1. 先修 gate、審過、對稱部署。
2. 經**既有恢復入口** fresh admission 解 FOG code 22 鎖；daily 若已被鎖一併同法解。
3. 確認 daily 下一輪（17:30 自然）能通過容量 gate（可先以唯讀 `measure` 對同一共用根驗 PASS）。

## 硬界線
- 只認「已知良性 pnpm 消費端指標」，不放寬任何容量/時間/身分門檻；不手動清鎖、不繞保護、不刪 Pantheon 指標。
- **趕不上 17:30**：不可為了趕時間跳過審查或弱化保護。趕不上就如實回報，今晚報牌退而手動補跑一次（照舊可成），gate 修補仍照完整流程收。
- 同一 blocker 第 3 次失敗即停；缺關鍵資訊也停。
- 不動 review 排程、不重送、不改其他無關碼。

## 回報
- 修補 diff／hash／固定版本交 CC 直讀放行（沿上輪 cc-direct-verdict 模式）。
- 解堵後沿三殘留格式回報：①今晚 17:30 自然 daily 回執＋Discord 實收 ②刪檔歸因仍屬 ai-core ③FOG 連續週期（修後能否自然累積到 ACCEPTED）。
