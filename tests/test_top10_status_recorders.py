from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from scripts import record_top10_daily_status_events as daily_recorder
from scripts.record_top10_daily_status_events import build_daily_events
from scripts.top10_agent_status import read_manifest, validate_event, write_agent_event


class Top10StatusRecorderTest(unittest.TestCase):
    def setUp(self) -> None:
        self.manifest = read_manifest(Path("docs/architecture/top10_harness_team.dashboard.json"))

    def test_previous_day_success_cannot_be_relabelled_as_today(self):
        """原始故障接縫：昨日八個成功節點不得換日期後繼續成功。"""
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp)
            events = build_daily_events(
                status=sample_automation_status(artifacts),
                status_path=artifacts / "automation_status.json",
                artifacts_dir=artifacts,
                run_date="2026-06-24",
                run_id="daily-2026-06-24",
            )
            self.assertFalse(any(event["status"] == "ok" for event in events))
            harness = next(event for event in events if event["agent_id"] == "harness_runner")
            self.assertEqual((harness["status"], harness["decision"]), ("failed", "stop"))

    def test_current_invocation_rejects_stale_or_invalid_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp)
            for changes, boundary in [
                ({}, "2026-06-23T12:01:00+00:00"),
                ({"mode": "retrain"}, "2026-06-23T11:59:59+00:00"),
                ({"run_date": None}, "2026-06-23T11:59:59+00:00"),
                ({"started_at": None}, "2026-06-23T11:59:59+00:00"),
                ({"started_at": "invalid"}, "2026-06-23T11:59:59+00:00"),
                ({"started_at": "2026-06-23T12:00:00"}, "2026-06-23T11:59:59+00:00"),
                ({"started_at": "2999-06-23T12:00:00+00:00"}, "2026-06-23T11:59:59+00:00"),
                # 同秒舊 run 仍要拒絕，不能把 wrapper 起點截成整秒。
                ({}, "2026-06-23T12:00:00.000001+00:00"),
            ]:
                with self.subTest(changes=changes, boundary=boundary):
                    status = {**sample_automation_status(artifacts), **changes}
                    events = build_daily_events(
                        status=status, status_path=artifacts / "automation_status.json",
                        artifacts_dir=artifacts, run_date="2026-06-23", run_id="daily-2026-06-23",
                        min_started_at_epoch=datetime.fromisoformat(boundary).timestamp(),
                    )
                    self.assertFalse(any(event["status"] == "ok" for event in events))
                    self.assertFalse(any(event["metrics"].get("steps") for event in events))
                    self.assertEqual(events[0]["status"], "failed")
                    self.assertFalse(events[0]["metrics"]["input_status_accepted"])
                    self.assertIsNotNone(events[0]["failure_reason"])
                    for event in events:
                        self.assertEqual(validate_event(event, self.manifest), [])

    def test_nonzero_runner_exit_overrides_success_steps(self):
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp)
            events = build_daily_events(
                status=sample_automation_status(artifacts), status_path=artifacts / "automation_status.json",
                artifacts_dir=artifacts, run_date="2026-06-23", run_id="daily-2026-06-23",
                min_started_at_epoch=datetime.fromisoformat("2026-06-23T11:59:59+00:00").timestamp(),
                runner_exit_code=143,
            )
            self.assertFalse(any(event["status"] == "ok" for event in events))
            self.assertEqual(events[0]["status"], "failed")
            self.assertIn("143", events[0]["failure_reason"])
            self.assertEqual(events[0]["metrics"]["runner_exit_code"], 143)

    def test_missing_invocation_boundary_cannot_accept_same_day_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp)
            events = build_daily_events(
                status=sample_automation_status(artifacts), status_path=artifacts / "automation_status.json",
                artifacts_dir=artifacts, run_date="2026-06-23", run_id="daily-2026-06-23",
            )
            self.assertFalse(any(event["status"] == "ok" for event in events))

    def test_cli_records_failure_when_status_is_missing_or_invalid(self):
        for contents in [None, "{", "[]"]:
            with self.subTest(contents=contents), tempfile.TemporaryDirectory() as tmp:
                artifacts = Path(tmp)
                status_path = artifacts / "automation_status.json"
                if contents is not None:
                    status_path.write_text(contents, encoding="utf-8")
                argv = ["recorder", "--run-date", "2026-06-23", "--status", str(status_path),
                        "--artifacts-dir", str(artifacts), "--skip-rollup",
                        "--min-started-at-epoch", str(datetime.fromisoformat("2026-06-23T11:59:59+00:00").timestamp()),
                        "--runner-exit-code", "143"]
                with patch("sys.argv", argv):
                    self.assertNotEqual(daily_recorder.main(), 0)
                event_path = artifacts / "harness_status/2026-06-23/daily-2026-06-23/events/harness_runner.json"
                event = json.loads(event_path.read_text(encoding="utf-8"))
                self.assertEqual((event["status"], event["decision"]), ("failed", "stop"))
                self.assertEqual(event["metrics"]["runner_exit_code"], 143)

    def test_current_skipped_backfill_uses_invocation_time_not_calendar_date(self):
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp)
            status = {**sample_automation_status(artifacts), "run_date": "2020-01-01",
                      "status": "SKIPPED", "steps": [], "skip_reason": "non-trading day"}
            events = build_daily_events(
                status=status, status_path=artifacts / "automation_status_2020-01-01.json",
                artifacts_dir=artifacts, run_date="2020-01-01", run_id="daily-2020-01-01",
                min_started_at_epoch=datetime.fromisoformat(status["started_at"]).timestamp(),
            )
            self.assertEqual(events[0]["status"], "skipped")
            self.assertTrue(events[0]["metrics"]["input_status_accepted"])

    def test_daily_wrapper_propagates_failure_and_rejects_old_status(self):
        """只複製 wrapper，以 fake runner 退出 143，再跑真 recorder；不啟動 daily。"""
        source = Path(__file__).resolve().parents[1]
        for previous_date in ["2026-06-23", "2026-06-24"]:
            with self.subTest(previous_date=previous_date), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                scripts = root / "scripts"
                scripts.mkdir()
                wrapper = scripts / "run_daily.sh"
                wrapper.write_bytes((source / "scripts/run_daily.sh").read_bytes())
                artifacts = root / "artifacts"
                artifacts.mkdir()
                status = {**sample_automation_status(artifacts), "run_date": previous_date}
                status_path = artifacts / "automation_status.json"
                status_path.write_text(json.dumps(status), encoding="utf-8")
                original = status_path.read_bytes()
                fake_python = root / "fake-python"
                fake_python.write_text('''#!/bin/bash
case "$1" in
  -c) exec "$TEST_REAL_PYTHON" "$@" ;;
  -m) exit 143 ;;
  scripts/print_daily_status.py) exit 1 ;;
  scripts/record_top10_daily_status_events.py)
    shift
    exec "$TEST_REAL_PYTHON" -B "$TEST_SOURCE/scripts/record_top10_daily_status_events.py" "$@" \\
      --artifacts-dir "$TEST_ARTIFACTS" --manifest "$TEST_SOURCE/docs/architecture/top10_harness_team.dashboard.json" ;;
  *) exit 99 ;;
esac
''', encoding="utf-8")
                fake_python.chmod(0o755)
                result = subprocess.run(
                    ["/bin/bash", str(wrapper)], cwd=root, capture_output=True, text=True, timeout=30,
                    env={**os.environ, "TEST_REAL_PYTHON": sys.executable, "TEST_SOURCE": str(source),
                         "TEST_ARTIFACTS": str(artifacts), "TOP10_DAILY_PYTHON": str(fake_python),
                         "TOP10_RUN_DATE": "2026-06-24", "TOP10_BACKFILL": "0",
                         "TOP10_ENABLE_PRODUCTION_TRAIL10_SHADOW": "0",
                         "TOP10_ENABLE_PRODUCTION_TRAIL10_DAILY_REPORT_DRY_RUN": "0",
                         "PYTHONDONTWRITEBYTECODE": "1"},
                )
                self.assertEqual(result.returncode, 143, result.stdout + result.stderr)
                event_dir = artifacts / "harness_status/2026-06-24/daily-2026-06-24/events"
                events = [json.loads(path.read_text(encoding="utf-8")) for path in event_dir.glob("*.json")]
                self.assertEqual(len(events), 8, result.stdout + result.stderr)
                self.assertFalse(any(event["status"] == "ok" for event in events))
                harness = next(event for event in events if event["agent_id"] == "harness_runner")
                self.assertEqual(harness["status"], "failed")
                self.assertEqual(harness["metrics"]["runner_exit_code"], 143)
                self.assertIn("143", harness["failure_reason"])
                self.assertEqual(status_path.read_bytes(), original)

    def test_daily_status_builds_harness_events_without_absolute_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp)
            status_path = artifacts / "automation_status.json"
            status = sample_automation_status(artifacts)
            status_path.write_text(json.dumps(status, ensure_ascii=False), encoding="utf-8")

            events = build_daily_events(
                status=status,
                status_path=status_path,
                artifacts_dir=artifacts,
                run_date="2026-06-23",
                run_id="daily-2026-06-23",
                min_started_at_epoch=datetime.fromisoformat(status["started_at"]).timestamp(),
            )

            self.assertEqual(
                [event["agent_id"] for event in events],
                [
                    "harness_runner",
                    "preflight",
                    "data_etl",
                    "data_quality_gate",
                    "ranking",
                    "anomaly_circuit_breaker",
                    "outcome_tracker",
                    "ops_reporter",
                ],
            )
            for event in events:
                self.assertEqual(validate_event(event, self.manifest), [])
                for key in ("input_refs", "artifact_paths"):
                    self.assertFalse(any(str(item).startswith("/Users/") for item in event[key]))
                    self.assertFalse(any(str(item).startswith("/private/") for item in event[key]))

            ranking = next(event for event in events if event["agent_id"] == "ranking")
            self.assertEqual(ranking["status"], "ok")
            self.assertEqual(ranking["decision"], "pass")
            anomaly = next(event for event in events if event["agent_id"] == "anomaly_circuit_breaker")
            self.assertEqual(anomaly["status"], "ok")
            self.assertEqual(anomaly["decision"], "pass")
            self.assertEqual(anomaly["metrics"]["optional_skipped_steps"][0]["name"], "daily.postcheck")
            ops = next(event for event in events if event["agent_id"] == "ops_reporter")
            self.assertEqual(ops["discord_channel"], "ops_progress_channel")

    def test_daily_events_can_be_written_and_rolled_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = Path(tmp)
            status_path = artifacts / "automation_status.json"
            status = sample_automation_status(artifacts)
            for event in build_daily_events(
                status=status,
                status_path=status_path,
                artifacts_dir=artifacts,
                run_date="2026-06-23",
                run_id="daily-2026-06-23",
                min_started_at_epoch=datetime.fromisoformat(status["started_at"]).timestamp(),
            ):
                write_agent_event(event, artifacts_dir=artifacts)

            event_path = artifacts / "harness_status" / "2026-06-23" / "daily-2026-06-23" / "events" / "ranking.json"
            self.assertTrue(event_path.exists())
            payload = json.loads(event_path.read_text(encoding="utf-8"))
            self.assertEqual(payload["agent_id"], "ranking")


