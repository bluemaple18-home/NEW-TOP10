# Claude Code / Gemini 外部檢核工作流

平日 20:30 由 `com.new-top10.external-review` 進入 `scripts/run_external_review_host_runner.sh`，並等待同日 Daily 成功。`scripts/run_external_review_host_runner.py` 在同一輪呼叫 Claude Code Opus 4.8 與 Antigravity CLI 的 Gemini 4 Neon High。

## 固定分工

| 順序 | formal agent | 負責 harness / script | 責任 | 輸出 |
| --- | --- | --- | --- | --- |
| 1 | `external_review_harness` | `run_external_review_host_runner.py` | 確認 daily OK、建立同日 `run_id`、產生並驗證 review packet、拒送 manifest | `review_packet_YYYY-MM-DD.json`、`host_runner_status_YYYY-MM-DD.json` |
| 2 | `ai_review_adapter` | 同一個 host runner 呼叫 provider adapter | 驗證 Claude Code 登入與 Antigravity CLI 上的 Gemini 模型後提交封包，保存兩方原文 | `claude_raw/response/status`、`gemini_raw/response/status` |
| 3 | `disagreement_next_actions` | `build_external_review_summary.py` + `verify_external_review_summary.py` | 比較兩個外部 AI 與我們結果的分歧，產生人工複核與研究題目 | `external_review_summary_YYYY-MM-DD.json/md` |
| 4 | `fog_map` | `run_top10_fog_map_handoff.py` | 把外部檢核分歧與後驗訊號交給迷霧地圖，不直接改 ranking | `research_fog_map_latest.json`、`index.html` |
| 5 | `ops_reporter` | `build_top10_ops_progress_message.py` + `send_top10_ops_report.py` | 用中文送工作進度頻道，回報狀態、分歧、下一步 | `ops_progress_message_YYYY-MM-DD.md`、send receipt |

## Provider adapter 固定規則

| Provider | Adapter | 固定模型 | 成功條件 |
| --- | --- | --- | --- |
| Claude Code | `scripts/external_review_api_provider.py` | `claude-opus-4-8` | Native CLI 回執確認模型，結構化回覆通過 normalize 與 contract verify |
| Google Antigravity CLI | `scripts/external_review_api_provider.py` | `gemini-4-neon-high` | CLI 回執確認模型和結構化回覆，通過 normalize 與 contract verify；不使用加購 credits |

排程與前置檢查都只走這組 provider。前置檢查只驗 Claude 登入和 Gemini 模型是否可用。供應商失敗時由 host runner 記錄狀態，瀏覽器不參與排程。

## 狀態規則

| 情況 | `ai_review_adapter` 狀態 | host runner 狀態 | 後續 |
| --- | --- | --- | --- |
| Claude 與 Gemini 都成功 | `ok` | `OK` | 建立 summary，交給分歧處置與迷霧地圖 |
| 只有一個 provider 成功 | `degraded` | `PARTIAL` | 可以保留 partial summary，但工作進度必須說明缺哪一個 |
| 兩個 provider 都失敗 | `failed` | `FAILED` | 停止採信外部檢核，工作進度 fail-loud |
| daily 不是 OK | `skipped` | `SKIPPED` | 不送外部 AI，只回報等待 daily OK |

## 邊界

- Claude / Gemini 只能產生外部檢核與研究假設。
- 外部 AI 結果不能直接改 ranking、模型、權重、報牌訊息。
- 任何分歧都要先變成 research card 或人工複核項目，再交給 Fog Map / Research Worker。
- 工作進度頻道只回報中文狀態與下一步，不送報牌內容。
