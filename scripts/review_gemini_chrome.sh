#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
DEFAULT_OUT_DIR="$PROJECT_DIR/artifacts/external_review"
OUTPUT_ROOT_OVERRIDE="${TOP10_EXTERNAL_REVIEW_OUTPUT_ROOT:-}"
if [[ -n "$OUTPUT_ROOT_OVERRIDE" ]]; then
  if [[ "$OUTPUT_ROOT_OVERRIDE" != /* || "$OUTPUT_ROOT_OVERRIDE" == "/" || ! -d "$OUTPUT_ROOT_OVERRIDE" ]]; then
    echo '{"ok":false,"reason":"canonical existing output root required"}'
    exit 64
  fi
  OUT_DIR="$(cd -P "$OUTPUT_ROOT_OVERRIDE" && pwd)"
  if [[ "$OUT_DIR" != "$OUTPUT_ROOT_OVERRIDE" ]]; then
    echo '{"ok":false,"reason":"canonical output root required"}'
    exit 64
  fi
else
  echo '{"ok":false,"reason":"canonical explicit output root required"}'
  exit 64
fi

for option in "$@"; do
  case "$option" in --materialize-*) echo "unrecognized arguments: $option" >&2; exit 2 ;; esac
done

AS_PROVIDER="gemini"
MODE="probe"
PACKET_FILE=""
DATE_TEXT=""
URL_PART="${TOP10_GEMINI_URL_PART:-gemini.google.com/app/ea58b54eef550ded}"
[[ "$URL_PART" == https://* ]] || URL_PART="https://$URL_PART"
EXPECTED_TITLE="${TOP10_GEMINI_EXPECTED_TITLE:-}"
EXPECTED_ACCOUNT="${TOP10_GEMINI_EXPECTED_ACCOUNT:-}"
EXPECTED_PLAN="${TOP10_GEMINI_EXPECTED_PLAN:-}"
BROWSER_APP="${TOP10_GEMINI_BROWSER_APP:-Google Chrome}"
WAIT_SECONDS="${TOP10_REVIEW_WAIT_SECONDS:-45}"
TEST_PROMPT="${TOP10_GEMINI_TEST_PROMPT:-}"
COLLECT_RESPONSE_CONTAINS="${TOP10_GEMINI_COLLECT_RESPONSE_CONTAINS:-}"
PRINT_PROBE_CONFIG=false
MATERIALIZE_PROBE_JS_TEST_ONLY=false
PROBE_JS_B64='KCgpID0+IHsKICBjb25zdCBkZWNvZGUgPSAodmFsdWUpID0+IG5ldyBUZXh0RGVjb2RlcigidXRmLTgiKS5kZWNvZGUoVWludDhBcnJheS5mcm9tKGF0b2IodmFsdWUpLCAoY2hhcikgPT4gY2hhci5jaGFyQ29kZUF0KDApKSk7CiAgY29uc3QgZXhwZWN0ZWRUaXRsZSA9IGRlY29kZSgiX19FWFBFQ1RFRF9USVRMRV9CNjRfXyIpOwogIGNvbnN0IGV4cGVjdGVkQWNjb3VudCA9IGRlY29kZSgiX19FWFBFQ1RFRF9BQ0NPVU5UX0I2NF9fIik7CiAgY29uc3QgZXhwZWN0ZWRQbGFuID0gZGVjb2RlKCJfX0VYUEVDVEVEX1BMQU5fQjY0X18iKTsKICBjb25zdCBib2R5VGV4dCA9IGRvY3VtZW50LmJvZHkuaW5uZXJUZXh0IHx8ICIiOwogIGNvbnN0IGd1YXJkRmFpbHVyZXMgPSBbXTsKICBpZiAoZXhwZWN0ZWRUaXRsZSAmJiAhZG9jdW1lbnQudGl0bGUuaW5jbHVkZXMoZXhwZWN0ZWRUaXRsZSkgJiYgIWJvZHlUZXh0LmluY2x1ZGVzKGV4cGVjdGVkVGl0bGUpKSBndWFyZEZhaWx1cmVzLnB1c2goImV4cGVjdGVkX3RpdGxlX25vdF92aXNpYmxlIik7CiAgaWYgKGV4cGVjdGVkQWNjb3VudCAmJiAhYm9keVRleHQuaW5jbHVkZXMoZXhwZWN0ZWRBY2NvdW50KSkgZ3VhcmRGYWlsdXJlcy5wdXNoKCJleHBlY3RlZF9hY2NvdW50X25vdF92aXNpYmxlIik7CiAgaWYgKGV4cGVjdGVkUGxhbiAmJiAhYm9keVRleHQuaW5jbHVkZXMoZXhwZWN0ZWRQbGFuKSkgZ3VhcmRGYWlsdXJlcy5wdXNoKCJleHBlY3RlZF9wbGFuX25vdF92aXNpYmxlIik7CiAgY29uc3QgdmlzaWJsZSA9IChlbCkgPT4gewogICAgaWYgKCFlbCkgcmV0dXJuIGZhbHNlOwogICAgY29uc3QgcmVjdCA9IGVsLmdldEJvdW5kaW5nQ2xpZW50UmVjdCgpOwogICAgY29uc3Qgc3R5bGUgPSBnZXRDb21wdXRlZFN0eWxlKGVsKTsKICAgIHJldHVybiByZWN0LndpZHRoID4gMCAmJiByZWN0LmhlaWdodCA+IDAgJiYgc3R5bGUuZGlzcGxheSAhPT0gIm5vbmUiICYmIHN0eWxlLnZpc2liaWxpdHkgIT09ICJoaWRkZW4iOwogIH07CiAgY29uc3QgY29tcG9zZXJTZWxlY3RvcnMgPSBbCiAgICAicmljaC10ZXh0YXJlYSBkaXZbY29udGVudGVkaXRhYmxlPSd0cnVlJ10iLAogICAgImRpdi5xbC1lZGl0b3JbY29udGVudGVkaXRhYmxlPSd0cnVlJ10iLAogICAgImRpdlthcmlhLWxhYmVsKj0nRW50ZXIgYSBwcm9tcHQnXSIsCiAgICAiZGl2W2FyaWEtbGFiZWwqPSfovLjlhaXmj5DnpLonXSIsCiAgICAiZGl2W2NvbnRlbnRlZGl0YWJsZT0ndHJ1ZSddIiwKICAgICJ0ZXh0YXJlYSIKICBdOwogIGNvbnN0IHNlbmRTZWxlY3RvcnMgPSBbCiAgICAiYnV0dG9uW2FyaWEtbGFiZWwqPSdTZW5kIG1lc3NhZ2UnXSIsCiAgICAiYnV0dG9uW2FyaWEtbGFiZWwqPSdTZW5kJ10iLAogICAgImJ1dHRvblthcmlhLWxhYmVsKj0n5YKz6YCB6KiK5oGvJ10iLAogICAgImJ1dHRvblthcmlhLWxhYmVsKj0n5YKz6YCBJ10iLAogICAgImJ1dHRvblthcmlhLWxhYmVsKj0n6YCB5Ye6J10iLAogICAgImJ1dHRvbi5zZW5kLWJ1dHRvbiIKICBdOwogIGNvbnN0IGNvbXBvc2VyID0gY29tcG9zZXJTZWxlY3RvcnMubWFwKChzZWxlY3RvcikgPT4gZG9jdW1lbnQucXVlcnlTZWxlY3RvcihzZWxlY3RvcikpLmZpbmQodmlzaWJsZSk7CiAgY29uc3Qgc2VuZEJ1dHRvbiA9IHNlbmRTZWxlY3RvcnMubWFwKChzZWxlY3RvcikgPT4gZG9jdW1lbnQucXVlcnlTZWxlY3RvcihzZWxlY3RvcikpLmZpbmQodmlzaWJsZSkKICAgIHx8IEFycmF5LmZyb20oZG9jdW1lbnQucXVlcnlTZWxlY3RvckFsbCgiYnV0dG9uIikpLmZpbmQoKGJ1dHRvbikgPT4gdmlzaWJsZShidXR0b24pICYmIC9zZW5kfOWCs+mAgXzpgIHlh7ovaS50ZXN0KGAke2J1dHRvbi5nZXRBdHRyaWJ1dGUoImFyaWEtbGFiZWwiKSB8fCAiIn0gJHtidXR0b24uaW5uZXJUZXh0IHx8ICIifWApKTsKICByZXR1cm4gSlNPTi5zdHJpbmdpZnkoewogICAgb2s6IGd1YXJkRmFpbHVyZXMubGVuZ3RoID09PSAwICYmIEJvb2xlYW4oY29tcG9zZXIpLAogICAgbW9kZTogInByb2JlIiwKICAgIHJlYWRpbmVzczogY29tcG9zZXIgPyAiaW5wdXRfcmVhZHkiIDogImNvbXBvc2VyX21pc3NpbmciLAogICAgcmVhc29uOiBndWFyZEZhaWx1cmVzLmxlbmd0aCA/ICJndWFyZF9mYWlsZWQiIDogbnVsbCwKICAgIGd1YXJkX2ZhaWx1cmVzOiBndWFyZEZhaWx1cmVzLAogICAgZXhwZWN0ZWRfdGl0bGU6IGV4cGVjdGVkVGl0bGUsCiAgICBleHBlY3RlZF9hY2NvdW50OiBleHBlY3RlZEFjY291bnQsCiAgICBleHBlY3RlZF9wbGFuOiBleHBlY3RlZFBsYW4sCiAgICB0aXRsZTogZG9jdW1lbnQudGl0bGUsCiAgICB1cmw6IGxvY2F0aW9uLmhyZWYsCiAgICBoYXNDb21wb3NlcjogQm9vbGVhbihjb21wb3NlciksCiAgICBoYXNTZW5kQnV0dG9uOiBCb29sZWFuKHNlbmRCdXR0b24pLAogICAgYm9keVNhbXBsZTogYm9keVRleHQuc2xpY2UoLTUwMCkKICB9KTsKfSkoKQo='

JS_FILE=""
trap '[[ -n "$JS_FILE" && "$MATERIALIZE_PROBE_JS_TEST_ONLY" != "true" ]] && rm -f "$JS_FILE"' EXIT

usage() {
  cat <<'EOF'
Usage:
  bash scripts/review_gemini_chrome.sh probe
  bash scripts/review_gemini_chrome.sh --date YYYY-MM-DD --packet artifacts/external_review/YYYY-MM-DD/review_packet_YYYY-MM-DD.json
  bash scripts/review_gemini_chrome.sh collect --date YYYY-MM-DD --packet artifacts/external_review/YYYY-MM-DD/review_packet_YYYY-MM-DD.json

Environment:
  TOP10_GEMINI_URL_PART        Chrome tab URL marker. Default: current TOP10 Gemini conversation id.
  TOP10_EXTERNAL_REVIEW_OUTPUT_ROOT Existing canonical absolute sandbox directory for local probe evidence.
  TOP10_GEMINI_EXPECTED_TITLE  Optional visible title guard, e.g. 盤後選股檢討報告
  TOP10_GEMINI_EXPECTED_ACCOUNT Optional visible account guard, e.g. 風17 一年
  TOP10_GEMINI_EXPECTED_PLAN   Optional visible plan guard, e.g. Pro
  TOP10_GEMINI_BROWSER_APP     Browser app name. Default: Google Chrome
  TOP10_REVIEW_WAIT_SECONDS    Wait time after submit. Default: 45
  TOP10_GEMINI_TEST_PROMPT     Optional non-project prompt for smoke tests.
  TOP10_GEMINI_COLLECT_RESPONSE_CONTAINS Optional marker for collect mode.
EOF
}

python_bin() {
  local candidate="$PROJECT_DIR/.venv/bin/python"
  if [[ -x "$candidate" ]]; then
    printf '%s\n' "$candidate"
  else
    printf '%s\n' "python3"
  fi
}

verify_sendable_packet() {
  if [[ -n "$TEST_PROMPT" ]]; then
    return
  fi
  if [[ -z "$PACKET_FILE" ]]; then
    echo "send mode requires --packet so the exact payload can pass scripts/verify_external_review_packet.py" >&2
    exit 2
  fi
  if [[ "$URL_PART" == "gemini.google.com/app" || "$URL_PART" == "https://gemini.google.com/app" ]]; then
    echo "send mode requires TOP10_GEMINI_URL_PART to include the exact Gemini conversation id, not the broad gemini.google.com/app marker" >&2
    exit 2
  fi
  "$(python_bin)" "$PROJECT_DIR/scripts/verify_external_review_packet.py" --packet "$PACKET_FILE"
}

init_js_file() {
  if [[ -z "$JS_FILE" ]]; then
    if [[ -n "$OUTPUT_ROOT_OVERRIDE" ]]; then
      JS_FILE="$(mktemp "$OUT_DIR/.top10_gemini_probe.XXXXXX.js")"
    else
      JS_FILE="$(mktemp "${TMPDIR:-/tmp}/top10_gemini_review.XXXXXX")"
    fi
  fi
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    probe|send|collect)
      MODE="$1"
      shift
      ;;
    --date)
      DATE_TEXT="${2:-}"
      shift 2
      ;;
    --packet)
      PACKET_FILE="${2:-}"
      if [[ "$MODE" == "probe" ]]; then
        MODE="send"
      fi
      shift 2
      ;;
    --print-probe-config)
      PRINT_PROBE_CONFIG=true
      shift
      ;;
    --materialize-probe-js-test-only)
      MATERIALIZE_PROBE_JS_TEST_ONLY=true
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "unknown argument: $1" >&2
      usage
      exit 2
      ;;
  esac
done

if [[ "$PRINT_PROBE_CONFIG" == "true" ]]; then
  "$(python_bin)" -c 'import json
import sys

print(json.dumps({"mode": "probe_only", "review_packet_sent": False, "output_root": sys.argv[1]}))
' "$OUT_DIR"
  exit 0
fi

infer_date() {
  if [[ -n "$DATE_TEXT" ]]; then
    printf '%s\n' "$DATE_TEXT"
    return
  fi
  if [[ "$PACKET_FILE" =~ review_packet_([0-9]{4}-[0-9]{2}-[0-9]{2})\.json$ ]]; then
    printf '%s\n' "${BASH_REMATCH[1]}"
    return
  fi
  echo "send mode requires --date YYYY-MM-DD or a review_packet_YYYY-MM-DD.json path" >&2
  exit 2
}

read_prompt() {
  if [[ -n "$TEST_PROMPT" ]]; then
    printf '%s\n' "$TEST_PROMPT"
    return
  fi
  if [[ -z "$PACKET_FILE" ]]; then
    echo "send mode requires --packet; TOP10_REVIEW_PROMPT/TOP10_REVIEW_PROMPT_FILE direct send is disabled" >&2
    exit 2
  fi
  "$(python_bin)" -c 'import json
import re
import sys
from pathlib import Path

contract_path = Path(sys.argv[1])
packet_path = Path(sys.argv[2])
contract = contract_path.read_text(encoding="utf-8")
packet = json.loads(packet_path.read_text(encoding="utf-8"))
sendable_packet = {
    "packet_date": packet.get("packet_date"),
    "market": packet.get("market"),
    "market_overview": packet.get("market_overview"),
    "outcome_status": packet.get("outcome_status"),
    "recommendations": packet.get("recommendations"),
}

match = re.search(r"## Reviewer Prompt\b.*?```text\s+(.*?)\s+```", contract, flags=re.S)
if not match:
    raise SystemExit("Reviewer Prompt block not found in EXTERNAL_REVIEW_CONTRACT.md")
boundary = match.group(1).strip()
packet_date = packet.get("packet_date")

print(boundary)
print()
print(f"review_date={packet_date}, provider=gemini, market=TW。")
print("請用專業台股操盤手角度自由 review；請至少涵蓋：整體評分/信心、選股品質、主要優點、主要風險、可能誤判、強弱族群、隔日觀察重點、可回測研究假設。")
print("請優先回覆單一 JSON object，欄位名稱可以自然命名；如果資料不足，請明確寫出限制與需要人工判讀的地方。")
print("不要要求或推測內部演算法、權重、feature engineering、模型或未公開策略參數。")
print()
print("以下是已通過本地安全驗證的 review_packet 摘要，內容只取自 verified packet：")
print(json.dumps(sendable_packet, ensure_ascii=False, separators=(",", ":")))
' "$PROJECT_DIR/docs/architecture/EXTERNAL_REVIEW_CONTRACT.md" "$PACKET_FILE"
}

write_probe_js() {
  local expected_title_b64 expected_account_b64 expected_plan_b64
  expected_title_b64="$(printf '%s' "$EXPECTED_TITLE" | "$(python_bin)" -c 'import base64,sys; print(base64.b64encode(sys.stdin.buffer.read()).decode())')"
  expected_account_b64="$(printf '%s' "$EXPECTED_ACCOUNT" | "$(python_bin)" -c 'import base64,sys; print(base64.b64encode(sys.stdin.buffer.read()).decode())')"
  expected_plan_b64="$(printf '%s' "$EXPECTED_PLAN" | "$(python_bin)" -c 'import base64,sys; print(base64.b64encode(sys.stdin.buffer.read()).decode())')"
  if [[ -n "$OUTPUT_ROOT_OVERRIDE" ]]; then
    printf '%s' "$PROBE_JS_B64" | "$(python_bin)" -c 'import base64,sys; from pathlib import Path; text=base64.b64decode(sys.stdin.buffer.read()).decode("utf-8"); Path(sys.argv[1]).write_text(text.replace("__EXPECTED_TITLE_B64__",sys.argv[2]).replace("__EXPECTED_ACCOUNT_B64__",sys.argv[3]).replace("__EXPECTED_PLAN_B64__",sys.argv[4]),encoding="utf-8")' "$JS_FILE" "$expected_title_b64" "$expected_account_b64" "$expected_plan_b64"
    return
  fi
  cat > "$JS_FILE" <<'JS'
(() => {
  const decode = (value) => new TextDecoder("utf-8").decode(Uint8Array.from(atob(value), (char) => char.charCodeAt(0)));
  const expectedTitle = decode("__EXPECTED_TITLE_B64__");
  const expectedAccount = decode("__EXPECTED_ACCOUNT_B64__");
  const expectedPlan = decode("__EXPECTED_PLAN_B64__");
  const bodyText = document.body.innerText || "";
  const guardFailures = [];
  if (expectedTitle && !document.title.includes(expectedTitle) && !bodyText.includes(expectedTitle)) guardFailures.push("expected_title_not_visible");
  if (expectedAccount && !bodyText.includes(expectedAccount)) guardFailures.push("expected_account_not_visible");
  if (expectedPlan && !bodyText.includes(expectedPlan)) guardFailures.push("expected_plan_not_visible");
  const visible = (el) => {
    if (!el) return false;
    const rect = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    return rect.width > 0 && rect.height > 0 && style.display !== "none" && style.visibility !== "hidden";
  };
  const composerSelectors = [
    "rich-textarea div[contenteditable='true']",
    "div.ql-editor[contenteditable='true']",
    "div[aria-label*='Enter a prompt']",
    "div[aria-label*='輸入提示']",
    "div[contenteditable='true']",
    "textarea"
  ];
  const sendSelectors = [
    "button[aria-label*='Send message']",
    "button[aria-label*='Send']",
    "button[aria-label*='傳送訊息']",
    "button[aria-label*='傳送']",
    "button[aria-label*='送出']",
    "button.send-button"
  ];
  const composer = composerSelectors.map((selector) => document.querySelector(selector)).find(visible);
  const sendButton = sendSelectors.map((selector) => document.querySelector(selector)).find(visible)
    || Array.from(document.querySelectorAll("button")).find((button) => visible(button) && /send|傳送|送出/i.test(`${button.getAttribute("aria-label") || ""} ${button.innerText || ""}`));
  return JSON.stringify({
    ok: guardFailures.length === 0 && Boolean(composer),
    mode: "probe",
    readiness: composer ? "input_ready" : "composer_missing",
    reason: guardFailures.length ? "guard_failed" : null,
    guard_failures: guardFailures,
    expected_title: expectedTitle,
    expected_account: expectedAccount,
    expected_plan: expectedPlan,
    title: document.title,
    url: location.href,
    hasComposer: Boolean(composer),
    hasSendButton: Boolean(sendButton),
    bodySample: bodyText.slice(-500)
  });
})()
JS
  "$(python_bin)" -c 'import sys
from pathlib import Path

path = Path(sys.argv[1])
title, account, plan = sys.argv[2:]
text = path.read_text(encoding="utf-8")
text = text.replace("__EXPECTED_TITLE_B64__", title)
text = text.replace("__EXPECTED_ACCOUNT_B64__", account)
text = text.replace("__EXPECTED_PLAN_B64__", plan)
path.write_text(text, encoding="utf-8")
' "$JS_FILE" "$expected_title_b64" "$expected_account_b64" "$expected_plan_b64"
}

if [[ "$MATERIALIZE_PROBE_JS_TEST_ONLY" == "true" ]]; then
  if [[ -z "$OUTPUT_ROOT_OVERRIDE" ]]; then
    echo "--materialize-probe-js-test-only requires TOP10_EXTERNAL_REVIEW_OUTPUT_ROOT" >&2
    exit 64
  fi
  init_js_file
  write_probe_js
  "$(python_bin)" -c 'import hashlib,json,sys; from pathlib import Path; path=Path(sys.argv[1]); print(json.dumps({"mode":"probe_only","review_packet_sent":False,"js_file":str(path),"sha256":hashlib.sha256(path.read_bytes()).hexdigest()}))' "$JS_FILE"
  exit 0
fi

write_send_js() {
  local prompt_b64
  local expected_title_b64 expected_account_b64 expected_plan_b64
  prompt_b64="$(printf '%s' "$SEND_PROMPT" | "$(python_bin)" -c 'import base64,sys; print(base64.b64encode(sys.stdin.buffer.read()).decode())')"
  expected_title_b64="$(printf '%s' "$EXPECTED_TITLE" | "$(python_bin)" -c 'import base64,sys; print(base64.b64encode(sys.stdin.buffer.read()).decode())')"
  expected_account_b64="$(printf '%s' "$EXPECTED_ACCOUNT" | "$(python_bin)" -c 'import base64,sys; print(base64.b64encode(sys.stdin.buffer.read()).decode())')"
  expected_plan_b64="$(printf '%s' "$EXPECTED_PLAN" | "$(python_bin)" -c 'import base64,sys; print(base64.b64encode(sys.stdin.buffer.read()).decode())')"
  cat > "$JS_FILE" <<JS
(() => {
  const prompt = new TextDecoder("utf-8").decode(Uint8Array.from(atob("$prompt_b64"), (char) => char.charCodeAt(0)));
  const decode = (value) => new TextDecoder("utf-8").decode(Uint8Array.from(atob(value), (char) => char.charCodeAt(0)));
  const expectedTitle = decode("$expected_title_b64");
  const expectedAccount = decode("$expected_account_b64");
  const expectedPlan = decode("$expected_plan_b64");
  const bodyText = document.body.innerText || "";
  const guardFailures = [];
  if (expectedTitle && !document.title.includes(expectedTitle) && !bodyText.includes(expectedTitle)) guardFailures.push("expected_title_not_visible");
  if (expectedAccount && !bodyText.includes(expectedAccount)) guardFailures.push("expected_account_not_visible");
  if (expectedPlan && !bodyText.includes(expectedPlan)) guardFailures.push("expected_plan_not_visible");
  if (guardFailures.length) {
    return JSON.stringify({
      ok: false,
      mode: "fill",
      reason: "guard_failed",
      guard_failures: guardFailures,
      title: document.title,
      url: location.href,
      bodySample: bodyText.slice(-500)
    });
  }
  const visible = (el) => {
    if (!el) return false;
    const rect = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    return rect.width > 0 && rect.height > 0 && style.display !== "none" && style.visibility !== "hidden";
  };
  const textOf = (el) => (el.innerText || el.textContent || "").replace(/\\s+/g, " ").trim();
  const composerSelectors = [
    "rich-textarea div[contenteditable='true']",
    "div.ql-editor[contenteditable='true']",
    "div[aria-label*='Enter a prompt']",
    "div[aria-label*='輸入提示']",
    "div[contenteditable='true']",
    "textarea"
  ];

  const composer = composerSelectors.map((selector) => document.querySelector(selector)).find(visible);
  if (!composer) {
    return JSON.stringify({ ok: false, mode: "fill", reason: "composer_not_found", title: document.title, url: location.href });
  }

  composer.focus();
  if (composer.tagName === "TEXTAREA" || composer.tagName === "INPUT") {
    composer.value = prompt;
  } else {
    composer.replaceChildren(document.createTextNode(prompt));
    composer.classList.remove("ql-blank");
  }
  composer.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: prompt }));
  composer.dispatchEvent(new Event("change", { bubbles: true }));

  return JSON.stringify({
    ok: true,
    mode: "fill",
    title: document.title,
    url: location.href,
    promptChars: prompt.length,
    composerText: textOf(composer).slice(0, 200)
  });
})()
JS
}

write_submit_js() {
  {
    if [[ "${1:-}" == "verify" ]]; then printf '%s\n' '/* TOP10_VERIFY_DRAFT */'; fi
    cat <<'JS'
(() => {
  const visible = (el) => {
    if (!el) return false;
    const rect = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    return rect.width > 0 && rect.height > 0 && style.display !== "none" && style.visibility !== "hidden";
  };
  const sendSelectors = [
    "button[aria-label*='Send message']",
    "button[aria-label*='Send']",
    "button[aria-label*='Submit']",
    "button[aria-label*='傳送訊息']",
    "button[aria-label*='傳送']",
    "button[aria-label*='送出']",
    "button[aria-label*='提交']",
    "button.send-button"
  ];
  const isStopButton = (button) => /stop|停止/i.test(`${button.getAttribute("aria-label") || ""} ${button.innerText || ""}`);
  const isSendable = (button) => visible(button) && !button.disabled
    && button.getAttribute("aria-disabled") !== "true" && !isStopButton(button);
  const visibleButtons = Array.from(document.querySelectorAll("button")).filter(visible);
  const selectorSendButton = sendSelectors
    .map((selector) => document.querySelector(selector))
    .find(isSendable);
  const fallbackSendButton = [...visibleButtons]
    .reverse()
    .find((button) => isSendable(button)
      && /send|submit|傳送|送出|提交/i.test(`${button.getAttribute("aria-label") || ""} ${button.innerText || ""}`));
  const ariaSendButton = [...visibleButtons]
    .reverse()
    .find((button) => isSendable(button)
      && String(button.getAttribute("aria-label") || "").includes("傳送訊息"));
  const sendButton = selectorSendButton || fallbackSendButton || ariaSendButton;
  if (!sendButton) {
    return JSON.stringify({
      ok: false,
      mode: "submit",
      reason: "send_button_not_found",
      title: document.title,
      url: location.href,
      visible_buttons: visibleButtons
        .slice(-12)
        .map((button) => ({
          text: (button.innerText || button.textContent || "").trim(),
          aria: button.getAttribute("aria-label"),
          disabled: button.disabled
        }))
    });
  }
  if (g.verify_draft) return JSON.stringify({ok: true, mode: "verify_draft"});
  try {
    sendButton.dispatchEvent(new PointerEvent("pointerdown", {bubbles: true, cancelable: true, pointerType: "mouse"}));
    sendButton.dispatchEvent(new MouseEvent("mousedown", {bubbles: true, cancelable: true}));
    sendButton.dispatchEvent(new MouseEvent("mouseup", {bubbles: true, cancelable: true}));
  } catch (_err) {}
  sendButton.click();
  return JSON.stringify({
    ok: true,
    mode: "submit",
    submitted: true,
    aria: sendButton.getAttribute("aria-label"),
    text: (sendButton.innerText || sendButton.textContent || "").trim(),
    title: document.title,
    url: location.href
  });
})()
JS
  } > "$JS_FILE"
}

