from __future__ import annotations

import errno
import json
import os
import sys
import time
from pathlib import Path
from unittest import mock

import pytest

from app import storage_safety
from app.storage_safety import (
    GlobalPolicy,
    Inventory,
    JobPolicy,
    Sample,
    StorageObservationError,
    measure_paths,
    project_write_snapshot,
    run_guarded_job,
    take_sample,
)


def test_measure_paths_does_not_restat_every_regular_file(tmp_path: Path) -> None:
    """Fog 每分鐘掃描不可對同一 regular file 重複做 metadata stat。"""

    metered = tmp_path / "artifacts" / "autonomous_research"
    metered.mkdir(parents=True)
    expected_bytes = 0
    file_count = 128
    for index in range(file_count):
        payload = b"x" * (index + 1)
        (metered / f"sample-{index:03d}.bin").write_bytes(payload)
        expected_bytes += len(payload)

    original_stat = Path.stat
    regular_file_stat_calls = 0

    def counted_stat(self: Path, *args: object, **kwargs: object):
        nonlocal regular_file_stat_calls
        if self.suffix == ".bin":
            regular_file_stat_calls += 1
        return original_stat(self, *args, **kwargs)

    with mock.patch.object(Path, "stat", counted_stat):
        inventory = measure_paths(tmp_path, ("artifacts/autonomous_research",))

    assert inventory.bytes == expected_bytes
    assert inventory.file_count == file_count
    assert regular_file_stat_calls <= file_count


def test_project_snapshot_fails_closed_when_directory_cannot_be_observed(
    tmp_path: Path,
) -> None:
    """權限拒絕不可被 os.walk 靜默略過，否則 unknown-write 證據不完整。"""

    locked = tmp_path / "artifacts" / "locked"
    locked.mkdir(parents=True)
    (locked / "payload.json").write_text("{}", encoding="utf-8")
    original_scandir = os.scandir

    def deny_locked_directory(path: os.PathLike[str] | str):
        if Path(path) == locked:
            raise PermissionError(errno.EACCES, "fixture denied", str(locked))
        return original_scandir(path)

    with mock.patch("app.storage_safety.os.scandir", side_effect=deny_locked_directory):
        with pytest.raises(RuntimeError, match="WRITE_SNAPSHOT_PERMISSION_DENIED"):
            project_write_snapshot(tmp_path)


def test_fog_take_sample_applies_bounded_meter_deadline(tmp_path: Path) -> None:
    """Fog live meter 必須在 60 秒 cadence 前保留明確停止餘裕。"""

    policy = _job_policy(job="fog-research-worker", sample_interval_seconds=60)
    with (
        mock.patch.object(
            storage_safety,
            "measure_paths",
            return_value=Inventory(bytes=7, file_count=1),
        ) as meter,
        mock.patch.object(
            storage_safety,
            "_measure_host_capacity",
            return_value=(100_000, 50_000, 50_000, "fixture"),
        ),
        mock.patch.object(storage_safety, "process_tree_rss_snapshot", return_value=(0, ())),
        mock.patch.object(storage_safety, "read_swap_bytes", return_value=0),
        mock.patch.object(storage_safety, "read_memory_pressure_level", return_value=1),
    ):
        sample = take_sample(tmp_path, policy)

    assert (sample.project_bytes, sample.project_file_count) == (7, 1)
    assert meter.call_args.kwargs["deadline_seconds"] == 15.0


def test_meter_deadline_has_stable_fail_closed_reason(tmp_path: Path) -> None:
    metered = tmp_path / "artifacts" / "autonomous_research"
    metered.mkdir(parents=True)
    for index in range(8):
        (metered / f"sample-{index}.json").write_text("{}", encoding="utf-8")

    ticks = iter(float(index) for index in range(100))
    with pytest.raises(StorageObservationError) as captured:
        measure_paths(
            tmp_path,
            ("artifacts/autonomous_research",),
            deadline_seconds=2.0,
            monotonic_clock=lambda: next(ticks),
        )

    assert captured.value.reason == "METER_PATHS_PROBE_DEADLINE_EXCEEDED"


def test_guard_persists_observation_reason_without_generic_internal_code(
    tmp_path: Path,
) -> None:
    (tmp_path / "output").mkdir()
    calls = 0

    def sampler(_pid: int | None) -> Sample:
        nonlocal calls
        calls += 1
        raise StorageObservationError("METER_PATHS_PROBE_DEADLINE_EXCEEDED")

    result = run_guarded_job(
        tmp_path,
        _global_policy(),
        _job_policy(),
        (),
        ["/bin/sleep", "30"],
        sampler=sampler,
    )
    receipt = json.loads(
        (tmp_path / "logs/storage_safety/daily_latest.json").read_text(encoding="utf-8")
    )

    assert result == 70
    assert calls == 1
    assert "METER_PATHS_PROBE_DEADLINE_EXCEEDED" in receipt["reasons"]
    assert "GUARD_INTERNAL_ERROR_StorageObservationError" not in receipt["reasons"]


