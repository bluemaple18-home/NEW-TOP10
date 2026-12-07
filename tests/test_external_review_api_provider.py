from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from threading import Barrier, Event

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from scripts import external_review_api_provider as api
from scripts import normalize_external_review_response as normalizer
from scripts.external_review_api_provider import build_dry_run_review
from scripts.normalize_external_review_response import normalize_payload
from scripts.verify_external_review_contract import validate
from scripts.verify_external_review_host_runner import validate_status
from scripts import run_external_review_host_runner as host
from scripts.run_external_review_host_runner import run_provider


class ExternalReviewApiProviderTest(unittest.TestCase):
    def test_gemini_native_terminal_reply_keeps_contract_and_rejects_tools(self) -> None:
        packet = sample_packet()
        payload = build_dry_run_review("gemini", packet["packet_date"], packet)
        events = [
            {"event": "init", "init": {"model": "gemini-4-neon-high", "tools": ["finish", "read_file"]}},
            {"event": "step_update", "step_update": {"step_type": "finish"}},
            {"event": "result", "result": {"status": "SUCCESS", "response": json.dumps(payload)}},
        ]
        result = subprocess.CompletedProcess([], 0, "\n".join(map(json.dumps, events)), "")
        with patch.object(api, "agy_subprocess", return_value=result) as run:
            receipt = api.call_gemini_cli(packet["packet_date"], packet)
        self.assertEqual([], receipt["tool_steps"])
        self.assertEqual(["finish"], receipt["step_types"])
        self.assertNotIn("structured_output", receipt)
        self.assertEqual(payload, json.loads(api.extract_gemini_cli_output(receipt)))
        content = json.loads(run.call_args.kwargs["input_text"])["message"]["content"]
        self.assertIn(json.dumps(api.external_review_json_schema(packet), ensure_ascii=False), content)
        self.assertIn("0 到 5", content)
        with self.assertRaisesRegex(RuntimeError, "unexpected_tool"):
            api.extract_gemini_cli_output({**receipt, "tool_steps": ["read_file"]})
        for body in ("```json\n{}\n```", "[]", "{", "null", "plain text"):
            with self.subTest(body=body), self.assertRaisesRegex(RuntimeError, "structured_output_missing"):
                api.extract_gemini_cli_output({**receipt, "response": body})
        payload["quality"]["risk_control"] = 70
        raw = api.extract_gemini_cli_output({**receipt, "response": json.dumps(payload)})
        rejected = normalize_payload("gemini", packet["packet_date"], payload, raw, packet)
        self.assertEqual("REJECTED", rejected["status"])
        self.assertIn("quality.risk_control", rejected["reason"])

    def test_live_verifier_binds_native_json_body_and_rejects_invalid_reply(self) -> None:
        from scripts import verify_external_review_host_runner as verifier
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            status = {"status": "OK", "provider_mode": "claude", "provider_dispatch": "parallel",
                      "summary_verified": True, "run_date": "2026-12-03", "packet_identity": "fixed"}
            envelopes = {}
            for provider, transport in (("claude", "claude_cli"), ("gemini", "agy_cli")):
                payload = build_dry_run_review(provider, "2026-12-03", sample_packet())
                raw, full, collect = [root / (provider + suffix) for suffix in (".txt", ".json", "-collect.json")]
                raw.write_text(json.dumps(payload))
                envelope = ({"cli_exit_code": 0, "is_error": False,
                             "modelUsage": {"claude-opus-4-8": {}}, "structured_output": payload}
                            if provider == "claude" else
                            {"cli_exit_code": 0, "status": "SUCCESS", "model": "gemini-4-neon-high",
                             "tool_steps": [], "use_g1_credits": False, "response": json.dumps(payload)})
                full.write_text(json.dumps(envelope))
                collect.write_text(json.dumps({"dry_run": False, "provider": provider,
                    "review_date": status["run_date"], "packet_identity": "fixed", "provider_mode": transport}))
                status[provider] = {"status": "OK", "raw_path": str(raw),
                                    "full_response_path": str(full), "collect_status_path": str(collect)}
                envelopes[provider] = envelope
            with patch.object(verifier, "SOURCE_ARTIFACT_ROOT", None), patch.object(verifier, "ARCHIVE_ARTIFACT_ROOT", None):
                self.assertEqual([], verifier.live_pair_errors(status))
                raw = Path(status["gemini"]["raw_path"])
                full = Path(status["gemini"]["full_response_path"])
                original = raw.read_bytes()
                altered = json.loads(original)
                altered["overall"]["score"] = 1
                raw.write_text(json.dumps(altered))
                self.assertTrue(verifier.live_pair_errors(status))
                raw.write_bytes(original)
                for mutation in ({"tool_steps": ["read_file"]}, {"use_g1_credits": True}, {"structured_output": []},
                                 {"finished_reason": "print_timeout"},
                                 {"finished_reason": "print_timeout", "structured_output": payload}):
                    with self.subTest(mutation=mutation):
                        full.write_text(json.dumps({**envelopes["gemini"], **mutation}))
                        self.assertTrue(verifier.live_pair_errors(status))
                invalid = json.loads(original)
                invalid["quality"]["risk_control"] = 70
                raw.write_text(json.dumps(invalid))
                full.write_text(json.dumps({**envelopes["gemini"], "response": json.dumps(invalid)}))
                self.assertTrue(verifier.live_pair_errors(status))

    def test_gemini_cli_account_pin_accepts_native_log_versions_and_rejects_unknown(self) -> None:
        expected = hashlib.sha256(b"approved@example.invalid").hexdigest()
        cases = (
            ("applyAuthResult: email=approved@example.invalid authMethod=consumer", True),
            ("applyAuthResult: email=Approved@example.invalid, authMethod=consumer", True),
            ("applyAuthResult: email=other@example.invalid, authMethod=consumer", False),
            ("applyAuthResult: email=approved@example.invalid, authMethod=service", False),
            ("applyAuthResult: email=approved@example.invalid,, authMethod=consumer", False),
            ("", False),
            ("applyAuthResult: email=approved@example.invalid, authMethod=consumer\n"
             "applyAuthResult: email=other@example.invalid, authMethod=consumer", False),
        )
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"TMPDIR": tmp, "TOP10_GEMINI_ACCOUNT_SHA256": expected}):
                for diagnostic, accepted in cases:
                    with self.subTest(diagnostic=diagnostic):
                        def native(command, **kwargs):
                            Path(command[command.index("--log-file") + 1]).write_text(diagnostic)
                            return subprocess.CompletedProcess(command, 0, "models", "")
                        with patch.object(api.shutil, "which", return_value="/fixture/agy"), \
                             patch.object(api.Path, "is_relative_to", return_value=True), \
                             patch.object(api.subprocess, "run", side_effect=native):
                            if accepted:
                                self.assertEqual(0, api.agy_subprocess(["models"], timeout=1).returncode)
                            else:
                                with self.assertRaisesRegex(RuntimeError, "account_identity_mismatch"):
                                    api.agy_subprocess(["models"], timeout=1)

    def test_keys_reuse_existing_local_review_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "legacy_review.env"
            path.write_text("OPENAI_API_KEY=fixture-openai\nGEMINI_API_KEYS=fixture-gemini,fixture-other\n")
            with patch.dict(os.environ, {"TOP10_LLM_REWRITE_ENV_FILE": str(path)}, clear=True):
                self.assertEqual("fixture-openai", api.api_credential("chatgpt"))
                self.assertEqual("fixture-gemini", api.api_credential("gemini"))
                with patch.dict(os.environ, {"GEMINI_API_KEY": "fixture-override"}):
                    self.assertEqual("fixture-override", api.api_credential("gemini"))

    def test_api_schema_requires_fields_checked_by_normalizer(self) -> None:
        packet = sample_packet()
        schema = api.external_review_json_schema(packet)
        self.assertTrue({"grounding_proof", "per_stock_commentary", "structured_opinion"} <= set(schema["required"]))
        self.assertIn("cited_close", schema["properties"]["grounding_proof"]["required"])
        commentary = schema["properties"]["per_stock_commentary"]
        self.assertEqual([str(row["stock_id"]) for row in packet["recommendations"]], commentary["required"])
        for row in packet["recommendations"]:
            symbol = str(row["stock_id"])
            self.assertEqual([f"rank={row['rank']}"],
                             commentary["properties"][symbol]["properties"]["cites_input_attr"]["enum"])

    def test_gemini_uses_supported_generate_content_with_full_schema(self) -> None:
        with (
            patch.object(api, "api_credential", return_value="fixture-secret"),
            patch.object(api, "post_json", return_value={"candidates": []}) as request,
        ):
            api.call_gemini("2026-12-03", sample_packet())
        url, payload = request.call_args.args
        self.assertTrue(url.endswith("/gemini-3.5-flash-lite:generateContent"))
        config = payload["generationConfig"]
        self.assertEqual({"thinkingLevel": "LOW"}, config["thinkingConfig"])
        self.assertEqual(6144, config["maxOutputTokens"])
        self.assertEqual("application/json", config["responseMimeType"])
        self.assertIn("grounding_proof", config["responseJsonSchema"]["required"])

    def test_gemini_cli_requires_its_pinned_model_and_native_structured_output(self) -> None:
        payload = {"provider": "gemini", "review_date": "2026-12-03"}
        events = [
            {"event": "init", "init": {"model": "gemini-4-neon-high"}},
            {"event": "result", "result": {"status": "SUCCESS", "structured_output": payload}},
        ]
        result = subprocess.CompletedProcess([], 0, "\n".join(map(json.dumps, events)), "")
        with patch.object(api, "agy_subprocess", return_value=result) as run:
            receipt = api.call_gemini_cli("2026-12-03", sample_packet())
        args, = run.call_args.args
        self.assertEqual("gemini-4-neon-high", args[args.index("--model") + 1])
        self.assertFalse(json.loads(args[args.index("--settings") + 1])["useG1Credits"])
        self.assertEqual("user", json.loads(run.call_args.kwargs["input_text"])["event"])
        self.assertEqual(payload, json.loads(api.extract_gemini_cli_output(receipt)))
        with self.assertRaisesRegex(RuntimeError, "model_identity_mismatch"):
            api.extract_gemini_cli_output({**receipt, "model": "gemini-4-carbon-high"})
        with self.assertRaisesRegex(RuntimeError, "structured_output_missing"):
            api.extract_gemini_cli_output({**receipt, "structured_output": None})

    def test_claude_requires_native_opus_4_8_receipt(self) -> None:
        payload = {"provider": "claude", "review_date": "2026-12-03"}
        envelope = {"cli_exit_code": 0, "is_error": False, "structured_output": payload,
                    "modelUsage": {"claude-opus-4-8": {"outputTokens": 1}}}
        self.assertEqual(payload, json.loads(api.extract_claude_output(envelope)))
        with self.assertRaisesRegex(RuntimeError, "model_identity_mismatch"):
            api.extract_claude_output({**envelope, "modelUsage": {"claude-opus-4-7": {}}})

    def test_claude_dry_run_preserves_its_provider_identity(self) -> None:
        packet = sample_packet()
        raw = build_dry_run_review("claude", "2026-11-23", packet)
        normalized = normalize_payload(provider="claude", review_date="2026-11-23",
                                       raw_payload=raw, raw_text=json.dumps(raw, ensure_ascii=False),
                                       packet=packet)
        self.assertEqual("claude", normalized["provider"])
        self.assertEqual("ACCEPTED", normalized["status"])
        self.assertEqual([], validate(normalized))

    def test_unavailable_provider_is_recorded_after_daily_without_submit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            args = ["run_external_review_host_runner", "--date", "2026-12-03",
                    "--artifacts-dir", tmp, "--provider-mode", "api",
                    "--skip-fog-map-handoff", "--skip-ops-report"]
            with (
                patch.object(sys, "argv", args),
                patch.object(host, "wait_for_daily_ok", return_value=True),
                patch("external_review_api_provider.api_credential",
                      side_effect=lambda provider: "fixture-gemini" if provider == "gemini" else ""),
                patch.object(host, "run_command") as run,
            ):
                self.assertEqual(1, host.main())
                run.assert_not_called()
            receipt = json.loads((Path(tmp) / "host_runner/2026-12-03/host_runner_status_2026-12-03.json").read_text())
            self.assertEqual("FAILED", receipt["status"])
            self.assertIn("EXTERNAL_REVIEW_PROVIDERS_UNAVAILABLE chatgpt", receipt["notes"])

    def test_missing_daily_skips_before_provider_probe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            args = ["run_external_review_host_runner", "--date", "2026-12-03",
                    "--artifacts-dir", tmp, "--provider-mode", "claude",
                    "--skip-fog-map-handoff", "--skip-ops-report"]
            with (
                patch.object(sys, "argv", args),
                patch("external_review_api_provider.provider_available") as probe,
            ):
                self.assertEqual(0, host.main())
                probe.assert_not_called()

    def test_dry_run_refuses_canonical_artifacts_before_creating_attempt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            args = ["run_external_review_host_runner", "--date", "2026-12-03",
                    "--artifacts-dir", tmp, "--provider-mode", "claude", "--dry-run-provider-api"]
            with patch.object(sys, "argv", args), patch.dict(os.environ, {"AI_CORE_TMP_ARTIFACT_ACTIVE": ""}):
                self.assertEqual(1, host.main())
            self.assertFalse((Path(tmp) / "host_runner").exists())

    def test_cli_pair_dispatches_together_and_saves_each_result(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp).resolve()
            date = "2026-11-23"
            review_dir = artifacts / "external_review" / date
            review_dir.mkdir(parents=True)
            packet = review_dir / f"review_packet_{date}.json"
            packet.write_text(json.dumps(sample_packet()))
            packet_sha256 = hashlib.sha256(packet.read_bytes()).hexdigest()
            both_started = Barrier(2)
            failure_saved = Event()
            real_write = host.write_json

            def collect(**kwargs):
                provider = kwargs["provider"]
                self.assertEqual(kwargs["expected_packet_identity"], packet_sha256)
                both_started.wait(timeout=8)
                if provider == "claude":
                    raise RuntimeError("fixture provider failed")
                self.assertTrue(failure_saved.wait(timeout=8), "應先保存 Claude 的失敗回執")
                raw = review_dir / f"gemini_raw_{date}.txt"
                raw.write_text("Gemini 的獨立回件")
                return {"status": "OK", "raw_path": str(raw), "notes": []}

            def record(path, payload):
                real_write(path, payload)
                if (path.name.startswith("host_runner_status_")
                        and payload["claude"]["status"] == "FAILED"):
                    failure_saved.set()

            args = ["run_external_review_host_runner", "--date", date, "--artifacts-dir", str(artifacts),
                    "--provider-mode", "claude", "--skip-fog-map-handoff"]
            with (
                patch.object(sys, "argv", args),
                patch("external_review_api_provider.provider_available", return_value=True),
                patch.object(host, "wait_for_daily_ok", return_value=True),
                patch.object(host, "run_checked") as run,
                patch.object(host, "run_provider", side_effect=collect) as providers,
                patch.object(host, "write_json", side_effect=record),
            ):
                self.assertEqual(1, host.main())

            self.assertEqual({"claude", "gemini"}, {call.kwargs["provider"] for call in providers.call_args_list})
            self.assertEqual(2, providers.call_count)
            self.assertEqual(1, run.call_count)
            result = json.loads((artifacts / "host_runner" / date / f"host_runner_status_{date}.json").read_text())
            self.assertEqual("parallel", result["provider_dispatch"])
            self.assertEqual("PARTIAL", result["status"])
            self.assertEqual("FAILED", result["claude"]["status"])
            self.assertEqual("OK", result["gemini"]["status"])
            self.assertIsNone(result["summary_path"])
            self.assertTrue(Path(result["gemini"]["raw_path"]).is_file())

    def test_cli_adapter_refuses_a_changed_packet_before_submit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "packet.json"
            path.write_text(json.dumps(sample_packet()))
            args = ["external_review_api_provider", "--provider", "gemini", "--gemini-cli",
                    "--date", "2026-11-23", "--packet", str(path), "--packet-sha256", "0" * 64,
                    "--artifacts-dir", tmp]
            with patch.object(sys, "argv", args), patch.object(api, "call_gemini_cli") as send:
                self.assertEqual(1, api.main())
                send.assert_not_called()
            self.assertFalse((Path(tmp) / "2026-11-23").exists())

    def test_normalizer_refuses_packet_replaced_after_submit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            packet, raw, out = (root / name for name in ("packet.json", "raw.txt", "out.json"))
            original = sample_packet()
            packet.write_text(json.dumps(original))
            expected = hashlib.sha256(packet.read_bytes()).hexdigest()
            packet.write_text(json.dumps({**original, "generated_at": "2026-11-23T12:00:00Z"}))
            raw.write_text("{}")
            args = ["normalize_external_review_response", "--provider", "gemini", "--date", "2026-11-23",
                    "--packet", str(packet), "--packet-sha256", expected, "--raw", str(raw), "--out", str(out)]
            with patch.object(sys, "argv", args), patch.object(normalizer, "normalize_payload") as normalize:
                self.assertEqual(1, normalizer.main())
                normalize.assert_not_called()
            self.assertFalse(out.exists())

    def test_failed_cli_response_is_archived_and_checked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            date = "2026-11-23"
            out = root / "external_review" / date
            out.mkdir(parents=True)
            packet = out / "packet.json"
            packet.write_text(json.dumps(sample_packet()))
            packet_sha256 = hashlib.sha256(packet.read_bytes()).hexdigest()
            receipt = out / f"claude_api_response_{date}.json"

            def fail_after_collect(command):
                receipt.write_text('{"is_error": true}')
                return host.CommandResult(command, 1, "", "fixture rejected model")

            with patch.object(host, "run_command", side_effect=fail_after_collect):
                failed = run_provider("claude", date, packet, root, False, "claude", False, "unused",
                                      expected_packet_identity=packet_sha256)

            self.assertEqual("FAILED", failed["status"])
            self.assertEqual(str(receipt), failed["full_response_path"])
            status_path = root / "host_status.json"
            status = host.initial_status(date, root, status_path, root / "host_summary.json",
                                         ("claude", "gemini"), "claude")
            status.update(provider_dispatch="parallel", packet_path=str(packet), packet_identity=packet_sha256,
                          claude=failed)
            self.assertEqual([], validate_status(status, status_path, require_success=False))
            receipt.unlink()
            self.assertTrue(any("claude.full_response" in error
                                for error in validate_status(status, status_path, require_success=False)))

    def test_dry_run_review_matches_external_review_contract(self) -> None:
        packet = sample_packet()
        payload = build_dry_run_review("chatgpt", "2026-11-23", packet)

        self.assertEqual(validate(payload), [])

    def test_dry_run_raw_normalizes_and_verifies(self) -> None:
        packet = sample_packet()
        raw_payload = build_dry_run_review("gemini", "2026-11-23", packet)
        normalized = normalize_payload(
            provider="gemini",
            review_date="2026-11-23",
            raw_payload=raw_payload,
            raw_text=json.dumps(raw_payload, ensure_ascii=False),
            packet=packet,
        )

        self.assertEqual(validate(normalized), [])

    def test_generic_aliases_are_rejected_without_inventing_missing_fields(self) -> None:
        packet = sample_packet()
        raw_payload = {
            "overall": {
                "score": 6.6,
                "confidence": "中等",
                "summary": "強勢動能選股，但需要防追高與停損過寬。",
            },
            "quality": {
                "mainstream_alignment": {"rating": "中上"},
                "relative_strength": {"rating": "高"},
                "risk_control": {"rating": "偏弱"},
                "timing_quality": {"rating": "中等"},
                "theme_fit": {"rating": "中上"},
            },
            "observations": [{"point": "動能強", "evidence": "2330 放量突破。"}],
            "misses": [{"issue": "追高風險", "detail": "2317 開高走低。"}],
            "research_hypotheses": [{"hypothesis": "測試強勢收盤隔日續航", "why": "避免追高。"}],
            "safety": {"manual_review_required": ["停損過寬需覆核"]},
        }
        normalized = normalize_payload(
            provider="chatgpt",
            review_date="2026-11-23",
            raw_payload=raw_payload,
            raw_text=json.dumps(raw_payload, ensure_ascii=False),
            packet=packet,
        )

        self.assertEqual(normalized["status"], "REJECTED")
        self.assertNotIn("overall", normalized)
        self.assertTrue(normalized["safety"]["needs_human_review"])


    def test_overall_assessment_alias_is_rejected_without_schema_conversion(self) -> None:
        packet = sample_packet()
        raw_payload = {
            "status": "review_complete",
            "provider": "chatgpt",
            "overall_assessment": {
                "score_0_to_10": 7.1,
                "confidence_0_to_1": 0.55,
                "summary": "中上偏強，但短線過熱與高價股集中風險明顯。",
            },
            "misses": [
                {
                    "issue": "把爆量強攻誤判為安全起漲",
                    "evidence": "隔日若未能續量站穩高點，可能只是短線情緒高潮。",
                }
            ],
        }
        normalized = normalize_payload(
            provider="chatgpt",
            review_date="2026-07-03",
            raw_payload=raw_payload,
            raw_text=json.dumps(raw_payload, ensure_ascii=False),
            packet=packet,
        )

        self.assertEqual(normalized["status"], "REJECTED")
        self.assertNotIn("overall", normalized)
        self.assertTrue(normalized["safety"]["needs_human_review"])


    def test_host_runner_dry_run_uses_expected_provider_transport(self) -> None:
        cases = (("chatgpt", "api", "api"), ("gemini", "claude", "agy_cli"))
        for provider, mode, transport in cases:
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as tmp:
                artifacts = Path(tmp) / "artifacts"
                packet_path = artifacts / "external_review" / "2026-11-23" / "review_packet_2026-11-23.json"
                packet_path.parent.mkdir(parents=True, exist_ok=True)
                packet_path.write_text(json.dumps(sample_packet(), ensure_ascii=False), encoding="utf-8")

                state = run_provider(
                    provider=provider,
                    run_date="2026-11-23",
                    packet_path=packet_path,
                    artifacts_dir=artifacts,
                    skip_submit=False,
                    provider_mode=mode,
                    dry_run_provider_api=True,
                    command_template="unused",
                )

                self.assertEqual(state["status"], "OK")
                self.assertEqual(state["provider_mode"], mode)
                self.assertEqual(state["preflight"]["mode"], transport)
                self.assertEqual("--gemini-cli" in state["command"], transport == "agy_cli")
                response_path = artifacts / "external_review" / "2026-11-23" / f"{provider}_response_2026-11-23.json"
                self.assertTrue(response_path.exists())
                response = json.loads(response_path.read_text(encoding="utf-8"))
                self.assertEqual(validate(response), [])



