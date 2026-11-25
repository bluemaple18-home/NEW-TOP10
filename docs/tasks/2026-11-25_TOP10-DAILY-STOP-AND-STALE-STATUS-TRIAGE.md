# 11/25 全鏈路排查：shared cache 掃描中止 daily，harness 沿用舊成功

> 本卡保留修復前排查快照；下列狀態與 pin 均指當時。後續已授權恢復、部署與 20:17:48 報牌實收，見 `2026-11-25_TOP10-GUARD-UNBLOCK-RECEIPT.md`，不以本歷史快照代表目前狀態。

- 狀態：DIAGNOSED_WITH_ATTRIBUTION_GAP；尚未修復、未解除停損、未重跑或補送。
- Owner 要求：查清楚今天為何被終止，以及每日報牌 → review → 研究接收各段實況。
- 範圍：唯讀查核既有 runtime／ai-core 原碼、原生日誌及 receipt；兩個記憶體重放無檔案寫入。只有本排查紀錄新增；既有其他 WIP 不碰。
- 日期及時間口徑：2026-11-25，Asia/Taipei。
- 正式 runtime：`/Volumes/VibeCode/Development/TOP10-Runtimes/TOP10-runtime-automation-bbd32b4`，程式 pin `bcc36b8a883cba35989201af8ba6352cbec2330d`，以下簡稱 `R`。
- ai-core：`/Users/mattkuo/ai-core`，以下簡稱 `A`。
- 本次 invocation：`daily-20261125T093003Z-88618`。

## 結論與證據強度

1. **已證實的直接停止原因**：ai-core shared cache 掃描的 `visit → entry.stat(follow_symlinks=False)` 發生 `FileNotFoundError(errno=2)`，轉成 `ManagedCacheError(code=20)`，再由 TOP10 薄接點轉成 `EXTERNAL_CACHE_MANAGED_ADMISSION_DENIED`。guard 因觀測失效終止 process group，寫入 `STOPPED` 與 persistent restart denial。不是今天的排名模型主動退出，也不是 Chrome 授權問題。
2. **已證實的監看缺陷**：wrapper 知道當次失敗且拒認昨日 status，但之後仍無條件呼叫狀態事件紀錄器。紀錄器接受 11/24 的成功資料，卻以 `--run-date 2026-11-25` 產出 8 個今日 `ok/pass` 事件。整體 rollup 為 `degraded`，不能誇稱整體全綠；其中八個成功節點則確實錯置日期。
3. **仍未知**：消失項目的完整路徑，以及哪個程序刪除／移動了它。原 receipt 保留 exception type／errno／frame，沒有該檔名或 writer identity。不能據此斷言是特定 agent、清理程序、cache 損壞或惡意操作；也不能未審既有安全契約就把所有 ENOENT 當成可以忽略。

## 今天時間線

| 台北時間 | 真實事件 |
|---|---|
| 17:30:03 | launchd 自然啟動 daily；trigger_type=natural。 |
| 17:30:09 | 原 daily publish／daily wrapper 啟動，run_date=2026-11-25。 |
| 17:30:14 | ETL FetchStage 開始；範圍 2025-10-01～2026-11-25，共 301 天。既有設定 `pipeline_lookback_days: 420`，不是本輪新增資料範圍。 |
| 17:30:44～47 | TWSE 曾 TimeoutError，沿既有 requests fallback 成功，取得 1293 records；此暫時網路失敗不是最後停止原因。 |
| 17:41:34 | 最近一次完整 shared cache 容量取樣仍 PASS。 |
| 約 17:42:20 | 後續 shared cache 掃描中，列舉後的項目在 stat 時不存在；當次取樣 0.310 秒失敗，非取樣 timeout。ETL 最後進度 116/301，尚未完成。 |
| 17:42:20 | guard 終止程序群組；wrapper 記 exit_code=143／Terminated:15；launchd 最終 exit=70。guard 證明 final_process_group_quiescent=true，並留下不得自動清除的停損。 |
| 17:42:20 | wrapper 將昨日 automation_status 拒作當次結果，卻仍呼叫 recorder；形成今日八個錯誤成功節點。 |

