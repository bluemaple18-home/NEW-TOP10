#!/bin/bash
# 外部 review 檢查 Claude Code 登入與 Antigravity CLI 上的 Gemini 模型，不送封包。

set -euo pipefail

export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"

cd "$(dirname "$0")/.."
PROJECT_DIR=$(pwd -P)

PYTHON_BIN="${TOP10_DAILY_PYTHON:-$PROJECT_DIR/.venv/bin/python}"
if [ ! -x "$PYTHON_BIN" ]; then
  PYTHON_BIN="python3"
fi

RUN_DATE="${TOP10_RUN_DATE:-$(date +%F)}"
LOG_DIR="${TOP10_EXTERNAL_REVIEW_LOG_DIR:-$PROJECT_DIR/logs}"
if [ -n "${TOP10_EXTERNAL_REVIEW_OUTPUT_ROOT:-}" ] && [ -z "${TOP10_EXTERNAL_REVIEW_LOG_DIR:-}" ]; then
  LOG_DIR="$(dirname "$(dirname "$TOP10_EXTERNAL_REVIEW_OUTPUT_ROOT")")/logs"
fi
if [ -z "${TOP10_EXTERNAL_REVIEW_OUTPUT_ROOT:-}" ]; then
  ARTIFACTS_DIR="$PROJECT_DIR/artifacts"
  REVIEW_ROOT="$ARTIFACTS_DIR/external_review"
  if [ -L "$ARTIFACTS_DIR" ] || [ -L "$REVIEW_ROOT" ]; then
    echo "external review preflight requires canonical artifacts root" >&2
    exit 64
  fi
  mkdir -p "$ARTIFACTS_DIR"
  if [ "$(cd "$ARTIFACTS_DIR" && pwd -P)" != "$ARTIFACTS_DIR" ]; then
    echo "external review preflight requires canonical artifacts root" >&2
    exit 64
  fi
  mkdir -p "$REVIEW_ROOT"
  export TOP10_EXTERNAL_REVIEW_OUTPUT_ROOT="$REVIEW_ROOT"
fi
mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/external_review_provider_preflight_$(date +%Y%m%d).log"

echo "========================================" | tee -a "$LOG_FILE"
echo "external review provider preflight start - $(date)" | tee -a "$LOG_FILE"
echo "run_date: $RUN_DATE" | tee -a "$LOG_FILE"
echo "provider_mode: claude" | tee -a "$LOG_FILE"
echo "========================================" | tee -a "$LOG_FILE"

set +e
"$PYTHON_BIN" scripts/preflight_external_review_providers.py --date "$RUN_DATE" --provider-mode claude >> "$LOG_FILE" 2>&1
EXIT_CODE=$?
set -e

if [ "$EXIT_CODE" -eq 0 ]; then
  echo "external review provider preflight finished - $(date)" | tee -a "$LOG_FILE"
else
  echo "external review provider preflight failed - $(date) exit_code=$EXIT_CODE" | tee -a "$LOG_FILE"
fi

exit "$EXIT_CODE"
