# XBRL 原始資料預設外接

大型原始 ZIP 由 `scripts/import_mops_xbrl_fundamentals.py` 自動寫到既有機器設定 `AI_CORE_CACHE_VOLUME` 下的 `Projects/TOP10-data/fundamental_xbrl`。本機為 `/Volumes/VibeCode/Projects/TOP10-data/fundamental_xbrl`。小型基本面 JSON 與 summary 仍在本專案；程式、Git、索引及 `.venv` 保持原位置。

正常使用原匯入命令即可，不需每次指定下載目錄或手動搬檔。季度選擇仍由 `--start-period`／`--end-period` 控制，未新增排程。`--offline` 只讀已有 ZIP；缺檔拒絕下載。

寫入前沿既有外接卷 UUID／device 與容量 gate 驗證。缺卷、錯卷、symlink、目錄替換、容量不足均停止，不回寫內建。原始檔單檔限 256 MiB、資料根限 4 GiB／64 檔、每次最多 32 季，超限不自動刪歷史。下載使用有界串流與同目錄暫存，CRC 通過後原子替換。

同一輸出根只允許一個基本面 writer。匯入／Goodinfo 寫入競爭會立即拒絕；唯讀 API 可繼續。JSON 單檔原子發布，受控錯誤／SIGTERM 回復本批舊檔；讀者可能短暫讀到完整 JSON 的不同批次。SIGKILL、斷電與復原 I/O 失敗不保證自動回復，殘留 `.old` 須保留供處置。

外接是原始資料正本，不代表獨立備份。重接後先確認原卷及資料，再重跑原命令；勿在共用磁碟工作中實體拔碟測試。

驗收與恢復材料位於 ai-core 的 `.work/storage-placement-20261201/top10-implementation/`：原始程式在 `before/`，安裝 SHA 在 `installation.json`，正式入口證據在 `installed-full-flow.json`，六份來源移除與容量對帳在 `release.json`。回退程式前須核對現檔仍為該安裝 SHA，保留之後的同步開發修改；若回退到舊入口，需先恢復舊入口所需原始檔或明確指定外接路徑。

本環境 pytest 啟動會載入內建 libedit readline，影響被遮罩的程序級 TERM 故障注入。單元測試以真正的主執行緒 TERM 與 pending 斷言驗證臨界區；另有未啟動 pytest runner／readline 的獨立程序驗證原始 `os.kill` 五個故障點。測試 payload 必須沿既有外接 lifecycle owned sandbox。
