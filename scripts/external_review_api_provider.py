#!/usr/bin/env python3
"""External review API provider adapter.

正式排程使用 Claude Code 與 Google Antigravity CLI；測試模式只產生合法 raw reviewer JSON，
用來驗證 host runner、normalizer、summary 與 harness event 是否已打通。
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from external_review_provider_contract import (
    CLAUDE_REVIEW_MODEL, GEMINI_CLI_REVIEW_MODEL, SUPPORTED_REVIEW_PROVIDERS, gemini_cli_review_payload,
)
from rewrite_clawd_publish_message_llm import DEFAULT_ENV_FILE, load_env_file, split_values
from verify_external_review_packet import validate_packet


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_VERSION = "external-review.v1"
MAX_REVIEW_OUTPUT_TOKENS = 8192
GEMINI_REVIEW_MODEL = "gemini-3.5-flash-lite"
GEMINI_MAX_OUTPUT_TOKENS = 6144
PROVIDERS = SUPPORTED_REVIEW_PROVIDERS
CLI_REVIEW_TIMEOUT_SECONDS = 600
GEMINI_PRINT_TIMEOUT = "570s"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run external review through official provider APIs.")
    parser.add_argument("--provider", required=True, choices=PROVIDERS)
    parser.add_argument("--date", required=True)
    parser.add_argument("--packet", required=True, type=Path)
    parser.add_argument("--packet-sha256", help="與共用送件封包核對的 SHA-256")
    parser.add_argument("--artifacts-dir", default=Path("artifacts/external_review"), type=Path)
    parser.add_argument("--gemini-cli", action="store_true", help="Gemini 使用已登入的 Antigravity CLI")
    parser.add_argument("--dry-run", action="store_true", help="不外送，產生可驗證的 reviewer 測試回覆")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.gemini_cli and args.provider != "gemini":
        print("GEMINI_CLI_REQUIRES_GEMINI_PROVIDER", file=sys.stderr)
        return 1
    transport = "claude_cli" if args.provider == "claude" else "api"
    if args.gemini_cli:
        transport = "agy_cli"
    packet_path = resolve_project_path(args.packet)
    artifacts_dir = resolve_project_path(args.artifacts_dir)
    packet_bytes = packet_path.read_bytes()
    packet_identity = hashlib.sha256(packet_bytes).hexdigest()
    if args.packet_sha256 and packet_identity != args.packet_sha256:
        print("EXTERNAL_REVIEW_PACKET_IDENTITY_MISMATCH", file=sys.stderr)
        return 1
    packet = json.loads(packet_bytes)
    if args.packet_sha256 or transport in {"claude_cli", "agy_cli"}:
        if validate_packet(packet) or packet.get("packet_date") != args.date:
            print("EXTERNAL_REVIEW_PACKET_NOT_SENDABLE", file=sys.stderr)
            return 1
    review_dir = artifacts_dir / args.date
    review_dir.mkdir(parents=True, exist_ok=True)

    raw_path = review_dir / f"{args.provider}_raw_{args.date}.txt"
    status_path = review_dir / f"{args.provider}_collect_status_{args.date}.json"
    full_response_path = review_dir / f"{args.provider}_api_response_{args.date}.json"

    started_at = datetime.now(timezone.utc).isoformat()
    status: dict[str, Any] = {
        "schema_version": "external-review-api-provider-status.v1",
        "generated_at": started_at,
        "provider": args.provider,
        "review_date": args.date,
        "provider_mode": transport,
        "dry_run": bool(args.dry_run),
        "packet_path": repo_relative(packet_path),
        "packet_identity": packet_identity,
        "raw_path": repo_relative(raw_path),
        "full_response_path": repo_relative(full_response_path),
        "status": "RUNNING",
        "errors": [],
    }
    write_json(status_path, status)

    try:
        if args.dry_run:
            output_text = json.dumps(build_dry_run_review(args.provider, args.date, packet), ensure_ascii=False, indent=2)
            full_response = {"dry_run": True, "output_text": output_text}
            write_json(full_response_path, full_response)
        else:
            providers = {
                "chatgpt": (call_openai, extract_openai_output_text),
                "claude": (call_claude, extract_claude_output),
                "gemini": (call_gemini, extract_gemini_output_text),
            }
            if args.gemini_cli:
                providers["gemini"] = (call_gemini_cli, extract_gemini_cli_output)
            call, extract = providers[args.provider]
            full_response = call(args.date, packet)
            # 先保存收到的回執，解析失敗仍可核對。
            write_json(full_response_path, full_response)
            output_text = extract(full_response)

        raw_path.write_text(output_text.strip() + "\n", encoding="utf-8")
        status.update(
            {
                "ok": True,
                "status": "OK",
                "completed_at": datetime.now(timezone.utc).isoformat(),
                "raw_chars": len(output_text.strip()),
                "output_chars": len(output_text),
                "reason": "raw_saved_pending_normalize",
            }
        )
        write_json(status_path, status)
        print(f"EXTERNAL_REVIEW_API_PROVIDER_OK provider={args.provider} raw={raw_path} status={status_path}")
        return 0
    except Exception as exc:
        status["status"] = "FAILED"
        status["completed_at"] = datetime.now(timezone.utc).isoformat()
        status["errors"].append(str(exc))
        write_json(status_path, status)
        print(f"EXTERNAL_REVIEW_API_PROVIDER_FAILED provider={args.provider} status={status_path}", file=sys.stderr)
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


def api_credential(provider: str) -> str:
    """沿用 Daily 維護的本機憑證檔，只讀取呼叫對應 provider 所需的欄位。"""
    env_file = os.environ.get("TOP10_LLM_REWRITE_ENV_FILE") or str(DEFAULT_ENV_FILE)
    if provider == "chatgpt":
        return (os.environ.get("OPENAI_API_KEY") or load_env_file(Path(env_file).expanduser()).get("OPENAI_API_KEY") or "").strip()
    values = {**load_env_file(Path(env_file).expanduser()), **os.environ}
    explicit = values.get("GEMINI_API_KEY", "").strip() or values.get("GOOGLE_API_KEY", "").strip()
    shared_keys = split_values(values.get("GEMINI_API_KEYS", ""))
    return explicit or (shared_keys[0] if shared_keys else "")


def claude_cli_path() -> str | None:
    node_path = os.environ.get("NODE_BIN")
    search_path = os.environ.get("PATH", "")
    if node_path:
        search_path = os.pathsep.join((str(Path(node_path).parent), search_path))
    return shutil.which("claude", path=search_path)


def claude_cli_env() -> dict[str, str]:
    # 使用原生訂閱登入；禁止繼承可能將同一資料送到其他帳戶的 API 或代理設定。
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("ANTHROPIC_", "CLAUDE_CODE_USE_"))
           and key not in {"CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_SIMPLE"}}
    return {**env, "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "CLAUDE_CODE_SKIP_PROMPT_HISTORY": "1"}


def provider_available(provider: str, *, transport: str = "api") -> bool:
    if transport == "agy_cli":
        return gemini_cli_model_available()
    if provider != "claude":
        return bool(api_credential(provider))
    executable = claude_cli_path()
    if not executable:
        return False
    try:
        result = subprocess.run(
            [executable, "auth", "status", "--json"], env=claude_cli_env(),
            capture_output=True, text=True, timeout=12, check=False,
        )
        data = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return False
    return (
        result.returncode == 0 and isinstance(data, dict) and data.get("loggedIn") is True
        and data.get("authMethod") == "claude.ai" and data.get("apiProvider") == "firstParty"
        and (not os.environ.get("TOP10_CLAUDE_ACCOUNT_SHA256")
             or hashlib.sha256(str(data.get("email", "")).strip().lower().encode()).hexdigest()
             == os.environ["TOP10_CLAUDE_ACCOUNT_SHA256"])
    )



def cli_timeout_failure(error: subprocess.TimeoutExpired) -> dict[str, Any]:
    """逾時沒有完整 native reply；只保存原 partial，不把 argv/schema 寫入錯誤。"""
    envelope: dict[str, Any] = {
        "cli_exit_code": None,
        "failure": {"type": "TimeoutExpired", "timeout_seconds": error.timeout},
    }
    for name, value in (("partial_stdout", error.stdout), ("partial_stderr", error.stderr)):
        # text=True 的 TimeoutExpired 仍可能帶 bytes；base64 保留非 UTF-8 原件。
        envelope[name] = (
            {"encoding": "base64", "data": base64.b64encode(value).decode("ascii")}
            if isinstance(value, bytes) else
            {"encoding": "text", "data": value} if value is not None else None
        )
    return envelope


def reject_cli_timeout(response: dict[str, Any], provider: str) -> None:
    failure = response.get("failure")
    if isinstance(failure, dict) and failure.get("type") == "TimeoutExpired":
        raise RuntimeError(
            f"{provider}_cli_timeout: TimeoutExpired after {failure['timeout_seconds']} seconds"
        )


def call_claude(review_date: str, packet: dict[str, Any]) -> dict[str, Any]:
    executable = claude_cli_path()
    if not executable or not provider_available("claude"):
        raise RuntimeError("claude_code_subscription_unavailable")
    workdir = Path(os.environ.get("TMPDIR", "")).resolve()
    if not workdir.is_dir() or not workdir.is_relative_to("/Volumes"):
        raise RuntimeError("claude_code_external_workdir_required")
    try:
        result = subprocess.run(
            [executable, "--print", "--model", CLAUDE_REVIEW_MODEL, "--safe-mode", "--restricted",
             "--permission-mode", "plan", "--tools", "", "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
             "--no-chrome", "--no-session-persistence", "--max-turns", "1", "--output-format", "json",
             "--json-schema", json.dumps(external_review_json_schema(packet))],
            input=reviewer_instructions("claude", review_date) + "\n\n" + review_input(packet),
            cwd=workdir, env=claude_cli_env(), capture_output=True, text=True, check=False, timeout=CLI_REVIEW_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as error:
        return cli_timeout_failure(error)
    try:
        response = json.loads(result.stdout)
    except ValueError as error:
        raise RuntimeError(f"claude_code_response_unavailable exit={result.returncode}") from error
    if not isinstance(response, dict):
        raise RuntimeError("claude_code_response_not_object")
    response["cli_exit_code"] = result.returncode
    return response


def extract_claude_output(response: dict[str, Any]) -> str:
    reject_cli_timeout(response, "claude")
    if response.get("cli_exit_code") != 0 or response.get("is_error") is not False:
        raise RuntimeError("claude_code_failed")
    if set(object_value(response.get("modelUsage"))) != {CLAUDE_REVIEW_MODEL}:
        raise RuntimeError("claude_code_model_identity_mismatch")
    structured = response.get("structured_output")
    if not isinstance(structured, dict):
        raise RuntimeError("claude_code_structured_output_missing")
    return json.dumps(structured, ensure_ascii=False)


def agy_subprocess(args: list[str], *, timeout: int, input_text: str = "") -> subprocess.CompletedProcess[str]:
    executable = shutil.which("agy")
    if not executable:
        raise RuntimeError("gemini_cli_not_installed")
    tmpdir = Path(os.environ.get("TMPDIR", "")).resolve()
    if not tmpdir.is_dir() or not tmpdir.is_relative_to("/Volumes"):
        raise RuntimeError("gemini_cli_external_workdir_required")
    # 使用原本的 Google 登入與受管 TMPDIR，移除可能改用 API 或 Vertex 的憑證。
    api_vars = {"GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_CLOUD_PROJECT"}
    env = {key: value for key, value in os.environ.items() if key not in api_vars}
    with tempfile.TemporaryDirectory(prefix="top10-agy-", dir=tmpdir) as workdir:
        logfile = Path(workdir) / "agy.log"
        result = subprocess.run(
            [executable, "--log-file", str(logfile), *args],
            input=input_text, cwd=workdir, env=env, capture_output=True, text=True,
            timeout=timeout, check=False,
        )
        expected = os.environ.get("TOP10_GEMINI_ACCOUNT_SHA256")
        if expected:
            diagnostic = logfile.read_text(errors="replace") if logfile.is_file() else ""
            accounts = {hashlib.sha256(email.lower().encode()).hexdigest()
                        for email in re.findall(
                            r"applyAuthResult: email=([^\s,]+),?\s+authMethod=consumer", diagnostic)}
            if accounts != {expected}:
                raise RuntimeError("gemini_cli_account_identity_mismatch")
        return result


def gemini_cli_model_available() -> bool:
    try:
        result = agy_subprocess(["models"], timeout=20)
    except (OSError, RuntimeError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and any(
        line.split("\t", 1)[0].strip() == GEMINI_CLI_REVIEW_MODEL for line in result.stdout.splitlines()
    )


def call_gemini_cli(review_date: str, packet: dict[str, Any]) -> dict[str, Any]:
    # 讓 CLI 只完成這次結構化回覆，禁止工具與加購 credits。
    settings = {
        "agentMode": "", "toolPermission": "strict", "useG1Credits": False,
        "statusLine": False, "title": False,
        "permissions": {"allow": [], "deny": [
            "read_file(*)", "write_file(*)", "read_url(*)", "execute_url(*)",
            "download_url(*)", "command(*)", "mcp(*)",
        ]},
    }
    prompt = (reviewer_instructions("gemini", review_date) + " 請直接輸出結果，不要使用任何工具。\n\n"
              + review_input(packet)
              + "\n以下是完整輸出 JSON Schema，必須逐欄符合，不得省略。"
                "quality 的五項分數必須為 0 到 5 的整數；overall.score 才是 0 到 100。\n"
              + json.dumps(external_review_json_schema(packet), ensure_ascii=False))
    request = json.dumps({"event": "user", "message": {"content": prompt}}, ensure_ascii=False)
    try:
        result = agy_subprocess(
            ["--model", GEMINI_CLI_REVIEW_MODEL, "--settings", json.dumps(settings),
             "--disable-slash-commands", "--mode", "plan", "--input-format", "stream-json",
             "--output-format", "stream-json", "--json-schema", json.dumps(external_review_json_schema(packet)),
             "--print-timeout", GEMINI_PRINT_TIMEOUT],
            input_text=request + "\n", timeout=CLI_REVIEW_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as error:
        return cli_timeout_failure(error)
    try:
        events = [object_value(json.loads(line)) for line in result.stdout.splitlines() if line.strip()]
    except ValueError:
        raise RuntimeError(f"gemini_cli_invalid_stream exit={result.returncode}") from None
    init, final = ([object_value(event.get(kind)) for event in events if event.get("event") == kind]
                   for kind in ("init", "result"))
    if len(init) != 1 or len(final) != 1:
        raise RuntimeError(f"gemini_cli_incomplete_stream exit={result.returncode}")
    # 只保存模型與最終回覆，不把 CLI 附帶的讀取或推理事件寫入研究產物。
    steps = [object_value(event.get("step_update")) for event in events if event.get("event") == "step_update"]
    step_types = sorted({str(step.get("step_type")) for step in steps})
    tools = set(list_value(init[0].get("tools")))
    tool_steps = [kind for kind in step_types
                  if kind != "finish" and (kind in tools or kind in {"tool_call", "tool_result", "tool_invocation"})]
    return {**final[0], "model": init[0].get("model"), "cli_exit_code": result.returncode,
            "step_types": step_types, "tool_steps": tool_steps, "use_g1_credits": False}


def extract_gemini_cli_output(response: dict[str, Any]) -> str:
    reject_cli_timeout(response, "gemini")
    if response.get("finished_reason") == "print_timeout":
        raise RuntimeError("gemini_cli_print_timeout")
    if response.get("cli_exit_code") != 0 or response.get("status") != "SUCCESS":
        raise RuntimeError("gemini_cli_failed")
    if response.get("model") != GEMINI_CLI_REVIEW_MODEL:
        raise RuntimeError("gemini_cli_model_identity_mismatch")
    if response.get("tool_steps"):
        raise RuntimeError("gemini_cli_unexpected_tool_activity")
    structured = gemini_cli_review_payload(response)
    if structured is None:
        raise RuntimeError("gemini_cli_structured_output_missing")
    return json.dumps(structured, ensure_ascii=False)


def call_openai(review_date: str, packet: dict[str, Any]) -> dict[str, Any]:
    api_key = api_credential("chatgpt")
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY missing")
    model = os.environ.get("TOP10_OPENAI_REVIEW_MODEL", "gpt-4.1-mini").strip()
    payload = {
        "model": model,
        "instructions": reviewer_instructions("chatgpt", review_date),
        "input": review_input(packet),
        "max_output_tokens": MAX_REVIEW_OUTPUT_TOKENS,
        "text": {
            "format": {
                "type": "json_schema",
                "name": "external_review_v1",
                "schema": external_review_json_schema(packet),
                "strict": True,
            }
        },
    }
    response = post_json(
        "https://api.openai.com/v1/responses",
        payload,
        headers={"Authorization": f"Bearer {api_key}"},
    )
    return response


def call_gemini(review_date: str, packet: dict[str, Any]) -> dict[str, Any]:
    api_key = api_credential("gemini")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY or GOOGLE_API_KEY missing")
    instructions = (
        reviewer_instructions("gemini", review_date)
        + " 審查請精簡，優先寫最有證據的觀察與假說，每檔仍須符合原欄位與字數要求。"
    )
    payload = {
        "systemInstruction": {"parts": [{"text": instructions}]},
        "contents": [{"role": "user", "parts": [{"text": review_input(packet)}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseJsonSchema": external_review_json_schema(packet),
            "maxOutputTokens": GEMINI_MAX_OUTPUT_TOKENS,
            "thinkingConfig": {"thinkingLevel": "LOW"},
        },
    }
    return post_json(
        f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_REVIEW_MODEL}:generateContent",
        payload,
        headers={"x-goog-api-key": api_key},
    )


def post_json(url: str, payload: dict[str, Any], *, headers: dict[str, str]) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=int(os.environ.get("TOP10_EXTERNAL_REVIEW_API_TIMEOUT", "90"))) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"api_http_error status={exc.code}") from exc


def extract_openai_output_text(response: dict[str, Any]) -> str:
    texts: list[str] = []
    for item in list_value(response.get("output")):
        if not isinstance(item, dict):
            continue
        for content in list_value(item.get("content")):
            if isinstance(content, dict) and isinstance(content.get("text"), str):
                texts.append(content["text"])
    output_text = "\n".join(texts).strip()
    if not output_text and isinstance(response.get("output_text"), str):
        output_text = response["output_text"].strip()
    if not output_text:
        raise RuntimeError("openai_output_text_missing")
    return output_text


def extract_gemini_output_text(response: dict[str, Any]) -> str:
    for key in ("output_text", "text"):
        if isinstance(response.get(key), str) and response[key].strip():
            return response[key].strip()
    candidates = list_value(response.get("candidates"))
    parts: list[str] = []
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        content = candidate.get("content")
        for part in list_value(object_value(content).get("parts")):
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                parts.append(part["text"])
    output_text = "\n".join(parts).strip()
    if not output_text:
        raise RuntimeError("gemini_output_text_missing")
    return output_text


def reviewer_instructions(provider: str, review_date: str) -> str:
    return (
        "你是一位專業台股操盤手。你不知道也不需要知道系統演算法。"
        "請只根據推薦名單、公開市場資訊、盤面邏輯、族群資金流與風險控管角度做事後檢討。"
        "禁止要求或推測內部演算法、權重、feature engineering、訓練資料結構、模型程式碼或任何未公開策略參數。"
        "grounding_proof 請引用至少三個封包代號、兩筆不同股票的原始名次，以及原始收盤價或產業。"
        "每檔 per_stock_commentary 以至少三十字說明判斷，cites_input_attr 填該檔封包的 rank=N。"
        "只根據本日封包與可核對資料提出研究假設。"
        f"請輸出單一 JSON object，必須符合 external-review.v1；provider={provider}，review_date={review_date}，market=TW。"
    )


def review_input(packet: dict[str, Any]) -> str:
    sendable_packet = {
        "packet_date": packet.get("packet_date"),
        "market": packet.get("market"),
        "market_overview": packet.get("market_overview"),
        "outcome_status": packet.get("outcome_status"),
        "recommendations": packet.get("recommendations"),
    }
    return "以下是已通過本地安全驗證的 review_packet 摘要：\n" + json.dumps(
        sendable_packet,
        ensure_ascii=False,
        separators=(",", ":"),
    )


def build_dry_run_review(provider: str, review_date: str, packet: dict[str, Any]) -> dict[str, Any]:
    recommendations = list_value(packet.get("recommendations"))
    symbols = [string_value(item.get("stock_id")) for item in recommendations if isinstance(item, dict)]
    symbols = [symbol for symbol in symbols if symbol][:10]
    first_symbol = symbols[0] if symbols else ""
    provider_bias = "API dry-run fixture" if provider == "chatgpt" else "Gemini API dry-run fixture"
    review = {
        "schema_version": SCHEMA_VERSION,
        "provider": provider,
        "review_date": review_date,
        "market": "TW",
        "overall": {
            "score": 78 if provider == "chatgpt" else 74,
            "verdict": "good",
            "confidence": 0.72,
            "summary": f"{provider_bias}：推薦名單可檢討，未接觸內部演算法。",
        },
        "quality": {
            "mainstream_alignment": 4,
            "relative_strength": 4,
            "risk_control": 3,
            "timing_quality": 3,
            "theme_fit": 4,
        },
        "observations": [
            {
                "type": "strength",
                "title": "族群與相對強度需要持續追蹤",
                "evidence": "根據外送 packet 的推薦名單與公開摘要，候選標的仍需用隔日量價確認。",
                "affected_symbols": symbols[:3],
                "severity": "medium",
            }
        ],
        "misses": [
            {
                "symbol": first_symbol,
                "name": "",
                "issue": "dry-run reviewer 保留一個待人工核對的風險點。",
                "likely_cause": "unknown",
                "evidence": "此為 API adapter 打通測試，不作為投資判斷。",
            }
        ],
        "themes": {
            "strong": ["相對強勢股"],
            "weak": ["追價風險"],
            "watch": ["隔日量價確認"],
        },
        "tomorrow_watch": {
            "continue": symbols[:5],
            "avoid_chasing": symbols[:1],
            "watch_for_reversal": symbols[:1],
            "theme_candidates": ["相對強勢股"],
        },
        "research_hypotheses": [
            {
                "hypothesis": "檢驗外部 reviewer 標記追價風險後的隔日回撤率",
                "why_it_matters": "可把 reviewer disagreement 轉成 replay 研究題目，而不是直接改 ranking。",
                "candidate_signal_family": "risk_control",
                "validation_hint": "用 historical replay 比較被標記風險與未標記樣本的隔日最大回撤。",
                "priority": "medium",
            }
        ],
        "safety": {
            "algorithm_requested": False,
            "contains_algorithm_claim": False,
            "needs_human_review": False,
        },
    }
    rows = [item for item in recommendations[:10] if isinstance(item, dict)]
    if len(rows) < 10:
        raise ValueError("dry-run packet requires ten recommendations")
    review["grounding_proof"] = {
        "cited_stock_ids": [str(item["stock_id"]) for item in rows[:3]],
        "cited_rank": [{"stock_id": str(item["stock_id"]), "rank": item["rank"]} for item in rows[:2]],
        "cited_close": {"stock_id": str(rows[0]["stock_id"]), "close": rows[0]["close"]},
    }
    review["per_stock_commentary"] = {
        str(item["stock_id"]): {
            "assessment": f"本地 dry-run 僅核對第 {item['rank']} 名的公開封包欄位與收件契約，研究判斷仍須由真實 reviewer 獨立提供。",
            "cites_input_attr": f"rank={item['rank']}",
        }
        for item in rows[:7]
    }
    review["structured_opinion"] = {
        "agreement_with_top3": True,
        "concerns": [],
        "divergent_picks": [],
    }
    return review


def external_review_json_schema(packet: dict[str, Any]) -> dict[str, Any]:
    rows = list_value(packet.get("recommendations"))
    stock_ids = [str(row["stock_id"]) for row in rows]
    stock_id = {"type": "string", "enum": stock_ids}
    close_ids = [str(row["stock_id"]) for row in rows if type(row.get("close")) in {int, float}]
    if close_ids:
        witness = {"cited_close": closed_object({
            "stock_id": {"type": "string", "enum": close_ids}, "close": {"type": "number"},
        })}
    else:
        industry_ids = [str(row["stock_id"]) for row in rows if object_value(row.get("reference")).get("industry_name")]
        if not industry_ids:
            raise ValueError("review packet 缺可引用的收盤價與產業")
        witness = {"cited_industry": closed_object({
            "stock_id": {"type": "string", "enum": industry_ids}, "industry": {"type": "string"},
        })}
    return {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "schema_version",
            "provider",
            "review_date",
            "market",
            "overall",
            "quality",
            "observations",
            "misses",
            "themes",
            "tomorrow_watch",
            "research_hypotheses",
            "safety",
            "grounding_proof",
            "per_stock_commentary",
            "structured_opinion",
        ],
        "properties": {
            "schema_version": {"type": "string", "enum": [SCHEMA_VERSION]},
            "provider": {"type": "string", "enum": list(PROVIDERS)},
            "review_date": {"type": "string"},
            "market": {"type": "string", "enum": ["TW"]},
            "overall": {
                "type": "object",
                "additionalProperties": False,
                "required": ["score", "verdict", "confidence", "summary"],
                "properties": {
                    "score": {"type": "integer", "minimum": 0, "maximum": 100},
                    "verdict": {"type": "string", "enum": ["excellent", "good", "mixed", "poor"]},
                    "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                    "summary": {"type": "string"},
                },
            },
            "quality": {
                "type": "object",
                "additionalProperties": False,
                "required": ["mainstream_alignment", "relative_strength", "risk_control", "timing_quality", "theme_fit"],
                "properties": {
                    key: {"type": "integer", "minimum": 0, "maximum": 5}
                    for key in ["mainstream_alignment", "relative_strength", "risk_control", "timing_quality", "theme_fit"]
                },
            },
            "observations": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["type", "title", "evidence", "affected_symbols", "severity"],
                    "properties": {
                        "type": {"type": "string", "enum": ["strength", "weakness", "risk", "missed_opportunity"]},
                        "title": {"type": "string"},
                        "evidence": {"type": "string"},
                        "affected_symbols": {"type": "array", "items": {"type": "string"}},
                        "severity": {"type": "string", "enum": ["low", "medium", "high"]},
                    },
                },
            },
            "misses": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["symbol", "name", "issue", "likely_cause", "evidence"],
                    "properties": {
                        "symbol": {"type": "string"},
                        "name": {"type": "string"},
                        "issue": {"type": "string"},
                        "likely_cause": {
                            "type": "string",
                            "enum": ["market_drag", "theme_rotation", "overextended", "liquidity_weakness", "news_risk", "unknown"],
                        },
                        "evidence": {"type": "string"},
                    },
                },
            },
            "themes": string_list_object_schema(["strong", "weak", "watch"]),
            "tomorrow_watch": string_list_object_schema(["continue", "avoid_chasing", "watch_for_reversal", "theme_candidates"]),
            "research_hypotheses": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["hypothesis", "why_it_matters", "candidate_signal_family", "validation_hint", "priority"],
                    "properties": {
                        "hypothesis": {"type": "string"},
                        "why_it_matters": {"type": "string"},
                        "candidate_signal_family": {
                            "type": "string",
                            "enum": ["theme_momentum", "relative_strength", "risk_control", "liquidity", "timing", "other"],
                        },
                        "validation_hint": {"type": "string"},
                        "priority": {"type": "string", "enum": ["low", "medium", "high"]},
                    },
                },
            },
            "grounding_proof": closed_object({
                "cited_stock_ids": {"type": "array", "items": stock_id},
                "cited_rank": {"type": "array", "items": closed_object({
                    "stock_id": stock_id, "rank": {"type": "integer"},
                })},
                **witness,
            }),
            "per_stock_commentary": closed_object({
                symbol: closed_object({
                    "assessment": {"type": "string"},
                    "cites_input_attr": {"type": "string", "enum": [f"rank={row['rank']}"]},
                })
                for symbol, row in zip(stock_ids, rows)
            }),
            "structured_opinion": closed_object({
                "agreement_with_top3": {"type": "boolean"},
                "concerns": {"type": "array", "items": closed_object({
                    "stock_id": stock_id,
                    "concern_type": {"type": "string"},
                    "severity": {"type": "string", "enum": ["low", "med", "high"]},
                })},
                "divergent_picks": {"type": "array", "items": closed_object({
                    "stock_id": stock_id,
                    "direction": {"type": "string", "enum": ["pass", "caution", "strong"]},
                })},
            }),
            "safety": {
                "type": "object",
                "additionalProperties": False,
                "required": ["algorithm_requested", "contains_algorithm_claim", "needs_human_review"],
                "properties": {
                    "algorithm_requested": {"type": "boolean"},
                    "contains_algorithm_claim": {"type": "boolean"},
                    "needs_human_review": {"type": "boolean"},
                },
            },
        },
    }


def closed_object(properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "required": list(properties), "properties": properties, "additionalProperties": False}


def string_list_object_schema(keys: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": keys,
        "properties": {key: {"type": "array", "items": {"type": "string"}} for key in keys},
    }


def resolve_project_path(path: Path) -> Path:
    return path if path.is_absolute() else PROJECT_ROOT / path


def repo_relative(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(PROJECT_ROOT))
    except ValueError:
        return str(path)


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def list_value(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def object_value(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def string_value(value: Any) -> str:
    return str(value).strip() if value is not None else ""


if __name__ == "__main__":
    raise SystemExit(main())