def _global_policy() -> GlobalPolicy:
    return GlobalPolicy(
        start_min_free_bytes=1024,
        start_min_free_percent=0.01,
        runtime_min_free_bytes=512,
        runtime_min_free_percent=0.01,
        require_swap_metric=True,
        log_max_bytes=4096,
        log_backups=2,
    )


def _job_policy(**overrides: object) -> JobPolicy:
    values: dict[str, object] = {
        "job": "daily",
        "launch_verified": True,
        "verification_basis": "bounded fixture",
        "meter_paths": ("output", "logs"),
        "registered_write_paths": ("output", "logs"),
        "cleanup_rule_ids": (),
        "max_bytes": 1024 * 1024,
        "max_file_count": 100,
        "max_process_tree_rss_bytes": 1024 * 1024,
        "max_swap_growth_bytes": 1024 * 1024,
        "expected_growth_bytes_per_hour": 1024 * 1024,
        "spike_window_seconds": 60,
        "stabilize_after_seconds": 60,
        "reclaim_after_seconds": 3600,
        "retention_days": 1,
        "sample_interval_seconds": 1,
    }
    values.update(overrides)
    return JobPolicy(**values)


@pytest.mark.parametrize(
    ("phase", "problem"),
    [(phase, problem) for phase in ("preflight", "live", "final")
     for problem in ("none", "permission", "cause", "context", "other-job",
                     "unknown-write", "audit", "capacity", "worker-lock", "receipt")
     if phase != "preflight" or problem not in {"unknown-write", "audit", "capacity"}]
    + [("zero-live", "none")],
)
def test_fog_meter_timeout_retries_only_after_verified_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, phase: str, problem: str,
) -> None:
    """純 meter 逾時可重試；混合錯誤、盤點／落盤失敗仍持久停損。"""

    monkeypatch.setenv("AI_CORE_CACHE_MODE", "directory")
    monkeypatch.setenv("TOP10_PROCESS_IDENTITY_MODE", "validation-libproc")
    job = "daily" if problem == "other-job" else "fog-research-worker"
    policy = _job_policy(job=job)
    _, _, rules = storage_safety.load_policy(
        Path(__file__).parents[1] / "docs/operations/top10-storage-policy.json", job,
    )
    output = tmp_path / "output"
    cache_root = output / "cache"
    cache_root.mkdir(parents=True)
    instances: list[object] = []
    observations: list[int | None] = []
    failed = False
    live_reads = 0
    clock = [0.0]
    final_decisions: list[dict] = []
    injected = {"audit": False, "receipt": False}

    class Cache:
        directory_mode = True
        max_bytes = 1024 * 1024
        max_files = 100

        def __init__(self, *args: object, **kwargs: object) -> None:
            self.root = cache_root
            self.root_identity = (cache_root.stat().st_dev, cache_root.stat().st_ino)
            instances.append(self)

        def sample(self, **kwargs: object) -> dict:
            return {
                "roots": [{"name": "fixture", "path": str(self.root), "bytes": 0, "files": 0}],
                "managed_contract": {"device": self.root_identity[0], "volume_uuid": "fixture"},
            }

        def reclaim_expired_before_child(self, **kwargs: object) -> None:
            pass

        def materialize(self) -> dict:
            return {"TMPDIR": str(self.root)}

        def close(self) -> None:
            pass

    def sampler(pid: int | None) -> Sample:
        nonlocal failed, live_reads
        observations.append(pid)
        if pid is not None:
            live_reads += 1
        should_fail = not failed and (
            phase == "preflight"
            or (phase == "zero-live" and pid is not None)
            or (phase == "live" and pid is not None and live_reads >= 2)
            or (phase == "final" and pid is None and live_reads >= 1)
        )
        if should_fail:
            failed = True
            if phase in {"live", "zero-live"}:
                deadline = time.monotonic() + 2
                while not (output / "started").exists() and time.monotonic() < deadline:
                    time.sleep(0.01)
                assert (output / "started").exists(), "fixture child 未啟動"
            if problem == "unknown-write":
                (tmp_path / "unexpected").write_text("fixture", encoding="utf-8")
            if problem == "worker-lock":
                (tmp_path / "logs/fog_research_worker.lock").mkdir()
            reason = ("METER_PATHS_PERMISSION_DENIED" if problem == "permission"
                      else "METER_PATHS_PROBE_DEADLINE_EXCEEDED")
            error = StorageObservationError(reason)
            if problem in {"cause", "context"}:
                try:
                    raise PermissionError("fixture")
                except PermissionError:
                    if problem == "cause":
                        raise error from PermissionError("fixture cause")
                    raise error
            raise error
        if failed and problem == "audit":
            injected["audit"] = True
            raise StorageObservationError("METER_PATHS_PROBE_DEADLINE_EXCEEDED")
        return Sample(
            time.time(), policy.max_bytes + 1 if failed and problem == "capacity" else 0,
            0, 1024**4, 512 * 1024**3, 0, 0,
            boot_volume_path=str(storage_safety._BOOT_VOLUME_PATH),
            boot_volume_total_bytes=1024**4, boot_volume_free_bytes=512 * 1024**3,
            boot_volume_raw_free_bytes=512 * 1024**3,
            boot_volume_capacity_source=("macos_foundation_important_usage"
                                         if sys.platform == "darwin" else "shutil.disk_usage"),
            host_boot_shared_container=False,
        )

    monkeypatch.setattr(storage_safety, "ExternalCache", Cache)
    monkeypatch.setattr(storage_safety, "_external_cache_spawn_command", lambda r, p, c, a: a)
    original_write = storage_safety._atomic_json

    def write(path: Path, payload: dict) -> None:
        if problem == "receipt" and payload.get("status") == "TIMEOUT_SKIPPED":
            injected["receipt"] = True
            raise OSError("fixture receipt failure")
        original_write(path, payload)

    monkeypatch.setattr(storage_safety, "_atomic_json", write)
    original_decision = storage_safety.evaluate_runtime

    def decision(gp, jp, samples, **kwargs):
        result = original_decision(gp, jp, samples, **kwargs)
        if any(sample.phase == "final" for sample in samples):
            final_decisions.append({
                "reasons": list(result.reasons),
                "live_count": sum(sample.phase == "live" for sample in samples),
            })
        return result

    monkeypatch.setattr(storage_safety, "evaluate_runtime", decision)

    def wait(child, timeout):
        clock[0] += timeout
        if phase == "final" or failed:
            (output / "finish").touch()
            return child.wait(timeout=2)
        # 只推進注入時鐘，下一個既有取樣點再拋 timeout；不改正式 deadline。
        return None

    def run() -> int:
        nonlocal live_reads
        live_reads = 0
        clock[0] = 0.0
        (output / "finish").unlink(missing_ok=True)
        return run_guarded_job(
            tmp_path, _global_policy(), policy, rules,
            ["/bin/sh", "-c", "echo started > output/started; "
             "while [ ! -f output/finish ]; do /bin/sleep 0.01; done"],
            sampler=sampler, external_cache_required=True,
            monotonic_clock=lambda: clock[0], process_waiter=wait,
        )

    result = run()
    receipt = json.loads((tmp_path / f"logs/storage_safety/{job}_latest.json").read_text())
    marker = tmp_path / f"logs/storage_safety/restart_denied/{job}.json"
    expected_skip = problem == "none" and phase != "zero-live"
    if os.environ.get("TMP_ARTIFACT_ROOT"):
        evidence = Path(os.environ["TMP_ARTIFACT_ROOT"]) / "evidence"
        (evidence / f"meter-{phase}-{problem}.json").write_text(json.dumps({
            "receipt": receipt, "final_decisions": final_decisions,
            "injected": injected, "expected_skip": expected_skip,
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    assert receipt["internal_error"]["type"] == "StorageObservationError", receipt
    assert result == (75 if expected_skip else 70), receipt.get("reasons")
    assert marker.exists() is not expected_skip
    if expected_skip:
        assert receipt["status"] == "TIMEOUT_SKIPPED"
        assert receipt["timeout_cleanup_verified"] is True
        assert receipt["next_cycle_requires_fresh_admission"] is True
        if phase == "live":
            assert receipt["final_process_group_quiescent"] is True
        if phase in {"live", "final"}:
            assert final_decisions[-1]["live_count"] >= 1
            assert final_decisions[-1]["reasons"] == []
            assert receipt["reasons"] == ["METER_PATHS_PROBE_DEADLINE_EXCEEDED"]
        if problem == "none":
            count = len(observations)
            assert run() == 0
            assert len(instances) == 2 and len(observations) > count
    else:
        assert receipt["status"] == "STOPPED"
        assert run() == 75
        assert len(instances) == 1
        if phase == "zero-live":
            assert "MISSING_VALID_LIVE_RESOURCE_SAMPLE" in final_decisions[-1]["reasons"]
        elif problem in {"worker-lock", "receipt"}:
            if phase != "preflight":
                assert final_decisions[-1]["reasons"] == []
            else:
                assert final_decisions == []
            if problem == "receipt":
                assert injected["receipt"]
        elif problem == "audit":
            assert injected["audit"]
        elif problem == "capacity":
            assert "PROJECT_BYTES_BUDGET_EXCEEDED" in final_decisions[-1]["reasons"]