class ExternalReviewTimeoutTest(unittest.TestCase):
    """只以 mock 反例驗逾時與原件保存，不啟動 CLI 或外送資料。"""

    def test_cli_timeout_partial_is_archived_before_rejection(self) -> None:
        for provider in ("claude", "gemini"):
            for stdout, stderr in ((None, None), ("partial 正文", "partial stderr"),
                                   (b"partial\xffstdout", b"partial\xfestderr")):
                with self.subTest(provider=provider, stdout=stdout), tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    packet = root / "packet.json"
                    data = sample_packet()
                    packet.write_text(json.dumps(data))
                    date = data["packet_date"]
                    args = ["adapter", "--provider", provider, "--date", date,
                            "--packet", str(packet), "--artifacts-dir", str(root)]
                    if provider == "gemini":
                        args.append("--gemini-cli")
                    failure = subprocess.TimeoutExpired(
                        ["fixture-cli", "MUST_NOT_LEAK_ARGV_OR_SCHEMA"], 600,
                        output=stdout, stderr=stderr,
                    )
                    with (patch.object(sys, "argv", args),
                          patch.object(api, "provider_available", return_value=True),
                          patch.object(api, "claude_cli_path", return_value="/fixture/claude"),
                          patch.object(api.subprocess, "run", side_effect=failure),
                          patch.object(api, "agy_subprocess", side_effect=failure)):
                        self.assertEqual(1, api.main())
                    full = root / date / f"{provider}_api_response_{date}.json"
                    self.assertTrue(full.is_file(), "逾時原件必須先落盤再拒絕")
                    saved = json.loads(full.read_text())
                    self.assertEqual({"type": "TimeoutExpired", "timeout_seconds": 600}, saved["failure"])
                    self.assertIsNone(saved["cli_exit_code"])
                    for key, original in (("partial_stdout", stdout), ("partial_stderr", stderr)):
                        stream = saved[key]
                        if original is None:
                            self.assertIsNone(stream)
                        elif isinstance(original, bytes):
                            self.assertEqual("base64", stream["encoding"])
                            self.assertEqual(original, base64.b64decode(stream["data"], validate=True))
                        else:
                            self.assertEqual({"encoding": "text", "data": original}, stream)
                    collect = json.loads((root / date / f"{provider}_collect_status_{date}.json").read_text())
                    self.assertEqual("FAILED", collect["status"])
                    self.assertIn("TimeoutExpired", collect["errors"][0])
                    self.assertIn("600", collect["errors"][0])
                    self.assertNotIn("MUST_NOT_LEAK_ARGV_OR_SCHEMA", collect["errors"][0])
                    self.assertFalse((root / date / f"{provider}_raw_{date}.txt").exists())

    def test_print_timeout_native_is_saved_unchanged_and_never_accepted(self) -> None:
        from scripts.external_review_provider_contract import gemini_cli_review_payload
        data = sample_packet()
        date = data["packet_date"]
        valid = build_dry_run_review("gemini", date, data)
        for body in ({"response": ""}, {"response": json.dumps(valid)},
                     {"structured_output": valid, "response": json.dumps(valid)}):
            with self.subTest(body_keys=list(body)), tempfile.TemporaryDirectory() as tmp:
                envelope = {"status": "SUCCESS", "finished_reason": "print_timeout",
                            "model": "gemini-4-neon-high", "cli_exit_code": 0,
                            "step_types": ["user_input"], "tool_steps": [],
                            "use_g1_credits": False, "usage": {"total_tokens": 0}, **body}
                original = json.dumps(envelope, sort_keys=True)
                self.assertIsNone(gemini_cli_review_payload(envelope))
                with self.assertRaisesRegex(RuntimeError, "gemini_cli_print_timeout"):
                    api.extract_gemini_cli_output(envelope)
                self.assertEqual(original, json.dumps(envelope, sort_keys=True))
                root = Path(tmp)
                packet = root / "packet.json"
                packet.write_text(json.dumps(data))
                args = ["adapter", "--provider", "gemini", "--gemini-cli", "--date", date,
                        "--packet", str(packet), "--artifacts-dir", str(root)]
                with patch.object(sys, "argv", args), patch.object(api, "call_gemini_cli", return_value=envelope):
                    self.assertEqual(1, api.main())
                saved = json.loads((root / date / f"gemini_api_response_{date}.json").read_text())
                self.assertEqual(envelope, saved)
                collect = json.loads((root / date / f"gemini_collect_status_{date}.json").read_text())
                self.assertEqual("FAILED", collect["status"])
                self.assertEqual(["gemini_cli_print_timeout"], collect["errors"])
                self.assertFalse((root / date / f"gemini_raw_{date}.txt").exists())

    def test_wait_bounds_preserve_native_fields_and_request_constraints(self) -> None:
        data = sample_packet()
        date = data["packet_date"]
        payload = build_dry_run_review("claude", date, data)
        native = {"is_error": False, "modelUsage": {"claude-opus-4-8": {}},
                  "structured_output": payload, "native_extra": "原樣"}
        with (patch.object(api, "claude_cli_path", return_value="/fixture/claude"),
              patch.object(api, "provider_available", return_value=True),
              patch.object(api.subprocess, "run", return_value=subprocess.CompletedProcess(
                  [], 0, json.dumps(native), "")) as run):
            result = api.call_claude(date, data)
        self.assertEqual({**native, "cli_exit_code": 0}, result)
        self.assertEqual(payload, json.loads(api.extract_claude_output(result)))
        self.assertEqual(600, run.call_args.kwargs["timeout"])
        argv = run.call_args.args[0]
        self.assertIn("--no-session-persistence", argv)
        self.assertEqual("claude-opus-4-8", argv[argv.index("--model") + 1])
        self.assertEqual("", argv[argv.index("--tools") + 1])
        payload = build_dry_run_review("gemini", date, data)
        native = {"status": "SUCCESS", "finished_reason": "STOP", "response": json.dumps(payload),
                  "usage": {"total_tokens": 1}, "native_extra": "原樣"}
        events = [{"event": "init", "init": {"model": "gemini-4-neon-high"}},
                  {"event": "result", "result": native}]
        with patch.object(api, "agy_subprocess", return_value=subprocess.CompletedProcess(
                [], 0, "\n".join(map(json.dumps, events)), "")) as run:
            result = api.call_gemini_cli(date, data)
        self.assertEqual({**native, "model": "gemini-4-neon-high", "cli_exit_code": 0,
                          "step_types": [], "tool_steps": [], "use_g1_credits": False}, result)
        self.assertEqual(payload, json.loads(api.extract_gemini_cli_output(result)))
        self.assertEqual(600, run.call_args.kwargs["timeout"])
        argv = run.call_args.args[0]
        self.assertEqual("570s", argv[argv.index("--print-timeout") + 1])
        self.assertEqual("gemini-4-neon-high", argv[argv.index("--model") + 1])
        settings = json.loads(argv[argv.index("--settings") + 1])
        self.assertIs(settings["useG1Credits"], False)
        self.assertEqual([], settings["permissions"]["allow"])


def sample_packet() -> dict:
    # 使用已通過現場驗收的公開十檔 packet，避免兩檔 stub 偽裝成 Top10。
    path = Path(__file__).parent / "fixtures/external_review_mcp/review_packet_2026-11-23.json"
    return json.loads(path.read_text(encoding="utf-8"))



if __name__ == "__main__":
    unittest.main()