write_collect_js() {
  local collect_contains_b64 collect_date="${1:-}"
  if [[ -n "$TEST_PROMPT" ]]; then collect_date=""; fi
  collect_contains_b64="$(printf '%s' "$COLLECT_RESPONSE_CONTAINS" | "$(python_bin)" -c 'import base64,sys; print(base64.b64encode(sys.stdin.buffer.read()).decode())')"
  cat > "$JS_FILE" <<'JS'
(() => {
  const textOf = (el) => (el.innerText || el.textContent || "").trim();
  const decode = (value) => new TextDecoder("utf-8").decode(Uint8Array.from(atob(value), (char) => char.charCodeAt(0)));
  const collectContains = decode("__COLLECT_RESPONSE_CONTAINS_B64__");
  const reviewDate = "__TOP10_REVIEW_DATE__";
  const bodyText = document.body.innerText || "";
  const bodyTail = bodyText.slice(-12000);
  const userSaidMarker = String.fromCharCode(20320, 35498, 20102);
  const geminiSaidMarker = "Gemini " + String.fromCharCode(35498, 20102);
  const geminiDisclaimerMarker = "Gemini " + String.fromCharCode(26159) + " AI";
  const cleanResponse = (text) => {
    let response = (text || "").trim();
    for (const marker of ["\n\nFlash", "\nFlash", "\n\n" + geminiDisclaimerMarker, "\n" + geminiDisclaimerMarker]) {
      const index = response.indexOf(marker);
      if (index >= 0) {
        response = response.slice(0, index).trim();
      }
    }
    if (response === "Flash" || response.startsWith("你停止了這則回覆") || response.startsWith("You stopped this response")) {
      return "";
    }
    // 新版 transcript 尾端的模型選單不是 assistant 回答。
    return response.replace(/\s+(?:New\s+)?Hydrogen\s*$/, "").trim();
  };
  const transcriptResponses = bodyText.split(userSaidMarker).slice(1).map((segment) => {
    if (!segment.includes(geminiSaidMarker)) {
      return "";
    }
    return cleanResponse(segment.split(geminiSaidMarker).pop());
  }).filter(Boolean);
  const reviewTurn = reviewDate
    ? bodyText.split(userSaidMarker).slice(1).map((segment) => {
        const boundary = segment.indexOf(geminiSaidMarker);
        const user = boundary < 0 ? segment : segment.slice(0, boundary);
        const packetDate = user.match(/"packet_date"\s*:\s*"(\d{4}-\d{2}-\d{2})"/)?.[1];
        if (!user.includes(`review_date=${reviewDate}, provider=gemini, market=TW`) || packetDate !== reviewDate) return null;
        return { response: boundary < 0 ? "" : cleanResponse(segment.slice(boundary + geminiSaidMarker.length)) };
      }).filter(Boolean).pop()
    : null;
  const responseSelectors = [
    "model-response",
    "[data-test-id='response']",
    "[data-testid='response']",
    ".model-response-text",
    ".response-container",
    ".markdown",
    "message-content"
  ];
  const responseNodes = responseSelectors.flatMap((selector) => Array.from(document.querySelectorAll(selector)));
  const visibleResponses = responseNodes
    .filter((node, index, nodes) => nodes.indexOf(node) === index)
    .filter((node) => {
      const rect = node.getBoundingClientRect();
      const style = getComputedStyle(node);
      return rect.width > 0 && rect.height > 0 && style.display !== "none" && style.visibility !== "hidden";
    })
    .map((node) => textOf(node))
    .filter((text) => text.length > 40);
  const cleanVisibleResponses = visibleResponses.map(cleanResponse).filter(Boolean);
  const matchingTranscriptResponse = collectContains
    ? transcriptResponses.filter((text) => text.includes(collectContains)).pop() || ""
    : "";
  const matchingVisibleResponse = collectContains
    ? cleanVisibleResponses.filter((text) => text.includes(collectContains)).pop() || ""
    : "";
  const latestTranscriptResponse = collectContains
    ? matchingTranscriptResponse
    : transcriptResponses[transcriptResponses.length - 1] || "";
  const lastAssistant = visibleResponses[visibleResponses.length - 1] || "";
  const response = reviewTurn?.response || "";
  const rawResponse = reviewDate
    ? (!collectContains || response.includes(collectContains) ? response : "")
    : latestTranscriptResponse || matchingVisibleResponse || (collectContains ? "" : cleanResponse(lastAssistant));
  return JSON.stringify({
    ok: Boolean(rawResponse),
    mode: "collect",
    title: document.title,
    url: location.href,
    assistant_count: visibleResponses.length,
    transcript_response_count: transcriptResponses.length,
    collect_response_contains: collectContains,
    transcript_response_chars: latestTranscriptResponse.length,
    raw_response: rawResponse,
    body_tail: bodyTail
  });
})()
JS
  "$(python_bin)" -c 'import re
import sys
from pathlib import Path

path = Path(sys.argv[1])
collect_contains, collect_date = sys.argv[2:]
if collect_date and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", collect_date):
    raise SystemExit("invalid review date")
text = path.read_text(encoding="utf-8")
text = text.replace("__COLLECT_RESPONSE_CONTAINS_B64__", collect_contains)
text = text.replace("__TOP10_REVIEW_DATE__", collect_date)
path.write_text(text, encoding="utf-8")
' "$JS_FILE" "$collect_contains_b64" "$collect_date"
}

