# CC 直讀：pnpm projects 泛版本 gate 固定候選

任務：`AICORE-GATE-PNPM-PROJECTS-VERSION-GENERIC-20261126`。
狀態：**CC 已放行，16:29 共用 live gate 部署 PASS；FOG code22 鎖保留，17:30 自然 daily／Discord 尚待驗。**
Owner 契約：[派工卡](2026-11-26_OWNER-DISPATCH-GATE-PNPM-VERSION-GENERIC-RACE-1730.md)：「兩名獨立 reviewer（盲 verdict）＋ CC 本體直讀 diff 放行，再動 production。」不以趕 17:30 為由跳過。

## 2026-11-26 CC 放行與實際部署

- CC 原件：[固定版 GO 與 FOG 範圍裁定](2026-11-26_CC-DIRECT-VERDICT-GATE-PNPM-GENERIC-GO.md)。已逐項核對其 before／after／test SHA，沒有沿用前張 meter 裁決。
- **台北 16:29:20 套用，16:29:21 驗收完成**。只由 `git apply gate.diff` 更新一個 shared gate；套前 SHA `4f51d15b…`，套後精確為 `2f77df7f…`，與本卡下表完整 SHA 一致。原件 durable 備份、diff check 與回退反向 check 已備；沒有 commit／push。
- 套前以候選、套後以 **`/Users/mattkuo/ai-core/scripts/runtime_cache_capacity_gate.py` 正式檔**，分別用 FOG／daily 的已安裝 plist 原環境 fresh `--managed-check`；四次 exit0／PASS。兩 actor 都讀相同 shared gate，不另複製檔案，ai-core live 亦是該實體檔。
- Pantheon 指標 device／inode／mtime／ctime／target 未變；三份 policy、兩份 installed plist、其他已追蹤 WIP bytes 均核對未變。容量／檔數／deadline／RSS／swap／身分保護未動。
- FOG marker 原 bytes／inode／SHA 均未動，沒有解鎖；daily active denial 仍不存在。兩個正式 job、review 排程及 provider 送出都未操作，沒有 kickstart。
- 部署證據：`<package>/deployment-20261126T0827Z/acceptance.json`，狀態 `PASS_LIVE_SHARED_GATE_DEPLOYED_FOG_HELD`；同目錄有 CC 原件、live before 原件與前後四次 native output，且沒有 `failure.json`。前次 PENDING snapshot 保存為 `<package>/acceptance-before-deployment.json`，未塗改審查歷史。
- **本 PASS 僅代表 gate 部署與共用准入。** 17:30 自然 daily／Discord 實收尚未發生；FOG 恢復入口窄修、code22 解堵與後續連續 ACCEPTED 仍未完成。照新裁定保留第三順位，不急推。

## 固定交付物

`<candidate-root>`：`/Volumes/VibeCode/Development/Codex-Worktrees/top10-guard-cc-review/ai-core`。
`<package>` 的原始位置為 `<candidate-root>/docs/evidence/AICORE-GATE-PNPM-PROJECTS-VERSION-GENERIC-20261126`。11/30 審查工作樹收回基線後，請直接讀[本機封存的原始證據包](../../.work/ship-today-rightsize-20261126/worktree-checkpoint-20261130/files/docs/evidence/AICORE-GATE-PNPM-PROJECTS-VERSION-GENERIC-20261126/review-request.md)。下表的工作樹路徑是 11/26 審查當時的來源位置，三份固定檔可在封存的 `<package>` 依 SHA 核對。

| 實體檔案 | SHA-256 |
|---|---|
| `<package>/gate-before.py`，與未動的 ai-core live gate 相同 | `4f51d15be1b5f77359eaa1d03d99409dedc179af24e64b2d1ab6837365e4ba7c` |
| `<candidate-root>/scripts/runtime_cache_capacity_gate.py`／`<package>/gate-candidate.py` | `2f77df7f5db08efe27678fa7b321c3a7eeec23b8cab440e826e8aa65df87bb78` |
| `<candidate-root>/tests/test_managed_cache_pnpm_registry.py`／`<package>/test-candidate.py` | `a19519d8a45511aa955e95a041e67a38587bb02f1cc001dc5d6a21595c741382` |

完整差異：`<package>/gate.diff`、`tests.diff`；凍結契約：`candidate-freeze.json`；審查與執行摘要：`acceptance.json`、`review-a.json`、`review-b.json`。檔案真的存在，未以卡上文字代替 diff。

gate 唯一行為差異（5 行 diff，含註解）：

```diff
-                        # pnpm v10 原生 project registry 只存 consumer 指標，不是 cache 寫入根。
+                        # pnpm 各 store 版本的 project registry 只存 consumer 指標，不是 cache 寫入根。
                         # 不跟隨、不計入外部內容；consumer 被移除後的 dangling metadata 仍可計量。
-                        if relative[-3:] == ('pnpm-store', 'v10', 'projects') and re.fullmatch(r'[0-9a-f]{32}', entry.name):
+                        if (len(relative) >= 3 and relative[-3] == 'pnpm-store'
+                                and relative[-1] == 'projects' and re.fullmatch(r'[0-9a-f]{32}', entry.name)):
```

其後 readlink＋re-stat／metadata 漂移拒絕、一般 symlink resolve＋root 檢查均保留；未改容量／檔數／deadline／RSS／swap／volume／跨 device 保護。沿原行為仍計量 symlink 本身的 metadata；不計量的是外部 consumer 內容，沒有把原已計量的資料扣掉。

## 可重現驗證

