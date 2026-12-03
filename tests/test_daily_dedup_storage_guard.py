"""重現同日已送達後，Daily wrapper 快於首筆 live 採樣完成的時序。"""

import hashlib
import json
import shutil
import subprocess
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app import storage_safety
from scripts.openclaw_gateway_sender import stable_idempotency_key
from scripts.verify_daily_publish_wrapper_guards import CATCH_UP_DATE, build_fake_project
from tests.test_storage_safety import Sample, fixture_global_policy, fixture_job_policy


PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def confirmed_daily(tmp_path, monkeypatch):
    root = tmp_path
    build_fake_project(root)
    for relative in (
        "scripts/record_top10_publish_event.py",
        "scripts/build_top10_agent_status_rollup.py",
        "scripts/top10_agent_status.py",
        "docs/architecture/top10_harness_team.dashboard.json",
    ):
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(PROJECT_ROOT / relative, target)

    today = datetime.now(ZoneInfo("Asia/Taipei")).date().isoformat()
    monkeypatch.setenv("TOP10_RUN_DATE", today)
    monkeypatch.delenv("TOP10_BACKFILL", raising=False)
    monkeypatch.delenv("TOP10_EXTERNAL_CACHE_ROOT", raising=False)
    message = root / "artifacts" / f"clawd_publish_message_{today}.md"
    payload = root / "artifacts" / f"clawd_publish_payload_{today}.json"
    receipt = root / "artifacts" / f"clawd_send_status_{today}.json"
    target = "channel:123456789012345678"
    content = "已送出的日報\n"
    message.write_text(content, encoding="utf-8")
    key = stable_idempotency_key(f"daily-publish:{today}", channel="discord", target=target, message=content)
    payload.write_text(json.dumps({
        "schema_version": "clawd-publish-payload.v1", "ranking_date": today,
        "delivery": {"status": "READY_FOR_CLAWD", "channel": "discord", "to": target},
        "source": {"ranking_source": {"delivery_safe": True}},
        "artifacts": {"message": str(message)}, "message_markdown": content,
    }))
    send_status = {
        "schema_version": "clawd-send-status.v2", "status": "OK", "delivery_outcome": "CONFIRMED",
        "exit_code": 0, "errors": [], "retry_allowed": False,
        "message_date": today, "run_id": f"daily-{today}", "dry_run": False, "send_attempted": True,
        "message_path": str(message), "payload_path": str(payload), "channel": "discord", "target": target,
        "message_sha256": hashlib.sha256(content.encode()).hexdigest(), "idempotency_key": key,
        "receipt": {"idempotency_key": key, "message_id": "123456789012345678"},
    }
    receipt.write_text(json.dumps(send_status))
    (root / "config/automation.yaml").write_text(
        f"timezone: Asia/Taipei\nnotify:\n  clawd_channel: discord\n  clawd_to: '{target}'\n"
        "  ops_clawd_enabled: false\n",
    )
    subprocess.run(
        [str(root / ".venv/bin/python"), "scripts/record_top10_publish_event.py",
         "--run-date", today, "--status", "ok", "--message", str(message), "--recover-confirmed-send"],
        cwd=root, check=True, capture_output=True,
    )
    return today, message, payload, receipt, send_status


def run_guard(root, monkeypatch, *, live=False, sample_failure=None):
    process = None
    spawn = storage_safety._spawn_verified_process_group

    def capture_process(*args, **kwargs):
        nonlocal process
        process, identity = spawn(*args, **kwargs)
        return process, identity

    def sampler(pid):
        if pid is not None and not live:
            # 讓實際 wrapper 完成後再回傳量測，重現 production 的 final 分類。
            assert process is not None and process.pid == pid
            process.wait(timeout=6)
        free = 0 if sample_failure == "capacity" and process is not None else 50_000
        rss = None if pid is None or sample_failure == "rss" else 0
        if sample_failure == "final-rss" and pid is not None:
            rss = 2 * 1024**2
        swap = None if sample_failure == "final-swap" and process is not None else 0
        return Sample(time.time(), 0, 0, 100_000, free, rss, swap)

    with monkeypatch.context() as scoped:
        scoped.setattr(storage_safety, "_spawn_verified_process_group", capture_process)
        result = storage_safety.run_guarded_job(
            root, fixture_global_policy(),
            fixture_job_policy(meter_paths=("artifacts", "logs"), registered_write_paths=("artifacts", "logs"),
                               sample_interval_seconds=10),
            (), ["/bin/bash", str(root / "scripts/run_daily_publish.sh")],
            sampler=sampler, monotonic_clock=time.monotonic,
        )
    state = json.loads((root / "logs/storage_safety/daily_latest.json").read_text())
    return result, state


