# 舊 FOG 驗收程式保存

這兩份程式是 2026-11 歷史候選與恢復交易的驗收原件，從尚未提交的 `tests/` 移入本目錄，內容逐位元不變。原路徑與 SHA-256 見 `historical-sources.json`。

原件依賴當時 `.work/fog-meter-recovery-20261126/apply_and_retire.py`、`.work/ship-today-rightsize-20261126/full-reclaim-candidate/fog`，以及外接檢查目錄內的 frozen runtime／marker primitive。這些相依項不屬於產品 checkout；原程式也依賴原檔案位置，保存位置不能直接當成可執行測試入口。

因此原件不列入產品 pytest 自動收集，不以改成 skip 或搬入整包控制工具來宣稱通過。若需重現歷史結果，先恢復完整原候選與原路徑佈局，核對全部來源 SHA，再沿原外接 lifecycle 入口執行；本次沒有重跑該歷史交易，也沒有執行正式恢復或回收。

現行產品的持鎖、inode 漂移、拒絕／部分失敗與 marker 保留，由 `tests/test_storage_reclaim_lock.py` 直接驗證 `scripts/storage_safety.py`；FOG meter timeout 的嚴格例外、live sample 與停止條件，由 `tests/test_fog_storage_observation_recovery.py` 直接驗證 `app/storage_safety.py`。本次收尾的結果與限制另記於收尾 receipt。
