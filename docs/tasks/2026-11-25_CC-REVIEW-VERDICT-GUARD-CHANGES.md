# CC 審查裁決：11/25 守門員修補（ai-core 6294389 + TOP10 5491221）

審查者：CC（唯讀 Level A 顧問，本人直接讀原始碼，非子代理、非 review runner）
審查方式：讀兩個 commit 的 diff（非整檔、未執行測試、未跑 runtime）
範圍：ai-core `runtime_cache_capacity_gate.py`、`tmp_artifact_lifecycle.py`；TOP10 `record_top10_daily_status_events.py`、`run_daily.sh`、`app/storage_safety.py`、`scripts/activate_automation_runtime.py`

## 裁決：PASS（有條件）——無 P0／P1
碼寫得紮實，defense-in-depth、疑則保守（出事一律保留/quarantine、不釋放未知狀態）、對未知誠實（writer 標 UNKNOWN 不捏造）。可上線。殘留見下。

## 逐項確認（我實際查到的）
**B1 守門員容忍（gate）** — 只放行「dirent 證明的普通檔 + 非 root 層 + 非 owner/manifest + 逐層父目錄 dev/ino 身分核對 + 沒有又重新出現」的 mid-scan 消失；symlink/目錄/未知類型/身分漂移全擋，消失檔只跳過不漏算容量，良性不留持久鎖。**沒有保護被繞**，不是 blanket-ignore ENOENT。

**孤兒 recover（tmp_artifact_lifecycle）** — 你最在意的「缺 session 就清任意 root」**明確不可能**：要同時過 ①parent==MANAGED_TMP_PARENT + marker status unknown + nonce(32hex)/digest(64hex)對上 pin + **已過期** ②layout 僅 manifest+空 tmp、manifest 0600/sha 對上 ③`lsof +D` **任何非自己 PID 持有即 NO_GO**。釋放是整個 inode 原子搬去 quarantine（可回退、不刪），INT/TERM 有 checkpoint 失敗即安全退，補償在同一把鎖內、任何錯誤一律保留 quarantine 不釋放未知 root。flag 衝突有擋（empty 不可混 generic/missing_root）。

**B2 跨日假綠燈（recorder + run_daily.sh）** — 起點改在單寫鎖內用高精度 time 取、傳 exit code；`status_rejection_reason` 以 **run_date 相符 + mode=daily + started_at 落在本次 invocation 時間窗** 三道綁定當次。昨天那個 11/24 成功會被 run_date 與時間窗**同時**擋下；失敗時用合成 FAILED 取代、不投影舊 steps/summary、回 exit 1。**昨天的假綠燈不會再發生，正常成功也不會被誤擋。**

**storage_safety 診斷 sanitizer** — 嚴格 schema、拒絕絕對路徑/`..`、強制 writer_identity=UNKNOWN、8KiB 上限；診斷 blob 不能被用來注入假 writer 或路徑穿越。

**activate 解堵入口** — 限 daily+預期 root、核 `automatic_clear_allowed is False`（不自動清鎖）、查 process group quiescent、**重跑真正的容量 gate**（ManagedCache fresh 准入）才恢復。**沒有放寬容量上限、沒有 auto-clear、沒有盲刪。**

## 殘留（P2／P3，非上線阻擋）
- **P2｜writer 歸因仍 UNKNOWN**：B1 治了「症狀」（良性消失不再中止 daily），但**11/25 到底哪個程序刪了掃描中的檔，仍沒查出**。新診斷下次會記 path+hash，但沒有 OS 操作事件就仍無法指認 writer。意思是：**outage 復發被壓下了，但那個「有東西在動共享快取」的根行為沒被診斷**——若是異常程序在攪，這是遮蓋而非定位。
- **P2｜鎖釋放回 False → code 2**：commit/quarantine 已成功但 `release_repo_lock` 失敗時回報 code 2（非成功）。fail-safe（寧報失敗、不釋放未知 root），可接受。
- **P3｜gate 保守面**：`is_file` 在 DT_UNKNOWN 罕例會先拋 ENOENT 走致命（fail-closed，可接受）；良性消失只容忍「檔」，若未來快取有合法 churn 的子目錄會被判致命。目前保守無害，記著即可。
- （B2 另有 CC 小包審出的兩條條件式 P2：summary 寫在 exit 0 前、`_now()` 用完整 isoformat——Mainline 已核，無碼改。）

## 審查範圍誠實界線
- 我只讀了這兩個 commit 的 **diff**，沒讀整檔、沒執行測試、沒驗 runtime 行為。
- 本裁決不含「自動排程穩定路徑」驗證：11/25 是**手動**補跑；B1 應能讓下次排程撐過良性 mid-scan 消失，但**尚未實際見證**。那一哩仍待下次自然週期回執。

## 建議
PASS 可收。殘留的 P2（writer 歸因）不擋上線，但**歸到 ai-core 外接碟/共享快取那條既有調查**（誰在重度 IO 下動快取），別當它已解。下次自然週期（平日 17:30）跑完，核新版本回執＝穩定路徑最後證明。