## 容量與停止的區別

- 最近完整 cache 樣本：allocated 1,018,941,440 bytes、7,619 files；容器餘量 219,560,726,528 bytes，所需保留 62,313,859,482 bytes，decision=PASS。
- 本次 guard 觀測 peak RSS 311,017,472 bytes，原 RSS 上限 4 GiB；swap peak growth=0，沒有 swap 超額理由。
- guard reasons 只有 `EXTERNAL_CACHE_MANAGED_ADMISSION_DENIED`，不是 `EXIT_BUDGET=21`；底層失敗為 code=20／errno=2。
- 這些樣本排除「已有容量超額證據」的說法；失敗掃描本身未完成，所以不把前一個 PASS 冒充停止瞬間的完整容量保證。

## 原碼因果鏈

### A. shared cache 掃描

`A/scripts/runtime_cache_capacity_gate.py:281–288` 以 scandir 列舉後逐筆 stat。項目在兩步之間移除／改名，可產生此 ENOENT。

同檔 `_sample_attempt` 將 OSError 包成 ManagedCacheError；`sample` 只對可信 ManagedCacheTimeoutError 做一次有界重試，其他錯誤直接拒絕。今天 receipt 僅一個 FAIL attempt，沒有 timeout 重試。

`R/app/external_cache.py:105–125` 把此錯誤包成 TOP10 admission denied。`R/app/storage_safety.py:2492–2500` 執行中約每秒再次 sample；同檔 `:3449` 起的 exception handler 終止 process group、留下 STOPPED／denial。guard fail-closed 確實執行，未繞過安全保護。

### B. 舊 status 被標成今天

`R/scripts/run_daily.sh:123` 的 print_daily_status 有 min-started-at 檢查，日誌已明確拒認昨天的 status。

但同檔 `:166` 在失敗後仍執行：

```text
record_top10_daily_status_events.py --run-date "$RUN_DATE" --status "$STATUS_PATH"
```

`R/scripts/record_top10_daily_status_events.py:40–54` 直接讀該檔，讓 CLI run_date 覆蓋輸出日期；`build_daily_events` 沿用輸入的成功 steps／started_at，沒有先拒絕跨日資料。故八個節點 run_date=11/25、status=ok、decision=pass，但 started_at 全是 11/24，ranking 也指向 `ranking_2026-11-24.csv`。

## 已執行的最小重放

1. **cache 掃描原方法**：載入當前 `A/scripts/runtime_cache_capacity_gate.py` 的 `ManagedCache._scan`；對既有目錄僅開唯讀 descriptor，以記憶體 scandir entry 模擬同卷普通檔。普通 entry 控制組 PASS、計 1 檔；entry.stat 回 ENOENT 時，原 visit 方法拋出同型 FileNotFoundError。無實際檔案建立、刪除或 rename，未呼叫 production sample。證明失敗機制；不證明現場哪個檔案或 writer。
2. **狀態事件原建構器**：載入部署版本 recorder，將磁碟上的原 11/24 status 傳入 `build_daily_events(..., run_date='2026-11-25', run_id='daily-2026-11-25')`。不呼叫 main／write_agent_event。實際返回 8 個今日 ok/pass 事件，全部保留昨日 started_at，重現現場誤報；無 production 事件寫入。

此輪沒有改碼，不能宣稱 RED→GREEN 修復完成；重放沒有冒稱正常 production 送達。

## 全鏈路結果