run_probe_js() {
  wrap_identity_js || return $?
  # 喚醒事件先返回，避免在同一 AppleEvent 內等待冷分頁恢復。
  "$(python_bin)" -c 'import json
import re
import subprocess
import sys
import time

browser, target, js_file = sys.argv[1:]
target = target if target.startswith("https://") else "https://" + target
phase, window_id, tab_id = "activate", "", ""
header = '"'"''"'"''"'"'on run argv
set browserName to item 1 of argv
set targetURL to item 2 of argv
using terms from application "Google Chrome"
tell application browserName
if not running then error "Gemini browser is not running"
'"'"''"'"''"'"'
footer = '"'"''"'"''"'"'end tell
end using terms from
end run
'"'"''"'"''"'"'
activate = '"'"''"'"''"'"'-- phase: activate
set matches to 0
repeat with w in windows
repeat with t in tabs of w
if URL of t is targetURL then
set matches to matches + 1
set selectedWindow to id of w
set selectedTab to id of t
end if
end repeat
end repeat
if matches is not 1 then error "Gemini exact target missing or ambiguous"
set w to window id selectedWindow
repeat with tabIndex from 1 to count of tabs of w
if id of tab tabIndex of w is selectedTab then set active tab index of w to tabIndex
end repeat
set index of w to 1
activate
-- Chrome 字典中的 tab 是分頁 class，不是字元分隔符。
return (selectedWindow as text) & "|" & (selectedTab as text)
'"'"''"'"''"'"'
selected = '"'"''"'"''"'"'set w to window id (item 3 of argv as integer)
set t to first tab of w whose id is (item 4 of argv as integer)
if URL of t is not targetURL then error "Gemini target URL changed"
'"'"''"'"''"'"'
ready = '"'"'-- phase: ready\n'"'"' + selected + '"'"'return loading of t\n'"'"'
execute = '"'"''"'"''"'"'-- phase: execute
'"'"''"'"''"'"' + selected + '"'"''"'"''"'"'if loading of t then error "Gemini target is still loading"
set jsSource to (read (POSIX file (item 5 of argv)) as «class utf8»)
return execute t javascript jsSource
'"'"''"'"''"'"'

def event(source, timeout):
    # 所有可變值經 argv 傳遞，不拼入 AppleScript 原始碼。
    result = subprocess.run(
        ["osascript", "-", browser, target, window_id, tab_id, js_file],
        input=header + source + footer, text=True, capture_output=True,
        timeout=timeout, check=False,
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "osascript failed")
    return result.stdout.strip()

try:
    if not re.fullmatch(r"https://gemini\.google\.com/app/[^/?#]+(?:[?#].*)?", target):
        raise ValueError("Gemini probe requires an exact conversation URL")
    identity = event(activate, 10).split("|")
    if len(identity) != 2 or not all(value.isdecimal() for value in identity):
        raise ValueError("Invalid Gemini window/tab identity")
    window_id, tab_id = identity
    phase = "ready"
    deadline = time.monotonic() + 15
    settled = 0
    while settled < 2:
        # 連續兩次未 loading，讓 activate 返回後的非同步喚醒有機會開始。
        time.sleep(0.25)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Gemini loading deadline exceeded")
        loading = event(ready, remaining)
        if loading not in {"true", "false"}:
            raise ValueError("Invalid Gemini loading state")
        settled = settled + 1 if loading == "false" else 0
    phase = "execute"
    payload = json.loads(event(execute, 10))
    if not isinstance(payload, dict):
        raise ValueError("Invalid Gemini probe payload")
except (RuntimeError, ValueError, OSError, subprocess.TimeoutExpired) as exc:
    error = str(exc)
    timed_out = isinstance(exc, (TimeoutError, subprocess.TimeoutExpired)) or "-1712" in error
    payload = {"ok": False, "reason": "probe_timeout" if timed_out else "probe_command_failed", "error": error}
    print(error, file=sys.stderr)
payload.update(phase=phase, window_id=window_id or None, tab_id=tab_id or None)
print(json.dumps(payload, ensure_ascii=False))
' "$BROWSER_APP" "$URL_PART" "$JS_FILE"
}

