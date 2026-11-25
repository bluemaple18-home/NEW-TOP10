#!/bin/bash
# NEW-TOP10 每日自動執行腳本
# 執行時間: 每日 22:00
# 功能: ETL 資料更新 + 選股推論

set -e  # setup 階段遇到錯誤立即停止

# 單一 opt-in 契約會傳給 runner 與所有子程序；不等同 dry-run。
for arg in "$@"; do
  case "$arg" in
    --backfill) export TOP10_BACKFILL=1 ;;
    *) echo "不支援參數: $arg" >&2; exit 64 ;;
  esac
done


# launchd / non-login shell 預設 PATH 很短，需明確納入 uv 常見安裝路徑。
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
export TOP10_SKIP_SIGNALS_PREVIEW=1

# 切換到專案目錄
cd "$(dirname "$0")/.."
PROJECT_DIR=$(pwd)

PYTHON_BIN="${TOP10_DAILY_PYTHON:-$PROJECT_DIR/.venv/bin/python}"
RUNNER_CMD=()
if [ -x "$PYTHON_BIN" ]; then
  RUNNER_CMD=("$PYTHON_BIN")
  RUNTIME_LABEL="$PYTHON_BIN"
else
  UV_BIN="${UV_BIN:-$(command -v uv 2>/dev/null || true)}"
  if [ -z "$UV_BIN" ]; then
    echo "❌ python runtime not found; expected $PYTHON_BIN or set UV_BIN"
    exit 127
  fi
  RUNNER_CMD=("$UV_BIN" run --with-requirements requirements.txt python)
  RUNTIME_LABEL="$UV_BIN run --with-requirements requirements.txt python"
fi

# 日誌目錄
LOG_DIR="$PROJECT_DIR/logs"
mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/daily_$(date +%Y%m%d).log"
LOCK_DIR="$LOG_DIR/daily.lock"
LOCK_PID_FILE="$LOCK_DIR/pid"
TOP10_RESOURCE_PROFILE="${TOP10_RESOURCE_PROFILE:-standard}"
export TOP10_RESOURCE_PROFILE
RUN_DATE="${TOP10_RUN_DATE:-$(date +%F)}"
RUN_DATE_ARGS=()
if [ -n "${TOP10_RUN_DATE:-}" ]; then
  RUN_DATE_ARGS=(--run-date "$TOP10_RUN_DATE")
fi

if [ "${TOP10_BACKFILL:-0}" = "1" ]; then
  RUN_DATE_ARGS+=(--backfill)
fi

acquire_daily_lock() {
  if mkdir "$LOCK_DIR" 2>/dev/null; then
    echo "$$" > "$LOCK_PID_FILE"
    trap 'rm -f "$LOCK_PID_FILE"; rmdir "$LOCK_DIR" 2>/dev/null || true' EXIT INT TERM
    return 0
  fi

  EXISTING_PID=""
  if [ -r "$LOCK_PID_FILE" ]; then
    EXISTING_PID="$(cat "$LOCK_PID_FILE" 2>/dev/null || true)"
  fi

  if [ -n "$EXISTING_PID" ] && kill -0 "$EXISTING_PID" 2>/dev/null; then
    echo "========================================" | tee -a "$LOG_FILE"
    echo "⏭️ 每日流程略過 - $(date)" | tee -a "$LOG_FILE"
    echo "📌 已有 daily run 執行中 pid=$EXISTING_PID lock=$LOCK_DIR" | tee -a "$LOG_FILE"
    echo "========================================" | tee -a "$LOG_FILE"
    exit 0
  fi

  echo "⚠️ 偵測到 stale daily lock，嘗試清理: $LOCK_DIR" | tee -a "$LOG_FILE"
  rm -f "$LOCK_PID_FILE"
  if rmdir "$LOCK_DIR" 2>/dev/null && mkdir "$LOCK_DIR" 2>/dev/null; then
    echo "$$" > "$LOCK_PID_FILE"
    trap 'rm -f "$LOCK_PID_FILE"; rmdir "$LOCK_DIR" 2>/dev/null || true' EXIT INT TERM
    return 0
  fi

  echo "========================================" | tee -a "$LOG_FILE"
  echo "⏭️ 每日流程略過 - $(date)" | tee -a "$LOG_FILE"
  echo "📌 無法取得 daily lock=$LOCK_DIR，避免重複寫入 data/artifacts" | tee -a "$LOG_FILE"
  echo "========================================" | tee -a "$LOG_FILE"
  exit 0
}

acquire_daily_lock

# 高精度起點在單寫鎖內取得，拒絕同日、甚至同秒的舊 status。
WRAPPER_STARTED_AT_EPOCH="$("${RUNNER_CMD[@]}" -c 'import time; print(time.time())')"

echo "========================================" | tee -a "$LOG_FILE"
echo "🚀 開始每日自動執行 - $(date)" | tee -a "$LOG_FILE"
echo "🧯 resource profile: $TOP10_RESOURCE_PROFILE" | tee -a "$LOG_FILE"
echo "🐍 runtime: $RUNTIME_LABEL" | tee -a "$LOG_FILE"
echo "📅 run date: $RUN_DATE" | tee -a "$LOG_FILE"
echo "========================================" | tee -a "$LOG_FILE"

