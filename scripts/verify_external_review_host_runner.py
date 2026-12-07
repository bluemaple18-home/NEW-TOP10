#!/usr/bin/env python3
"""驗證 external review host runner 證據。"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from external_review_provider_contract import (
    CLAUDE_REVIEW_MODEL, GEMINI_CLI_REVIEW_MODEL, REVIEW_PROVIDER_MODES,
    provider_artifact_errors, provider_transport, review_providers, gemini_cli_review_payload,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]
STATUS_SCHEMA_VERSION = "external-review-host-runner-status.v1"
SUMMARY_SCHEMA_VERSION = "external-review-host-runner-summary.v1"
STATUS_VALUES = {"OK", "PARTIAL", "FAILED", "SKIPPED", "RUNNING"}
PROVIDER_VALUES = {"OK", "FAILED", "SKIPPED", "PENDING"}
SOURCE_ARTIFACT_ROOT: Path | None = None
ARCHIVE_ARTIFACT_ROOT: Path | None = None


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="verify external review host runner artifacts")
    parser.add_argument("--status", required=True, type=Path, help="host_runner_status_YYYY-MM-DD.json")
    parser.add_argument("--summary", default=None, type=Path, help="host_runner_summary_YYYY-MM-DD.json")
    parser.add_argument("--require-success", action="store_true", help="要求 status 為 OK 或 PARTIAL")
    parser.add_argument("--require-live", action="store_true", help="要求兩家正式 CLI 回件均通過")
    parser.add_argument("--artifact-root", type=Path, help="驗證完整搬移的封存副本，原始回執 bytes 保持不變")
    return parser.parse_args()


def main() -> int:
    global SOURCE_ARTIFACT_ROOT, ARCHIVE_ARTIFACT_ROOT
    SOURCE_ARTIFACT_ROOT = ARCHIVE_ARTIFACT_ROOT = None
    args = parse_args()
    status_path = resolve_path(args.status)
    payload = read_json(status_path)
    if args.artifact_root is not None:
        destination = args.artifact_root.resolve(strict=True)
        original = Path(str(payload.get("host_runner_status_path", "")))
        day = payload.get("run_date")
        if (not destination.is_dir() or not original.is_absolute()
                or original.parent.name != day or original.parent.parent.name != "host_runner"
                or original.name != f"host_runner_status_{day}.json"
                or status_path.resolve() != destination / "host_runner" / day / original.name):
            raise ValueError("封存根與原始 host 回執路徑不符")
        SOURCE_ARTIFACT_ROOT, ARCHIVE_ARTIFACT_ROOT = original.parents[2], destination
    errors = validate_status(payload, status_path, require_success=args.require_success)
    if args.require_live and not errors:
        errors.extend(live_pair_errors(payload))

    summary_path = resolve_path(args.summary) if args.summary else resolve_optional_path(payload.get("host_runner_summary_path"))
    if summary_path:
        if not summary_path.exists():
            errors.append(f"host runner summary missing: {repo_relative(summary_path)}")
        else:
            errors.extend(validate_summary(read_json(summary_path), payload))

    if errors:
        print("EXTERNAL_REVIEW_HOST_RUNNER_FAILED")
        for error in errors:
            print(f"- {error}")
        return 1
    print("EXTERNAL_REVIEW_HOST_RUNNER_OK")
    return 0


def validate_status(payload: Any, status_path: Path, *, require_success: bool) -> list[str]:
    errors: list[str] = []
    if not isinstance(payload, dict):
        return ["root: must be object"]
    if payload.get("schema_version") != STATUS_SCHEMA_VERSION:
        errors.append(f"schema_version: must be {STATUS_SCHEMA_VERSION}")
    check_string(payload.get("run_date"), "run_date", errors)
    check_enum(payload.get("status"), "status", STATUS_VALUES, errors)
    if require_success and payload.get("status") not in {"OK", "PARTIAL"}:
        errors.append(f"status: must be OK or PARTIAL when --require-success is used, got {payload.get('status')}")
    check_bool(payload.get("daily_status_ok"), "daily_status_ok", errors)
    check_bool(payload.get("packet_verified"), "packet_verified", errors)
    check_bool(payload.get("manifest_refused"), "manifest_refused", errors)
    check_bool(payload.get("summary_verified"), "summary_verified", errors)
    check_list(payload.get("notes"), "notes", errors)

    expected_status = repo_relative(status_path)
    saved_status = payload.get("host_runner_status_path")
    if ARCHIVE_ARTIFACT_ROOT is not None:
        saved_status = repo_relative(resolve_path(Path(str(saved_status))))
    if saved_status != expected_status:
        errors.append(f"host_runner_status_path: expected {expected_status}, got {payload.get('host_runner_status_path')}")

    parallel = payload.get("provider_dispatch") == "parallel"
    if payload.get("status") in {"OK", "PARTIAL"}:
        if payload.get("daily_status_ok") is not True:
            errors.append("daily_status_ok: must be true for OK/PARTIAL")
        if payload.get("packet_verified") is not True:
            errors.append("packet_verified: must be true for OK/PARTIAL")
        if payload.get("manifest_refused") is not True:
            errors.append("manifest_refused: must be true for OK/PARTIAL")
        if parallel and payload["status"] == "PARTIAL":
            if payload.get("summary_verified") is not False or payload.get("summary_path") is not None:
                errors.append("summary: must be withheld for a partial provider pair")
        else:
            if payload.get("summary_verified") is not True:
                errors.append("summary_verified: must be true for a completed review")
            check_existing_path(payload.get("summary_path"), "summary_path", errors)

    manifest_path = str(payload.get("manifest_path") or "")
    packet_path = str(payload.get("packet_path") or "")
    if packet_path and "manifest" in Path(packet_path).name:
        errors.append("packet_path: must not point to manifest")
    if manifest_path and payload.get("manifest_refused") is not True:
        errors.append("manifest_path exists but manifest_refused is not true")

    if parallel:
        pinned_packet = resolve_optional_path(packet_path)
        if (pinned_packet is None or not pinned_packet.is_file()
                or hashlib.sha256(pinned_packet.read_bytes()).hexdigest() != payload.get("packet_identity")):
            errors.append("packet_identity: missing packet or SHA-256 mismatch")

    mode = payload.get("provider_mode", "browser")
    check_enum(mode, "provider_mode", set(REVIEW_PROVIDER_MODES), errors)
    for provider in review_providers(mode):
        provider_payload = payload.get(provider)
        if not isinstance(provider_payload, dict):
            errors.append(f"{provider}: must be object")
            continue
        validate_provider(provider, provider_payload, errors)
        if parallel and provider_payload.get("status") == "OK":
            hashes = provider_payload.get("artifact_identity")
            hashes = hashes if isinstance(hashes, dict) else {}
            for artifact in ("raw", "response", "collect_status"):
                path = resolve_optional_path(provider_payload.get(f"{artifact}_path"))
                if (not hashes.get(artifact) or path is None or not path.is_file()
                        or hashlib.sha256(path.read_bytes()).hexdigest() != hashes[artifact]):
                    errors.append(f"{provider}.{artifact}: missing artifact or SHA-256 mismatch")
            if provider_payload.get("packet_identity") != payload.get("packet_identity"):
                errors.append(f"{provider}.packet_identity: mismatch with the shared packet")
        if parallel and (provider_payload.get("status") == "OK"
                         or "full_response_path" in provider_payload or "full_response_sha256" in provider_payload):
            full_response = resolve_optional_path(provider_payload.get("full_response_path"))
            if (full_response is None or not full_response.is_file()
                    or hashlib.sha256(full_response.read_bytes()).hexdigest() != provider_payload.get("full_response_sha256")):
                errors.append(f"{provider}.full_response: missing receipt or SHA-256 mismatch")
    return errors


def live_pair_errors(status: dict[str, Any]) -> list[str]:
    if (status.get("status") != "OK" or status.get("provider_mode") != "claude"
            or status.get("provider_dispatch") != "parallel" or status.get("summary_verified") is not True):
        return ["live: expected a complete parallel CLI pair"]
    errors = []
    for provider in review_providers("claude"):
        state = status[provider]
        if state.get("status") != "OK":
            errors.append(f"{provider}.status: live receipt required")
            continue
        receipt = read_json(resolve_path(Path(state["collect_status_path"])))
        envelope = read_json(resolve_path(Path(state["full_response_path"])))
        if (receipt.get("dry_run") is not False or receipt.get("provider") != provider
                or receipt.get("review_date") != status.get("run_date")
                or receipt.get("packet_identity") != status.get("packet_identity")
                or receipt.get("provider_mode") != provider_transport(provider, "claude")):
            errors.append(f"{provider}.collect_status: expected the live transport and exact packet")
        if provider == "claude":
            model_ok = (envelope.get("cli_exit_code") == 0 and envelope.get("is_error") is False
                and isinstance(envelope.get("modelUsage"), dict) and set(envelope["modelUsage"]) == {CLAUDE_REVIEW_MODEL})
        else:
            model_ok = (envelope.get("cli_exit_code") == 0 and envelope.get("status") == "SUCCESS"
                        and envelope.get("model") == GEMINI_CLI_REVIEW_MODEL
                        and envelope.get("tool_steps") == [] and envelope.get("use_g1_credits") is False)
        review = (envelope.get("structured_output") if provider == "claude"
                  else gemini_cli_review_payload(envelope))
        if not model_ok or not isinstance(review, dict):
            errors.append(f"{provider}.full_response: expected native model and structured output")
        elif provider == "gemini" and not isinstance(envelope.get("structured_output"), dict):
            from verify_external_review_contract import validate
            raw = read_json(resolve_path(Path(state["raw_path"])))
            if raw != review or validate(review):
                errors.append("gemini.full_response: native JSON body must match validated raw reply")
    return errors


def validate_provider(provider: str, payload: dict[str, Any], errors: list[str]) -> None:
    check_enum(payload.get("status"), f"{provider}.status", PROVIDER_VALUES, errors)
    check_string(payload.get("target"), f"{provider}.target", errors)
    check_string(payload.get("raw_path"), f"{provider}.raw_path", errors)
    check_string(payload.get("response_path"), f"{provider}.response_path", errors)
    check_list(payload.get("notes"), f"{provider}.notes", errors)
    if payload.get("status") == "OK":
        check_existing_path(payload.get("raw_path"), f"{provider}.raw_path", errors)
        check_existing_path(payload.get("response_path"), f"{provider}.response_path", errors)
        artifact_errors = provider_status_artifact_errors(provider, payload)
        if artifact_errors:
            errors.append(f"{provider}.status: OK but artifacts invalid: {'; '.join(artifact_errors)}")


def provider_status_artifact_errors(provider: str, payload: dict[str, Any]) -> list[str]:
    raw_path = resolve_optional_path(payload.get("raw_path"))
    status_path = resolve_optional_path(payload.get("collect_status_path"))
    response_path = resolve_optional_path(payload.get("response_path"))
    if raw_path is None or status_path is None:
        return ["raw_or_collect_status_path_missing"]
    response_payload = read_json(response_path) if response_path and response_path.exists() else None
    review_date = response_payload.get("review_date") if isinstance(response_payload, dict) else None
    if not isinstance(review_date, str) or not review_date:
        review_date = infer_review_date(raw_path)
    if not review_date:
        return ["review_date_missing"]
    return provider_artifact_errors(
        provider=provider,
        review_date=review_date,
        raw_path=raw_path,
        collect_status_path=status_path,
        response_payload=response_payload,
    )


def infer_review_date(path: Path) -> str:
    parent = path.parent.name
    return parent if parent.count("-") == 2 else ""


def validate_summary(payload: Any, status: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if not isinstance(payload, dict):
        return ["summary root: must be object"]
    if payload.get("schema_version") != SUMMARY_SCHEMA_VERSION:
        errors.append(f"summary.schema_version: must be {SUMMARY_SCHEMA_VERSION}")
    if payload.get("run_date") != status.get("run_date"):
        errors.append(f"summary.run_date: mismatch {payload.get('run_date')} != {status.get('run_date')}")
    if payload.get("status") != status.get("status"):
        errors.append(f"summary.status: mismatch {payload.get('status')} != {status.get('status')}")
    check_list(payload.get("providers"), "summary.providers", errors)
    check_list(payload.get("notes"), "summary.notes", errors)
    validate_external_summary_alignment(payload, errors)
    return errors


def validate_external_summary_alignment(payload: dict[str, Any], errors: list[str]) -> None:
    external_path = resolve_optional_path(payload.get("external_review_summary_path"))
    if not external_path:
        return
    if not external_path.exists():
        errors.append(f"summary.external_review_summary_path: missing on disk: {payload.get('external_review_summary_path')}")
        return
    external = read_json(external_path)
    if payload.get("valid_provider_count") != external.get("valid_provider_count"):
        errors.append(
            "summary.valid_provider_count: mismatch with external review summary "
            f"{payload.get('valid_provider_count')} != {external.get('valid_provider_count')}"
        )

    summary_safety = object_value(payload.get("safety"))
    external_safety = object_value(external.get("safety"))
    if summary_safety.get("invalid_providers") != external_safety.get("invalid_providers"):
        errors.append(
            "summary.safety.invalid_providers: mismatch with external review summary "
            f"{summary_safety.get('invalid_providers')} != {external_safety.get('invalid_providers')}"
        )
    if payload.get("promotion_boundary") != external.get("promotion_boundary"):
        errors.append("summary.promotion_boundary: mismatch with external review summary")

    summary_validity = provider_validity(payload.get("providers"))
    external_validity = provider_validity(external.get("providers"))
    for provider, valid in external_validity.items():
        if summary_validity.get(provider) != valid:
            errors.append(
                f"summary.providers[{provider}].valid: mismatch with external review summary "
                f"{summary_validity.get(provider)} != {valid}"
            )


def provider_validity(value: Any) -> dict[str, bool]:
    if not isinstance(value, list):
        return {}
    result: dict[str, bool] = {}
    for item in value:
        if not isinstance(item, dict):
            continue
        provider = item.get("provider")
        if isinstance(provider, str) and provider:
            result[provider] = item.get("valid") is True
    return result


def object_value(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def check_string(value: Any, path: str, errors: list[str]) -> None:
    if not isinstance(value, str) or not value.strip():
        errors.append(f"{path}: must be non-empty string")


def check_bool(value: Any, path: str, errors: list[str]) -> None:
    if not isinstance(value, bool):
        errors.append(f"{path}: must be boolean")


def check_list(value: Any, path: str, errors: list[str]) -> None:
    if not isinstance(value, list):
        errors.append(f"{path}: must be list")


def check_enum(value: Any, path: str, allowed: set[str], errors: list[str]) -> None:
    if value not in allowed:
        errors.append(f"{path}: must be one of {sorted(allowed)}, got {value}")


def check_existing_path(value: Any, path: str, errors: list[str]) -> None:
    if not isinstance(value, str) or not value.strip():
        errors.append(f"{path}: must be non-empty path")
        return
    target = resolve_path(Path(value))
    if not target.exists():
        errors.append(f"{path}: missing on disk: {value}")


def resolve_optional_path(value: Any) -> Path | None:
    if not isinstance(value, str) or not value.strip():
        return None
    return resolve_path(Path(value))


def resolve_path(path: Path) -> Path:
    if ARCHIVE_ARTIFACT_ROOT is not None and SOURCE_ARTIFACT_ROOT is not None:
        if not path.is_absolute() or ".." in path.parts:
            raise ValueError("封存回執只接受已核對的絕對來源路徑")
        relative = path.relative_to(SOURCE_ARTIFACT_ROOT)
        mapped = ARCHIVE_ARTIFACT_ROOT / relative
        if mapped.resolve() != mapped:
            raise ValueError("封存內容不得透過 symlink 指向其他位置")
        return mapped
    return path if path.is_absolute() else PROJECT_ROOT / path


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def repo_relative(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(PROJECT_ROOT))
    except ValueError:
        return str(path)


if __name__ == "__main__":
    raise SystemExit(main())