# 每次 AppleScript 操作先核唯一對話與登入身分；不從正文猜帳號。
wrap_identity_js() {
  local expected_account expected_title expected_prompt=""
  if [[ "$AS_PROVIDER" == chatgpt ]]; then
    expected_account="${TOP10_CHATGPT_EXPECTED_ACCOUNT:-}"; expected_title="${TOP10_CHATGPT_EXPECTED_TITLE:-}"
  else
    expected_account="${TOP10_GEMINI_EXPECTED_ACCOUNT:-}"; expected_title="${TOP10_GEMINI_EXPECTED_TITLE:-}"
  fi
  [[ -n "$expected_account" ]] || { echo "expected_account_required" >&2; return 64; }
  if grep -Eq 'sendButton\.click\(\)|^/\* TOP10_VERIFY_DRAFT \*/' "$JS_FILE"; then expected_prompt="$SEND_PROMPT"; fi
  "$(python_bin)" -c 'import json,re,sys
from pathlib import Path
path=Path(sys.argv[1]);body=path.read_text()
if body.startswith('"'"'/* TOP10_AS_IDENTITY */'"'"'):raise SystemExit(0)
verify_draft = body.startswith("/* TOP10_VERIFY_DRAFT */")
compare_draft = verify_draft or "sendButton.click()" in body
provider,url,account,title,prompt=sys.argv[2:]
if not url.startswith('"'"'https://'"'"'):url='"'"'https://'"'"'+url
values=json.dumps(dict(provider=provider,url=url,account=account,title=title,prompt=prompt,verify_draft=verify_draft,compare_draft=compare_draft),ensure_ascii=False)
body=body.replace('"'"'!bodyText.includes(expectedAccount)'"'"','"'"'identity !== expectedAccount'"'"')
body=body.replace('"'"'!document.title.includes(expectedTitle) && !bodyText.includes(expectedTitle)'"'"','"'"'document.title !== expectedTitle'"'"')
prefix='"'"''"'"''"'"'/* TOP10_AS_IDENTITY */
(() => {
 const g=__VALUES__;
 const reject=reason=>JSON.stringify({ok:false,guard_blocked:true,reason});
 const visible=e=>{const r=e.getBoundingClientRect();const s=getComputedStyle(e);return r.width>0&&r.height>0&&s.display!=='"'"'none'"'"'&&s.visibility!=='"'"'hidden'"'"';};
 if(location.href!==g.url)return reject('"'"'conversation_url_changed'"'"');
 if(g.title&&document.title!==g.title)return reject('"'"'expected_title_mismatch'"'"');
 let identity;
 if(g.provider==='"'"'gemini'"'"'){
  const links=[...document.querySelectorAll('"'"'a[href]'"'"')].filter(e=>{try{const u=new URL(e.href);return visible(e)&&u.origin==='"'"'https://accounts.google.com'"'"'&&u.pathname==='"'"'/SignOutOptions'"'"';}catch{return false;}});
  if(links.length!==1)return reject('"'"'account_identity_missing_or_ambiguous'"'"');
  const emails=(links[0].getAttribute('"'"'aria-label'"'"')||links[0].innerText||'"'"''"'"').match(/[^\\s@()]+@[^\\s@()]+\\.[^\\s@()]+/g)||[];
  if(emails.length!==1)return reject('"'"'account_identity_missing_or_ambiguous'"'"');
  identity=emails[0];
 }else{
  const items=[...document.querySelectorAll('"'"'[role=menuitem]'"'"')].filter(visible).map(e=>e.innerText.replace(/\\s+/g,'"'"' '"'"').trim()).filter(s=>/\\S.+ (Free|Go|Plus|Pro|Business|Enterprise|Team)$/.test(s));
  if(items.length===0){
   const buttons=[...document.querySelectorAll('"'"'button[aria-label]'"'"')].filter(e=>visible(e)&&['"'"'開啟個人檔案選單'"'"','"'"'Open profile menu'"'"'].includes(e.getAttribute('"'"'aria-label'"'"')));
   if(buttons.length!==1||buttons[0].getAttribute('"'"'aria-expanded'"'"')==='"'"'true'"'"')return reject('"'"'account_identity_missing_or_ambiguous'"'"');
   buttons[0].dispatchEvent(new PointerEvent('"'"'pointerdown'"'"',{bubbles:true,button:0,pointerType:'"'"'mouse'"'"'}));
   return JSON.stringify({ok:false,guard_pending:true,reason:'"'"'identity_menu_pending'"'"'});
  }
  if(items.length!==1)return reject('"'"'account_identity_missing_or_ambiguous'"'"');
  identity=items[0];
 }
 if(identity!==g.account)return reject('"'"'account_identity_mismatch'"'"');
 if(g.provider==='"'"'chatgpt'"'"')for(const menu of document.querySelectorAll('"'"'[role=menu]'"'"'))if(visible(menu))menu.dispatchEvent(new KeyboardEvent('"'"'keydown'"'"',{key:'"'"'Escape'"'"',code:'"'"'Escape'"'"',bubbles:true}));
 if(g.compare_draft){
  const editors=[...document.querySelectorAll('"'"'[contenteditable=true],textarea'"'"')].filter(visible);
  if(editors.length!==1||String(editors[0].value??editors[0].innerText).replace(/\\r\\n/g,'"'"'\\n'"'"')!==g.prompt.replace(/\\r\\n/g,'"'"'\\n'"'"'))return reject('"'"'composer_full_text_mismatch'"'"');
 }
 const value=__BODY__;
 const result=JSON.parse(value);result.account_identity=identity;result.guards_verified=true;
 return JSON.stringify(result);
})()
'"'"''"'"''"'"'
parts = {"VALUES": values, "BODY": body.rstrip().rstrip(";")}
prefix = re.sub(r"__(VALUES|BODY)__", lambda match: parts[match[1]], prefix)
path.write_text(prefix)
' "$JS_FILE" "$AS_PROVIDER" "$URL_PART" "$expected_account" "$expected_title" "$expected_prompt"
}