set +e
"${RUNNER_CMD[@]}" -m scripts.run_automation daily "${RUN_DATE_ARGS[@]}" >> "$LOG_FILE" 2>&1
RUN_EXIT_CODE=$?
set -e

STATUS_PATH="$PROJECT_DIR/artifacts/automation_status.json"
if [ "${TOP10_BACKFILL:-0}" = "1" ]; then
  STATUS_PATH="$PROJECT_DIR/artifacts/automation_status_${RUN_DATE}.json"
fi

# 完成
echo "" | tee -a "$LOG_FILE"
echo "========================================" | tee -a "$LOG_FILE"
if [ "$RUN_EXIT_CODE" -eq 0 ]; then
  echo "✨ 每日流程結束 - $(date)" | tee -a "$LOG_FILE"
else
  echo "❌ 每日流程失敗 - $(date) exit_code=$RUN_EXIT_CODE" | tee -a "$LOG_FILE"
fi

set +e
STATUS_OUTPUT="$("${RUNNER_CMD[@]}" scripts/print_daily_status.py --status "$STATUS_PATH" --min-started-at-epoch "$WRAPPER_STARTED_AT_EPOCH" 2>&1)"
STATUS_EXIT_CODE=$?
set -e

if [ "$STATUS_EXIT_CODE" -eq 0 ]; then
  echo "$STATUS_OUTPUT" | tee -a "$LOG_FILE"
else
  echo "📄 每日狀態: $STATUS_PATH" | tee -a "$LOG_FILE"
  echo "$STATUS_OUTPUT" | tee -a "$LOG_FILE"
  echo "⚠️ 無法讀取每日狀態；請查看 log 內 run_automation 輸出。" | tee -a "$LOG_FILE"
fi

if [ "${TOP10_ENABLE_PRODUCTION_TRAIL10_SHADOW:-0}" = "1" ]; then
  echo "🧪 production trail10 shadow enabled; running shadow builder..." | tee -a "$LOG_FILE"
  set +e
  "${RUNNER_CMD[@]}" scripts/build_production_trail10_shadow.py --date "$RUN_DATE" >> "$LOG_FILE" 2>&1
  SHADOW_EXIT_CODE=$?
  set -e
  if [ "$SHADOW_EXIT_CODE" -eq 0 ]; then
    echo "✅ production trail10 shadow completed" | tee -a "$LOG_FILE"
  else
    echo "⚠️ production trail10 shadow failed; daily main exit_code remains $RUN_EXIT_CODE shadow_exit_code=$SHADOW_EXIT_CODE" | tee -a "$LOG_FILE"
  fi
else
  echo "🧪 production trail10 shadow disabled (TOP10_ENABLE_PRODUCTION_TRAIL10_SHADOW=0)" | tee -a "$LOG_FILE"
fi

if [ "${TOP10_ENABLE_PRODUCTION_TRAIL10_DAILY_REPORT_DRY_RUN:-0}" = "1" ]; then
  echo "🧪 production trail10 daily report dry-run enabled; building dry-run artifact..." | tee -a "$LOG_FILE"
  set +e
  "${RUNNER_CMD[@]}" scripts/build_production_trail10_daily_report_dry_run.py --date "$RUN_DATE" >> "$LOG_FILE" 2>&1
  DRY_RUN_EXIT_CODE=$?
  set -e
  if [ "$DRY_RUN_EXIT_CODE" -eq 0 ]; then
    echo "✅ production trail10 daily report dry-run completed" | tee -a "$LOG_FILE"
  else
    echo "⚠️ production trail10 daily report dry-run failed; daily main exit_code remains $RUN_EXIT_CODE dry_run_exit_code=$DRY_RUN_EXIT_CODE" | tee -a "$LOG_FILE"
  fi
else
  echo "🧪 production trail10 daily report dry-run disabled (TOP10_ENABLE_PRODUCTION_TRAIL10_DAILY_REPORT_DRY_RUN=0)" | tee -a "$LOG_FILE"
fi

set +e
"${RUNNER_CMD[@]}" scripts/record_top10_daily_status_events.py --run-date "$RUN_DATE" --status "$STATUS_PATH" \
  --min-started-at-epoch "$WRAPPER_STARTED_AT_EPOCH" --runner-exit-code "$RUN_EXIT_CODE" >> "$LOG_FILE" 2>&1
STATUS_EVENT_EXIT_CODE=$?
set -e
if [ "$STATUS_EVENT_EXIT_CODE" -eq 0 ]; then
  echo "📡 TOP10 harness daily status events recorded" | tee -a "$LOG_FILE"
else
  echo "❌ TOP10 harness daily status event recording failed exit_code=$STATUS_EVENT_EXIT_CODE" | tee -a "$LOG_FILE"
  if [ "$RUN_EXIT_CODE" -eq 0 ]; then
    RUN_EXIT_CODE="$STATUS_EVENT_EXIT_CODE"
  fi
fi
echo "========================================" | tee -a "$LOG_FILE"

exit "$RUN_EXIT_CODE"