def sample_automation_status(artifacts: Path) -> dict:
    started = "2026-06-23T12:00:00+00:00"
    finished = "2026-06-23T12:10:00+00:00"
    ranking = artifacts / "ranking_2026-06-23.csv"
    decision_quality = artifacts / "decision_quality_2026-06-23.json"
    market_context = artifacts / "market_context_2026-06-23.json"
    return {
        "schema_version": "automation-status.v1",
        "run_date": "2026-06-23",
        "mode": "daily",
        "status": "OK",
        "dry_run": False,
        "started_at": started,
        "finished_at": finished,
        "errors": [],
        "steps": [
            step("resource_guard.daily", "OK"),
            step("daily.schema", "OK"),
            step("daily.run_date", "OK"),
            step("model.exists", "OK"),
            step("data.freshness.preflight", "OK"),
            step("etl", "OK"),
            step("data.validate", "OK"),
            step("data.freshness.after_etl", "OK"),
            step("ranking", "OK"),
            step("ranking.artifact", "OK", str(ranking)),
            step("candidate.persistence", "OK"),
            step("weekly.snapshot", "OK"),
            step("market.context", "OK"),
            step("decision.quality", "OK"),
            step("decision.quality.artifact", "OK", str(decision_quality)),
            step("daily.postcheck", "SKIPPED", "config daily.postcheck_enabled=false"),
        ],
        "metadata": {
            "ranking_artifact": str(ranking),
            "decision_quality_artifact": str(decision_quality),
            "market_context_artifact": str(market_context),
            "data_freshness": {
                "datasets": {
                    "features.parquet": {
                        "path": str(artifacts / "data" / "clean" / "features.parquet"),
                        "latest_date": "2026-06-23",
                    }
                }
            },
        },
    }


def step(name: str, status: str, message: str | None = None) -> dict:
    return {
        "name": name,
        "status": status,
        "message": message,
        "started_at": "2026-06-23T12:00:00+00:00",
        "finished_at": "2026-06-23T12:00:01+00:00",
        "exit_code": 0 if status == "OK" else None,
    }


if __name__ == "__main__":
    unittest.main()