run_chrome_js() {
  wrap_identity_js || return $?
  local result pending
  result="$(run_chrome_js_once)" || return $?
  pending="$(printf '%s' "$result" | "$(python_bin)" -c 'import json,sys; print("1" if json.load(sys.stdin).get("guard_pending") is True else "0")')" || return 64
  # 僅重取已在 payload 前返回的帳號選單；結果未知不重放。
  if [[ "$pending" == 1 ]]; then result="$(run_chrome_js_once)" || return $?; fi
  printf '%s' "$result" | "$(python_bin)" -c 'import json,sys; d=json.load(sys.stdin); raise SystemExit(64 if d.get("guard_blocked") or d.get("guard_pending") else 0)' || { printf '%s\n' "$result" >&2; return 64; }
  printf '%s\n' "$result"
}

run_chrome_js_once() {
  osascript \
    -e 'set jsSource to read POSIX file "'"$JS_FILE"'" as «class utf8»' \
    -e 'tell application "'"$BROWSER_APP"'"' \
    -e 'set targetURLPart to "'"$URL_PART"'"' \
    -e 'repeat with windowIndex from 1 to count of windows' \
    -e 'set w to window windowIndex' \
    -e 'repeat with tabIndex from 1 to count of tabs of w' \
    -e 'set t to tab tabIndex of w' \
    -e 'set tabUrl to URL of t' \
    -e 'if tabUrl contains targetURLPart then' \
    -e 'set active tab index of w to tabIndex' \
    -e 'set index of w to 1' \
    -e 'return execute t javascript jsSource' \
    -e 'end if' \
    -e 'end repeat' \
    -e 'end repeat' \
    -e 'error "Gemini review tab not found"' \
    -e 'end tell'
}