def test_confirmed_daily_finishes_before_first_live_sample(tmp_path, monkeypatch, confirmed_daily):
    root = tmp_path
    _, _, _, receipt, _ = confirmed_daily
    original = receipt.read_bytes()
    result, state = run_guard(root, monkeypatch)
    assert not (root / "artifacts/automation_status.json").exists()
    assert not (root / "artifacts/fake_send_args.json").exists()
    assert not (root / "artifacts/fake_ops_args.json").exists()
    assert receipt.read_bytes() == original
    assert not any(sample["phase"] == "live" for sample in state["samples"])
    assert result == 0, (result, state["status"], state["child_exit_code"], state["reasons"])
    assert state["status"] == "OK"
    assert state["child_exit_code"] == 76
    assert state["final_process_group_quiescent"] is True
    assert state["daily_publish_outcome"] == "ALREADY_CONFIRMED"
    assert state["summary"]["peak_rss_bytes"] is None
    assert not (root / "logs/storage_safety/restart_denied/daily.json").exists()


@pytest.mark.parametrize("scenario", [
    "pending", "unknown", "corrupt", "date", "target", "content", "source", "ops", "contradictory",
])
def test_untrusted_or_non_dedup_exit_does_not_waive_sampling(tmp_path, monkeypatch, confirmed_daily, scenario):
    _, message, payload, receipt, send_status = confirmed_daily
    if scenario in ("pending", "unknown"):
        send_status.update(status=f"DELIVERY_{scenario.upper()}", delivery_outcome="UNKNOWN")
    elif scenario == "date":
        send_status["message_date"] = "2000-01-03"
    elif scenario == "target":
        # 保留 payload／收據互相一致，驗證真正綁定的是現行設定目標。
        config = tmp_path / "config/automation.yaml"
        config.write_text(config.read_text().replace(send_status["target"], "channel:987654321012345678"))
    elif scenario == "content":
        message.write_text("message was changed\n")
    elif scenario == "source":
        data = json.loads(payload.read_text())
        data["source"]["ranking_source"]["delivery_safe"] = False
        payload.write_text(json.dumps(data))
    elif scenario == "ops":
        config = tmp_path / "config/automation.yaml"
        config.write_text(config.read_text().replace("ops_clawd_enabled: false", "ops_clawd_enabled: true"))
    elif scenario == "contradictory":
        send_status.update(exit_code=1, errors=["send failed"])
    receipt.write_text("{" if scenario == "corrupt" else json.dumps(send_status))
    original = receipt.read_bytes()

    result, state = run_guard(tmp_path, monkeypatch)
    assert result == 70
    assert state["status"] == "STOPPED"
    assert state["child_exit_code"] == 2
    assert "MISSING_VALID_LIVE_RESOURCE_SAMPLE" in state["reasons"]
    assert "daily_publish_outcome" not in state
    assert (tmp_path / "logs/storage_safety/restart_denied/daily.json").is_file()
    assert not (tmp_path / "artifacts/automation_status.json").exists()
    assert not (tmp_path / "artifacts/fake_send_args.json").exists()
    assert (tmp_path / "artifacts/fake_ops_args.json").exists() == (scenario == "ops")
    assert receipt.read_bytes() == original


@pytest.mark.parametrize("exit_code", [2, 76])
def test_missing_live_sample_on_real_work_remains_denied(tmp_path, monkeypatch, confirmed_daily, exit_code):
    _, _, _, receipt, _ = confirmed_daily
    receipt.unlink()
    daily = tmp_path / "scripts/run_daily.sh"
    daily.write_text(f"#!/bin/bash\ntouch artifacts/work-ran\nexit {exit_code}\n")
    result, state = run_guard(tmp_path, monkeypatch)

    assert (tmp_path / "artifacts/work-ran").is_file()
    assert result == 70
    assert state["child_exit_code"] == (1 if exit_code == 76 else 2)
    assert "MISSING_VALID_LIVE_RESOURCE_SAMPLE" in state["reasons"]
    assert "daily_publish_outcome" not in state
    assert (tmp_path / "logs/storage_safety/restart_denied/daily.json").is_file()