| 環節 | 今日狀態 | 判定依據 |
|---|---|---|
| 正式版本／排程 | 新版本已在 R，17:30 自然觸發 | Git HEAD、launchctl 與同一 invocation receipt。 |
| 容量准入／持續監看 | 初始及多次取樣通過，後續掃描失效，中止並鎖住 | STOPPED receipt、code20／errno2、denial marker。 |
| 資料擷取 | 未完成，最後 116/301 | `logs/daily_20261125.log`；FetchStage 尚未結束。 |
| clean data／排名 | 今天未更新／未產出 | features、events、universe mtime 仍 11/24；不存在 `artifacts/ranking_2026-11-25.csv`。 |
| 每日報告／發布 payload | 今天無產物 | 今日 daily_run_summary、automation_status snapshot、clawd_publish_payload／message 均不存在。 |
| Discord | 無今日確認送達證據 | 不存在 `clawd_send_status_2026-11-25.json`；沒有進入可確認成功的 publish 結果。此輪未補送，也沒有拿11/24訊息冒充今日。 |
| GPT／Gemini review | 本日未送收；無人 review 仍停用 | external-review unloaded／disabled；無 11/25 review 目錄；preflight 原 Owner hold 未清。 |
| review → 研究接收 | 今天沒有新輸入 | 無今日 review summary／decision brief；先前 11/23 packet 的接收成果仍在，不能改日期冒充今日。此判定不擴張為其他獨立研究線都停止。 |
| harness 監看 | 部分假綠燈 | 今日 8 個節點取昨日 success；整體 rollup degraded，尚不能信任節點 ok/pass。 |

## 證據與版本

- 原始封存 receipt：`R/logs/storage_safety/receipts/daily/daily-20261125T093003Z-88618.json`；與 daily_latest 同 SHA256 `a3b2485d193d49250e67ecb04e23e1d36bb624f997ecb6f2d9f6ef3fe1e383da`。
- denial：`R/logs/storage_safety/restart_denied/daily.json`，root_invocation_id 相符、automatic_clear_allowed=false，內嵌 root receipt；未修改。
- 原始 logs：`R/logs/daily_20261125.log`、`R/logs/daily_publish_20261125.log`。
- 錯誤節點與 rollup：`R/artifacts/harness_status/2026-11-25/daily-2026-11-25/`，原件未覆寫。
- 舊 status：`R/artifacts/automation_status.json`，run_date=2026-11-24，SHA256 `b58903c754bad750f43edba9779c106d68691600780361a7e0a4bb628fbf68cc`。
- ai-core cache gate SHA256：`d39a3c47bd4efc75b3b86e948b19ba5bc5a0b3b722aad2b14349eb250ec637ff`；製卡時該檔相對 ai-core HEAD 無未提交差異，最後修改提交 `f63a08dc`（2026-11-20）。不把目前檔案存在當作能辨認已退出程序的全部載入狀態。
- 部署 recorder SHA256：`863225563c536167135abca5da4d8215eebc941d509cfe0535a40bf83f4ab3c3`。

## 下一步與責任邊界

1. ai-core：沿既有 shared cache seam 判斷掃描中 entry 變動的安全契約，補正常生命週期與 root／symlink／跨卷漂移反例；取得足夠的有界檔案類型／相對路徑診斷。不得直接略過所有 FileNotFoundError、提高容量或移除保護。先查現有處理與測試，不另建服務。
2. TOP10：沿原 recorder／wrapper 補輸入日期、當次身分與開始時間的拒絕邊界；停止時記錄真實失敗，不能以 yesterday status 產生 today 成功事件。保留今日誤報原件供驗證，不能只改畫面狀態。
3. 兩處問題與所需真實邊界驗證完成後，才按既有恢復入口處理 denial、核對當日是否已有未決送達，再決定一次正式補跑。這張排查卡不授權自動清鎖／重送。
4. 先前同源離線 core 兩週期及舊 packet 研究接收，沒有證明這個「共享樹掃描中變動＋程序中止後舊 status」情境已受驗；不得引用那些 PASS 宣稱今日全鏈正常。