write_evidence() {
  local kind="$1"
  local payload="$2"
  local stamp
  stamp="$(date +"%Y%m%d_%H%M%S")"
  local path="$OUT_DIR/gemini_${kind}_${stamp}.json"
  "$(python_bin)" -c 'import json
import sys

path, raw = sys.argv[1:]
try:
    payload = json.loads(raw)
except Exception:
    payload = {"ok": False, "reason": "invalid_json", "raw": raw[-4000:]}

with open(path, "w", encoding="utf-8") as file:
    json.dump(payload, file, ensure_ascii=False, indent=2)
    file.write("\n")

print(path)
' "$path" "$payload"
}

require_payload_ok() {
  local kind="$1"
  local payload="$2"
  "$(python_bin)" -c 'import json
import sys

kind, raw = sys.argv[1:]
try:
    payload = json.loads(raw)
except Exception as exc:
    print(f"{kind}: invalid JSON payload: {exc}", file=sys.stderr)
    raise SystemExit(1)

if payload.get("ok") is not True:
    print(f"{kind}: failed: {json.dumps(payload, ensure_ascii=False)}", file=sys.stderr)
    raise SystemExit(1)
' "$kind" "$payload"
}

store_gemini_response() {
  local date_text="$1"
  local payload="$2"
  local review_dir="$OUT_DIR/$date_text"
  mkdir -p "$review_dir"
  if [[ -n "$TEST_PROMPT" ]]; then
    local smoke_path="$review_dir/gemini_smoke_${date_text}.json"
    "$(python_bin)" -c 'import json
import sys
from pathlib import Path

payload_raw, smoke_path_raw = sys.argv[1:]
try:
    payload = json.loads(payload_raw)
except Exception as exc:
    payload = {"ok": False, "reason": "invalid_collect_payload", "error": str(exc), "raw": payload_raw}

path = Path(smoke_path_raw)
path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(f"smoke={path}")
' "$payload" "$smoke_path"
    return
  fi
  local raw_path="$review_dir/gemini_raw_${date_text}.txt"
  local response_path="$review_dir/gemini_response_${date_text}.json"
  local status_path="$review_dir/gemini_collect_status_${date_text}.json"
  "$(python_bin)" -c 'import json
import sys
from pathlib import Path

payload_raw, raw_path_raw, response_path_raw, status_path_raw = sys.argv[1:]
raw_path = Path(raw_path_raw)
response_path = Path(response_path_raw)
status_path = Path(status_path_raw)

try:
    payload = json.loads(payload_raw)
except Exception as exc:
    payload = {"ok": False, "reason": "invalid_collect_payload", "error": str(exc), "raw": payload_raw}

raw_response = str(payload.get("raw_response") or "").strip()
if not raw_response and payload.get("body_tail"):
    raw_response = str(payload.get("body_tail") or "").strip()
raw_path.write_text(raw_response + ("\n" if raw_response else ""), encoding="utf-8")

status = {
    "ok": False,
    "raw_path": str(raw_path),
    "response_path": str(response_path),
    "reason": "raw_saved_pending_normalize",
    "assistant_count": payload.get("assistant_count"),
    "raw_chars": len(raw_response),
}
status_path.write_text(json.dumps(status, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(json.dumps(status, ensure_ascii=False))
' "$payload" "$raw_path" "$response_path" "$status_path"

  if ! "$(python_bin)" - "$status_path" "$raw_path" <<'PY'
import json
import sys
from pathlib import Path

status_path = Path(sys.argv[1])
raw_path = Path(sys.argv[2])
status = json.loads(status_path.read_text(encoding="utf-8"))
raw = raw_path.read_text(encoding="utf-8").strip()
is_smoke = "top10-browser" in raw or '"marker"' in raw
if len(raw) >= 500 and not is_smoke:
    raise SystemExit(0)
status["ok"] = False
status["reason"] = "formal_raw_too_short_or_smoke"
status["min_raw_chars"] = 500
status["smoke_marker_detected"] = is_smoke
status_path.write_text(json.dumps(status, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
raise SystemExit(1)
PY
  then
    printf 'raw=%s\nresponse=%s\nstatus=%s\n' "$raw_path" "$response_path" "$status_path"
    return 1
  fi

  if "$(python_bin)" "$PROJECT_DIR/scripts/normalize_external_review_response.py" \
    --provider gemini \
    --date "$date_text" \
    --raw "$raw_path" \
    --packet "$PACKET_FILE" \
    --out "$response_path"; then
    "$(python_bin)" -c 'import json
import sys
from pathlib import Path

path = Path(sys.argv[1])
status = json.loads(path.read_text(encoding="utf-8"))
status["reason"] = "normalized_pending_contract"
path.write_text(json.dumps(status, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
' "$status_path"
  else
    "$(python_bin)" -c 'import json
import sys
from pathlib import Path

path = Path(sys.argv[1])
status = json.loads(path.read_text(encoding="utf-8"))
status["ok"] = False
status["reason"] = "normalize_failed"
path.write_text(json.dumps(status, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
' "$status_path"
    printf 'raw=%s\nresponse=%s\nstatus=%s\n' "$raw_path" "$response_path" "$status_path"
    return 1
  fi

  if "$(python_bin)" "$PROJECT_DIR/scripts/verify_external_review_contract.py" "$response_path"; then
    "$(python_bin)" -c 'import json
import sys
from pathlib import Path

path = Path(sys.argv[1])
status = json.loads(path.read_text(encoding="utf-8"))
status["ok"] = True
status["reason"] = "normalized_contract_ok"
path.write_text(json.dumps(status, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
' "$status_path"
  else
    "$(python_bin)" -c 'import json
import sys
from pathlib import Path

path = Path(sys.argv[1])
status = json.loads(path.read_text(encoding="utf-8"))
status["ok"] = False
status["reason"] = "contract_failed"
path.write_text(json.dumps(status, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
' "$status_path"
    printf 'raw=%s\nresponse=%s\nstatus=%s\n' "$raw_path" "$response_path" "$status_path"
    return 1
  fi
  printf 'raw=%s\nresponse=%s\nstatus=%s\n' "$raw_path" "$response_path" "$status_path"
}

# 沿既有 collect status 保留送出未明狀態；不新增另一套紀錄庫。
refuse_existing_submit() {
  local current="$OUT_DIR/$date_text/${AS_PROVIDER}_collect_status_${date_text}.json"
  local canonical="$PROJECT_DIR/artifacts/external_review/$date_text/${AS_PROVIDER}_collect_status_${date_text}.json"
  if [[ -e "$current" || -e "$canonical" ]]; then
    echo "existing_attempt_or_response: collect only; do not resend" >&2
    return 75
  fi
}
reserve_submit() {
  mkdir -p "$OUT_DIR/$date_text"
  "$(python_bin)" -c 'import json,sys; from pathlib import Path; p=Path(sys.argv[1]); f=p.open("x"); json.dump({"ok":False,"submit_pending":True,"review_date":sys.argv[2],"reason":"OUTCOME_UNKNOWN_COLLECT_ONLY"},f); f.close()' "$OUT_DIR/$date_text/${AS_PROVIDER}_collect_status_${date_text}.json" "$date_text"
}

case "$MODE" in
  probe)
    init_js_file
    write_probe_js
    result="$(run_probe_js)"
    evidence_path="$(write_evidence probe "$result")"
    printf '%s\n' "$result"
    printf 'evidence=%s\n' "$evidence_path"
    require_payload_ok probe "$result"
    ;;
  send)
    date_text="$(infer_date)"
    verify_sendable_packet
    refuse_existing_submit
    SEND_PROMPT="$(read_prompt)"
    init_js_file
    write_send_js
    result="$(run_chrome_js)"
    evidence_path="$(write_evidence fill "$result")"
    printf '%s\n' "$result"
    printf 'evidence=%s\n' "$evidence_path"
    require_payload_ok fill "$result"
    sleep 1
    # 先唯讀核對瀏覽器穩定後的草稿，實際送出前仍由同一守衛重核。
    write_submit_js verify
    draft_result="$(run_chrome_js)"
    printf 'draft_evidence=%s\n' "$(write_evidence draft "$draft_result")"
    "$(python_bin)" -c 'import json,sys; d=json.loads(sys.argv[1]); raise SystemExit(0 if d.get("mode") == "verify_draft" and d.get("guards_verified") is True else 1)' "$draft_result"
    reserve_submit
    write_submit_js
    submit_result="$(run_chrome_js)"
    submit_path="$(write_evidence submit "$submit_result")"
    printf '%s\n' "$submit_result"
    printf 'submit_evidence=%s\n' "$submit_path"
    require_payload_ok submit "$submit_result"
    sleep "$WAIT_SECONDS"
    write_collect_js "$date_text"
    collect_result="$(run_chrome_js)"
    collect_path="$(write_evidence collect "$collect_result")"
    printf '%s\n' "$collect_result"
    printf 'collect_evidence=%s\n' "$collect_path"
    require_payload_ok collect "$collect_result"
    store_gemini_response "$date_text" "$collect_result"
    ;;
  collect)
    date_text="$(infer_date)"
    verify_sendable_packet
    init_js_file
    write_collect_js "$date_text"
    collect_result="$(run_chrome_js)"
    collect_path="$(write_evidence collect "$collect_result")"
    printf '%s\n' "$collect_result"
    printf 'collect_evidence=%s\n' "$collect_path"
    require_payload_ok collect "$collect_result"
    store_gemini_response "$date_text" "$collect_result"
    ;;
  -h|--help|help)
    usage
    ;;
  *)
    usage >&2
    exit 2
    ;;
esac