@pytest.mark.parametrize(("sample_failure", "reason"), [
    ("capacity", "HOST_RUNTIME_FREE_SPACE_BELOW_THRESHOLD"),
    ("rss", "RSS_METRIC_UNAVAILABLE"),
    ("final-rss", "PROCESS_TREE_RSS_BUDGET_EXCEEDED"),
    ("final-swap", "SWAP_METRIC_UNAVAILABLE"),
])
def test_confirmed_daily_preserves_resource_stops(tmp_path, monkeypatch, confirmed_daily, sample_failure, reason):
    result, state = run_guard(
        tmp_path, monkeypatch, live=sample_failure == "rss", sample_failure=sample_failure,
    )
    assert result == 70
    assert reason in state["reasons"]
    assert "daily_publish_outcome" not in state


def test_next_report_date_runs_normally_after_dedup(tmp_path, monkeypatch, confirmed_daily):
    today, _, _, old_receipt, send_status = confirmed_daily
    assert run_guard(tmp_path, monkeypatch)[0] == 0
    original = old_receipt.read_bytes()
    next_date = (date.fromisoformat(today) + timedelta(days=1)).isoformat()
    monkeypatch.setenv("TOP10_RUN_DATE", next_date)
    daily = tmp_path / "scripts/run_daily.sh"
    daily.write_text(daily.read_text().replace(CATCH_UP_DATE, next_date).replace(
        '"channel": "fake", "to": "fake"', f'"channel": "discord", "to": "{send_status["target"]}"',
    ))
    config = tmp_path / "config/automation.yaml"
    config.write_text(config.read_text() + "  clawd_enabled: true\n  clawd_dry_run: false\n")

    next_receipt = tmp_path / "artifacts" / f"clawd_send_status_{next_date}.json"
    message = tmp_path / "artifacts" / f"clawd_publish_message_{next_date}.md"
    content = f"# Top10 {next_date}\n"
    key = stable_idempotency_key(f"daily-publish:{next_date}", channel="discord",
                                 target=send_status["target"], message=content)
    send_status.update(message_date=next_date, run_id=f"daily-{next_date}", message_path=str(message),
                       message_sha256=hashlib.sha256(content.encode()).hexdigest(), idempotency_key=key,
                       receipt={"idempotency_key": key, "message_id": "123456789012345679"})
    sender = tmp_path / "scripts/send_clawd_publish_message.py"
    sender.write_text("from pathlib import Path\n"
                      f"Path({str(next_receipt)!r}).write_text({json.dumps(send_status)!r})\n")

    result, state = run_guard(tmp_path, monkeypatch, live=True)
    assert result == 0, (result, state["status"], state["child_exit_code"], state["reasons"])
    assert state["child_exit_code"] == 0
    assert any(sample["phase"] == "live" for sample in state["samples"])
    assert json.loads(next_receipt.read_text())["message_date"] == next_date
    assert old_receipt.read_bytes() == original
    assert not (tmp_path / "logs/storage_safety/restart_denied/daily.json").exists()


def test_dedup_projection_failure_archives_stop(tmp_path, monkeypatch, confirmed_daily):
    atomic = storage_safety._atomic_json

    def fail_projection(path, payload):
        if path.name == "daily_latest.json" and payload.get("daily_publish_outcome") == "ALREADY_CONFIRMED":
            raise OSError("模擬成功投影寫入失敗")
        return atomic(path, payload)

    monkeypatch.setattr(storage_safety, "_atomic_json", fail_projection)
    result, state = run_guard(tmp_path, monkeypatch)
    assert result == 70
    assert state["status"] == "STOPPED"
    guard = tmp_path / "logs/storage_safety"
    archive = list((guard / "receipts/daily").glob("*.json"))
    assert len(archive) == 1 and json.loads(archive[0].read_bytes()) == state
    assert (guard / "restart_denied/daily.json").is_file()