- 凍結舊 gate 的同一 v11 正例：**1 FAIL、16 deselected**，精確落在 `_relative`／`ManagedCacheError` code22，不是 import 或 fixture 錯誤；新候選同組轉 GREEN。
- Mainline：**98 PASS、103 subtests、3 deselected**；包含 v10／v11／v12／泛版本、nested registry、dangling consumer、外部內容不計量、指標不能當寫入父層、非 registry 逃逸 code22、換鏈仍拒絕及原 churn／timeout 保護。
- Reviewer A `01a216ee-5449-71d2-b996-f44b67b4102d`：clean native、獨立執行，同為 **98 PASS／103 subtests、pytest exit0／lifecycle exit0**，GO_CODE_ONLY。log SHA `036fa68d9578d7d79359360514bfb520b45597d6e6888b42fd4530f1c4053782`。
- Reviewer B `01a216f0-2af2-75f3-9e17-be70a61ba164`：另一 clean native、未讀 A verdict，獨立執行，同為 **98 PASS／103 subtests、pytest exit0／lifecycle exit0**，GO_CODE_ONLY。log SHA `c24b2dd20de62ab875b6baa250a4eee4bc58863e3813f9f62acf687ebe089a43`。
- 各自獨立證據目錄：`<checks-root>/TOP10-STORAGE-LIFECYCLE-20261118/evidence/pnpm-generic-review-{a,b}-20261126-01/evidence/pytest.log`。先後執行，source 無平行 writer；兩人 verdict 僅回 Mainline，未互傳。未使用 CC runner、未自行改模型。
- lifecycle 維持 cache 2 GiB／50000、fixture 800 MiB／50000／300 秒與最多 8 symlink；未使用原 run-tests.sh 的 3 GiB／75000 override。三個 browser／Seatbelt host 既有排除案例不冒稱已驗。
- 首次原命令在 live 舊 gate 的 lifecycle 准入即 code22，pytest 沒開跑；另保存真正的凍結原版 pytest RED，不塗掉前次失敗。後續隔離 lifecycle 由外接候選讀取共用根，保護仍完整，沒有部署正式 gate。
- FOG／daily **已安裝 plist 的原環境**，分別對真實共用根跑候選原 `--managed-check`，兩次均 exit0／PASS；UUID `30802630-CBA5-404D-8045-7B9952C7658D`，2 GiB／50000 未變，logical 1008015756、allocated 1023365120 bytes、7683 檔。原始輸出與 actor 接線見 `<package>/native-candidate-readonly.json`、`native-{fog,daily}-candidate.stdout.json`。這是候選唯讀准入，不冒稱正式部署後驗收。
- Pantheon v11 指標 inode／device／mtime／ctime／target 前後相同，未刪除或搬移。

## 正式接線、部署與回退界線

FOG、daily 的已安裝 job 都設定 `AI_CORE_DIR=/Users/mattkuo/ai-core`；各自 `app/external_cache.py` 從此處載入 `scripts/runtime_cache_capacity_gate.py`。兩 runtime 沒有該 gate 副本。**同一實體 shared gate 供兩 actor 與 ai-core live 使用**；不另複製或重寫 runtime。

原部署契約已依文首 CC GO 實際執行：重新核對 live 原 SHA／其他 WIP、原 policy／plist／Pantheon 身分 → 僅套用 gate.diff → 核對新 SHA → 逐 actor 用原 live gate／原環境 fresh admission。回退只還原此 gate 的已保存 bytes，先核新 SHA，第三版漂移時停止，不覆蓋其他工作。回退後舊版仍不識別 v11，因此不以回退作為清鎖或送達成功的證據。

## FOG 解堵：已知原入口缺口，不能偷越

原入口仍是 `<checks-root>/FOG-LIVE-REPAIR-20261119/post-reboot/timeout-recovery-20261123/apply_and_retire.py`。本次唯讀核對確認：

1. `configure_request` 只接受已固定的 meter request；舊 request 已有成功收據，不能重播。
2. `validate_marker` 的 managed 拒絕分支要求 `ManagedCacheTimeoutError/code23`；本次 `ManagedCacheError/code22` 會拒絕。
3. 舊 profile 也綁兩個特定舊 worker lock layout，不能假造原件或將已不存在的鎖視為當時原件。

**本 gate diff 不修改恢復器，也不授權通過手動清鎖、改舊 pin 或另起腳本繞過。** Gate 放行可先保住共用准入；FOG code22 解堵仍需讓 CC／Owner 裁定原入口的本次適用性／窄修範圍：僅本輪 marker/archive/source/PG/鎖狀態精確身分、fresh admission、保留式退役與既有回退，不能擴成「任意 code22 都能清」。若要窄修，仍須把其固定 diff／測試交審後才執行。

## 三殘留與截止線

1. 今日 17:30 自然 daily／Discord 實收：**未驗，時間未到；未手動補跑、未重送**。CC 前不部署；若趕不上，照 Owner 已定 fallback 如實回報，不跳審，手動補跑最多一次且仍須先通原准入／解堵要求，不能保證一定成功。
2. 刪檔歸因：仍屬 ai-core `AICORE-EXTERNAL-VIBECODE-EPERM-20261125`，未在此擴查。
3. FOG：第 29 輪 NO-GO／新 code22 marker 保留，連續計數 0；解堵及後續 ACCEPTED 均未完成。題材供給 `TOPIC_SUPPLY_EXHAUSTED` 也仍是獨立未解項目。

原 CC 請求已由文首實體裁決卡完成，並依其固定三個 SHA 部署；本卡未自行批准或擴大 FOG 解堵範圍。
