from __future__ import annotations

import errno
import hashlib
import json
import os
import plistlib
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from unittest import mock
import pytest
from app.external_cache import FIELDS

import app.storage_safety as storage_safety


PROJECT_ROOT = Path(__file__).resolve().parents[1]
REAL_BOOT_VOLUME_PROBE = storage_safety._measure_boot_volume_capacity


@pytest.fixture(autouse=True)
def isolated_storage_cache_environment(monkeypatch):
    """舊隔離 fixture 明確移除 host 外接設定；產品仍拒絕 configured 外接。"""
    for key in (*FIELDS, "TOP10_EXTERNAL_CACHE_ROOT"):
        monkeypatch.delenv(key, raising=False)
    # 舊案例只描述 workload 卷；新增內建卷探針使用獨立、健康的固定 fixture。
    monkeypatch.setattr(storage_safety, "_measure_boot_volume_capacity", lambda: (
        256 * 1024**3, 60 * 1024**3, 64 * 1024**3,
        "macos_foundation_important_usage" if sys.platform == "darwin" else "shutil.disk_usage",
    ))


SCHEDULED_JOBS = {
    "daily": ("daily", "run_daily_publish.sh"),
    "retrain": ("retrain-monitor", "daily_retrain.sh"),
    "reference": ("reference", "run_reference_update.sh"),
    "fog-research-worker": ("fog-research-worker", "run_fog_research_worker.sh"),
    "pm-research-harness": ("pm-research-harness", "run_pm_research_harness_loop.sh"),
    "external-review": ("external-review", "run_external_review_host_runner.sh"),
    "external-review-preflight": (
        "external-review-preflight",
        "run_external_review_provider_preflight.sh",
    ),
    "baseline-harness": ("baseline-harness", "run_baseline_harness_host_runner.sh"),
}
POLICY_JOBS = {storage_job for storage_job, _ in SCHEDULED_JOBS.values()} | {"retrain"}

from app.storage_safety import (  # noqa: E402
    GlobalPolicy,
    JobPolicy,
    ProcessGroupIdentity,
    RetentionRule,
    RotatingLog,
    Sample as StorageSample,
    TrustedValidationEntrypoint,
    UntrustedValidationEntrypoint,
    VALIDATION_ENTRYPOINT_SCHEMA_VERSION,
    _atomic_json,
    _existing_lexical_directory,
    capture_process_group_identity,
    evaluate_preflight,
    evaluate_runtime,
    load_trusted_validation_entrypoint,
    load_policy,
    measure_paths,
    process_group_is_quiescent,
    read_memory_pressure_level,
    reclaim_allowlisted,
    run_guarded_job,
    take_sample,
    terminate_process_group,
    unknown_changed_paths,
)
from scripts.storage_safety import (  # noqa: E402
    _effective_trigger_type,
    _path_under_root,
    parse_args as parse_storage_args,
    validate_isolated_root,
)


@dataclass(frozen=True)
class Sample(StorageSample):
    """既有小數值案例的內建卷固定基線；未知案例需明確傳 None。"""

    boot_volume_path: str | None = str(storage_safety._BOOT_VOLUME_PATH)
    boot_volume_total_bytes: int | None = 256 * 1024**3
    boot_volume_free_bytes: int | None = 64 * 1024**3
    boot_volume_raw_free_bytes: int | None = 60 * 1024**3
    boot_volume_capacity_source: str | None = (
        "macos_foundation_important_usage" if sys.platform == "darwin" else "shutil.disk_usage"
    )
    host_boot_shared_container: bool | None = False


def fixture_global_policy() -> GlobalPolicy:
    return GlobalPolicy(
        start_min_free_bytes=1024,
        start_min_free_percent=0.01,
        runtime_min_free_bytes=512,
        runtime_min_free_percent=0.01,
        require_swap_metric=True,
        log_max_bytes=4096,
        log_backups=2,
    )


def fixture_job_policy(**overrides: object) -> JobPolicy:
    policy = JobPolicy(
        job="daily",
        launch_verified=True,
        verification_basis="bounded fixture",
        meter_paths=("output", "logs"),
        registered_write_paths=("output", "logs"),
        cleanup_rule_ids=(),
        max_bytes=1024 * 1024,
        max_file_count=100,
        max_process_tree_rss_bytes=1024 * 1024,
        max_swap_growth_bytes=1024 * 1024,
        expected_growth_bytes_per_hour=1024 * 1024,
        spike_window_seconds=60,
        stabilize_after_seconds=60,
        reclaim_after_seconds=3600,
        retention_days=1,
        sample_interval_seconds=1,
    )
    return replace(policy, **overrides)


def owned_native_validation_fixture() -> tuple[Path, Path]:
    """六個單例沿既有 exact-owner 親權；來源種子只讀且位於真正寫入邊界外。"""
    from scripts.storage_validation.boundary import owned_validation_paths, owned_write_contract

    root = Path(os.environ.get("TMP_ARTIFACT_ROOT", ""))
    if not root.is_absolute() or root.resolve(strict=True) != root:
        raise ValueError("需明示 canonical TMP_ARTIFACT_ROOT")
    contract = owned_write_contract(root)
    if contract is None or owned_validation_paths(root) != root:
        raise ValueError("需 existing active exact-owner lifecycle；不得以 wide parent 替代")
    source = PROJECT_ROOT / "tests/fixtures/storage_native"
    if source.resolve(strict=True) != source or source.is_relative_to(root):
        raise ValueError("唯讀 fixture 必須位於真正 owned root 外")
    for name, content in (("source.txt", b"original\n"), ("outside.txt", b"original\n"),
                          ("input.txt", b"readable\n")):
        path = source / name
        if path.is_symlink() or path.read_bytes() != content:
            raise ValueError(f"唯讀 fixture 內容不符：{name}")
    evidence = root / "validation_evidence"
    evidence.mkdir(exist_ok=True)
    (evidence / "storage-native-owner-contract.json").write_text(
        json.dumps(contract, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    return root, source


def native_validation_fixture_policy(**overrides: object) -> JobPolicy:
    """只登記並計量三個測試基建路徑；不擴大產品 policy 或涵蓋 unmetered artifacts。"""
    policy = fixture_job_policy(**overrides)
    infrastructure = ("pytest", "tmp", "validation_evidence")
    return replace(
        policy,
        meter_paths=tuple(dict.fromkeys((*policy.meter_paths, *infrastructure))),
        registered_write_paths=tuple(dict.fromkeys((*policy.registered_write_paths, *infrastructure))),
    )


def write_fog_terminal_fixture(
    root: Path,
    *,
    scheduled_at: str,
    invocation_id: str,
    run_date: str,
    run_id: str,
) -> None:
    event_path = (
        root
        / "artifacts"
        / "harness_status"
        / run_date
        / run_id
        / "events"
        / "fog_map.json"
    )
    event_path.parent.mkdir(parents=True, exist_ok=True)
    event_path.write_text(
        json.dumps(
            {
                "schema_version": "top10-agent-status-event.v1",
                "run_id": run_id,
                "run_date": run_date,
                "agent_id": "fog_map",
                "status": "ok",
                "decision": "pass",
            }
        ),
        encoding="utf-8",
    )
    evidence_path = (
        root
        / "logs"
        / "storage_safety"
        / "runtime"
        / "fog-research-worker"
        / "terminal_evidence"
        / f"{invocation_id}.json"
    )
    evidence_path.parent.mkdir(parents=True, exist_ok=True)
    evidence_path.write_text(
        json.dumps(
            {
                "schema_version": "top10-fog-terminal-evidence.v1",
                "job": "fog-research-worker",
                "scheduled_at": scheduled_at,
                "invocation_id": invocation_id,
                "run_id": run_id,
                "artifact_run_date": run_date,
                "terminal_result": "OK",
                "canonical_artifact_path": event_path.relative_to(root).as_posix(),
                "canonical_artifact_sha256": hashlib.sha256(
                    event_path.read_bytes()
                ).hexdigest(),
                "event_status": "ok",
                "event_decision": "pass",
            }
        ),
        encoding="utf-8",
    )


def write_fog_plist_fixture(root: Path, start_interval: int = 3600) -> None:
    path = root / "scripts" / "com.new-top10.fog-research-worker.plist"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(plistlib.dumps({"StartInterval": start_interval}))


def test_host_capacity_alignment_uses_admission_not_raw() -> None:
    """同一主機 raw 未達線、important 已達線時，應依既有准入口徑通過。"""
    total = 100 * 1024**3
    raw = 9 * 1024**3
    admission = 25 * 1024**3
    global_policy, job_policy, _ = load_policy(
        PROJECT_ROOT / "docs/operations/top10-storage-policy.json", "fog-research-worker"
    )
    with (
        mock.patch.object(storage_safety, "_measure_host_capacity",
                          return_value=(total, raw, admission, "macos_foundation_important_usage")),
        mock.patch.object(storage_safety, "measure_paths", return_value=storage_safety.Inventory(7, 1)),
        mock.patch.object(storage_safety.shutil, "disk_usage",
                          return_value=shutil._ntuple_diskusage(total, total - raw, raw)),
        mock.patch.object(storage_safety, "process_tree_rss_snapshot", return_value=(0, ())),
        mock.patch.object(storage_safety, "read_swap_bytes", return_value=0),
        mock.patch.object(storage_safety, "read_memory_pressure_level", return_value=1),
    ):
        sample = take_sample(PROJECT_ROOT, job_policy)
    assert evaluate_preflight(global_policy, job_policy, sample).triggered is False
    assert sample.host_free_bytes == admission
    assert sample.host_raw_free_bytes == raw
    assert sample.host_capacity_source == "macos_foundation_important_usage"
    assert sample.project_bytes == 7


@pytest.mark.parametrize("admission_gib,preflight_stops,runtime_stops", [
    (9, True, True), (15, False, True), (25, False, False),
])
def test_host_capacity_alignment_preserves_thresholds_and_meter(
    admission_gib, preflight_stops, runtime_stops,
) -> None:
    """同一重要用途容量餵給既有兩道門檻；meter 與 host_root 不互換。"""
    gp, jp, _ = load_policy(PROJECT_ROOT / "docs/operations/top10-storage-policy.json", "fog-research-worker")
    output = Path("/fixture/output")
    host = Path("/fixture/host")
    with (
        mock.patch.object(storage_safety, "_measure_host_capacity",
                          return_value=(100 * 1024**3, 8 * 1024**3, admission_gib * 1024**3,
                                        "macos_foundation_important_usage")) as sensor,
        mock.patch.object(storage_safety, "measure_paths", return_value=storage_safety.Inventory(7, 1)) as meter,
        mock.patch.object(storage_safety, "process_tree_rss_snapshot", return_value=(1, ())),
        mock.patch.object(storage_safety, "read_swap_bytes", return_value=0),
        mock.patch.object(storage_safety, "read_memory_pressure_level", return_value=1),
    ):
        sample = take_sample(output, jp, host_root=host)
    sensor.assert_called_once_with(host)
    meter.assert_called_once_with(
        output,
        jp.meter_paths,
        deadline_seconds=15.0,
    )
    assert evaluate_preflight(gp, jp, sample).triggered is preflight_stops
    assert evaluate_runtime(gp, jp, [sample]).triggered is runtime_stops
    assert sample.to_dict()["host_raw_free_bytes"] == 8 * 1024**3
    assert sample.to_dict()["host_capacity_source"] == "macos_foundation_important_usage"


def test_host_capacity_alignment_darwin_reuses_shared_sensor() -> None:
    """只接現有共用感測器，不複製 Foundation 程式碼或啟動業務負載。"""
    payload = {"total_bytes": 1000, "physical_available_bytes": 90,
               "admission_available_bytes": 250, "source": "macos_foundation_important_usage"}
    with (
        mock.patch.object(storage_safety.sys, "platform", "darwin"),
        mock.patch.dict(os.environ, {"AI_CORE_DIR": "/fixture/ai-core"}),
        mock.patch.object(storage_safety.subprocess, "run",
                          return_value=subprocess.CompletedProcess([], 0, json.dumps(payload))) as run,
        mock.patch.object(storage_safety.shutil, "disk_usage") as raw,
    ):
        assert storage_safety._measure_host_capacity(Path("/fixture/host")) == (
            1000, 90, 250, "macos_foundation_important_usage"
        )
    argv = run.call_args.args[0]
    assert argv[:4] == ["/fixture/ai-core/.venv/bin/python", "-I", "-B", "-c"]
    assert "from host_capacity_sensor import measure_host_capacity" in argv[4]
    assert argv[-2:] == ["/fixture/ai-core/scripts", "/fixture/host"]
    assert run.call_args.kwargs["check"] is True
    assert run.call_args.kwargs["timeout"] == 15
    raw.assert_not_called()


@pytest.mark.parametrize("response", [
    "null", "{}", "not-json",
    {"total_bytes": 1000, "physical_available_bytes": 90, "admission_available_bytes": None,
     "source": "macos_foundation_important_usage"},
    {"total_bytes": 1000, "physical_available_bytes": 90, "admission_available_bytes": 80,
     "source": "macos_foundation_important_usage"},
    {"total_bytes": 1000, "physical_available_bytes": 90, "admission_available_bytes": 250,
     "source": "shutil.disk_usage"},
    subprocess.TimeoutExpired("sensor", 15),
    subprocess.CalledProcessError(1, "sensor"),
    FileNotFoundError("sensor"),
])
def test_host_capacity_alignment_unknown_fails_closed(response) -> None:
    """必要觀測失敗必須穿出 sampler，不能偽造空間或默默 fallback。"""
    kwargs = ({"side_effect": response} if isinstance(response, Exception) else
              {"return_value": subprocess.CompletedProcess(
                  [], 0, response if isinstance(response, str) else json.dumps(response))})
    with (
        mock.patch.object(storage_safety.sys, "platform", "darwin"),
        mock.patch.dict(os.environ, {"AI_CORE_DIR": "/fixture/ai-core"}),
        mock.patch.object(storage_safety.subprocess, "run", **kwargs),
        mock.patch.object(storage_safety.shutil, "disk_usage") as raw,
        mock.patch.object(storage_safety, "measure_paths", return_value=storage_safety.Inventory(0, 0)),
    ):
        with pytest.raises(RuntimeError, match="HOST_CAPACITY_UNAVAILABLE"):
            take_sample(PROJECT_ROOT, fixture_job_policy())
    raw.assert_not_called()


def test_host_capacity_alignment_nonmac_preserves_raw() -> None:
    with (
        mock.patch.object(storage_safety.sys, "platform", "linux"),
        mock.patch.object(storage_safety.shutil, "disk_usage",
                          return_value=shutil._ntuple_diskusage(1000, 910, 90)) as raw,
        mock.patch.object(storage_safety.subprocess, "run") as run,
    ):
        assert storage_safety._measure_host_capacity(PROJECT_ROOT) == (1000, 90, 90, "shutil.disk_usage")
    raw.assert_called_once_with(PROJECT_ROOT)
    run.assert_not_called()


def test_take_sample_attributes_process_tree_rss_by_pid_and_command() -> None:
    ps_output = "\n".join(
        (
            "100 1 128 python worker.py --mode fog",
            "101 100 64 python strategy_matrix.py --scenario baseline",
            "102 100 32 /bin/sh helper.sh",
            "999 1 4096 unrelated-process",
        )
    )
    completed = subprocess.CompletedProcess([], 0, stdout=ps_output, stderr="")
    disk_usage = shutil._ntuple_diskusage(total=100_000, used=50_000, free=50_000)

    with (
        mock.patch("app.storage_safety.subprocess.run", return_value=completed),
        mock.patch("app.storage_safety.measure_paths", return_value=type("I", (), {"bytes": 0, "file_count": 0})()),
        mock.patch("app.storage_safety._measure_host_capacity",
                   return_value=(disk_usage.total, disk_usage.free, disk_usage.free, "shutil.disk_usage")),
        mock.patch("app.storage_safety.read_swap_bytes", return_value=0),
        mock.patch("app.storage_safety.read_memory_pressure_level", return_value=1),
        mock.patch("app.storage_safety.read_process_phys_footprint", return_value=None),
        mock.patch("app.storage_safety._shares_boot_container", return_value=False),
    ):
        sample = take_sample(PROJECT_ROOT, fixture_job_policy(), process_pid=100)

    self_rows = [row for row in sample.process_rss_attribution]
    assert sample.rss_bytes == (128 + 64 + 32) * 1024
    assert [row.pid for row in self_rows] == [100, 101, 102]
    assert [row.command for row in self_rows] == [
        "python worker.py --mode fog",
        "python strategy_matrix.py --scenario baseline",
        "/bin/sh helper.sh",
    ]
    assert sample.to_dict()["process_rss_attribution"][1] == {
        "pid": 101,
        "ppid": 100,
        "rss_bytes": 64 * 1024,
        "command": "python strategy_matrix.py --scenario baseline",
        "phys_footprint": None,
    }
    assert [row["probe"] for row in sample.to_dict()["probe_timings"]] == [
        "meter_paths",
        "host_capacity",
        "boot_volume_capacity",
        "volume_identity",
        "process_tree_rss",
        "swap",
        "memory_pressure",
        "sample_total",
    ]


def test_host_metric_subprocesses_are_bounded_and_timeout_as_unavailable() -> None:
    timeout = subprocess.TimeoutExpired(["probe"], 5)

    with (
        mock.patch("app.storage_safety.sys.platform", "darwin"),
        mock.patch("app.storage_safety.subprocess.run", side_effect=timeout) as run,
    ):
        assert storage_safety.read_swap_bytes() is None
        assert read_memory_pressure_level() is None
        assert storage_safety.process_tree_rss_snapshot(100) == (None, ())

    assert len(run.call_args_list) == 3
    assert all(call.kwargs["timeout"] == 5.0 for call in run.call_args_list)


def test_storage_guard_cli_accepts_scheduler_invocation_metadata() -> None:
    args = parse_storage_args(
        [
            "run",
            "--job",
            "daily",
            "--trigger-type",
            "natural",
            "--scheduled-at",
            "2026-09-05T09:30:00+00:00",
            "--invocation-id",
            "daily-20260905T093000Z-test",
            "--",
            "/usr/bin/true",
        ]
    )

    assert args.trigger_type == "natural"
    assert args.scheduled_at == "2026-09-05T09:30:00+00:00"
    assert args.invocation_id == "daily-20260905T093000Z-test"


def test_manual_cli_cannot_self_attest_natural_origin() -> None:
    assert _effective_trigger_type("natural", parent_pid=4321) == "manual"
    assert _effective_trigger_type("natural", parent_pid=1) == "natural"
    assert _effective_trigger_type("manual", parent_pid=1) == "manual"


def wrapper_toolchain_fixture(root: Path) -> dict[str, str]:
    """wrapper fixture 不碰真實主機 toolchain 或外接掛載。"""
    core = root / "ai-core"
    (core / "config").mkdir(parents=True)
    (core / "config/ai_core_env.sh").write_text("\n".join(
        f"export {key}=fixture" for key in (
            "AI_CORE_CACHE_VOLUME", "AI_CORE_CACHE_IMAGE", "AI_CORE_CACHE_BACKING_VOLUME",
            "AI_CORE_CACHE_BACKING_UUID", "AI_CORE_CACHE_VOLUME_UUID", "AI_CORE_CACHE_MAX_BYTES",
        )
    ) + "\n")
    (core / "config/toolchain_paths.sh").write_text(":\n")
    # 固定 image fixture，不繼承主機正在使用的 directory cache 設定。
    environment = {
        key: value for key, value in os.environ.items()
        if not key.startswith("AI_CORE_CACHE_") and key != "TOP10_EXTERNAL_CACHE_ROOT"
    }
    environment.update({"AI_CORE_DIR": str(core), "AI_CORE_CACHE_MODE": "image"})
    return environment


def test_wrapper_preserves_non_fog_overrides_but_fog_self_generates_metadata() -> None:
    """共同 wrapper 只對 Fog 封鎖 caller metadata；其他 job 保留既有 override。"""

    with tempfile.TemporaryDirectory(prefix="top10-storage-wrapper-metadata-") as tmp:
        root = Path(tmp)
        scripts = root / "scripts"
        python_bin = root / ".venv" / "bin" / "python"
        scripts.mkdir(parents=True)
        python_bin.parent.mkdir(parents=True)
        shutil.copy2(PROJECT_ROOT / "scripts" / "run_with_storage_guard.sh", scripts)
        python_bin.write_text(
            """#!/usr/bin/env bash
printf 'job=%s\n' "${TOP10_STORAGE_JOB:-}"
printf 'scheduled=%s\n' "${TOP10_STORAGE_SCHEDULED_AT:-}"
printf 'invocation=%s\n' "${TOP10_STORAGE_INVOCATION_ID:-}"
printf 'arg=%s\n' "$@"
""",
            encoding="utf-8",
        )
        python_bin.chmod(0o755)
        wrapper = scripts / "run_with_storage_guard.sh"
        supplied_scheduled = "2026-09-05T09:30:00Z"
        supplied_invocation = "daily-20260905T093000Z-supplied"
        environment = {
            **wrapper_toolchain_fixture(root),
            "TOP10_STORAGE_SCHEDULED_AT": supplied_scheduled,
            "TOP10_STORAGE_INVOCATION_ID": supplied_invocation,
        }

        daily = subprocess.run(
            [str(wrapper), "daily", "/usr/bin/true"],
            cwd=root,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.splitlines()
        retrain_monitor = subprocess.run(
            [
                str(wrapper),
                "retrain-monitor",
                "/bin/bash",
                str(root / "scripts" / "daily_retrain.sh"),
                "monitor",
                "--trigger",
                "scheduled",
            ],
            cwd=root,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.splitlines()
        fog = subprocess.run(
            [str(wrapper), "fog-research-worker", "/usr/bin/true"],
            cwd=root,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.splitlines()

        assert f"scheduled={supplied_scheduled}" in daily
        assert f"invocation={supplied_invocation}" in daily
        assert f"arg={supplied_scheduled}" in daily
        assert f"arg={supplied_invocation}" in daily
        assert "job=retrain-monitor" in retrain_monitor
        assert f"arg={supplied_scheduled}" in retrain_monitor
        assert f"arg={supplied_invocation}" in retrain_monitor
        assert retrain_monitor[-5:] == [
            "arg=/bin/bash",
            f"arg={root / 'scripts' / 'daily_retrain.sh'}",
            "arg=monitor",
            "arg=--trigger",
            "arg=scheduled",
        ]
        assert f"scheduled={supplied_scheduled}" not in fog
        assert f"invocation={supplied_invocation}" not in fog
        assert any(line.startswith("invocation=fog-research-worker-") for line in fog)


def test_wrapper_retrain_monitor_rejects_noncanonical_commands_before_runtime_setup() -> None:
    with tempfile.TemporaryDirectory(prefix="top10-storage-wrapper-contract-") as tmp:
        root = Path(tmp)
        scripts = root / "scripts"
        python_bin = root / ".venv" / "bin" / "python"
        scripts.mkdir(parents=True)
        python_bin.parent.mkdir(parents=True)
        shutil.copy2(PROJECT_ROOT / "scripts" / "run_with_storage_guard.sh", scripts)
        python_bin.write_text(
            """#!/usr/bin/env bash
: > "$WRAPPER_CHILD_MARKER"
""",
            encoding="utf-8",
        )
        python_bin.chmod(0o755)
        wrapper = scripts / "run_with_storage_guard.sh"
        canonical_script = str(root / "scripts" / "daily_retrain.sh")
        marker = root / "python-child-spawned"
        environment = {**os.environ, "WRAPPER_CHILD_MARKER": str(marker)}
        rejected_commands = (
            ("/usr/bin/true",),
            ("/bin/sh", canonical_script, "monitor", "--trigger", "scheduled"),
            ("/bin/bash", canonical_script, "retrain", "--trigger", "scheduled"),
            ("/bin/bash", canonical_script, "status", "--trigger", "scheduled"),
            ("/bin/bash", canonical_script, "monitor"),
            ("/bin/bash", canonical_script, "monitor", "--source", "scheduled"),
            ("/bin/bash", canonical_script, "monitor", "--trigger", "manual"),
            (
                "/bin/bash",
                canonical_script,
                "monitor",
                "--trigger",
                "scheduled",
                "extra",
            ),
            (
                "/bin/bash",
                str(root.resolve() / "scripts" / "alternate_retrain.sh"),
                "monitor",
                "--trigger",
                "scheduled",
            ),
            (
                "/bin/bash",
                "scripts/daily_retrain.sh",
                "monitor",
                "--trigger",
                "scheduled",
            ),
        )

        for command in rejected_commands:
            result = subprocess.run(
                [str(wrapper), "retrain-monitor", *command],
                cwd=root,
                env=environment,
                check=False,
                capture_output=True,
                text=True,
            )

            assert result.returncode == 64
            assert "requires the canonical monitor command" in result.stderr
            assert not (root / "logs" / "storage_safety" / "runtime").exists()
            assert not marker.exists()


def test_wrapper_other_jobs_keep_arbitrary_child_contract() -> None:
    with tempfile.TemporaryDirectory(prefix="top10-storage-wrapper-other-jobs-") as tmp:
        root = Path(tmp)
        scripts = root / "scripts"
        python_bin = root / ".venv" / "bin" / "python"
        scripts.mkdir(parents=True)
        python_bin.parent.mkdir(parents=True)
        shutil.copy2(PROJECT_ROOT / "scripts" / "run_with_storage_guard.sh", scripts)
        python_bin.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
        python_bin.chmod(0o755)
        wrapper = scripts / "run_with_storage_guard.sh"

        environment = wrapper_toolchain_fixture(root)
        for job in (
            "daily",
            "retrain",
            "reference",
            "fog-research-worker",
            "pm-research-harness",
            "external-review",
            "external-review-preflight",
            "baseline-harness",
        ):
            result = subprocess.run(
                [str(wrapper), job, "/usr/bin/true"],
                cwd=root,
                env=environment,
                check=False,
                capture_output=True,
                text=True,
            )

            assert result.returncode == 0, (job, result.stderr)


def validation_contract_fixture(
    sandbox: Path,
    body: str,
    *,
    argv: tuple[str, ...] = (),
    job: str = "daily",
) -> tuple[Path, dict[str, object]]:
    entrypoint = sandbox / "trusted_validation_harness.py"
    entrypoint.write_text(body, encoding="utf-8")
    entrypoint_digest = hashlib.sha256(entrypoint.read_bytes()).hexdigest()
    contract = sandbox / "trusted_validation_contract.json"
    contract.write_text(
        json.dumps(
            {
                "schema_version": VALIDATION_ENTRYPOINT_SCHEMA_VERSION,
                "job": job,
                "interpreter": "python-isolated",
                "entrypoint": entrypoint.name,
                "entrypoint_sha256": entrypoint_digest,
                "argv": list(argv),
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    contract_digest = hashlib.sha256(contract.read_bytes()).hexdigest()
    marker: dict[str, object] = {
        "trusted_entrypoints": {
            job: {
                "contract_path": contract.name,
                "contract_sha256": contract_digest,
            }
        }
    }
    return contract, marker


def trusted_validation_fixture(
    sandbox: Path,
    body: str,
    *,
    argv: tuple[str, ...] = (),
    job: str = "daily",
) -> TrustedValidationEntrypoint:
    contract, marker = validation_contract_fixture(
        sandbox,
        body,
        argv=argv,
        job=job,
    )
    return load_trusted_validation_entrypoint(sandbox, job, marker, contract)


class FakeMonotonicClock:
    def __init__(self) -> None:
        self.value = 0.0

    def __call__(self) -> float:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += seconds


class HookedMonotonicClock(FakeMonotonicClock):
    def __init__(self) -> None:
        super().__init__()
        self._hook: Callable[[], None] | None = None
        self._skip_calls = 0

    def schedule_hook(self, hook: Callable[[], None], *, skip_calls: int = 0) -> None:
        self._hook = hook
        self._skip_calls = skip_calls

    def __call__(self) -> float:
        if self._hook is not None:
            if self._skip_calls > 0:
                self._skip_calls -= 1
            else:
                hook = self._hook
                self._hook = None
                hook()
        return self.value


class StorageSafetyRegressionTest(unittest.TestCase):
    def test_policy_contract_is_complete_and_verified_jobs_have_evidence(self) -> None:
        policy_path = PROJECT_ROOT / "docs" / "operations" / "top10-storage-policy.json"
        verified_jobs = {
            "daily",
            "external-review-preflight",
            "fog-research-worker",
            "retrain-monitor",
        }
        policy_payload = json.loads(policy_path.read_text(encoding="utf-8"))
        self.assertEqual(set(policy_payload["jobs"]), POLICY_JOBS)
        for job in POLICY_JOBS:
            with self.subTest(job=job):
                global_policy, policy, rules = load_policy(policy_path, job)
                self.assertIs(policy.launch_verified, job in verified_jobs)
                self.assertTrue(policy.verification_basis)
                self.assertGreater(policy.max_bytes, 0)
                self.assertGreater(policy.max_file_count, 0)
                self.assertGreater(policy.max_process_tree_rss_bytes, 0)
                self.assertGreater(policy.max_swap_growth_bytes, 0)
                self.assertGreater(policy.expected_growth_bytes_per_hour, 0)
                self.assertGreater(policy.spike_window_seconds, 0)
                self.assertGreater(policy.stabilize_after_seconds, 0)
                self.assertGreater(policy.reclaim_after_seconds, 0)
                self.assertGreater(policy.retention_days, 0)
                self.assertLessEqual(policy.sample_interval_seconds, 300)
                self.assertTrue(policy.meter_paths)
                self.assertTrue(policy.registered_write_paths)
                self.assertTrue(rules)
                runtime_rule = next(rule for rule in rules if rule.rule_id == "runtime_workspace")
                self.assertEqual(
                    runtime_rule.base_path,
                    f"logs/storage_safety/runtime/{job}",
                )
                receipt_rule = next(
                    rule for rule in rules if rule.rule_id == "storage_receipts"
                )
                self.assertEqual(
                    receipt_rule.base_path,
                    f"logs/storage_safety/receipts/{job}",
                )
                self.assertGreaterEqual(receipt_rule.protect_newest, 2)
                self.assertEqual(global_policy.start_min_free_bytes, 0)
                self.assertEqual(global_policy.start_min_free_percent, 0.10)

        retrain_policy = policy_payload["jobs"]["retrain"]
        retrain_monitor_policy = policy_payload["jobs"]["retrain-monitor"]
        self.assertIs(retrain_policy["launch_verified"], False)
        self.assertIs(retrain_monitor_policy["launch_verified"], True)
        self.assertEqual(
            retrain_monitor_policy["verification_basis"],
            "2026-08-03 兩個 scheduled monitor 週期均 OK：project delta "
            "11030/1997 bytes、peak RSS 231112704/170065920 bytes、swap delta "
            "1832323645/0 bytes；此 launch_verified=true 僅授權 daily_retrain.sh "
            "monitor --trigger scheduled 的排程監控，不授權模型 retrain。",
        )
        self.assertEqual(
            {
                key: value
                for key, value in retrain_monitor_policy.items()
                if key not in {"launch_verified", "verification_basis"}
            },
            {
                key: value
                for key, value in retrain_policy.items()
                if key not in {"launch_verified", "verification_basis"}
            },
        )

        payload = json.loads(policy_path.read_text(encoding="utf-8"))
        _global_policy, fog_policy, _rules = load_policy(
            policy_path,
            "fog-research-worker",
        )
        self.assertIn("artifacts/host_runner", fog_policy.meter_paths)
        self.assertIn("data/research/research_ledger.duckdb", fog_policy.meter_paths)
        self.assertIn(
            "data/research/research_ledger.duckdb",
            fog_policy.registered_write_paths,
        )
        self.assertIn("data/research/research_ledger.duckdb.wal", fog_policy.meter_paths)
        self.assertIn(
            "data/research/research_ledger.duckdb.wal",
            fog_policy.registered_write_paths,
        )
        self.assertIn(
            "data/research/.research-ledger-rebuild", fog_policy.meter_paths
        )
        self.assertIn(
            "data/research/.research-ledger-rebuild",
            fog_policy.registered_write_paths,
        )
        self.assertEqual(fog_policy.max_bytes, 2147483648)
        self.assertEqual(fog_policy.max_file_count, 30000)
        self.assertIn("R18", fog_policy.verification_basis)
        self.assertIn("兩輪", fog_policy.verification_basis)
        self.assertIn("外層 lifecycle exit 0", fog_policy.verification_basis)
        _global_policy, preflight_policy, _rules = load_policy(
            policy_path,
            "external-review-preflight",
        )
        self.assertTrue(preflight_policy.launch_verified)
        self.assertIn("probe_only", preflight_policy.verification_basis)
        self.assertIn("review_packet_sent=false", preflight_policy.verification_basis)
        self.assertIn("不授權安裝或啟用 LaunchAgent", preflight_policy.verification_basis)
        payload["jobs"]["daily"]["launch_verified"] = "false"
        with tempfile.TemporaryDirectory(prefix="top10-storage-policy-") as tmp:
            invalid = Path(tmp) / "invalid.json"
            invalid.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "JSON boolean"):
                load_policy(invalid, "daily")

    def test_policy_rejects_noncanonical_start_threshold(self) -> None:
        policy_path = PROJECT_ROOT / "docs" / "operations" / "top10-storage-policy.json"
        for field, value in (
            ("start_min_free_bytes", 1),
            ("start_min_free_percent", 0.09),
            ("start_min_free_percent", 0.11),
        ):
            with self.subTest(field=field, value=value), tempfile.TemporaryDirectory(
                prefix="top10-storage-start-threshold-"
            ) as tmp:
                payload = json.loads(policy_path.read_text(encoding="utf-8"))
                payload["host"][field] = value
                invalid = Path(tmp) / "invalid.json"
                invalid.write_text(json.dumps(payload), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "只採用全域 10%"):
                    load_policy(invalid, "daily")

    def test_fog_meters_sibling_external_review_changes_and_keeps_unknown_fail_closed(
        self,
    ) -> None:
        policy_path = PROJECT_ROOT / "docs" / "operations" / "top10-storage-policy.json"
        _global_policy, policy, _rules = load_policy(
            policy_path,
            "fog-research-worker",
        )

        with tempfile.TemporaryDirectory(prefix="top10-fog-shared-meter-") as tmp:
            root = Path(tmp)
            shared = root / "artifacts" / "external_review"
            shared.mkdir(parents=True)
            retained = shared / "retained.json"
            removed = shared / "old.json"
            retained.write_bytes(b"12345")
            removed.write_bytes(b"old")
            before = storage_safety.project_write_snapshot(root)

            removed.unlink()
            (shared / "new.json").write_bytes(b"1234567")
            (root / "source.py").write_bytes(b"unknown")
            after = storage_safety.project_write_snapshot(root)

            self.assertEqual(
                storage_safety.registered_changed_paths_outside_meter(
                    before,
                    after,
                    policy.registered_write_paths,
                    policy.meter_paths,
                ),
                (),
            )
            self.assertEqual(
                unknown_changed_paths(before, after, policy.registered_write_paths),
                ("source.py",),
            )
            inventory = measure_paths(root, policy.meter_paths)

        self.assertEqual((inventory.bytes, inventory.file_count), (12, 2))
        self.assertEqual(policy.meter_paths.count("artifacts/external_review"), 1)
        self.assertNotIn("artifacts", policy.meter_paths)
        self.assertTrue(policy.launch_verified)
        self.assertEqual((policy.max_bytes, policy.max_file_count), (2147483648, 30000))

    def test_preflight_uses_ten_percent_without_fixed_gib_floor(self) -> None:
        policy_path = PROJECT_ROOT / "docs" / "operations" / "top10-storage-policy.json"
        global_policy, policy, _rules = load_policy(policy_path, "daily")
        total = 245_107_195_904

        above_ten_below_fifteen = Sample(
            0,
            0,
            0,
            total,
            32_000_000_000,
            0,
            0,
        )
        below_ten = Sample(
            0,
            0,
            0,
            total,
            24_000_000_000,
            0,
            0,
        )

        self.assertNotIn(
            "HOST_START_FREE_SPACE_BELOW_THRESHOLD",
            evaluate_preflight(global_policy, policy, above_ten_below_fifteen).reasons,
        )
        self.assertIn(
            "HOST_START_FREE_SPACE_BELOW_THRESHOLD",
            evaluate_preflight(global_policy, policy, below_ten).reasons,
        )

    def test_daily_peak_budget_deducted_before_child(self) -> None:
        gp, policy, _ = load_policy(PROJECT_ROOT / "docs/operations/top10-storage-policy.json", "daily")
        total = 245_107_195_904
        assert policy.host_peak_budget_bytes >= policy.max_bytes + policy.max_swap_growth_bytes
        assert policy.host_peak_budget_bytes - policy.boot_volume_swap_headroom_bytes >= policy.max_bytes
        reserve = max(gp.runtime_min_free_bytes, int(total * gp.runtime_min_free_percent))
        # 保留原本共卷／未知卷的完整峰值，另驗遠端新增的獨立內建卷預留。
        for shared_container in (False, True, None):
            with self.subTest(shared_container=shared_container):
                project_peak = policy.host_peak_budget_bytes - (
                    policy.boot_volume_swap_headroom_bytes if shared_container is False else 0)
                denied = Sample(0, 0, 0, total, reserve + project_peak - 1,
                                0, 0, host_capacity_source="macos_foundation_important_usage",
                                host_boot_shared_container=shared_container)
                allowed = replace(denied, host_free_bytes=reserve + project_peak)
                assert "HOST_PEAK_BUDGET_INSUFFICIENT" in evaluate_preflight(gp, policy, denied).reasons
                assert "HOST_PEAK_BUDGET_INSUFFICIENT" not in evaluate_preflight(gp, policy, allowed).reasons
                if sys.platform == "darwin":
                    assert "HOST_CAPACITY_SOURCE_UNVERIFIED" in evaluate_preflight(
                        gp, policy, replace(allowed, host_capacity_source=None)).reasons

    def test_unknown_write_detection_includes_deletions(self) -> None:
        before = {"registered/ok.txt": (1, 1), "source.py": (2, 2)}
        after = {"registered/ok.txt": (3, 3)}

        self.assertEqual(
            unknown_changed_paths(before, after, ("registered",)),
            ("source.py",),
        )

    def test_persistent_denial_preserves_original_unknown_write_evidence(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-denial-evidence-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            (root / "artifacts").mkdir()
            policy = fixture_job_policy(sample_interval_seconds=1)
            policy = replace(
                policy,
                registered_write_paths=("output", "logs", "artifacts"),
            )
            sample = Sample(time.time(), 0, 0, 100_000, 50_000, 1024, 0)
            command = [
                "/bin/sh",
                "-c",
                "printf changed > source.py; printf unmetered > artifacts/new.txt; sleep 30",
            ]

            stopped = run_guarded_job(
                root,
                fixture_global_policy(),
                policy,
                (),
                command,
                sampler=lambda _pid: replace(sample, timestamp=time.time()),
            )
            receipt_path = root / "logs" / "storage_safety" / "daily_latest.json"
            stopped_receipt = receipt_path.read_bytes()
            marker_path = root / "logs" / "storage_safety" / "restart_denied" / "daily.json"
            marker = json.loads(marker_path.read_text(encoding="utf-8"))
            denied = run_guarded_job(
                root,
                fixture_global_policy(),
                policy,
                (),
                command,
                sampler=lambda _pid: replace(sample, timestamp=time.time()),
            )
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))

            self.assertEqual((stopped, denied), (70, 75))
            self.assertEqual(receipt_path.read_bytes(), stopped_receipt)
            root_receipt_path = root / marker["root_receipt_path"]
            self.assertTrue(root_receipt_path.is_file())
            self.assertEqual(
                hashlib.sha256(root_receipt_path.read_bytes()).hexdigest(),
                marker["root_receipt_sha256"],
            )
            unrelated_latest = {
                **receipt,
                "status": "OK",
                "invocation_id": "unrelated-old-success",
                "reasons": [],
            }
            receipt_path.write_text(
                json.dumps(unrelated_latest, ensure_ascii=False),
                encoding="utf-8",
            )
            recovered_denial = run_guarded_job(
                root,
                fixture_global_policy(),
                policy,
                (),
                command,
                sampler=lambda _pid: replace(sample, timestamp=time.time()),
            )
            self.assertEqual(recovered_denial, 75)
            self.assertEqual(receipt_path.read_bytes(), root_receipt_path.read_bytes())
            self.assertEqual(marker["unknown_changed_paths"], ["source.py"])
            self.assertEqual(
                marker["registered_unmetered_changed_paths"],
                ["artifacts/new.txt"],
            )
            self.assertEqual(receipt["status"], "STOPPED")
            self.assertEqual(
                receipt["reasons"],
                [
                    "UNREGISTERED_WRITE_PATH",
                    "REGISTERED_WRITE_OUTSIDE_METER",
                ],
            )
            self.assertEqual(receipt["summary"]["unknown_changed_paths"], ["source.py"])
            self.assertEqual(
                receipt["summary"]["registered_unmetered_changed_paths"],
                ["artifacts/new.txt"],
            )

    def test_persistent_denial_handles_legacy_and_malformed_marker_fields(self) -> None:
        cases = (
            (
                "legacy",
                {"reasons": ["UNREGISTERED_WRITE_PATH"]},
                ["UNREGISTERED_WRITE_PATH", "PERSISTENT_RESTART_DENIED_MARKER"],
            ),
            (
                "malformed",
                {
                    "reasons": None,
                    "unknown_changed_paths": "source.py",
                    "registered_unmetered_changed_paths": {"path": "artifacts/new.txt"},
                },
                ["PERSISTENT_RESTART_DENIED_MARKER"],
            ),
        )
        for label, fields, expected_reasons in cases:
            with self.subTest(label=label), tempfile.TemporaryDirectory(
                prefix=f"top10-storage-{label}-marker-"
            ) as tmp:
                root = Path(tmp)
                (root / "output").mkdir()
                marker = root / "logs" / "storage_safety" / "restart_denied" / "daily.json"
                marker.parent.mkdir(parents=True)
                marker.write_text(
                    json.dumps(
                        {
                            "schema_version": "top10-storage-restart-denied.v1",
                            "job": "daily",
                            "automatic_clear_allowed": False,
                            **fields,
                        }
                    ),
                    encoding="utf-8",
                )
                spawned = root / "output" / "spawned"

                result = run_guarded_job(
                    root,
                    fixture_global_policy(),
                    fixture_job_policy(),
                    (),
                    ["/usr/bin/touch", str(spawned)],
                )
                receipt = json.loads(
                    (root / "logs" / "storage_safety" / "daily_latest.json").read_text(
                        encoding="utf-8"
                    )
                )

                self.assertEqual(result, 75)
                self.assertFalse(spawned.exists())
                self.assertEqual(receipt["reasons"], expected_reasons)
                self.assertEqual(receipt["summary"]["unknown_changed_paths"], [])
                self.assertEqual(
                    receipt["summary"]["registered_unmetered_changed_paths"], []
                )

    def test_legacy_denial_replaces_unrelated_success_latest(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-legacy-success-") as tmp:
            root = Path(tmp).resolve()
            (root / "output").mkdir()
            runtime_dir = root / "logs" / "storage_safety"
            marker = runtime_dir / "restart_denied" / "daily.json"
            marker.parent.mkdir(parents=True)
            marker.write_text(
                json.dumps(
                    {
                        "schema_version": "top10-storage-restart-denied.v1",
                        "job": "daily",
                        "reasons": ["LIVE_SAMPLE_CADENCE_EXCEEDED"],
                        "automatic_clear_allowed": False,
                    }
                ),
                encoding="utf-8",
            )
            latest = runtime_dir / "daily_latest.json"
            latest.write_text(
                json.dumps({"job": "daily", "status": "OK"}),
                encoding="utf-8",
            )

            result = run_guarded_job(
                root,
                fixture_global_policy(),
                fixture_job_policy(),
                (),
                ["/usr/bin/touch", str(root / "output" / "spawned")],
            )
            receipt = json.loads(latest.read_text(encoding="utf-8"))

            self.assertEqual(result, 75)
            self.assertEqual(receipt["status"], "RESTART_DENIED")
            self.assertEqual(
                receipt["reasons"],
                ["LIVE_SAMPLE_CADENCE_EXCEEDED", "PERSISTENT_RESTART_DENIED_MARKER"],
            )
            self.assertFalse((root / "output" / "spawned").exists())

    def test_denial_created_while_acquiring_guard_lock_still_blocks_restart(self) -> None:
        """取得 lock 後出現的 marker 也必須在啟動 child 前 fail closed。"""

        with tempfile.TemporaryDirectory(prefix="top10-storage-marker-lock-race-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            marker = root / "logs" / "storage_safety" / "restart_denied" / "daily.json"
            original_flock = storage_safety.fcntl.flock
            marker_written = False

            def flock_with_marker(fd: int, operation: int) -> None:
                nonlocal marker_written
                original_flock(fd, operation)
                if operation & storage_safety.fcntl.LOCK_EX and not marker_written:
                    marker.parent.mkdir(parents=True, exist_ok=True)
                    marker.write_text('{"reason":"concurrent denial"}\n', encoding="utf-8")
                    marker_written = True

            with mock.patch.object(storage_safety.fcntl, "flock", side_effect=flock_with_marker):
                result = run_guarded_job(
                    root,
                    fixture_global_policy(),
                    fixture_job_policy(),
                    (),
                    ["/bin/sh", "-c", "printf ran > output/child-ran"],
                    sampler=lambda _pid: Sample(0, 0, 0, 100_000, 50_000, 1024, 0),
                )

            self.assertEqual(result, 75)
            self.assertFalse((root / "output" / "child-ran").exists())

    def test_denial_receipt_write_failure_releases_guard_lock(self) -> None:
        """marker refusal receipt 失敗時也必須關閉 lock，讓後續程序可取得。"""

        with tempfile.TemporaryDirectory(prefix="top10-storage-denial-receipt-error-") as tmp:
            root = Path(tmp).resolve()
            (root / "output").mkdir()
            runtime_dir = root / "logs" / "storage_safety"
            marker = runtime_dir / "restart_denied" / "daily.json"
            marker.parent.mkdir(parents=True)
            marker.write_text('{"reason":"existing denial"}\n', encoding="utf-8")
            receipt = runtime_dir / "daily_latest.json"
            lock_path = runtime_dir / "daily.lock"
            original_open = Path.open
            original_atomic_json = storage_safety._atomic_json
            held: dict[str, object] = {}

            class TrackingHandle:
                def __init__(self, handle: object) -> None:
                    self.handle = handle
                    self.closed = False

                def fileno(self) -> int:
                    return self.handle.fileno()  # type: ignore[union-attr]

                def close(self) -> None:
                    self.closed = True
                    self.handle.close()  # type: ignore[union-attr]

            def open_with_tracking(path: Path, *args: object, **kwargs: object) -> object:
                handle = original_open(path, *args, **kwargs)
                if path == lock_path:
                    tracked = TrackingHandle(handle)
                    held["handle"] = tracked
                    return tracked
                return handle

            def fail_receipt(path: Path, payload: dict[str, object]) -> None:
                if path == receipt:
                    raise OSError("injected denial receipt write failure")
                original_atomic_json(path, payload)

            with (
                mock.patch.object(Path, "open", new=open_with_tracking),
                mock.patch.object(storage_safety, "_atomic_json", side_effect=fail_receipt),
                self.assertRaisesRegex(OSError, "injected denial receipt write failure"),
            ):
                run_guarded_job(
                    root,
                    fixture_global_policy(),
                    fixture_job_policy(),
                    (),
                    ["/bin/true"],
                )

            tracked = held["handle"]
            self.assertTrue(tracked.closed)  # type: ignore[union-attr]
            reacquire = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    (
                        "import fcntl,sys; "
                        "h=open(sys.argv[1], 'a+'); "
                        "fcntl.flock(h.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)"
                    ),
                    str(lock_path),
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(reacquire.returncode, 0, reacquire.stderr)

    def test_internal_error_after_unknown_write_preserves_stop_evidence(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-error-evidence-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            sample = Sample(time.time(), 0, 0, 100_000, 50_000, 1024, 0)
            termination_attempts = 0

            def fail_first_termination(
                process: subprocess.Popen[bytes],
                grace_seconds: float = 5.0,
                *,
                identity: ProcessGroupIdentity | None = None,
            ) -> None:
                nonlocal termination_attempts
                termination_attempts += 1
                if termination_attempts == 1:
                    raise RuntimeError("fixture termination failure")
                terminate_process_group(
                    process,
                    grace_seconds,
                    identity=identity,
                )

            with mock.patch(
                "app.storage_safety.terminate_process_group",
                side_effect=fail_first_termination,
            ):
                result = run_guarded_job(
                    root,
                    fixture_global_policy(),
                    fixture_job_policy(sample_interval_seconds=1),
                    (),
                    ["/bin/sh", "-c", "printf changed > source.py; sleep 30"],
                    sampler=lambda _pid: replace(sample, timestamp=time.time()),
                )
            marker = json.loads(
                (
                    root / "logs" / "storage_safety" / "restart_denied" / "daily.json"
                ).read_text(encoding="utf-8")
            )
            receipt = json.loads(
                (root / "logs" / "storage_safety" / "daily_latest.json").read_text(
                    encoding="utf-8"
                )
            )

            self.assertEqual(result, 70)
            self.assertGreaterEqual(termination_attempts, 2)
            self.assertEqual(marker["unknown_changed_paths"], ["source.py"])
            self.assertEqual(receipt["summary"]["unknown_changed_paths"], ["source.py"])
            self.assertEqual(
                receipt["reasons"],
                ["UNREGISTERED_WRITE_PATH", "GUARD_INTERNAL_ERROR_RuntimeError"],
            )

    def test_stop_evidence_survives_one_time_marker_or_receipt_write_failure(self) -> None:
        for failure_target in ("marker", "receipt"):
            with self.subTest(failure_target=failure_target), tempfile.TemporaryDirectory(
                prefix=f"top10-storage-{failure_target}-write-failure-"
            ) as tmp:
                root = Path(tmp)
                (root / "output").mkdir()
                sample = Sample(time.time(), 0, 0, 100_000, 50_000, 1024, 0)
                failure_injected = False

                def fail_once(path: Path, payload: dict[str, object]) -> None:
                    nonlocal failure_injected
                    is_target = (
                        failure_target == "marker" and path.parent.name == "restart_denied"
                    ) or (
                        failure_target == "receipt"
                        and path.name == "daily_latest.json"
                        and payload.get("status") == "STOPPED"
                    )
                    if is_target and not failure_injected:
                        failure_injected = True
                        raise OSError("fixture atomic write failure")
                    _atomic_json(path, payload)

                with mock.patch("app.storage_safety._atomic_json", side_effect=fail_once):
                    result = run_guarded_job(
                        root,
                        fixture_global_policy(),
                        fixture_job_policy(sample_interval_seconds=1),
                        (),
                        ["/bin/sh", "-c", "printf changed > source.py; sleep 30"],
                        sampler=lambda _pid: replace(sample, timestamp=time.time()),
                    )
                marker = json.loads(
                    (
                        root
                        / "logs"
                        / "storage_safety"
                        / "restart_denied"
                        / "daily.json"
                    ).read_text(encoding="utf-8")
                )
                receipt = json.loads(
                    (root / "logs" / "storage_safety" / "daily_latest.json").read_text(
                        encoding="utf-8"
                    )
                )

                self.assertEqual(result, 70)
                self.assertTrue(failure_injected)
                self.assertEqual(marker["unknown_changed_paths"], ["source.py"])
                self.assertEqual(receipt["summary"]["unknown_changed_paths"], ["source.py"])
                self.assertEqual(
                    receipt["reasons"],
                    ["UNREGISTERED_WRITE_PATH", "GUARD_INTERNAL_ERROR_OSError"],
                )

    def test_exception_branch_retries_transient_denial_marker_write(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-exception-marker-retry-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            unrelated = root / "unrelated.txt"
            unrelated.write_text("unchanged", encoding="utf-8")
            spawned = root / "output" / "spawned"
            marker_failures = 0

            def fail_first_marker(path: Path, payload: dict[str, object]) -> None:
                nonlocal marker_failures
                if path.parent.name == "restart_denied" and marker_failures == 0:
                    marker_failures += 1
                    raise OSError("fixture transient marker failure")
                _atomic_json(path, payload)

            def failing_sampler(_pid: int | None) -> Sample:
                raise RuntimeError("fixture preflight sampler failure")

            with mock.patch("app.storage_safety._atomic_json", side_effect=fail_first_marker):
                result = run_guarded_job(
                    root,
                    fixture_global_policy(),
                    fixture_job_policy(),
                    (),
                    ["/usr/bin/touch", str(spawned)],
                    sampler=failing_sampler,
                )
            marker = json.loads(
                (
                    root / "logs" / "storage_safety" / "restart_denied" / "daily.json"
                ).read_text(encoding="utf-8")
            )
            receipt = json.loads(
                (root / "logs" / "storage_safety" / "daily_latest.json").read_text(
                    encoding="utf-8"
                )
            )

            self.assertEqual(result, 70)
            self.assertEqual(marker_failures, 1)
            self.assertFalse(spawned.exists())
            self.assertEqual(unrelated.read_text(encoding="utf-8"), "unchanged")
            self.assertEqual(marker["reasons"], ["GUARD_INTERNAL_ERROR_RuntimeError"])
            self.assertEqual(receipt["reasons"], marker["reasons"])

    def test_persistent_marker_write_failure_blocks_next_child_from_receipt(self) -> None:
        """marker 無法落盤時，durable STOPPED receipt 仍須封住下一次啟動。"""

        with tempfile.TemporaryDirectory(prefix="top10-storage-marker-persistent-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            original_atomic_json = storage_safety._atomic_json

            def fail_marker(path: Path, payload: dict[str, object]) -> None:
                if path.parent.name == "restart_denied":
                    raise OSError("fixture persistent marker failure")
                original_atomic_json(path, payload)

            with mock.patch.object(
                storage_safety,
                "_atomic_json",
                side_effect=fail_marker,
            ):
                stopped = run_guarded_job(
                    root,
                    fixture_global_policy(),
                    fixture_job_policy(sample_interval_seconds=1),
                    (),
                    ["/bin/sh", "-c", "printf changed > source.py; sleep 1"],
                    sampler=lambda _pid: Sample(
                        time.time(), 0, 0, 100_000, 50_000, 1024, 0
                    ),
                    invocation_id="daily-marker-failure",
                )
                denied = run_guarded_job(
                    root,
                    fixture_global_policy(),
                    fixture_job_policy(sample_interval_seconds=1),
                    (),
                    ["/bin/sh", "-c", "printf ran > output/second-child"],
                    sampler=lambda _pid: Sample(
                        time.time(), 0, 0, 100_000, 50_000, 1024, 0
                    ),
                    invocation_id="daily-after-marker-failure",
                )

            receipt = json.loads(
                (root / "logs" / "storage_safety" / "daily_latest.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual((stopped, denied), (70, 75))
            self.assertFalse((root / "output" / "second-child").exists())
            self.assertIs(receipt["restart_denied_marker_persisted"], False)
            self.assertIn("RESTART_DENIED_MARKER_WRITE_FAILED", receipt["reasons"])

    def test_marker_embeds_root_receipt_for_post_marker_process_death(self) -> None:
        """marker 成功後立刻死亡，下一輪仍須還原完整 root forensic receipt。"""

        with tempfile.TemporaryDirectory(prefix="top10-storage-marker-crash-") as tmp:
            root = Path(tmp).resolve()
            (root / "output").mkdir()
            runtime_dir = root / "logs" / "storage_safety"
            archive = runtime_dir / "receipts" / "daily" / "daily-crash-window.json"
            original_atomic_json = storage_safety._atomic_json
            marker_written = False

            def die_after_marker(path: Path, payload: dict[str, object]) -> None:
                nonlocal marker_written
                if path.parent.name == "restart_denied":
                    original_atomic_json(path, payload)
                    marker_written = True
                    return
                if marker_written and path == archive and payload.get("status") == "STOPPED":
                    raise KeyboardInterrupt("fixture process death after marker")
                original_atomic_json(path, payload)

            with (
                mock.patch.object(
                    storage_safety,
                    "_atomic_json",
                    side_effect=die_after_marker,
                ),
                mock.patch.object(
                    storage_safety,
                    "evaluate_runtime",
                    return_value=storage_safety.StopDecision(
                        True,
                        ("FIXTURE_RUNTIME_STOP",),
                    ),
                ),
                self.assertRaisesRegex(KeyboardInterrupt, "process death after marker"),
            ):
                run_guarded_job(
                    root,
                    fixture_global_policy(),
                    fixture_job_policy(sample_interval_seconds=1),
                    (),
                    ["/bin/sleep", "30"],
                    sampler=lambda _pid: Sample(
                        time.time(), 0, 0, 100_000, 50_000, 1024, 0
                    ),
                    invocation_id="daily-crash-window",
                )

            marker = json.loads(
                (runtime_dir / "restart_denied" / "daily.json").read_text(
                    encoding="utf-8"
                )
            )
            claim = json.loads(archive.read_text(encoding="utf-8"))
            self.assertEqual(claim["schema_version"], "top10-storage-invocation-claim.v1")
            self.assertEqual(marker["root_receipt"]["status"], "STOPPED")

            denied = run_guarded_job(
                root,
                fixture_global_policy(),
                fixture_job_policy(),
                (),
                ["/bin/sh", "-c", "printf ran > output/second-child"],
                invocation_id="daily-after-crash-window",
            )
            restored = json.loads(archive.read_text(encoding="utf-8"))

            self.assertEqual(denied, 75)
            self.assertFalse((root / "output" / "second-child").exists())
            self.assertEqual(restored["status"], "STOPPED")
            self.assertIn("FIXTURE_RUNTIME_STOP", restored["reasons"])
            self.assertGreaterEqual(len(restored["samples"]), 2)

    def test_unresolved_claim_blocks_new_invocation_after_pre_marker_death(self) -> None:
        """claim 已落盤但 marker 尚未完成時死亡，下一輪不得到達 child spawn。"""

        with tempfile.TemporaryDirectory(prefix="top10-storage-pre-marker-crash-") as tmp:
            root = Path(tmp).resolve()
            (root / "output").mkdir()

            def fail_preflight(_pid: int | None) -> Sample:
                raise RuntimeError("fixture exception path")

            def die_before_marker(path: Path, payload: dict[str, object]) -> None:
                if path.parent.name == "restart_denied":
                    raise KeyboardInterrupt("fixture process death before marker")
                _atomic_json(path, payload)

            with (
                mock.patch.object(
                    storage_safety,
                    "_atomic_json",
                    side_effect=die_before_marker,
                ),
                self.assertRaisesRegex(KeyboardInterrupt, "death before marker"),
            ):
                run_guarded_job(
                    root,
                    fixture_global_policy(),
                    fixture_job_policy(),
                    (),
                    ["/usr/bin/touch", "output/first-child"],
                    sampler=fail_preflight,
                    invocation_id="daily-pre-marker-crash",
                )

            denied = run_guarded_job(
                root,
                fixture_global_policy(),
                fixture_job_policy(),
                (),
                ["/usr/bin/touch", "output/second-child"],
                invocation_id="daily-after-pre-marker-crash",
            )

            self.assertEqual(denied, 75)
            self.assertFalse((root / "output" / "first-child").exists())
            self.assertFalse((root / "output" / "second-child").exists())

    def test_partial_invocation_archive_fails_closed_before_spawn(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-partial-claim-") as tmp:
            root = Path(tmp).resolve()
            (root / "output").mkdir()
            partial = (
                root
                / "logs"
                / "storage_safety"
                / "receipts"
                / "daily"
                / "interrupted-claim.json"
            )
            partial.parent.mkdir(parents=True)
            partial.write_bytes(b'{"schema_version":"top10-storage-invocation-')

            result = run_guarded_job(
                root,
                fixture_global_policy(),
                fixture_job_policy(),
                (),
                ["/usr/bin/touch", "output/child-ran"],
                invocation_id="daily-after-partial-claim",
            )

            self.assertEqual(result, 75)
            self.assertFalse((root / "output" / "child-ran").exists())

    def test_duplicate_invocation_is_rejected_before_child_spawn(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-duplicate-invocation-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            command = [
                sys.executable,
                "-c",
                "from pathlib import Path; import time; "
                "p=Path('output/count.txt'); "
                "p.write_text((p.read_text() if p.exists() else '') + 'x'); "
                "time.sleep(1)",
            ]
            sampler = lambda _pid: Sample(
                time.time(), 0, 0, 100_000, 50_000, 1024, 0
            )

            first = run_guarded_job(
                root,
                fixture_global_policy(),
                fixture_job_policy(sample_interval_seconds=1),
                (),
                command,
                sampler=sampler,
                invocation_id="daily-duplicate",
            )
            second = run_guarded_job(
                root,
                fixture_global_policy(),
                fixture_job_policy(sample_interval_seconds=1),
                (),
                command,
                sampler=sampler,
                invocation_id="daily-duplicate",
            )

            latest = json.loads(
                (root / "logs" / "storage_safety" / "daily_latest.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual((first, second), (0, 75), latest.get("reasons"))
            self.assertEqual(
                (root / "output" / "count.txt").read_text(encoding="utf-8"),
                "x",
            )

    def test_guard_stops_registered_new_and_modified_files_outside_meter(self) -> None:
        sandbox, source = owned_native_validation_fixture()
        existing = sandbox / "artifacts" / "unmetered" / "existing.txt"
        existing.parent.mkdir(parents=True)
        existing.write_text("before\n", encoding="utf-8")
        (sandbox / "output").mkdir()
        trusted = trusted_validation_fixture(
            sandbox,
            "from pathlib import Path\n"
            "import time\n"
            "Path('artifacts/unmetered/existing.txt').write_text('after')\n"
            "nested = Path('artifacts/unmetered/nested/new.txt')\n"
            "nested.parent.mkdir(parents=True)\n"
            "nested.write_text('new')\n"
            "time.sleep(0.1)\n",
        )
        policy = native_validation_fixture_policy(
            launch_verified=False,
            meter_paths=(
                "output",
                "logs",
                "artifacts/metered",
                "artifacts/metered/nested",
            ),
            registered_write_paths=("output", "logs", "artifacts"),
        )
        sample = Sample(time.time(), 0, 0, 100_000, 50_000, 1024, 0)

        result = run_guarded_job(
            sandbox,
            fixture_global_policy(),
            policy,
            (),
            trusted.command,
            sampler=lambda _pid: replace(sample, timestamp=time.time()),
            validation_only=True,
            max_runtime_seconds=2,
            validation_context={"source_input_root": str(source)},
            trusted_validation_entrypoint=trusted,
        )
        receipt = json.loads(
            (sandbox / "logs" / "storage_safety" / "daily_latest.json").read_text(
                encoding="utf-8"
            )
        )

        self.assertEqual(result, 70)
        self.assertIn("REGISTERED_WRITE_OUTSIDE_METER", receipt["reasons"])
        self.assertEqual(
            receipt["summary"]["registered_unmetered_changed_paths"],
            [
                "artifacts/unmetered/existing.txt",
                "artifacts/unmetered/nested/new.txt",
            ],
        )

    def test_overlapping_meter_paths_count_each_file_once(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-overlap-meter-") as tmp:
            root = Path(tmp)
            nested = root / "artifacts" / "metered" / "nested"
            nested.mkdir(parents=True)
            (root / "artifacts" / "metered" / "root.bin").write_bytes(b"123")
            (nested / "child.bin").write_bytes(b"4567")

            inventory = measure_paths(
                root,
                ("artifacts/metered", "artifacts/metered/nested"),
            )

            self.assertEqual(inventory.bytes, 7)
            self.assertEqual(inventory.file_count, 2)

    def test_file_meter_paths_count_existing_files_and_preserve_overlap(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-file-meter-") as tmp:
            root = Path(tmp)
            ledger = root / "data" / "research" / "research_ledger.duckdb"
            ledger.parent.mkdir(parents=True)
            ledger.write_bytes(b"ledger")
            artifacts = root / "artifacts"
            artifacts.mkdir()
            regime = artifacts / "market_regime_history.json"
            regime.write_bytes(b"regime")
            other = artifacts / "other.bin"
            other.write_bytes(b"ok")

            file_only = measure_paths(
                root,
                (
                    "data/research/research_ledger.duckdb",
                    "data/research/missing.duckdb",
                ),
            )
            overlapped = measure_paths(
                root,
                ("artifacts", "artifacts/market_regime_history.json"),
            )

            self.assertEqual(file_only.bytes, 6)
            self.assertEqual(file_only.file_count, 1)
            self.assertEqual(overlapped.bytes, 8)
            self.assertEqual(overlapped.file_count, 2)

    def test_meter_paths_reject_symlink_directory_and_file_roots(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-symlink-meter-") as tmp:
            root = Path(tmp)
            real_dir = root / "real-data"
            real_dir.mkdir()
            (real_dir / "payload.bin").write_bytes(b"payload")
            real_file = root / "real-ledger.duckdb"
            real_file.write_bytes(b"ledger")
            linked_dir = root / "linked-data"
            linked_file = root / "linked-ledger.duckdb"
            linked_dir.symlink_to(real_dir, target_is_directory=True)
            linked_file.symlink_to(real_file)

            with self.assertRaisesRegex(ValueError, "不得包含 symlink"):
                measure_paths(root, ("linked-data",))
            with self.assertRaisesRegex(ValueError, "不得包含 symlink"):
                measure_paths(root, ("linked-ledger.duckdb",))

    def test_overlapping_meter_paths_do_not_resolve_each_regular_file(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-meter-resolve-") as tmp:
            root = Path(tmp)
            nested = root / "artifacts" / "metered" / "nested"
            nested.mkdir(parents=True)
            expected_bytes = 0
            for index in range(50):
                root_file = root / "artifacts" / "metered" / f"root-{index}.bin"
                nested_file = nested / f"child-{index}.bin"
                root_file.write_bytes(b"r" * 3)
                nested_file.write_bytes(b"c" * 5)
                expected_bytes += 8
            (root / "artifacts" / "metered" / "linked-child.bin").symlink_to(
                nested / "child-0.bin"
            )
            original_resolve = Path.resolve
            resolved_regular_files: list[Path] = []

            def counted_resolve(self: Path, *args: object, **kwargs: object) -> Path:
                if self.suffix == ".bin":
                    resolved_regular_files.append(self)
                return original_resolve(self, *args, **kwargs)

            if os.environ.get("TOP10_MANAGED_PYTEST_ROOT"):
                managed = Path(os.environ["TOP10_MANAGED_PYTEST_ROOT"]).resolve(strict=True)
                resolved_root = root.resolve(strict=True)
                self.assertTrue(resolved_root.is_relative_to(managed / "tmp"))
                device = int(os.environ["TOP10_MANAGED_BACKING_DEVICE"])
                self.assertEqual(resolved_root.stat().st_dev, device)
                files = []
                for index in range(50):
                    for path in (root / "artifacts" / "metered" / f"root-{index}.bin",
                                 nested / f"child-{index}.bin"):
                        resolved = path.resolve(strict=True)
                        with path.open("rb") as stream:
                            info = os.fstat(stream.fileno())
                        self.assertTrue(resolved.is_relative_to(resolved_root))
                        self.assertEqual(info.st_dev, device)
                        files.append({"resolved": str(resolved), "device": info.st_dev,
                                      "size": info.st_size})
                self.assertEqual(len(files), 100)
                self.assertEqual(sum(item["size"] for item in files), expected_bytes)
                print(json.dumps({"root": str(resolved_root), "device": device,
                                  "file_count": len(files), "files": files}), flush=True)

            with mock.patch.object(Path, "resolve", counted_resolve):
                inventory = measure_paths(
                    root,
                    ("artifacts/metered", "artifacts/metered/nested"),
                )

            self.assertEqual(inventory.bytes, expected_bytes)
            self.assertEqual(inventory.file_count, 100)
            self.assertEqual(resolved_regular_files, [])

    def test_preflight_and_runtime_stop_loss_signals_fail_closed(self) -> None:
        global_policy = fixture_global_policy()
        policy = fixture_job_policy(
            launch_verified=False,
            max_bytes=400,
            max_file_count=4,
            expected_growth_bytes_per_hour=10,
            spike_window_seconds=1,
            stabilize_after_seconds=1,
            reclaim_after_seconds=3600,
        )
        preflight = Sample(0, 401, 5, 10_000, 100, 0, None)
        preflight_decision = evaluate_preflight(global_policy, policy, preflight)
        self.assertTrue(preflight_decision.triggered)
        self.assertEqual(
            set(preflight_decision.reasons),
            {
                "POLICY_NOT_LIVE_VERIFIED",
                "PROJECT_BYTES_BUDGET_EXCEEDED",
                "PROJECT_FILE_COUNT_BUDGET_EXCEEDED",
                "HOST_START_FREE_SPACE_BELOW_THRESHOLD",
                "SWAP_METRIC_UNAVAILABLE",
            },
        )

        runtime_samples = [
            Sample(0, 10, 1, 100_000, 50_000, 10, 10),
            Sample(1, 100, 2, 100_000, 49_900, 20, 20),
            Sample(2, 300, 3, 100_000, 49_700, 30, 30),
        ]
        runtime_decision = evaluate_runtime(
            global_policy,
            policy,
            runtime_samples,
            unknown_paths=("unexpected/output.bin",),
        )
        self.assertTrue(runtime_decision.triggered)
        self.assertTrue(
            {
                "UNREGISTERED_WRITE_PATH",
                "SUSTAINED_GROWTH_RATE_WILL_BREAK_BUDGET",
                "NO_STABILIZATION_OR_RECLAIM",
                "RSS_AND_SWAP_RISING",
            }.issubset(set(runtime_decision.reasons))
        )
        hard_memory_decision = evaluate_runtime(
            global_policy,
            replace(
                policy,
                max_process_tree_rss_bytes=25,
                max_swap_growth_bytes=15,
            ),
            runtime_samples,
        )
        self.assertTrue(
            {
                "PROCESS_TREE_RSS_BUDGET_EXCEEDED",
                "MEMORY_PRESSURE_METRIC_UNAVAILABLE_SWAP_GROWTH_BUDGET_EXCEEDED",
            }.issubset(set(hard_memory_decision.reasons))
        )

        missing_rss = replace(runtime_samples[-1], rss_bytes=None)
        self.assertIn(
            "RSS_METRIC_UNAVAILABLE",
            evaluate_runtime(global_policy, policy, [missing_rss]).reasons,
        )
        critical_preflight = evaluate_preflight(
            global_policy,
            policy,
            replace(preflight, memory_pressure_level=3),
        )
        self.assertIn(
            "HOST_MEMORY_PRESSURE_CRITICAL_OR_JETSAM",
            critical_preflight.reasons,
        )

        validation_decision = evaluate_preflight(
            global_policy,
            replace(policy, max_bytes=1000, max_file_count=10),
            replace(
                preflight,
                project_bytes=1,
                project_file_count=1,
                host_free_bytes=50_000,
                swap_bytes=0,
            ),
            validation_only=True,
        )
        self.assertFalse(validation_decision.triggered)

    def test_rising_rss_and_global_swap_do_not_stop_when_memory_pressure_improves(
        self,
    ) -> None:
        samples = [
            Sample(0, 10, 1, 100_000, 50_000, 400, 10, memory_pressure_level=2),
            Sample(60, 10, 1, 100_000, 50_000, 700, 20, memory_pressure_level=2),
            Sample(120, 10, 1, 100_000, 50_000, 1000, 30, memory_pressure_level=1),
        ]

        decision = evaluate_runtime(
            fixture_global_policy(),
            fixture_job_policy(max_process_tree_rss_bytes=2000),
            samples,
        )

        self.assertNotIn("RSS_AND_SWAP_RISING", decision.reasons)

    def test_swap_growth_alone_does_not_stop_when_pressure_is_readable_and_non_critical(
        self,
    ) -> None:
        global_policy = fixture_global_policy()
        policy = fixture_job_policy(max_swap_growth_bytes=100)
        samples = [
            Sample(0, 10, 1, 100_000, 50_000, 1000, 0, memory_pressure_level=0),
            Sample(1, 10, 1, 100_000, 50_000, 1000, 150, memory_pressure_level=1),
            Sample(2, 10, 1, 100_000, 50_000, 1000, 250, memory_pressure_level=2),
        ]

        decision = evaluate_runtime(global_policy, policy, samples)

        self.assertFalse(decision.triggered)
        self.assertNotIn("SWAP_GROWTH_BUDGET_EXCEEDED", decision.reasons)

    def test_earlier_pressure_sensor_gap_does_not_poison_later_swap_growth(
        self,
    ) -> None:
        global_policy = fixture_global_policy()
        policy = fixture_job_policy(max_swap_growth_bytes=100)
        samples = [
            Sample(0, 10, 1, 100_000, 50_000, 1000, 0, memory_pressure_level=None),
            Sample(1, 10, 1, 100_000, 50_000, 1000, 50, memory_pressure_level=0),
            Sample(2, 10, 1, 100_000, 50_000, 1000, 250, memory_pressure_level=1),
        ]

        decision = evaluate_runtime(global_policy, policy, samples)

        self.assertFalse(decision.triggered)
        self.assertNotIn(
            "MEMORY_PRESSURE_METRIC_UNAVAILABLE_SWAP_GROWTH_BUDGET_EXCEEDED",
            decision.reasons,
        )

    def test_memory_pressure_runtime_stop_loss_distinguishes_emergency_and_fallback(
        self,
    ) -> None:
        global_policy = fixture_global_policy()
        policy = fixture_job_policy(max_swap_growth_bytes=100)
        single_critical = [
            Sample(0, 10, 1, 100_000, 50_000, 1000, 0, memory_pressure_level=0),
            Sample(1, 10, 1, 100_000, 50_000, 1000, 0, memory_pressure_level=3),
        ]
        two_critical = [
            Sample(0, 10, 1, 100_000, 50_000, 1000, 0, memory_pressure_level=0),
            Sample(1, 10, 1, 100_000, 50_000, 1000, 0, memory_pressure_level=3),
            Sample(2, 10, 1, 100_000, 50_000, 1000, 0, memory_pressure_level=4),
        ]
        unavailable_pressure_with_swap_growth = [
            Sample(0, 10, 1, 100_000, 50_000, 1000, 0, memory_pressure_level=None),
            Sample(1, 10, 1, 100_000, 50_000, 1000, 150, memory_pressure_level=None),
        ]

        self.assertFalse(evaluate_runtime(global_policy, policy, single_critical).triggered)
        self.assertIn(
            "MEMORY_PRESSURE_CRITICAL_OR_JETSAM",
            evaluate_runtime(global_policy, policy, two_critical).reasons,
        )
        self.assertEqual(
            evaluate_runtime(
                global_policy,
                policy,
                unavailable_pressure_with_swap_growth,
            ).reasons,
            ("MEMORY_PRESSURE_METRIC_UNAVAILABLE_SWAP_GROWTH_BUDGET_EXCEEDED",),
        )

    def test_read_memory_pressure_level_accepts_only_xnu_defined_values(self) -> None:
        def completed(stdout: str, returncode: int = 0) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(
                args=["sysctl"],
                returncode=returncode,
                stdout=stdout,
                stderr="",
            )

        with mock.patch("app.storage_safety.sys.platform", "darwin"):
            with mock.patch(
                "app.storage_safety.subprocess.run",
                return_value=completed("2\n"),
            ) as run:
                self.assertEqual(read_memory_pressure_level(), 2)
                self.assertEqual(
                    run.call_args.args[0],
                    ["/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level"],
                )
            with mock.patch(
                "app.storage_safety.subprocess.run",
                return_value=completed("5\n"),
            ):
                self.assertIsNone(read_memory_pressure_level())
            with mock.patch(
                "app.storage_safety.subprocess.run",
                return_value=completed("warning\n"),
            ):
                self.assertIsNone(read_memory_pressure_level())
            with mock.patch(
                "app.storage_safety.subprocess.run",
                return_value=completed("2\n", returncode=1),
            ):
                self.assertIsNone(read_memory_pressure_level())
            with mock.patch(
                "app.storage_safety.subprocess.run",
                side_effect=OSError,
            ):
                self.assertIsNone(read_memory_pressure_level())

        with mock.patch("app.storage_safety.sys.platform", "linux"):
            self.assertIsNone(read_memory_pressure_level())

    def test_allowlisted_reclaim_recovers_bytes_without_touching_protected_file(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-reclaim-") as tmp:
            root = Path(tmp)
            rebuildable = root / "artifacts" / "rebuildable"
            rebuildable.mkdir(parents=True)
            old_a = rebuildable / "old-a.bin"
            old_b = rebuildable / "old-b.bin"
            newest = rebuildable / "newest.bin"
            protected = root / "protected.txt"
            old_a.write_bytes(b"aaaa")
            old_b.write_bytes(b"bbbb")
            newest.write_bytes(b"new")
            protected.write_bytes(b"do-not-touch")
            os.utime(old_a, (1, 1))
            os.utime(old_b, (2, 2))
            os.utime(newest, (95, 95))
            protected_hash = protected.read_bytes()
            rule = RetentionRule(
                rule_id="fixture",
                base_path="artifacts/rebuildable",
                pattern="*",
                retention_seconds=10,
                max_files=1,
                max_bytes=4,
                protect_newest=1,
            )

            result = reclaim_allowlisted(root, (rule,), execute=True, now=100)

            self.assertLess(result.bytes_after, result.bytes_before)
            self.assertEqual(result.file_count_after, 1)
            self.assertTrue(newest.exists())
            self.assertFalse(old_a.exists())
            self.assertFalse(old_b.exists())
            self.assertEqual(protected.read_bytes(), protected_hash)

    def test_guard_preserves_required_runtime_temp_dirs_across_pre_spawn_reclaim(self) -> None:
        """pre-spawn reclaim 不得刪掉本次 child 已綁定的 TMPDIR。"""

        with tempfile.TemporaryDirectory(prefix="top10-storage-runtime-tmp-") as tmp:
            root = Path(tmp)
            runtime_root = root / "logs" / "storage_safety" / "runtime" / "daily"
            for path in (
                runtime_root / "tmp" / "joblib",
                runtime_root / "cache" / "uv",
                runtime_root / "cache" / "xdg",
                runtime_root / "cache" / "matplotlib",
            ):
                path.mkdir(parents=True, exist_ok=True)
            tmpdir = runtime_root / "tmp"
            output = root / "output"
            output.mkdir()
            rule = RetentionRule(
                rule_id="runtime_workspace",
                base_path="logs/storage_safety/runtime/daily",
                pattern="**/*",
                retention_seconds=86400,
                max_files=20000,
                max_bytes=2 * 1024 * 1024 * 1024,
                protect_newest=16,
            )
            policy = fixture_job_policy(cleanup_rule_ids=("runtime_workspace",))
            sample = Sample(time.time(), 0, 0, 100_000, 50_000, 1024, 0)
            command = (
                "/bin/sh",
                "-c",
                'mktemp "$TMPDIR/top10-a2.XXXXXX" >/dev/null && printf ok > output/temp-ok',
            )

            with mock.patch.dict(os.environ, {"TMPDIR": str(tmpdir)}):
                result = run_guarded_job(
                    root,
                    fixture_global_policy(),
                    policy,
                    (rule,),
                    command,
                    sampler=lambda _pid: replace(sample, timestamp=time.time()),
                )

            receipt = json.loads(
                (root / "logs" / "storage_safety" / "daily_latest.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(0, result, receipt)
            self.assertEqual("ok", (output / "temp-ok").read_text(encoding="utf-8"))

    def test_baseline_reclaim_never_matches_unlock_policy(self) -> None:
        policy_path = PROJECT_ROOT / "docs" / "operations" / "top10-storage-policy.json"
        _, _, rules = load_policy(policy_path, "baseline-harness")
        baseline_rule = next(rule for rule in rules if rule.rule_id == "baseline_outputs")
        constrained_rule = replace(
            baseline_rule,
            retention_seconds=1,
            max_files=1,
            max_bytes=1,
            protect_newest=0,
        )
        with tempfile.TemporaryDirectory(prefix="top10-storage-baseline-reclaim-") as tmp:
            root = Path(tmp)
            outputs = root / "artifacts" / "weekend_training"
            outputs.mkdir(parents=True)
            replay = outputs / "baseline_harness_medium_window_replay_2026-08-03.json"
            policy = outputs / "baseline_harness_unlock_policy_review_2026-06-21.json"
            replay.write_text("replay\n", encoding="utf-8")
            policy.write_text("policy\n", encoding="utf-8")
            os.utime(replay, (1, 1))
            os.utime(policy, (1, 1))

            result = reclaim_allowlisted(root, (constrained_rule,), execute=True, now=100)

            self.assertIn(
                "artifacts/weekend_training/baseline_harness_medium_window_replay_2026-08-03.json",
                result.removed_paths,
            )
            self.assertFalse(replay.exists())
            self.assertTrue(policy.exists())

    def test_guard_log_rotation_has_a_hard_size_and_backup_limit(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-log-") as tmp:
            log_path = Path(tmp) / "guard.log"
            rotating = RotatingLog(log_path, max_bytes=10, backups=2)
            try:
                for chunk in (b"123456", b"abcdef", b"ABCDEFGHIJKLM"):
                    rotating.write(chunk)
            finally:
                rotating.close()

            files = sorted(log_path.parent.glob("guard.log*"))
            self.assertLessEqual(len(files), 3)
            self.assertTrue(all(path.stat().st_size <= 10 for path in files))

    def test_process_group_stop_is_isolated_from_unrelated_process(self) -> None:
        protected = subprocess.Popen(["/bin/sleep", "30"], start_new_session=True)
        target = subprocess.Popen(
            ["/bin/sh", "-c", "/bin/sleep 30 & wait"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        try:
            terminate_process_group(target, grace_seconds=1)
            self.assertIsNotNone(target.poll())
            self.assertIsNone(protected.poll())
        finally:
            if target.poll() is None:
                target.terminate()
                target.wait(timeout=2)
            if protected.poll() is None:
                protected.terminate()
                protected.wait(timeout=2)
            if target.stdout is not None:
                target.stdout.close()
            if target.stderr is not None:
                target.stderr.close()

    def test_leader_exit_does_not_leave_background_descendant(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-leader-exit-") as tmp:
            root = Path(tmp).resolve()
            (root / "output").mkdir()
            sample = Sample(time.time(), 0, 0, 100_000, 50_000, 1024, 0)
            background_pid: int | None = None
            try:
                result = run_guarded_job(
                    root,
                    fixture_global_policy(),
                    fixture_job_policy(),
                    (),
                    [
                        "/bin/sh",
                        "-c",
                        "/bin/sleep 30 >/dev/null 2>&1 & echo $! > output/background.pid; sleep 0.1",
                    ],
                    sampler=lambda _pid: replace(sample, timestamp=time.time()),
                )
                background_pid = int(
                    (root / "output" / "background.pid").read_text(encoding="utf-8")
                )
                receipt = json.loads(
                    (root / "logs" / "storage_safety" / "daily_latest.json").read_text(
                        encoding="utf-8"
                    )
                )

                self.assertEqual(result, 70)
                self.assertIn("PROCESS_GROUP_DESCENDANT_SURVIVED_LEADER", receipt["reasons"])
                with self.assertRaises(ProcessLookupError):
                    os.kill(background_pid, 0)
            finally:
                if background_pid is not None:
                    try:
                        os.kill(background_pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass

    def test_terminate_verified_group_after_leader_exit(self) -> None:
        target = subprocess.Popen(
            ["/bin/sh", "-c", "/bin/sleep 30 >/dev/null 2>&1 & sleep 0.1"],
            start_new_session=True,
        )
        identity = capture_process_group_identity(target)
        try:
            target.wait(timeout=2)
            self.assertFalse(process_group_is_quiescent(identity))

            terminate_process_group(target, grace_seconds=1, identity=identity)

            self.assertTrue(process_group_is_quiescent(identity))
        finally:
            if not process_group_is_quiescent(identity):
                try:
                    os.killpg(identity.group_id, signal.SIGKILL)
                except ProcessLookupError:
                    pass

    def test_process_group_identity_mismatch_fails_closed_without_signal(self) -> None:
        target = subprocess.Popen(["/bin/sleep", "30"], start_new_session=True)
        identity = capture_process_group_identity(target)
        mismatched = ProcessGroupIdentity(
            leader_pid=identity.leader_pid,
            group_id=identity.group_id,
            session_id=identity.session_id + 1,
            leader_start_token=identity.leader_start_token,
        )
        try:
            with self.assertRaisesRegex(RuntimeError, "identity 不符"):
                terminate_process_group(target, grace_seconds=1, identity=mismatched)
            self.assertIsNone(target.poll())
        finally:
            terminate_process_group(target, grace_seconds=1, identity=identity)

    def test_guard_stop_persists_restart_denial_without_touching_unrelated_process(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-stop-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            policy = fixture_job_policy(sample_interval_seconds=1)
            global_policy = fixture_global_policy()
            protected = subprocess.Popen(["/bin/sleep", "30"], start_new_session=True)
            sample_count = 0

            def sampler(_pid: int | None) -> Sample:
                nonlocal sample_count
                sample_count += 1
                return Sample(
                    timestamp=time.time(),
                    project_bytes=0,
                    project_file_count=0,
                    host_total_bytes=100_000,
                    host_free_bytes=50_000 if sample_count == 1 else 1,
                    rss_bytes=1024,
                    swap_bytes=0,
                )

            try:
                command = ["/bin/sh", "-c", "/bin/sleep 30 & wait"]
                stopped = run_guarded_job(
                    root,
                    global_policy,
                    policy,
                    (),
                    command,
                    sampler=sampler,
                )
                denied = run_guarded_job(
                    root,
                    global_policy,
                    policy,
                    (),
                    command,
                    sampler=sampler,
                )
                marker = root / "logs" / "storage_safety" / "restart_denied" / "daily.json"

                self.assertEqual(stopped, 70)
                self.assertEqual(denied, 75)
                self.assertTrue(marker.exists())
                self.assertIsNone(protected.poll())
            finally:
                if protected.poll() is None:
                    protected.terminate()
                    protected.wait(timeout=2)

    def test_guard_stops_when_latest_live_pressure_unavailable_and_swap_exceeds_budget(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-pressure-fallback-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            policy = fixture_job_policy(max_swap_growth_bytes=100, sample_interval_seconds=1)
            global_policy = fixture_global_policy()
            protected = subprocess.Popen(["/bin/sleep", "30"], start_new_session=True)
            sample_count = 0

            def sampler(_pid: int | None) -> Sample:
                nonlocal sample_count
                sample_count += 1
                is_latest_live = sample_count >= 3
                return Sample(
                    timestamp=time.time(),
                    project_bytes=0,
                    project_file_count=0,
                    host_total_bytes=100_000,
                    host_free_bytes=50_000,
                    rss_bytes=1024,
                    swap_bytes=250 if is_latest_live else 0,
                    memory_pressure_level=None if is_latest_live else 0,
                )

            try:
                result = run_guarded_job(
                    root,
                    global_policy,
                    policy,
                    (),
                    ["/bin/sh", "-c", "/bin/sleep 30 & wait"],
                    sampler=sampler,
                )
                receipt = json.loads(
                    (root / "logs" / "storage_safety" / "daily_latest.json").read_text(
                        encoding="utf-8"
                    )
                )
                marker = root / "logs" / "storage_safety" / "restart_denied" / "daily.json"
                denial = json.loads(marker.read_text(encoding="utf-8"))

                self.assertEqual(result, 70)
                self.assertEqual(receipt["status"], "STOPPED")
                self.assertEqual(
                    receipt["reasons"],
                    [
                        "MEMORY_PRESSURE_METRIC_UNAVAILABLE_SWAP_GROWTH_BUDGET_EXCEEDED"
                    ],
                )
                self.assertEqual(denial["reasons"], receipt["reasons"])
                self.assertIsNone(protected.poll())
            finally:
                if protected.poll() is None:
                    protected.terminate()
                    protected.wait(timeout=2)

    def test_live_sampling_uses_monotonic_absolute_deadlines_without_drift(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-cadence-deadline-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            clock = FakeMonotonicClock()
            waits: list[float] = []
            live_sample_starts: list[float] = []
            sample_count = 0

            def sampler(pid: int | None) -> Sample:
                nonlocal sample_count
                sample_count += 1
                if pid is not None:
                    live_sample_starts.append(clock())
                    clock.advance(2.0)
                return Sample(
                    timestamp=1000.0 - sample_count,
                    project_bytes=0,
                    project_file_count=0,
                    host_total_bytes=100_000,
                    host_free_bytes=50_000,
                    rss_bytes=1024,
                    swap_bytes=0,
                )

            def wait_for_process(process: subprocess.Popen[bytes], timeout: float) -> None:
                waits.append(timeout)
                if len(waits) <= 2:
                    clock.advance(timeout)
                    raise subprocess.TimeoutExpired(process.args, timeout)
                process.terminate()
                process.wait(timeout=2)

            result = run_guarded_job(
                root,
                fixture_global_policy(),
                fixture_job_policy(sample_interval_seconds=10),
                (),
                ["/bin/sleep", "30"],
                sampler=sampler,
                monotonic_clock=clock,
                process_waiter=wait_for_process,
            )
            receipt = json.loads(
                (root / "logs" / "storage_safety" / "daily_latest.json").read_text(
                    encoding="utf-8"
                )
            )

            self.assertEqual(result, receipt["child_exit_code"])
            self.assertEqual(receipt["status"], "CHILD_FAILED")
            self.assertEqual(waits[:2], [7.5, 7.5])
            self.assertEqual(live_sample_starts[:3], [0.0, 9.5, 19.0])
            self.assertEqual(receipt["limits"]["sample_interval_seconds"], 10)
            self.assertNotIn("LIVE_SAMPLE_CADENCE_EXCEEDED", receipt["reasons"])

    def test_live_sampling_headroom_keeps_normal_overhead_and_lateness_within_hard_maximum(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-cadence-headroom-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            clock = FakeMonotonicClock()
            waits: list[float] = []
            live_completions: list[float] = []

            def sampler(pid: int | None) -> Sample:
                if pid is not None:
                    clock.advance(0.2)
                    live_completions.append(clock())
                return Sample(
                    timestamp=-clock(),
                    project_bytes=0,
                    project_file_count=0,
                    host_total_bytes=100_000,
                    host_free_bytes=50_000,
                    rss_bytes=1024,
                    swap_bytes=0,
                )

            def wait_for_process(
                process: subprocess.Popen[bytes], timeout: float
            ) -> None:
                ready = root / "output" / "ready"
                ready_deadline = time.monotonic() + 2
                while not ready.exists() and time.monotonic() < ready_deadline:
                    time.sleep(0.001)
                self.assertTrue(ready.exists(), "fixture child 未完成 signal handler setup")
                waits.append(timeout)
                if len(waits) <= 2:
                    clock.advance(timeout + 0.005)
                    raise subprocess.TimeoutExpired(process.args, timeout)
                clock.advance(min(timeout / 2, 1.0))
                process.terminate()
                self.assertEqual(process.wait(timeout=2), 0)

            result = run_guarded_job(
                root,
                fixture_global_policy(),
                fixture_job_policy(sample_interval_seconds=60),
                (),
                [
                    sys.executable,
                    "-I",  # 隔離受管測試hook；child僅用stdlib與本root。
                    "-c",
                    "import signal,sys,time; from pathlib import Path; "
                    "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0)); "
                    "Path('output/ready').write_text('ready'); "
                    "time.sleep(30)",
                ],
                sampler=sampler,
                monotonic_clock=clock,
                process_waiter=wait_for_process,
            )
            receipt = json.loads(
                (root / "logs" / "storage_safety" / "daily_latest.json").read_text(
                    encoding="utf-8"
                )
            )
            denial_path = (
                root / "logs" / "storage_safety" / "restart_denied" / "daily.json"
            )
            completion_gaps = [
                later - earlier
                for earlier, later in zip(live_completions, live_completions[1:])
            ]

            self.assertEqual(
                result,
                0,
                f"completion_gaps={completion_gaps!r}, waits={waits!r}, "
                f"reasons={receipt['reasons']!r}",
            )
            self.assertEqual(receipt["status"], "OK")
            self.assertEqual(receipt["reasons"], [])
            self.assertFalse(denial_path.exists())
            self.assertEqual(len(live_completions), 3)
            self.assertEqual(len(completion_gaps), 2)
            self.assertTrue(all(gap <= 60 for gap in completion_gaps))
            self.assertAlmostEqual(completion_gaps[0], 28.005)
            self.assertAlmostEqual(completion_gaps[1], 28.0)
            self.assertEqual(len(waits), 3)
            self.assertTrue(all(timeout > 0 for timeout in waits))
            self.assertAlmostEqual(waits[0], 27.8)
            self.assertAlmostEqual(waits[1], 27.795)
            self.assertAlmostEqual(waits[2], 27.795)

    def test_live_sampling_handles_recorded_fog_probe_latency_spike(self) -> None:
        """重播 2026-09-08 production 10.34 秒 probe；硬上限仍為 60 秒。"""
        self._check_fog_probe_spike(10.339485291)

    def test_live_sampling_handles_recorded_2026_09_14_fog_probe_latency_spike(self) -> None:
        """重播 2026-09-14 production 14.79 秒 probe；合法 I/O 尖峰不得永久封鎖 Fog。"""
        self._check_fog_probe_spike(14.793615834088996)

    def test_fog_probe_spike_over_hard_maximum_still_denies_restart(self) -> None:
        """超過新 18 秒 completion headroom 的真實超標仍必須停損。"""
        self._check_fog_probe_spike(20.0, expected_reason="LIVE_SAMPLE_CADENCE_EXCEEDED")

    def test_fog_runtime_deadline_preempts_next_sample(self) -> None:
        """提前取樣後，較早的 runtime deadline 仍立即停損。"""
        self._check_fog_probe_spike(
            4.769675375, expected_reason="HARD_RUNTIME_EXCEEDED", runtime_limit=30.0,
        )

    def _check_fog_probe_spike(
        self, spike: float, *, expected_reason: str | None = None,
        runtime_limit: float | None = None,
    ) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-fog-probe-spike-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            clock = FakeMonotonicClock()
            durations = iter((1.132989875, spike, 1.132989875))
            completions: list[float] = []
            waits: list[float] = []

            def sampler(pid: int | None) -> Sample:
                if pid is not None:
                    clock.advance(next(durations))
                    completions.append(clock())
                return Sample(-clock(), 0, 0, 100_000, 50_000, 1024, 0)

            def waiter(process: subprocess.Popen[bytes], timeout: float) -> None:
                waits.append(timeout)
                if len(waits) <= 2:
                    # 重播 production scheduler 約 94ms 的 target lateness。
                    clock.advance(timeout + 0.094261279)
                    raise subprocess.TimeoutExpired(process.args, timeout)
                process.terminate()
                process.wait(timeout=2)

            policy = fixture_job_policy(job="fog-research-worker", sample_interval_seconds=60)
            result = run_guarded_job(
                root, fixture_global_policy(),
                policy, (),
                ["/bin/sleep", "30"], sampler=sampler,
                monotonic_clock=clock, process_waiter=waiter,
                max_runtime_seconds=runtime_limit,
            )
            receipt = json.loads(
                (root / "logs/storage_safety/fog-research-worker_latest.json").read_text()
            )
            marker = root / "logs/storage_safety/restart_denied/fog-research-worker.json"
            if expected_reason is not None:
                self.assertEqual(result, 70)
                self.assertEqual(receipt["reasons"], [expected_reason])
                self.assertEqual(receipt["status"], "STOPPED")
                self.assertIs(receipt["final_process_group_quiescent"], True)
                self.assertTrue(marker.exists())
                self.assertFalse(json.loads(marker.read_text())["automatic_clear_allowed"])
                if expected_reason == "LIVE_SAMPLE_CADENCE_EXCEEDED":
                    self.assertGreater(completions[-1] - completions[-2], 60)
                else:
                    self.assertEqual(len(completions), 1)
                    self.assertAlmostEqual(clock(), 30.094261279)
                self.assertEqual(run_guarded_job(
                    root, fixture_global_policy(), policy, (), ["/bin/sleep", "30"],
                    sampler=sampler, monotonic_clock=clock, process_waiter=waiter,
                ), 75)
                return
            self.assertNotIn("LIVE_SAMPLE_CADENCE_EXCEEDED", receipt["reasons"])
            self.assertEqual(result, receipt["child_exit_code"])
            self.assertEqual(len(completions), 3)
            self.assertTrue(all(b - a <= 60 for a, b in zip(completions, completions[1:])))
            self.assertTrue(all(wait > 0 for wait in waits))
            self.assertFalse(marker.exists())

    def test_live_sampling_hard_maximum_stops_true_completion_overrun(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-cadence-hard-max-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            clock = FakeMonotonicClock()
            waits: list[float] = []
            live_completions: list[float] = []
            target_pid: int | None = None

            def sampler(pid: int | None) -> Sample:
                nonlocal target_pid
                if pid is not None:
                    target_pid = pid
                    clock.advance(0.2)
                    live_completions.append(clock())
                return Sample(
                    timestamp=-clock(),
                    project_bytes=0,
                    project_file_count=0,
                    host_total_bytes=100_000,
                    host_free_bytes=50_000,
                    rss_bytes=1024,
                    swap_bytes=0,
                )

            def wait_for_process(
                process: subprocess.Popen[bytes], timeout: float
            ) -> None:
                waits.append(timeout)
                # 28秒目標後再遲到32.005秒，真正跨過原60秒完成上限。
                clock.advance(timeout + 32.005)
                raise subprocess.TimeoutExpired(process.args, timeout)

            policy = fixture_job_policy(sample_interval_seconds=60)
            result = run_guarded_job(
                root,
                fixture_global_policy(),
                policy,
                (),
                ["/bin/sleep", "30"],
                sampler=sampler,
                monotonic_clock=clock,
                process_waiter=wait_for_process,
            )
            receipt = json.loads(
                (root / "logs" / "storage_safety" / "daily_latest.json").read_text(
                    encoding="utf-8"
                )
            )
            denial_path = (
                root / "logs" / "storage_safety" / "restart_denied" / "daily.json"
            )
            denial = json.loads(denial_path.read_text(encoding="utf-8"))
            denied = run_guarded_job(
                root,
                fixture_global_policy(),
                policy,
                (),
                ["/bin/sleep", "30"],
                sampler=sampler,
                monotonic_clock=clock,
                process_waiter=wait_for_process,
            )
            completion_gap = live_completions[1] - live_completions[0]

            self.assertEqual((result, denied), (70, 75))
            self.assertEqual(receipt["status"], "STOPPED")
            self.assertEqual(receipt["reasons"], ["LIVE_SAMPLE_CADENCE_EXCEEDED"])
            self.assertEqual(
                [sample["phase"] for sample in receipt["samples"]],
                ["preflight", "live", "live"],
            )
            self.assertAlmostEqual(completion_gap, 60.005)
            self.assertEqual(len(waits), 1)
            self.assertGreater(waits[0], 0)
            self.assertAlmostEqual(waits[0], 27.8)
            self.assertEqual(denial["reasons"], ["LIVE_SAMPLE_CADENCE_EXCEEDED"])
            self.assertFalse(denial["automatic_clear_allowed"])
            self.assertIsNotNone(target_pid)
            with self.assertRaises(ProcessLookupError):
                os.kill(int(target_pid), 0)

    def test_stale_sample_target_fails_closed_without_unbounded_no_wait_sampling(
        self,
    ) -> None:
        class StaleTargetIterationCap(RuntimeError):
            pass

        with tempfile.TemporaryDirectory(prefix="top10-storage-stale-target-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            clock = FakeMonotonicClock()
            waits: list[float] = []
            live_completions: list[float] = []
            target_pid: int | None = None

            def sampler(pid: int | None) -> Sample:
                nonlocal target_pid
                if pid is not None:
                    target_pid = pid
                    if len(live_completions) >= 5:
                        os.kill(pid, 0)
                        raise StaleTargetIterationCap(
                            "stale target regression 超過五次 live sample"
                        )
                    clock.advance(9.6)
                    live_completions.append(clock())
                return Sample(
                    timestamp=-clock(),
                    project_bytes=0,
                    project_file_count=0,
                    host_total_bytes=100_000,
                    host_free_bytes=50_000,
                    rss_bytes=1024,
                    swap_bytes=0,
                )

            def wait_for_process(
                _process: subprocess.Popen[bytes], timeout: float
            ) -> None:
                waits.append(timeout)
                raise AssertionError("stale target 收斂前不應進入 waiter")

            policy = fixture_job_policy(sample_interval_seconds=10)
            result = run_guarded_job(
                root,
                fixture_global_policy(),
                policy,
                (),
                ["/bin/sleep", "30"],
                sampler=sampler,
                monotonic_clock=clock,
                process_waiter=wait_for_process,
            )
            receipt = json.loads(
                (root / "logs" / "storage_safety" / "daily_latest.json").read_text(
                    encoding="utf-8"
                )
            )
            denial_path = (
                root / "logs" / "storage_safety" / "restart_denied" / "daily.json"
            )
            denial = json.loads(denial_path.read_text(encoding="utf-8"))
            denied = run_guarded_job(
                root,
                fixture_global_policy(),
                policy,
                (),
                ["/bin/sleep", "30"],
                sampler=sampler,
                monotonic_clock=clock,
                process_waiter=wait_for_process,
            )
            completion_gaps = [
                later - earlier
                for earlier, later in zip(live_completions, live_completions[1:])
            ]
            target_lags = [
                completion - (index * 9.5)
                for index, completion in enumerate(live_completions, start=1)
            ]
            red_context = (
                f"completions={live_completions!r}, gaps={completion_gaps!r}, "
                f"target_lags={target_lags!r}, waits={waits!r}, result={result!r}, "
                f"reasons={receipt['reasons']!r}"
            )

            self.assertEqual(result, 70, red_context)
            self.assertEqual(denied, 75, red_context)
            self.assertEqual(receipt["status"], "STOPPED", red_context)
            self.assertEqual(
                receipt["reasons"],
                ["LIVE_SAMPLE_SCHEDULE_OVERRUN"],
                red_context,
            )
            self.assertEqual(denial["reasons"], receipt["reasons"], red_context)
            self.assertFalse(denial["automatic_clear_allowed"])
            self.assertEqual(len(live_completions), 1, red_context)
            self.assertAlmostEqual(live_completions[0], 9.6)
            self.assertEqual(waits, [], red_context)
            self.assertIsNotNone(target_pid)
            with self.assertRaises(ProcessLookupError):
                os.kill(int(target_pid), 0)

    def test_runtime_between_target_and_predicted_completion_preempts_sample(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-runtime-precedence-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            clock = FakeMonotonicClock()
            waits: list[float] = []
            live_completions: list[float] = []
            sampler_durations = [9.6, 9.6]
            target_pid: int | None = None

            def sampler(pid: int | None) -> Sample:
                nonlocal target_pid
                if pid is not None:
                    target_pid = pid
                    duration = sampler_durations[len(live_completions)]
                    clock.advance(duration)
                    live_completions.append(clock())
                return Sample(
                    timestamp=-clock(),
                    project_bytes=0,
                    project_file_count=0,
                    host_total_bytes=100_000,
                    host_free_bytes=50_000,
                    rss_bytes=1024,
                    swap_bytes=0,
                )

            def wait_for_process(
                process: subprocess.Popen[bytes], timeout: float
            ) -> None:
                waits.append(timeout)
                clock.advance(timeout)
                raise subprocess.TimeoutExpired(process.args, timeout)

            policy = fixture_job_policy(sample_interval_seconds=10)
            result = run_guarded_job(
                root,
                fixture_global_policy(),
                policy,
                (),
                ["/bin/sleep", "30"],
                sampler=sampler,
                max_runtime_seconds=19.2,
                monotonic_clock=clock,
                process_waiter=wait_for_process,
            )
            receipt = json.loads(
                (root / "logs" / "storage_safety" / "daily_latest.json").read_text(
                    encoding="utf-8"
                )
            )
            denial_path = (
                root / "logs" / "storage_safety" / "restart_denied" / "daily.json"
            )
            denial = json.loads(denial_path.read_text(encoding="utf-8"))
            denied = run_guarded_job(
                root,
                fixture_global_policy(),
                policy,
                (),
                ["/bin/sleep", "30"],
                sampler=sampler,
                max_runtime_seconds=19.2,
                monotonic_clock=clock,
                process_waiter=wait_for_process,
            )
            context = (
                f"completions={live_completions!r}, waits={waits!r}, "
                f"clock={clock()!r}, result={result!r}, "
                f"status={receipt['status']!r}, reasons={receipt['reasons']!r}"
            )

            self.assertEqual((result, denied), (70, 75), context)
            self.assertEqual(receipt["status"], "STOPPED", context)
            self.assertEqual(
                receipt["reasons"],
                ["HARD_RUNTIME_EXCEEDED"],
                context,
            )
            self.assertEqual(live_completions, [9.6], context)
            self.assertEqual(len(waits), 1, context)
            self.assertTrue(all(timeout > 0 for timeout in waits), context)
            self.assertAlmostEqual(waits[0], 9.6, msg=context)
            self.assertAlmostEqual(clock(), 19.2, msg=context)
            self.assertEqual(denial["reasons"], receipt["reasons"], context)
            self.assertFalse(denial["automatic_clear_allowed"])
            self.assertIsNotNone(target_pid)
            with self.assertRaises(ProcessLookupError):
                os.kill(int(target_pid), 0)

    def test_first_write_cannot_bypass_wait_runtime_preemption(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-first-write-runtime-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            clock = FakeMonotonicClock()
            waits: list[float] = []
            live_completions: list[float] = []
            target_pid: int | None = None

            def sampler(pid: int | None) -> Sample:
                nonlocal target_pid
                if pid is not None:
                    target_pid = pid
                    clock.advance(9.6)
                    live_completions.append(clock())
                return Sample(
                    timestamp=-clock(),
                    project_bytes=0,
                    project_file_count=0,
                    host_total_bytes=100_000,
                    host_free_bytes=50_000,
                    rss_bytes=1024,
                    swap_bytes=0,
                )

            def wait_for_process(
                process: subprocess.Popen[bytes], timeout: float
            ) -> None:
                waits.append(timeout)
                log_path = root / "logs" / "storage_safety" / "daily.log"
                deadline = time.monotonic() + 2
                while (
                    (not log_path.exists() or log_path.stat().st_size == 0)
                    and time.monotonic() < deadline
                ):
                    time.sleep(0.001)
                self.assertTrue(
                    log_path.exists() and log_path.stat().st_size > 0,
                    "WAIT_RUNTIME waiter 內未觀察到 first-write event",
                )
                clock.advance(timeout)
                raise subprocess.TimeoutExpired(process.args, timeout)

            policy = fixture_job_policy(sample_interval_seconds=10)
            command = [
                sys.executable,
                "-c",
                "import sys,time; "
                "sys.stdout.write('x' * 65536); sys.stdout.flush(); time.sleep(30)",
            ]
            result = run_guarded_job(
                root,
                fixture_global_policy(),
                policy,
                (),
                command,
                sampler=sampler,
                max_runtime_seconds=19.2,
                monotonic_clock=clock,
                process_waiter=wait_for_process,
            )
            receipt = json.loads(
                (root / "logs" / "storage_safety" / "daily_latest.json").read_text(
                    encoding="utf-8"
                )
            )
            denial_path = (
                root / "logs" / "storage_safety" / "restart_denied" / "daily.json"
            )
            denial = json.loads(denial_path.read_text(encoding="utf-8"))
            denied = run_guarded_job(
                root,
                fixture_global_policy(),
                policy,
                (),
                command,
                sampler=sampler,
                max_runtime_seconds=19.2,
                monotonic_clock=clock,
                process_waiter=wait_for_process,
            )
            context = (
                f"completions={live_completions!r}, waits={waits!r}, "
                f"clock={clock()!r}, reasons={receipt['reasons']!r}"
            )

            self.assertEqual((result, denied), (70, 75), context)
            self.assertEqual(receipt["status"], "STOPPED", context)
            self.assertEqual(receipt["reasons"], ["HARD_RUNTIME_EXCEEDED"], context)
            self.assertEqual(live_completions, [9.6], context)
            self.assertEqual(waits, [9.6], context)
            self.assertTrue(all(timeout > 0 for timeout in waits), context)
            self.assertAlmostEqual(clock(), 19.2, msg=context)
            self.assertEqual(denial["reasons"], receipt["reasons"], context)
            self.assertFalse(denial["automatic_clear_allowed"])
            self.assertIsNotNone(target_pid)
            with self.assertRaises(ProcessLookupError):
                os.kill(int(target_pid), 0)

    def test_runtime_deadline_target_and_predicted_completion_matrix(self) -> None:
        cases = (
            ("before_target", 9.4, [1.0]),
            ("equal_target", 9.5, [1.0]),
            ("after_target", 9.6, [1.0]),
            ("equal_predicted_completion", 10.5, [1.0, 10.5]),
            ("after_predicted_completion", 10.6, [1.0, 10.5]),
        )
        for name, runtime_deadline, expected_completions in cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory(
                prefix=f"top10-storage-runtime-matrix-{name}-"
            ) as tmp:
                root = Path(tmp)
                (root / "output").mkdir()
                clock = FakeMonotonicClock()
                waits: list[float] = []
                live_completions: list[float] = []
                target_pid: int | None = None

                def sampler(pid: int | None) -> Sample:
                    nonlocal target_pid
                    if pid is not None:
                        target_pid = pid
                        clock.advance(1.0)
                        live_completions.append(clock())
                    return Sample(
                        timestamp=-clock(),
                        project_bytes=0,
                        project_file_count=0,
                        host_total_bytes=100_000,
                        host_free_bytes=50_000,
                        rss_bytes=1024,
                        swap_bytes=0,
                    )

                def wait_for_process(
                    process: subprocess.Popen[bytes], timeout: float
                ) -> None:
                    waits.append(timeout)
                    clock.advance(timeout)
                    raise subprocess.TimeoutExpired(process.args, timeout)

                policy = fixture_job_policy(sample_interval_seconds=10)
                result = run_guarded_job(
                    root,
                    fixture_global_policy(),
                    policy,
                    (),
                    ["/bin/sleep", "30"],
                    sampler=sampler,
                    max_runtime_seconds=runtime_deadline,
                    monotonic_clock=clock,
                    process_waiter=wait_for_process,
                )
                receipt = json.loads(
                    (
                        root / "logs" / "storage_safety" / "daily_latest.json"
                    ).read_text(encoding="utf-8")
                )
                denial = json.loads(
                    (
                        root
                        / "logs"
                        / "storage_safety"
                        / "restart_denied"
                        / "daily.json"
                    ).read_text(encoding="utf-8")
                )
                denied = run_guarded_job(
                    root,
                    fixture_global_policy(),
                    policy,
                    (),
                    ["/bin/sleep", "30"],
                    sampler=sampler,
                    max_runtime_seconds=runtime_deadline,
                    monotonic_clock=clock,
                    process_waiter=wait_for_process,
                )
                context = (
                    f"name={name!r}, runtime={runtime_deadline!r}, "
                    f"completions={live_completions!r}, waits={waits!r}, "
                    f"clock={clock()!r}, reasons={receipt['reasons']!r}"
                )

                self.assertEqual((result, denied), (70, 75), context)
                self.assertEqual(
                    receipt["reasons"],
                    ["HARD_RUNTIME_EXCEEDED"],
                    context,
                )
                self.assertEqual(live_completions, expected_completions, context)
                self.assertTrue(waits, context)
                self.assertTrue(all(timeout > 0 for timeout in waits), context)
                self.assertAlmostEqual(clock(), runtime_deadline, msg=context)
                self.assertEqual(denial["reasons"], receipt["reasons"], context)
                self.assertFalse(denial["automatic_clear_allowed"])
                self.assertIsNotNone(target_pid)
                with self.assertRaises(ProcessLookupError):
                    os.kill(int(target_pid), 0)

    def test_runtime_deadline_sample_hard_deadline_matrix(self) -> None:
        cases = (
            ("before_sample_hard_deadline", 19.5, "HARD_RUNTIME_EXCEEDED"),
            ("equal_sample_hard_deadline", 19.6, "HARD_RUNTIME_EXCEEDED"),
            ("after_sample_hard_deadline", 19.7, "LIVE_SAMPLE_CADENCE_EXCEEDED"),
        )
        for name, runtime_deadline, expected_reason in cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory(
                prefix=f"top10-storage-runtime-hard-matrix-{name}-"
            ) as tmp:
                root = Path(tmp)
                (root / "output").mkdir()
                clock = FakeMonotonicClock()
                waits: list[float] = []
                live_completions: list[float] = []
                sampler_durations = [9.6, 9.6]
                target_pid: int | None = None

                def sampler(pid: int | None) -> Sample:
                    nonlocal target_pid
                    if pid is not None:
                        target_pid = pid
                        duration = sampler_durations[len(live_completions)]
                        clock.advance(duration)
                        live_completions.append(clock())
                    return Sample(
                        timestamp=-clock(),
                        project_bytes=0,
                        project_file_count=0,
                        host_total_bytes=100_000,
                        host_free_bytes=50_000,
                        rss_bytes=1024,
                        swap_bytes=0,
                    )

                def wait_for_process(
                    process: subprocess.Popen[bytes], timeout: float
                ) -> None:
                    waits.append(timeout)
                    clock.advance(timeout)
                    raise subprocess.TimeoutExpired(process.args, timeout)

                policy = fixture_job_policy(sample_interval_seconds=10)
                result = run_guarded_job(
                    root,
                    fixture_global_policy(),
                    policy,
                    (),
                    ["/bin/sleep", "30"],
                    sampler=sampler,
                    max_runtime_seconds=runtime_deadline,
                    monotonic_clock=clock,
                    process_waiter=wait_for_process,
                )
                receipt = json.loads(
                    (
                        root / "logs" / "storage_safety" / "daily_latest.json"
                    ).read_text(encoding="utf-8")
                )
                denial = json.loads(
                    (
                        root
                        / "logs"
                        / "storage_safety"
                        / "restart_denied"
                        / "daily.json"
                    ).read_text(encoding="utf-8")
                )
                denied = run_guarded_job(
                    root,
                    fixture_global_policy(),
                    policy,
                    (),
                    ["/bin/sleep", "30"],
                    sampler=sampler,
                    max_runtime_seconds=runtime_deadline,
                    monotonic_clock=clock,
                    process_waiter=wait_for_process,
                )
                context = (
                    f"name={name!r}, runtime={runtime_deadline!r}, "
                    f"completions={live_completions!r}, waits={waits!r}, "
                    f"clock={clock()!r}, reasons={receipt['reasons']!r}"
                )

                self.assertEqual((result, denied), (70, 75), context)
                self.assertEqual(receipt["reasons"], [expected_reason], context)
                self.assertEqual(live_completions, [9.6], context)
                self.assertTrue(waits, context)
                self.assertTrue(all(timeout > 0 for timeout in waits), context)
                self.assertAlmostEqual(clock(), runtime_deadline, msg=context)
                self.assertEqual(denial["reasons"], receipt["reasons"], context)
                self.assertFalse(denial["automatic_clear_allowed"])
                self.assertIsNotNone(target_pid)
                with self.assertRaises(ProcessLookupError):
                    os.kill(int(target_pid), 0)

    def test_actual_cadence_violation_before_runtime_keeps_cadence_reason(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-cadence-before-runtime-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            clock = FakeMonotonicClock()
            waits: list[float] = []
            live_completions: list[float] = []
            sampler_durations = [0.2, 0.7]
            target_pid: int | None = None

            def sampler(pid: int | None) -> Sample:
                nonlocal target_pid
                if pid is not None:
                    target_pid = pid
                    duration = sampler_durations[len(live_completions)]
                    clock.advance(duration)
                    live_completions.append(clock())
                return Sample(
                    timestamp=-clock(),
                    project_bytes=0,
                    project_file_count=0,
                    host_total_bytes=100_000,
                    host_free_bytes=50_000,
                    rss_bytes=1024,
                    swap_bytes=0,
                )

            def wait_for_process(
                process: subprocess.Popen[bytes], timeout: float
            ) -> None:
                waits.append(timeout)
                clock.advance(timeout + 0.1)
                raise subprocess.TimeoutExpired(process.args, timeout)

            policy = fixture_job_policy(sample_interval_seconds=10)
            result = run_guarded_job(
                root,
                fixture_global_policy(),
                policy,
                (),
                ["/bin/sleep", "30"],
                sampler=sampler,
                max_runtime_seconds=11.0,
                monotonic_clock=clock,
                process_waiter=wait_for_process,
            )
            receipt = json.loads(
                (root / "logs" / "storage_safety" / "daily_latest.json").read_text(
                    encoding="utf-8"
                )
            )
            denial = json.loads(
                (
                    root
                    / "logs"
                    / "storage_safety"
                    / "restart_denied"
                    / "daily.json"
                ).read_text(encoding="utf-8")
            )
            denied = run_guarded_job(
                root,
                fixture_global_policy(),
                policy,
                (),
                ["/bin/sleep", "30"],
                sampler=sampler,
                max_runtime_seconds=11.0,
                monotonic_clock=clock,
                process_waiter=wait_for_process,
            )
            context = (
                f"completions={live_completions!r}, waits={waits!r}, "
                f"clock={clock()!r}, reasons={receipt['reasons']!r}"
            )

            self.assertEqual((result, denied), (70, 75), context)
            self.assertEqual(
                receipt["reasons"],
                ["LIVE_SAMPLE_CADENCE_EXCEEDED"],
                context,
            )
            self.assertEqual(len(live_completions), 2, context)
            self.assertAlmostEqual(live_completions[0], 0.2, msg=context)
            self.assertAlmostEqual(live_completions[1], 10.3, msg=context)
            self.assertLess(clock(), 11.0, context)
            self.assertEqual(waits, [9.3], context)
            self.assertEqual(denial["reasons"], receipt["reasons"], context)
            self.assertFalse(denial["automatic_clear_allowed"])
            self.assertIsNotNone(target_pid)
            with self.assertRaises(ProcessLookupError):
                os.kill(int(target_pid), 0)

    def test_sampler_completion_orders_runtime_against_actual_cadence_deadline(
        self,
    ) -> None:
        cases = (
            ("runtime_before_actual_cadence_deadline", 9.9, "HARD_RUNTIME_EXCEEDED"),
            ("runtime_equal_actual_cadence_deadline", 10.0, "HARD_RUNTIME_EXCEEDED"),
            ("runtime_after_actual_cadence_deadline", 10.05, "LIVE_SAMPLE_CADENCE_EXCEEDED"),
        )
        for name, runtime_deadline, expected_reason in cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory(
                prefix=f"top10-storage-sampler-runtime-order-{name}-"
            ) as tmp:
                root = Path(tmp)
                (root / "output").mkdir()
                clock = FakeMonotonicClock()
                live_completions: list[float] = []
                target_pid: int | None = None

                def sampler(pid: int | None) -> Sample:
                    nonlocal target_pid
                    if pid is not None:
                        target_pid = pid
                        clock.advance(10.1)
                        live_completions.append(clock())
                    return Sample(
                        timestamp=-clock(),
                        project_bytes=0,
                        project_file_count=0,
                        host_total_bytes=100_000,
                        host_free_bytes=50_000,
                        rss_bytes=1024,
                        swap_bytes=0,
                    )

                policy = fixture_job_policy(sample_interval_seconds=10)
                result = run_guarded_job(
                    root,
                    fixture_global_policy(),
                    policy,
                    (),
                    ["/bin/sleep", "30"],
                    sampler=sampler,
                    max_runtime_seconds=runtime_deadline,
                    monotonic_clock=clock,
                )
                receipt = json.loads(
                    (
                        root / "logs" / "storage_safety" / "daily_latest.json"
                    ).read_text(encoding="utf-8")
                )
                denial = json.loads(
                    (
                        root
                        / "logs"
                        / "storage_safety"
                        / "restart_denied"
                        / "daily.json"
                    ).read_text(encoding="utf-8")
                )
                denied = run_guarded_job(
                    root,
                    fixture_global_policy(),
                    policy,
                    (),
                    ["/bin/sleep", "30"],
                    sampler=sampler,
                    max_runtime_seconds=runtime_deadline,
                    monotonic_clock=clock,
                )
                context = (
                    f"name={name!r}, runtime={runtime_deadline!r}, "
                    f"completions={live_completions!r}, clock={clock()!r}, "
                    f"reasons={receipt['reasons']!r}"
                )

                self.assertEqual((result, denied), (70, 75), context)
                self.assertEqual(receipt["reasons"], [expected_reason], context)
                self.assertEqual(live_completions, [10.1], context)
                self.assertEqual(denial["reasons"], receipt["reasons"], context)
                self.assertFalse(denial["automatic_clear_allowed"])
                self.assertIsNotNone(target_pid)
                with self.assertRaises(ProcessLookupError):
                    os.kill(int(target_pid), 0)

    def test_first_write_crossing_target_reconciles_to_positive_wait(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-first-write-target-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            clock = FakeMonotonicClock()
            waits: list[float] = []
            live_completions: list[float] = []
            pre_first_write_waits = 0

            def sampler(pid: int | None) -> Sample:
                if pid is not None:
                    clock.advance(9.49 if not live_completions else 0.02)
                    live_completions.append(clock())
                return Sample(
                    timestamp=-clock(),
                    project_bytes=0,
                    project_file_count=0,
                    host_total_bytes=100_000,
                    host_free_bytes=50_000,
                    rss_bytes=1024,
                    swap_bytes=0,
                )

            def wait_for_process(
                process: subprocess.Popen[bytes], timeout: float
            ) -> None:
                nonlocal pre_first_write_waits
                waits.append(timeout)
                if len(live_completions) == 1:
                    pre_first_write_waits += 1
                    if pre_first_write_waits > 200:
                        raise AssertionError("first-write pump 未在 bounded waits 內就緒")
                    time.sleep(0.01)
                    return None
                clock.advance(min(timeout / 2, 1.0))
                process.terminate()
                self.assertEqual(process.wait(timeout=2), 0)

            result = run_guarded_job(
                root,
                fixture_global_policy(),
                fixture_job_policy(sample_interval_seconds=10),
                (),
                [
                    sys.executable,
                    "-c",
                    "import signal,sys,time; "
                    "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0)); "
                    "sys.stdout.write('x' * 65536); sys.stdout.flush(); time.sleep(30)",
                ],
                sampler=sampler,
                monotonic_clock=clock,
                process_waiter=wait_for_process,
            )
            receipt = json.loads(
                (root / "logs" / "storage_safety" / "daily_latest.json").read_text(
                    encoding="utf-8"
                )
            )
            denial_path = (
                root / "logs" / "storage_safety" / "restart_denied" / "daily.json"
            )

            context = (
                f"completions={live_completions!r}, wait_count={len(waits)!r}, "
                f"last_waits={waits[-3:]!r}, "
                f"status={receipt['status']!r}, reasons={receipt['reasons']!r}, "
                f"child_exit_code={receipt['child_exit_code']!r}"
            )
            self.assertEqual(result, 0, context)
            self.assertEqual(receipt["status"], "OK")
            self.assertEqual(receipt["reasons"], [])
            self.assertFalse(denial_path.exists())
            self.assertEqual(len(live_completions), 2, live_completions)
            self.assertAlmostEqual(live_completions[0], 9.49)
            self.assertAlmostEqual(live_completions[1], 9.51)
            self.assertTrue(waits)
            self.assertTrue(all(timeout > 0 for timeout in waits), waits)
            self.assertAlmostEqual(waits[-1], 9.49)

    def test_scheduled_observation_consumes_first_write_pending_from_waiter(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-first-write-coalesce-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            clock = FakeMonotonicClock()
            waits: list[float] = []
            live_completions: list[float] = []
            sampler_durations = [0.1, 0.1, 10.1]
            target_pid: int | None = None

            def sampler(pid: int | None) -> Sample:
                nonlocal target_pid
                if pid is not None:
                    target_pid = pid
                    duration = sampler_durations[len(live_completions)]
                    clock.advance(duration)
                    live_completions.append(clock())
                return Sample(
                    timestamp=-clock(),
                    project_bytes=0,
                    project_file_count=0,
                    host_total_bytes=100_000,
                    host_free_bytes=50_000,
                    rss_bytes=1024,
                    swap_bytes=0,
                )

            def wait_for_process(
                process: subprocess.Popen[bytes], timeout: float
            ) -> None:
                waits.append(timeout)
                if len(waits) == 1:
                    (root / "output" / "emit").write_text("emit", encoding="utf-8")
                    log_path = root / "logs" / "storage_safety" / "daily.log"
                    deadline = time.monotonic() + 2
                    while (
                        (not log_path.exists() or log_path.stat().st_size == 0)
                        and time.monotonic() < deadline
                    ):
                        time.sleep(0.001)
                    self.assertTrue(
                        log_path.exists() and log_path.stat().st_size > 0,
                        "first-write event 未在首次 waiter 內完成 set",
                    )
                    clock.advance(timeout)
                    raise subprocess.TimeoutExpired(process.args, timeout)
                clock.advance(min(timeout / 2, 1.0))
                process.terminate()
                self.assertEqual(process.wait(timeout=2), 0)

            policy = fixture_job_policy(sample_interval_seconds=10)
            result = run_guarded_job(
                root,
                fixture_global_policy(),
                policy,
                (),
                [
                    sys.executable,
                    "-c",
                    "import signal,sys,time\n"
                    "from pathlib import Path\n"
                    "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))\n"
                    "trigger = Path('output/emit')\n"
                    "deadline = time.monotonic() + 5\n"
                    "while not trigger.exists() and time.monotonic() < deadline:\n"
                    "    time.sleep(0.001)\n"
                    "sys.stdout.write('x' * 65536)\n"
                    "sys.stdout.flush()\n"
                    "time.sleep(30)\n",
                ],
                sampler=sampler,
                monotonic_clock=clock,
                process_waiter=wait_for_process,
            )
            receipt = json.loads(
                (root / "logs" / "storage_safety" / "daily_latest.json").read_text(
                    encoding="utf-8"
                )
            )
            denial_path = (
                root / "logs" / "storage_safety" / "restart_denied" / "daily.json"
            )
            context = (
                f"completions={live_completions!r}, waits={waits!r}, "
                f"clock={clock()!r}, result={result!r}, "
                f"status={receipt['status']!r}, reasons={receipt['reasons']!r}"
            )

            self.assertEqual(result, 0, context)
            self.assertEqual(receipt["status"], "OK", context)
            self.assertEqual(receipt["reasons"], [], context)
            self.assertEqual(live_completions, [0.1, 9.6], context)
            self.assertEqual(len(live_completions), 2, context)
            self.assertEqual(len(waits), 2, context)
            self.assertTrue(all(timeout > 0 for timeout in waits), context)
            self.assertAlmostEqual(waits[0], 9.4, msg=context)
            self.assertAlmostEqual(waits[1], 9.4, msg=context)
            self.assertFalse(denial_path.exists(), context)
            self.assertIsNotNone(target_pid)
            with self.assertRaises(ProcessLookupError):
                os.kill(int(target_pid), 0)

    def test_first_write_observation_ownership_window_matrix(self) -> None:
        cases = (
            ("waiter", [0.1, 9.6], [9.4, 9.4], 0.1),
            ("before_scheduled_sample", [0.1, 9.6], [9.4, 9.4], 9.5),
            ("during_scheduled_sample", [0.1, 9.6, 19.1], [9.4, 9.4, 9.4], 9.5),
            ("after_scheduled_sample", [0.1, 9.6, 19.1], [9.4, 9.4, 9.4], 9.6),
        )
        for window, expected_completions, expected_waits, expected_event_at in cases:
            with self.subTest(window=window), tempfile.TemporaryDirectory(
                prefix=f"top10-storage-first-write-{window}-"
            ) as tmp:
                root = Path(tmp)
                (root / "output").mkdir()
                clock = HookedMonotonicClock()
                waits: list[float] = []
                live_completions: list[float] = []
                event_times: list[float] = []
                target_pid: int | None = None

                def trigger_first_write() -> None:
                    if event_times:
                        return
                    event_times.append(clock.value)
                    (root / "output" / "emit").write_text("emit", encoding="utf-8")
                    log_path = root / "logs" / "storage_safety" / "daily.log"
                    deadline = time.monotonic() + 2
                    while (
                        (not log_path.exists() or log_path.stat().st_size == 0)
                        and time.monotonic() < deadline
                    ):
                        time.sleep(0.001)
                    self.assertTrue(
                        log_path.exists() and log_path.stat().st_size > 0,
                        f"{window}: first-write event 未完成 set",
                    )

                def sampler(pid: int | None) -> Sample:
                    nonlocal target_pid
                    if pid is not None:
                        target_pid = pid
                        scheduled_sample = len(live_completions) == 1
                        if window == "during_scheduled_sample" and scheduled_sample:
                            trigger_first_write()
                        clock.advance(0.1)
                        live_completions.append(clock.value)
                        sample = Sample(
                            timestamp=-clock(),
                            project_bytes=0,
                            project_file_count=0,
                            host_total_bytes=100_000,
                            host_free_bytes=50_000,
                            rss_bytes=1024,
                            swap_bytes=0,
                        )
                        if window == "after_scheduled_sample" and scheduled_sample:
                            clock.schedule_hook(trigger_first_write, skip_calls=1)
                        return sample
                    return Sample(
                        timestamp=-clock(),
                        project_bytes=0,
                        project_file_count=0,
                        host_total_bytes=100_000,
                        host_free_bytes=50_000,
                        rss_bytes=1024,
                        swap_bytes=0,
                    )

                def wait_for_process(
                    process: subprocess.Popen[bytes], timeout: float
                ) -> None:
                    waits.append(timeout)
                    if len(waits) == 1:
                        if window == "waiter":
                            trigger_first_write()
                        clock.advance(timeout)
                        if window == "before_scheduled_sample":
                            clock.schedule_hook(trigger_first_write)
                        raise subprocess.TimeoutExpired(process.args, timeout)
                    if len(waits) < len(expected_waits):
                        clock.advance(timeout)
                        raise subprocess.TimeoutExpired(process.args, timeout)
                    clock.advance(min(timeout / 2, 1.0))
                    process.terminate()
                    self.assertEqual(process.wait(timeout=2), 0)

                result = run_guarded_job(
                    root,
                    fixture_global_policy(),
                    fixture_job_policy(sample_interval_seconds=10),
                    (),
                    [
                        sys.executable,
                        "-c",
                        "import signal,sys,time\n"
                        "from pathlib import Path\n"
                        "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))\n"
                        "trigger = Path('output/emit')\n"
                        "deadline = time.monotonic() + 5\n"
                        "while not trigger.exists() and time.monotonic() < deadline:\n"
                        "    time.sleep(0.001)\n"
                        "sys.stdout.write('x' * 65536)\n"
                        "sys.stdout.flush()\n"
                        "time.sleep(30)\n",
                    ],
                    sampler=sampler,
                    monotonic_clock=clock,
                    process_waiter=wait_for_process,
                )
                receipt = json.loads(
                    (
                        root / "logs" / "storage_safety" / "daily_latest.json"
                    ).read_text(encoding="utf-8")
                )
                denial_path = (
                    root
                    / "logs"
                    / "storage_safety"
                    / "restart_denied"
                    / "daily.json"
                )
                context = (
                    f"window={window!r}, event_times={event_times!r}, "
                    f"completions={live_completions!r}, waits={waits!r}, "
                    f"status={receipt['status']!r}, reasons={receipt['reasons']!r}"
                )

                self.assertEqual(result, 0, context)
                self.assertEqual(receipt["status"], "OK", context)
                self.assertEqual(receipt["reasons"], [], context)
                self.assertEqual(len(event_times), 1, context)
                self.assertAlmostEqual(event_times[0], expected_event_at, msg=context)
                self.assertEqual(len(live_completions), len(expected_completions), context)
                for actual, expected in zip(live_completions, expected_completions):
                    self.assertAlmostEqual(actual, expected, msg=context)
                self.assertEqual(len(waits), len(expected_waits), context)
                self.assertTrue(all(timeout > 0 for timeout in waits), context)
                for actual, expected in zip(waits, expected_waits):
                    self.assertAlmostEqual(actual, expected, msg=context)
                self.assertFalse(denial_path.exists(), context)
                self.assertIsNotNone(target_pid)
                with self.assertRaises(ProcessLookupError):
                    os.kill(int(target_pid), 0)

    def test_late_normal_return_after_sample_deadline_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-late-return-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            clock = FakeMonotonicClock()
            target_pid: int | None = None

            def sampler(pid: int | None) -> Sample:
                nonlocal target_pid
                if pid is not None:
                    target_pid = pid
                return Sample(
                    timestamp=-clock(),
                    project_bytes=0,
                    project_file_count=0,
                    host_total_bytes=100_000,
                    host_free_bytes=50_000,
                    rss_bytes=1024,
                    swap_bytes=0,
                )

            def wait_for_process(
                process: subprocess.Popen[bytes], timeout: float
            ) -> None:
                ready = root / "output" / "ready"
                ready_deadline = time.monotonic() + 2
                while not ready.exists() and time.monotonic() < ready_deadline:
                    time.sleep(0.001)
                self.assertTrue(ready.exists(), "fixture child 未完成 signal handler setup")
                clock.advance(timeout + 1.0)
                process.terminate()
                self.assertEqual(process.wait(timeout=2), 0)

            result = run_guarded_job(
                root,
                fixture_global_policy(),
                fixture_job_policy(sample_interval_seconds=10),
                (),
                [
                    sys.executable,
                    "-c",
                    "import signal,sys,time; from pathlib import Path; "
                    "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0)); "
                    "Path('output/ready').write_text('ready'); "
                    "time.sleep(30)",
                ],
                sampler=sampler,
                monotonic_clock=clock,
                process_waiter=wait_for_process,
            )
            receipt = json.loads(
                (root / "logs" / "storage_safety" / "daily_latest.json").read_text(
                    encoding="utf-8"
                )
            )
            denial_path = (
                root / "logs" / "storage_safety" / "restart_denied" / "daily.json"
            )

            self.assertEqual(
                (
                    result,
                    receipt["status"],
                    receipt["child_exit_code"],
                    receipt["reasons"],
                    denial_path.exists(),
                    [sample["phase"] for sample in receipt["samples"]],
                ),
                (
                    70,
                    "STOPPED",
                    0,
                    ["LIVE_SAMPLE_CADENCE_EXCEEDED"],
                    True,
                    ["preflight", "live"],
                ),
            )
            denial = json.loads(denial_path.read_text(encoding="utf-8"))
            self.assertFalse(denial["automatic_clear_allowed"])
            self.assertIsNotNone(target_pid)
            with self.assertRaises(ProcessLookupError):
                os.kill(int(target_pid), 0)

    def test_late_normal_return_preserves_hard_runtime_precedence(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-late-runtime-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            clock = FakeMonotonicClock()

            def sampler(_pid: int | None) -> Sample:
                return Sample(
                    timestamp=-clock(),
                    project_bytes=0,
                    project_file_count=0,
                    host_total_bytes=100_000,
                    host_free_bytes=50_000,
                    rss_bytes=1024,
                    swap_bytes=0,
                )

            def wait_for_process(
                process: subprocess.Popen[bytes], timeout: float
            ) -> None:
                ready = root / "output" / "ready"
                ready_deadline = time.monotonic() + 2
                while not ready.exists() and time.monotonic() < ready_deadline:
                    time.sleep(0.001)
                self.assertTrue(ready.exists(), "fixture child 未完成 signal handler setup")
                clock.advance(timeout + 1.0)
                process.terminate()
                self.assertEqual(process.wait(timeout=2), 0)

            result = run_guarded_job(
                root,
                fixture_global_policy(),
                fixture_job_policy(sample_interval_seconds=10),
                (),
                [
                    sys.executable,
                    "-c",
                    "import signal,sys,time; from pathlib import Path; "
                    "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0)); "
                    "Path('output/ready').write_text('ready'); "
                    "time.sleep(30)",
                ],
                sampler=sampler,
                max_runtime_seconds=5,
                monotonic_clock=clock,
                process_waiter=wait_for_process,
            )
            receipt = json.loads(
                (root / "logs" / "storage_safety" / "daily_latest.json").read_text(
                    encoding="utf-8"
                )
            )
            denial = json.loads(
                (
                    root
                    / "logs"
                    / "storage_safety"
                    / "restart_denied"
                    / "daily.json"
                ).read_text(encoding="utf-8")
            )

            self.assertEqual(result, 70)
            self.assertEqual(receipt["status"], "STOPPED")
            self.assertEqual(receipt["child_exit_code"], 0)
            self.assertEqual(receipt["reasons"], ["HARD_RUNTIME_EXCEEDED"])
            self.assertEqual(denial["reasons"], ["HARD_RUNTIME_EXCEEDED"])
            self.assertFalse(denial["automatic_clear_allowed"])

    def test_on_time_normal_return_remains_ok_without_denial(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-on-time-return-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            clock = FakeMonotonicClock()

            def sampler(_pid: int | None) -> Sample:
                return Sample(
                    timestamp=-clock(),
                    project_bytes=0,
                    project_file_count=0,
                    host_total_bytes=100_000,
                    host_free_bytes=50_000,
                    rss_bytes=1024,
                    swap_bytes=0,
                )

            def wait_for_process(
                process: subprocess.Popen[bytes], timeout: float
            ) -> None:
                ready = root / "output" / "ready"
                ready_deadline = time.monotonic() + 2
                while not ready.exists() and time.monotonic() < ready_deadline:
                    time.sleep(0.001)
                self.assertTrue(ready.exists(), "fixture child 未完成 signal handler setup")
                clock.advance(timeout - 1.0)
                process.terminate()
                self.assertEqual(process.wait(timeout=2), 0)

            result = run_guarded_job(
                root,
                fixture_global_policy(),
                fixture_job_policy(sample_interval_seconds=10),
                (),
                [
                    sys.executable,
                    "-c",
                    "import signal,sys,time; from pathlib import Path; "
                    "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0)); "
                    "Path('output/ready').write_text('ready'); "
                    "time.sleep(30)",
                ],
                sampler=sampler,
                monotonic_clock=clock,
                process_waiter=wait_for_process,
                trigger_type="natural",
                scheduled_at="2026-09-05T09:30:00+00:00",
                invocation_id="daily-20260905T093000Z-test",
            )
            receipt_path = root / "logs" / "storage_safety" / "daily_latest.json"
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
            denial_path = (
                root / "logs" / "storage_safety" / "restart_denied" / "daily.json"
            )

            self.assertEqual(result, 0, receipt.get("reasons"))
            self.assertEqual(receipt["status"], "OK")
            self.assertEqual(receipt["child_exit_code"], 0)
            self.assertEqual(receipt["trigger_type"], "natural")
            self.assertEqual(receipt["scheduled_at"], "2026-09-05T09:30:00+00:00")
            self.assertEqual(receipt["invocation_id"], "daily-20260905T093000Z-test")
            self.assertIs(receipt["child_spawned"], True)
            self.assertEqual(receipt["consecutive_natural_guard_cycles"], 0)
            self.assertIs(receipt["natural_trigger_verified"], False)
            self.assertEqual(receipt["accepted_natural_cycles"], 0)
            self.assertEqual(receipt["acceptance_status"], "NATURAL_ACCEPTANCE_PENDING")
            self.assertEqual(receipt["reasons"], [])
            self.assertIsNotNone(receipt["process_group_identity"])
            self.assertEqual(
                receipt["process_group_identity"]["leader_pid"],
                receipt["process_group_identity"]["group_id"],
            )
            self.assertEqual(
                receipt["process_group"]["verified_identity"],
                receipt["process_group_identity"],
            )
            self.assertIs(receipt["final_process_group_quiescent"], True)
            self.assertEqual(receipt["process_group"]["final_quiescent"], True)
            self.assertIsNotNone(receipt["final_process_group_checked_at"])
            archived_receipt = (
                root
                / "logs"
                / "storage_safety"
                / "receipts"
                / "daily"
                / "daily-20260905T093000Z-test.json"
            )
            self.assertEqual(
                json.loads(archived_receipt.read_text(encoding="utf-8")),
                receipt,
            )
            self.assertFalse(denial_path.exists())

            (root / "output" / "ready").unlink()
            second_result = run_guarded_job(
                root,
                fixture_global_policy(),
                fixture_job_policy(sample_interval_seconds=10),
                (),
                [
                    sys.executable,
                    "-c",
                    "import signal,sys,time; from pathlib import Path; "
                    "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0)); "
                    "Path('output/ready').write_text('ready'); "
                    "time.sleep(30)",
                ],
                sampler=sampler,
                monotonic_clock=clock,
                process_waiter=wait_for_process,
                trigger_type="natural",
                scheduled_at="2026-09-05T09:40:00+00:00",
                invocation_id="daily-20260905T094000Z-test",
            )
            second_receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
            self.assertEqual(second_result, 0, {
                "reasons": second_receipt.get("reasons"),
                "internal_error": second_receipt.get("internal_error"),
                "child_terminal_status": second_receipt.get("child_terminal_status"),
            })
            self.assertEqual(second_receipt["consecutive_natural_guard_cycles"], 0)
            self.assertIs(second_receipt["natural_trigger_verified"], False)
            self.assertEqual(second_receipt["accepted_natural_cycles"], 0)
            self.assertEqual(
                second_receipt["acceptance_status"],
                "NATURAL_ACCEPTANCE_PENDING",
            )
            self.assertTrue(
                (
                    root
                    / "logs"
                    / "storage_safety"
                    / "receipts"
                    / "daily"
                    / "daily-20260905T094000Z-test.json"
                ).is_file()
            )
            self.assertEqual(
                [sample["phase"] for sample in receipt["samples"]],
                ["preflight", "live", "final"],
            )

    def test_fog_ok_without_exact_terminal_evidence_stays_pending(self) -> None:
        """未綁定 latest 不得讓 Fog 的成功 child 被計入自然驗收。"""

        with tempfile.TemporaryDirectory(prefix="top10-fog-natural-missing-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            latest = (
                root
                / "logs"
                / "storage_safety"
                / "runtime"
                / "fog-research-worker"
                / "terminal_evidence"
                / "latest.json"
            )
            latest.parent.mkdir(parents=True)
            latest.write_text(
                json.dumps(
                    {
                        "schema_version": "top10-fog-terminal-evidence.v1",
                        "job": "fog-research-worker",
                        "scheduled_at": "2026-09-07T01:00:00+00:00",
                        "invocation_id": "fog-research-worker-wrong",
                    }
                ),
                encoding="utf-8",
            )
            sample = Sample(time.time(), 0, 0, 100_000, 50_000, 1024, 0)
            invocation_id = "fog-research-worker-20260907T010000Z-test"

            result = run_guarded_job(
                root,
                fixture_global_policy(),
                fixture_job_policy(job="fog-research-worker"),
                (),
                ["/usr/bin/true"],
                sampler=lambda _pid: replace(sample, timestamp=time.time()),
                trigger_type="natural",
                scheduled_at="2026-09-07T01:00:00+00:00",
                invocation_id=invocation_id,
            )
            receipt = json.loads(
                (
                    root
                    / "logs"
                    / "storage_safety"
                    / "fog-research-worker_latest.json"
                ).read_text(encoding="utf-8")
            )

            self.assertEqual(result, 0)
            self.assertEqual(receipt["acceptance_status"], "NATURAL_ACCEPTANCE_PENDING")
            self.assertEqual(receipt["accepted_natural_cycles"], 0)
            self.assertIs(receipt["terminal_evidence_verified"], False)
            self.assertEqual(receipt["terminal_evidence_status"], "MISSING")
            self.assertEqual(
                receipt["terminal_evidence_path"],
                "logs/storage_safety/runtime/fog-research-worker/terminal_evidence/"
                f"{invocation_id}.json",
            )

    def test_fog_valid_terminal_evidence_without_cadence_stays_pending(self) -> None:
        """Exact artifact 成功仍不能在缺 cadence provenance 時累加。"""

        with tempfile.TemporaryDirectory(prefix="top10-fog-natural-evidence-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            run_date = "2026-09-07"
            run_id = "fog-research-2026-09-07-20260907010000000000-b1"
            invocation_id = "fog-research-worker-20260907T010000Z-test"
            scheduled_at = "2026-09-07T01:00:00+00:00"
            event_path = (
                root
                / "artifacts"
                / "harness_status"
                / run_date
                / run_id
                / "events"
                / "fog_map.json"
            )
            event_path.parent.mkdir(parents=True)
            event_path.write_text(
                json.dumps(
                    {
                        "schema_version": "top10-agent-status-event.v1",
                        "run_id": run_id,
                        "run_date": run_date,
                        "agent_id": "fog_map",
                        "status": "ok",
                        "decision": "pass",
                    }
                ),
                encoding="utf-8",
            )
            evidence_path = (
                root
                / "logs"
                / "storage_safety"
                / "runtime"
                / "fog-research-worker"
                / "terminal_evidence"
                / f"{invocation_id}.json"
            )
            evidence_path.parent.mkdir(parents=True)
            evidence_path.write_text(
                json.dumps(
                    {
                        "schema_version": "top10-fog-terminal-evidence.v1",
                        "job": "fog-research-worker",
                        "scheduled_at": scheduled_at,
                        "invocation_id": invocation_id,
                        "run_id": run_id,
                        "artifact_run_date": run_date,
                        "terminal_result": "OK",
                        "canonical_artifact_path": event_path.relative_to(root).as_posix(),
                        "canonical_artifact_sha256": hashlib.sha256(
                            event_path.read_bytes()
                        ).hexdigest(),
                        "event_status": "ok",
                        "event_decision": "pass",
                    }
                ),
                encoding="utf-8",
            )
            sample = Sample(time.time(), 0, 0, 100_000, 50_000, 1024, 0)

            result = run_guarded_job(
                root,
                fixture_global_policy(),
                fixture_job_policy(job="fog-research-worker"),
                (),
                ["/usr/bin/true"],
                sampler=lambda _pid: replace(sample, timestamp=time.time()),
                trigger_type="natural",
                scheduled_at=scheduled_at,
                invocation_id=invocation_id,
            )
            receipt = json.loads(
                (
                    root
                    / "logs"
                    / "storage_safety"
                    / "fog-research-worker_latest.json"
                ).read_text(encoding="utf-8")
            )

            self.assertEqual(result, 0)
            self.assertIs(receipt["terminal_evidence_verified"], True)
            self.assertEqual(receipt["terminal_evidence_status"], "VALID")
            self.assertEqual(receipt["artifact_run_date"], run_date)
            self.assertEqual(receipt["publish_or_provider_result"], "OK")
            self.assertIs(receipt["cadence_verified"], False)
            self.assertEqual(receipt["accepted_natural_cycles"], 0)
            self.assertEqual(receipt["acceptance_status"], "NATURAL_ACCEPTANCE_PENDING")

    def test_fog_valid_evidence_and_cadence_increment_counter(self) -> None:
        """前一個合格 candidate receipt 可作 cadence anchor，但不能跳到兩輪。"""

        with tempfile.TemporaryDirectory(prefix="top10-fog-natural-cadence-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            write_fog_plist_fixture(root)
            previous_invocation = "fog-research-worker-20260907T000000Z-test"
            previous_dir = (
                root
                / "logs"
                / "storage_safety"
                / "receipts"
                / "fog-research-worker"
            )
            previous_dir.mkdir(parents=True)
            (previous_dir / f"{previous_invocation}.json").write_text(
                json.dumps(
                    {
                        "schema_version": "top10-storage-guard-receipt.v1",
                        "job": "fog-research-worker",
                        "status": "OK",
                        "trigger_type": "natural",
                        "scheduled_at": "2026-09-07T00:00:00+00:00",
                        "final_process_group_checked_at": "2026-09-07T00:00:59.345344+00:00",
                        "process_group": {
                            "final_checked_at": "2026-09-07T00:00:59.345344+00:00",
                            "final_quiescent": True,
                        },
                        "invocation_id": previous_invocation,
                        "child_exit_code": 0,
                        "final_process_group_quiescent": True,
                        "terminal_evidence_verified": False,
                        "terminal_evidence_status": "MISSING",
                        "artifact_run_date": None,
                        "publish_or_provider_result": None,
                        "cadence_verified": False,
                        "accepted_natural_cycles": 0,
                        "acceptance_status": "NATURAL_ACCEPTANCE_PENDING",
                    }
                ),
                encoding="utf-8",
            )
            scheduled_at = "2026-09-07T01:00:00+00:00"
            invocation_id = "fog-research-worker-20260907T010000Z-test"
            write_fog_terminal_fixture(
                root,
                scheduled_at=scheduled_at,
                invocation_id=invocation_id,
                run_date="2026-09-07",
                run_id="fog-research-2026-09-07-20260907010000000000-b1",
            )
            sample = Sample(time.time(), 0, 0, 100_000, 50_000, 1024, 0)

            result = run_guarded_job(
                root,
                fixture_global_policy(),
                fixture_job_policy(job="fog-research-worker"),
                (),
                ["/usr/bin/true"],
                sampler=lambda _pid: replace(sample, timestamp=time.time()),
                trigger_type="natural",
                scheduled_at=scheduled_at,
                invocation_id=invocation_id,
            )
            receipt = json.loads(
                (
                    root
                    / "logs"
                    / "storage_safety"
                    / "fog-research-worker_latest.json"
                ).read_text(encoding="utf-8")
            )

            self.assertEqual(result, 0)
            self.assertIs(receipt["terminal_evidence_verified"], True)
            self.assertIs(receipt["cadence_verified"], True)
            self.assertIs(receipt["natural_trigger_verified"], True)
            self.assertEqual(
                receipt["natural_provenance_method"],
                "ARCHIVED_RECEIPT_CADENCE_V1",
            )
            self.assertEqual(receipt["accepted_natural_cycles"], 1)
            self.assertEqual(receipt["acceptance_status"], "NATURAL_ACCEPTANCE_PENDING")

    def test_fog_two_consecutive_verified_cycles_become_accepted(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-fog-natural-accepted-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            write_fog_plist_fixture(root)
            anchor_invocation = "fog-research-worker-20260907T000000Z-test"
            receipts = (
                root
                / "logs"
                / "storage_safety"
                / "receipts"
                / "fog-research-worker"
            )
            receipts.mkdir(parents=True)
            (receipts / f"{anchor_invocation}.json").write_text(
                json.dumps(
                    {
                        "schema_version": "top10-storage-guard-receipt.v1",
                        "job": "fog-research-worker",
                        "status": "OK",
                        "trigger_type": "natural",
                        "scheduled_at": "2026-09-07T00:00:00+00:00",
                        "final_process_group_checked_at": "2026-09-07T00:00:59.345344+00:00",
                        "process_group": {
                            "final_checked_at": "2026-09-07T00:00:59.345344+00:00",
                            "final_quiescent": True,
                        },
                        "invocation_id": anchor_invocation,
                        "child_exit_code": 0,
                        "final_process_group_quiescent": True,
                        "terminal_evidence_verified": False,
                        "terminal_evidence_status": "MISSING",
                        "artifact_run_date": None,
                        "publish_or_provider_result": None,
                        "cadence_verified": False,
                        "accepted_natural_cycles": 0,
                        "acceptance_status": "NATURAL_ACCEPTANCE_PENDING",
                    }
                ),
                encoding="utf-8",
            )
            sample = Sample(time.time(), 0, 0, 100_000, 50_000, 1024, 0)

            for hour in (1, 2):
                scheduled_at = f"2026-09-07T{hour:02d}:00:00+00:00"
                invocation_id = (
                    f"fog-research-worker-20260907T{hour:02d}0000Z-test"
                )
                write_fog_terminal_fixture(
                    root,
                    scheduled_at=scheduled_at,
                    invocation_id=invocation_id,
                    run_date="2026-09-07",
                    run_id=(
                        "fog-research-2026-09-07-"
                        f"20260907{hour:02d}0000000000-b1"
                    ),
                )
                result = run_guarded_job(
                    root,
                    fixture_global_policy(),
                    fixture_job_policy(job="fog-research-worker"),
                    (),
                    ["/usr/bin/true"],
                    sampler=lambda _pid: replace(sample, timestamp=time.time()),
                    trigger_type="natural",
                    scheduled_at=scheduled_at,
                    invocation_id=invocation_id,
                )
                self.assertEqual(result, 0)
                if hour == 1:
                    first_receipt_path = receipts / f"{invocation_id}.json"
                    first_receipt = json.loads(
                        first_receipt_path.read_text(encoding="utf-8")
                    )
                    first_receipt["final_process_group_checked_at"] = (
                        "2026-09-07T01:00:59.345344+00:00"
                    )
                    first_receipt["process_group"]["final_checked_at"] = (
                        "2026-09-07T01:00:59.345344+00:00"
                    )
                    first_receipt_path.write_text(
                        json.dumps(first_receipt), encoding="utf-8"
                    )

            receipt = json.loads(
                (
                    root
                    / "logs"
                    / "storage_safety"
                    / "fog-research-worker_latest.json"
                ).read_text(encoding="utf-8")
            )
            self.assertEqual(receipt["accepted_natural_cycles"], 2)
            self.assertEqual(receipt["acceptance_status"], "ACCEPTED")

    def test_fog_broken_symlink_denial_marker_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-fog-natural-denial-link-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            write_fog_plist_fixture(root)
            previous_invocation = "fog-research-worker-20260907T000000Z-test"
            receipts = (
                root
                / "logs"
                / "storage_safety"
                / "receipts"
                / "fog-research-worker"
            )
            receipts.mkdir(parents=True)
            (receipts / f"{previous_invocation}.json").write_text(
                json.dumps(
                    {
                        "schema_version": "top10-storage-guard-receipt.v1",
                        "job": "fog-research-worker",
                        "status": "OK",
                        "trigger_type": "natural",
                        "scheduled_at": "2026-09-07T00:00:00+00:00",
                        "final_process_group_checked_at": "2026-09-07T00:00:59.345344+00:00",
                        "process_group": {
                            "final_checked_at": "2026-09-07T00:00:59.345344+00:00",
                            "final_quiescent": True,
                        },
                        "invocation_id": previous_invocation,
                        "child_exit_code": 0,
                        "final_process_group_quiescent": True,
                        "terminal_evidence_verified": True,
                        "terminal_evidence_status": "VALID",
                        "artifact_run_date": "2026-09-07",
                        "publish_or_provider_result": "OK",
                        "accepted_natural_cycles": 0,
                    }
                ),
                encoding="utf-8",
            )
            scheduled_at = "2026-09-07T01:00:00+00:00"
            invocation_id = "fog-research-worker-20260907T010000Z-test"
            write_fog_terminal_fixture(
                root,
                scheduled_at=scheduled_at,
                invocation_id=invocation_id,
                run_date="2026-09-07",
                run_id="fog-research-2026-09-07-20260907010000000000-b1",
            )
            sample = Sample(time.time(), 0, 0, 100_000, 50_000, 1024, 0)

            result = run_guarded_job(
                root,
                fixture_global_policy(),
                fixture_job_policy(job="fog-research-worker"),
                (),
                [
                    "/bin/sh",
                    "-c",
                    "mkdir -p logs/storage_safety/restart_denied; "
                    "ln -s missing logs/storage_safety/restart_denied/"
                    "fog-research-worker.json",
                ],
                sampler=lambda _pid: replace(sample, timestamp=time.time()),
                trigger_type="natural",
                scheduled_at=scheduled_at,
                invocation_id=invocation_id,
            )
            receipt = json.loads(
                (
                    root
                    / "logs"
                    / "storage_safety"
                    / "fog-research-worker_latest.json"
                ).read_text(encoding="utf-8")
            )

            self.assertEqual(result, 0)
            self.assertIs(receipt["denial_marker_absent"], False)
            self.assertEqual(receipt["accepted_natural_cycles"], 0)
            self.assertEqual(receipt["acceptance_status"], "NATURAL_ACCEPTANCE_PENDING")

    def test_ok_receipt_requires_verified_final_process_group_quiescence(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-quiescent-required-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            sample = Sample(time.time(), 0, 0, 100_000, 50_000, 1024, 0)

            with mock.patch(
                "app.storage_safety.process_group_is_quiescent",
                side_effect=[True, False, True, True, True],
            ):
                result = run_guarded_job(
                    root,
                    fixture_global_policy(),
                    fixture_job_policy(),
                    (),
                    ["/bin/sh", "-c", "sleep 0.1"],
                    sampler=lambda _pid: replace(sample, timestamp=time.time()),
                )

            receipt = json.loads(
                (root / "logs" / "storage_safety" / "daily_latest.json").read_text(
                    encoding="utf-8"
                )
            )
            denial = json.loads(
                (
                    root
                    / "logs"
                    / "storage_safety"
                    / "restart_denied"
                    / "daily.json"
                ).read_text(encoding="utf-8")
            )

            self.assertEqual(result, 70)
            self.assertEqual(receipt["status"], "STOPPED")
            self.assertIn(
                "PROCESS_GROUP_NOT_QUIESCENT_AT_FINAL_CHECK",
                receipt["reasons"],
            )
            self.assertEqual(denial["reasons"], receipt["reasons"])
            self.assertIs(receipt["final_process_group_quiescent"], True)
            self.assertIsNotNone(receipt["process_group_identity"])

    def test_live_sampling_cadence_overrun_stops_verified_group_and_denies_restart(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-cadence-stop-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            clock = FakeMonotonicClock()
            target_pid: int | None = None

            def sampler(pid: int | None) -> Sample:
                nonlocal target_pid
                if pid is not None:
                    target_pid = pid
                return Sample(
                    timestamp=-clock(),
                    project_bytes=0,
                    project_file_count=0,
                    host_total_bytes=100_000,
                    host_free_bytes=50_000,
                    rss_bytes=1024,
                    swap_bytes=0,
                )

            def wait_for_process(process: subprocess.Popen[bytes], timeout: float) -> None:
                clock.advance(timeout + 1.0)
                raise subprocess.TimeoutExpired(process.args, timeout)

            result = run_guarded_job(
                root,
                fixture_global_policy(),
                fixture_job_policy(sample_interval_seconds=10),
                (),
                ["/bin/sleep", "30"],
                sampler=sampler,
                monotonic_clock=clock,
                process_waiter=wait_for_process,
            )
            receipt = json.loads(
                (root / "logs" / "storage_safety" / "daily_latest.json").read_text(
                    encoding="utf-8"
                )
            )
            denial = json.loads(
                (
                    root
                    / "logs"
                    / "storage_safety"
                    / "restart_denied"
                    / "daily.json"
                ).read_text(encoding="utf-8")
            )
            denied = run_guarded_job(
                root,
                fixture_global_policy(),
                fixture_job_policy(sample_interval_seconds=10),
                (),
                ["/bin/sleep", "30"],
                sampler=sampler,
                monotonic_clock=clock,
                process_waiter=wait_for_process,
            )

            self.assertEqual((result, denied), (70, 75))
            self.assertIn("LIVE_SAMPLE_CADENCE_EXCEEDED", receipt["reasons"])
            self.assertIn("LIVE_SAMPLE_CADENCE_EXCEEDED", denial["reasons"])
            self.assertFalse(denial["automatic_clear_allowed"])
            self.assertIsNotNone(target_pid)
            with self.assertRaises(ProcessLookupError):
                os.kill(int(target_pid), 0)

    def test_live_sampler_overrun_stops_at_completion_without_another_sample(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-sampler-overrun-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            clock = FakeMonotonicClock()
            wait_calls = 0
            target_pid: int | None = None

            def sampler(pid: int | None) -> Sample:
                nonlocal target_pid
                if pid is not None:
                    target_pid = pid
                    clock.advance(11.0)
                return Sample(
                    timestamp=clock() * -1000,
                    project_bytes=0,
                    project_file_count=0,
                    host_total_bytes=100_000,
                    host_free_bytes=50_000,
                    rss_bytes=1024,
                    swap_bytes=0,
                )

            def wait_for_process(_process: subprocess.Popen[bytes], _timeout: float) -> None:
                nonlocal wait_calls
                wait_calls += 1
                raise AssertionError("sampler overrun後不得再等待或啟動下一次 sample")

            result = run_guarded_job(
                root,
                fixture_global_policy(),
                fixture_job_policy(sample_interval_seconds=10),
                (),
                ["/bin/sleep", "30"],
                sampler=sampler,
                monotonic_clock=clock,
                process_waiter=wait_for_process,
            )
            receipt = json.loads(
                (root / "logs" / "storage_safety" / "daily_latest.json").read_text(
                    encoding="utf-8"
                )
            )
            denial = json.loads(
                (
                    root
                    / "logs"
                    / "storage_safety"
                    / "restart_denied"
                    / "daily.json"
                ).read_text(encoding="utf-8")
            )

            self.assertEqual(result, 70)
            self.assertEqual(wait_calls, 0)
            self.assertEqual(
                [sample["phase"] for sample in receipt["samples"]],
                ["preflight", "live"],
            )
            self.assertIn("LIVE_SAMPLE_CADENCE_EXCEEDED", receipt["reasons"])
            self.assertIn("LIVE_SAMPLE_CADENCE_EXCEEDED", denial["reasons"])
            self.assertIsNotNone(target_pid)
            with self.assertRaises(ProcessLookupError):
                os.kill(int(target_pid), 0)

    def test_overlong_scheduled_sample_fails_when_child_exits_during_sampling(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-sample-exit-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            clock = FakeMonotonicClock()
            live_sample_calls = 0
            target_pid: int | None = None
            target_process: subprocess.Popen[bytes] | None = None

            def sampler(pid: int | None) -> Sample:
                nonlocal live_sample_calls, target_pid
                if pid is not None:
                    live_sample_calls += 1
                    target_pid = pid
                    if live_sample_calls == 2:
                        clock.advance(11.0)
                        assert target_process is not None
                        target_process.terminate()
                        self.assertEqual(target_process.wait(timeout=2), 0)
                return Sample(
                    timestamp=clock() * -1000,
                    project_bytes=0,
                    project_file_count=0,
                    host_total_bytes=100_000,
                    host_free_bytes=50_000,
                    rss_bytes=1024,
                    swap_bytes=0,
                )

            def wait_for_process(process: subprocess.Popen[bytes], timeout: float) -> None:
                nonlocal target_process
                target_process = process
                ready = root / "output" / "ready"
                deadline = time.monotonic() + 2
                while not ready.exists() and time.monotonic() < deadline:
                    time.sleep(0.001)
                self.assertTrue(ready.exists(), "fixture child 未完成 signal handler setup")
                clock.advance(timeout)
                raise subprocess.TimeoutExpired(process.args, timeout)

            result = run_guarded_job(
                root,
                fixture_global_policy(),
                fixture_job_policy(sample_interval_seconds=10),
                (),
                [
                    sys.executable,
                    "-c",
                    "import signal,sys,time; from pathlib import Path; "
                    "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0)); "
                    "Path('output/ready').write_text('ready'); "
                    "time.sleep(30)",
                ],
                sampler=sampler,
                monotonic_clock=clock,
                process_waiter=wait_for_process,
            )
            receipt = json.loads(
                (root / "logs" / "storage_safety" / "daily_latest.json").read_text(
                    encoding="utf-8"
                )
            )
            denial_path = (
                root / "logs" / "storage_safety" / "restart_denied" / "daily.json"
            )

            self.assertEqual(result, 70)
            self.assertEqual(receipt["status"], "STOPPED")
            self.assertEqual(receipt["child_exit_code"], 0)
            self.assertEqual(
                [sample["phase"] for sample in receipt["samples"]],
                ["preflight", "live", "final"],
            )
            self.assertIn("LIVE_SAMPLE_CADENCE_EXCEEDED", receipt["reasons"])
            self.assertTrue(denial_path.exists())
            denial = json.loads(denial_path.read_text(encoding="utf-8"))
            self.assertIn("LIVE_SAMPLE_CADENCE_EXCEEDED", denial["reasons"])
            self.assertIsNotNone(target_pid)
            with self.assertRaises(ProcessLookupError):
                os.kill(int(target_pid), 0)

    def test_live_metric_gap_cannot_be_hidden_by_valid_final_sample(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-live-gap-") as tmp:
            root = Path(tmp).resolve()
            (root / "output").mkdir()
            sample_count = 0

            def sampler(_pid: int | None) -> Sample:
                nonlocal sample_count
                sample_count += 1
                return Sample(
                    timestamp=time.time(),
                    project_bytes=0,
                    project_file_count=0,
                    host_total_bytes=100_000,
                    host_free_bytes=50_000,
                    rss_bytes=None if sample_count == 2 else 1024,
                    swap_bytes=0,
                )

            result = run_guarded_job(
                root,
                fixture_global_policy(),
                fixture_job_policy(),
                (),
                ["/bin/sh", "-c", "sleep 0.1"],
                sampler=sampler,
            )
            receipt = json.loads(
                (root / "logs" / "storage_safety" / "daily_latest.json").read_text(
                    encoding="utf-8"
                )
            )

            self.assertEqual(result, 70)
            self.assertIn("RSS_METRIC_UNAVAILABLE", receipt["reasons"])
            self.assertTrue(
                (root / "logs" / "storage_safety" / "restart_denied" / "daily.json").exists()
            )

    def test_runtime_metric_contract_uses_only_live_samples(self) -> None:
        global_policy = fixture_global_policy()
        policy = fixture_job_policy()
        base = Sample(time.time(), 0, 0, 100_000, 50_000, 1024, 0)

        rss_gap = evaluate_runtime(
            global_policy,
            policy,
            [
                replace(base, phase="preflight"),
                replace(base, phase="live", rss_bytes=None),
                replace(base, phase="final"),
            ],
        )
        swap_gap = evaluate_runtime(
            global_policy,
            policy,
            [
                replace(base, phase="preflight"),
                replace(base, phase="live", swap_bytes=None),
                replace(base, phase="final"),
            ],
        )
        no_live = evaluate_runtime(
            global_policy,
            policy,
            [replace(base, phase="preflight"), replace(base, phase="final", rss_bytes=0)],
        )
        valid_live = evaluate_runtime(
            global_policy,
            policy,
            [
                replace(base, phase="preflight", rss_bytes=None, swap_bytes=None),
                replace(base, phase="live"),
                replace(base, phase="final", rss_bytes=None, swap_bytes=None),
            ],
        )

        self.assertIn("RSS_METRIC_UNAVAILABLE", rss_gap.reasons)
        self.assertIn("SWAP_METRIC_UNAVAILABLE", swap_gap.reasons)
        self.assertEqual(no_live.reasons, ("MISSING_VALID_LIVE_RESOURCE_SAMPLE",))
        self.assertFalse(valid_live.triggered)

    def test_quick_child_without_live_sample_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-fast-child-") as tmp:
            root = Path(tmp).resolve()
            (root / "output").mkdir()
            sample = Sample(time.time(), 0, 0, 100_000, 50_000, 1024, 0)

            def sampler(pid: int | None) -> Sample:
                if pid is not None:
                    time.sleep(0.05)
                return replace(sample, timestamp=time.time())

            result = run_guarded_job(
                root,
                fixture_global_policy(),
                fixture_job_policy(),
                (),
                ["/usr/bin/true"],
                sampler=sampler,
            )
            receipt = json.loads(
                (root / "logs" / "storage_safety" / "daily_latest.json").read_text(
                    encoding="utf-8"
                )
            )

            self.assertEqual(result, 70)
            self.assertIn("MISSING_VALID_LIVE_RESOURCE_SAMPLE", receipt["reasons"])
            phases = [sample_payload["phase"] for sample_payload in receipt["samples"]]
            self.assertEqual(phases[0], "preflight")
            self.assertNotIn("live", phases)

    def test_guard_internal_error_terminates_child_and_denies_restart(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-error-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            policy = fixture_job_policy()
            global_policy = fixture_global_policy()
            sample_count = 0
            child_pid: int | None = None
            sensitive_message = "secret-monitor-token"
            sensitive_filename = "/Users/private-owner/secret-monitor-file"
            protected = subprocess.Popen(["/bin/sleep", "30"], start_new_session=True)

            def sampler(pid: int | None) -> Sample:
                nonlocal sample_count, child_pid
                sample_count += 1
                if sample_count == 2:
                    child_pid = pid
                    raise PermissionError(errno.EACCES, sensitive_message, sensitive_filename)
                return Sample(time.time(), 0, 0, 100_000, 50_000, 0, 0)

            try:
                command = ["/bin/sh", "-c", "/bin/sleep 30 & wait"]
                stopped = run_guarded_job(
                    root,
                    global_policy,
                    policy,
                    (),
                    command,
                    sampler=sampler,
                )
                receipt_path = root / "logs" / "storage_safety" / "daily_latest.json"
                receipt_before_restart = receipt_path.read_bytes()
                denied = run_guarded_job(
                    root,
                    global_policy,
                    policy,
                    (),
                    command,
                    sampler=sampler,
                )

                self.assertEqual((stopped, denied), (70, 75))
                self.assertEqual(receipt_path.read_bytes(), receipt_before_restart)
                self.assertEqual(sample_count, 2)
                receipt = json.loads(receipt_before_restart)
                self.assertEqual(receipt["status"], "STOPPED")
                self.assertIn("GUARD_INTERNAL_ERROR_PermissionError", receipt["reasons"])
                diagnostic = receipt["internal_error"]
                self.assertEqual(set(diagnostic), {"type", "errno", "frames"})
                self.assertEqual(diagnostic["type"], "PermissionError")
                self.assertEqual(diagnostic["errno"], errno.EACCES)
                self.assertGreater(len(diagnostic["frames"]), 0)
                self.assertLessEqual(len(diagnostic["frames"]), 4)
                for frame in diagnostic["frames"]:
                    self.assertEqual(set(frame), {"filename", "function", "line"})
                    self.assertEqual(frame["filename"], "app/storage_safety.py")
                    self.assertIsInstance(frame["function"], str)
                    self.assertIsInstance(frame["line"], int)
                    self.assertGreater(frame["line"], 0)
                self.assertIn("run_guarded_job", [f["function"] for f in diagnostic["frames"]])
                for persisted in (root / "logs" / "storage_safety").rglob("*.json"):
                    raw = persisted.read_text()
                    self.assertNotIn(sensitive_message, raw)
                    self.assertNotIn(sensitive_filename, raw)
                    self.assertNotIn(str(PROJECT_ROOT), raw)
                self.assertIsNotNone(child_pid)
                with self.assertRaises(ProcessLookupError):
                    os.kill(int(child_pid), 0)
                self.assertIsNone(protected.poll())
            finally:
                if protected.poll() is None:
                    protected.terminate()
                    protected.wait(timeout=2)

    def test_guard_internal_error_omits_non_integer_errno_and_external_frames(self) -> None:
        for error in (RuntimeError("private-message"), OSError("private-errno", "private-message")):
            with self.subTest(error_type=type(error).__name__), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                sampler = mock.Mock(side_effect=error)
                result = run_guarded_job(
                    root, fixture_global_policy(), fixture_job_policy(), (),
                    ["/bin/true"], sampler=sampler,
                )
                self.assertEqual(result, 70)
                payload = json.loads(
                    (root / "logs/storage_safety/daily_latest.json").read_text()
                )
                diagnostic = payload["internal_error"]
                self.assertEqual(set(diagnostic), {"type", "frames"})
                self.assertEqual(diagnostic["type"], type(error).__name__)
                self.assertEqual(len(diagnostic["frames"]), 1)
                frame = diagnostic["frames"][0]
                self.assertEqual(frame["filename"], "app/storage_safety.py")
                self.assertEqual(frame["function"], "run_guarded_job")
                source_line = (PROJECT_ROOT / frame["filename"]).read_text().splitlines()[frame["line"] - 1]
                self.assertIn("take(None)", source_line)
                self.assertNotIn("private-", json.dumps(payload))
                self.assertNotIn(str(PROJECT_ROOT), json.dumps(diagnostic))

    def test_sigterm_is_converted_to_isolated_stop_and_restart_denial(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-signal-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            runner = """
import sys
from pathlib import Path
from tests.test_storage_safety import fixture_global_policy, fixture_job_policy, Sample
from app.storage_safety import run_guarded_job

root = Path(sys.argv[1])
command = [\"/bin/sh\", \"-c\", \"echo $$ > output/child.pid; exec /bin/sleep 30\"]
sampler = lambda _pid: Sample(0, 0, 0, 100_000, 50_000, 1024, 0)
raise SystemExit(
    run_guarded_job(root, fixture_global_policy(), fixture_job_policy(), (), command, sampler=sampler)
)
"""
            guard = subprocess.Popen([sys.executable, "-c", runner, str(root)])
            child_pid_path = root / "output" / "child.pid"
            try:
                deadline = time.monotonic() + 5
                while not child_pid_path.exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertTrue(child_pid_path.exists(), "fixture child 未啟動")
                child_pid = int(child_pid_path.read_text(encoding="utf-8"))

                guard.terminate()
                self.assertEqual(guard.wait(timeout=5), 70)
                marker = root / "logs" / "storage_safety" / "restart_denied" / "daily.json"
                self.assertTrue(marker.exists())
                with self.assertRaises(ProcessLookupError):
                    os.kill(child_pid, 0)
            finally:
                if guard.poll() is None:
                    guard.kill()
                    guard.wait(timeout=2)

    def test_two_bounded_guard_cycles_write_receipt_without_restart_marker(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-cycles-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            policy = fixture_job_policy()
            global_policy = fixture_global_policy()

            def sampler(_pid: int | None) -> Sample:
                inventory = measure_paths(root, policy.meter_paths)
                return Sample(
                    timestamp=time.time(),
                    project_bytes=inventory.bytes,
                    project_file_count=inventory.file_count,
                    host_total_bytes=200 * 1024**3,
                    host_free_bytes=100 * 1024**3,
                    rss_bytes=1024,
                    swap_bytes=0,
                    memory_pressure_level=1,
                )

            command = [
                "/bin/sh",
                "-c",
                "printf x >> output/result.log; printf bounded-cycle; sleep 0.1",
            ]
            first = run_guarded_job(root, global_policy, policy, (), command, sampler=sampler)
            second = run_guarded_job(root, global_policy, policy, (), command, sampler=sampler)
            receipt = root / "logs" / "storage_safety" / "daily_latest.json"
            denied = root / "logs" / "storage_safety" / "restart_denied" / "daily.json"

            self.assertEqual((first, second), (0, 0))
            self.assertTrue(receipt.exists())
            self.assertFalse(denied.exists())
            self.assertEqual((root / "output" / "result.log").read_text(encoding="utf-8"), "xx")
            payload = json.loads(receipt.read_text(encoding="utf-8"))
            self.assertNotIn("internal_error", payload)
            self.assertGreaterEqual(len(payload["samples"]), 3)
            self.assertTrue(
                all("memory_pressure_level" in sample for sample in payload["samples"])
            )
            self.assertEqual(payload["summary"]["peak_live_memory_pressure_level"], 1)

    def test_validation_only_cycle_records_mode_and_keeps_production_policy_unverified(self) -> None:
        root, source = owned_native_validation_fixture()
        (root / "output").mkdir(parents=True)
        trusted = trusted_validation_fixture(
            root,
            "import time\ntime.sleep(0.1)\n",
        )
        policy = native_validation_fixture_policy(launch_verified=False)
        sample = Sample(time.time(), 0, 0, 100_000, 50_000, 1024, 0)
        result = run_guarded_job(
            root,
            fixture_global_policy(),
            policy,
            (),
            trusted.command,
            sampler=lambda _pid: replace(sample, timestamp=time.time()),
            validation_only=True,
            max_runtime_seconds=2,
            validation_context={
                "manual_only": True,
                "source_input_root": str(source),
            },
            trusted_validation_entrypoint=trusted,
        )
        receipt = json.loads(
            (root / "logs" / "storage_safety" / "daily_latest.json").read_text(
                encoding="utf-8"
            )
        )

        self.assertEqual(result, 0)
        self.assertTrue(receipt["validation_only"])
        self.assertFalse(receipt["launch_verified"])
        self.assertEqual(receipt["max_runtime_seconds"], 2)
        self.assertEqual(
            receipt["validation_context"],
            {"manual_only": True, "source_input_root": str(source)},
        )
        self.assertEqual(
            receipt["limits"]["max_process_tree_rss_bytes"],
            policy.max_process_tree_rss_bytes,
        )

    def test_validation_child_cannot_write_outside_sandbox(self) -> None:
        sandbox, protected = owned_native_validation_fixture()
        (sandbox / "output").mkdir(parents=True)
        protected_file = protected / "source.txt"
        original = protected_file.read_bytes()
        trusted = trusted_validation_fixture(
            sandbox,
            "from pathlib import Path\nimport sys\nPath(sys.argv[1]).write_text('changed')\n",
            argv=(str(protected_file),),
        )
        sample = Sample(time.time(), 0, 0, 100_000, 50_000, 1024, 0)

        result = run_guarded_job(
            sandbox,
            fixture_global_policy(),
            native_validation_fixture_policy(launch_verified=False),
            (),
            trusted.command,
            sampler=lambda _pid: replace(sample, timestamp=time.time()),
            validation_only=True,
            max_runtime_seconds=2,
            validation_context={"source_input_root": str(protected)},
            trusted_validation_entrypoint=trusted,
        )
        receipt = json.loads(
            (sandbox / "logs" / "storage_safety" / "daily_latest.json").read_text(
                encoding="utf-8"
            )
        )

        self.assertNotEqual(result, 0)
        self.assertEqual(protected_file.read_bytes(), original)
        self.assertNotEqual(receipt["status"], "OK")

    def test_validation_rejects_swallowed_outside_write_before_spawn(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-swallowed-denial-") as tmp:
            fixture_root = Path(tmp).resolve()
            sandbox = fixture_root / "sandbox"
            protected = fixture_root / "protected"
            (sandbox / "output").mkdir(parents=True)
            protected.mkdir()
            protected_file = protected / "source.txt"
            protected_file.write_text("original\n", encoding="utf-8")
            original = protected_file.read_bytes()
            sample = Sample(time.time(), 0, 0, 100_000, 50_000, 1024, 0)

            result = run_guarded_job(
                sandbox,
                fixture_global_policy(),
                fixture_job_policy(launch_verified=False),
                (),
                [
                    "/bin/sh",
                    "-c",
                    'printf spawned > output/spawned; printf changed > "$1" || true; sleep 0.1',
                    "validation-child",
                    str(protected_file),
                ],
                sampler=lambda _pid: replace(sample, timestamp=time.time()),
                validation_only=True,
                max_runtime_seconds=2,
                validation_context={"source_input_root": str(protected)},
            )
            receipt = json.loads(
                (sandbox / "logs" / "storage_safety" / "daily_latest.json").read_text(
                    encoding="utf-8"
                )
            )

            self.assertEqual(result, 70)
            self.assertEqual(protected_file.read_bytes(), original)
            self.assertFalse((sandbox / "output" / "spawned").exists())
            self.assertIn("UNTRUSTED_VALIDATION_ENTRYPOINT", receipt["reasons"])
            self.assertTrue(
                (sandbox / "logs" / "storage_safety" / "restart_denied" / "daily.json").exists()
            )

    def test_validation_child_can_read_source_and_write_only_sandbox(self) -> None:
        sandbox, source = owned_native_validation_fixture()
        (sandbox / "output").mkdir(parents=True)
        trusted = trusted_validation_fixture(
            sandbox,
            "from pathlib import Path\nimport sys\nimport time\nPath('output/copied.txt').write_text((Path(sys.argv[1]) / 'input.txt').read_text())\ntime.sleep(0.1)\n",
            argv=(str(source),),
        )
        sample = Sample(time.time(), 0, 0, 100_000, 50_000, 1024, 0)

        result = run_guarded_job(
            sandbox,
            fixture_global_policy(),
            native_validation_fixture_policy(launch_verified=False),
            (),
            trusted.command,
            sampler=lambda _pid: replace(sample, timestamp=time.time()),
            validation_only=True,
            max_runtime_seconds=2,
            validation_context={"source_input_root": str(source)},
            trusted_validation_entrypoint=trusted,
        )

        self.assertEqual(result, 0)
        self.assertEqual(
            (sandbox / "output" / "copied.txt").read_text(encoding="utf-8"),
            "readable\n",
        )

    def test_validation_confinement_allows_only_exact_dev_null_and_sandbox_write(
        self,
    ) -> None:
        sandbox, protected = owned_native_validation_fixture()
        (sandbox / "output").mkdir(parents=True)
        protected_file = protected / "outside.txt"
        trusted = trusted_validation_fixture(
            sandbox,
            "from pathlib import Path\n"
            "import sys\n"
            "import time\n"
            "Path('/dev/null').write_text('discarded', encoding='utf-8')\n"
            "Path('output/inside.txt').write_text('inside', encoding='utf-8')\n"
            "try:\n"
            "    Path(sys.argv[1]).write_text('outside', encoding='utf-8')\n"
            "except OSError:\n"
            "    pass\n"
            "else:\n"
            "    raise SystemExit(93)\n"
            "time.sleep(0.1)\n",
            argv=(str(protected_file),),
        )
        sample = Sample(time.time(), 0, 0, 100_000, 50_000, 1024, 0)

        result = run_guarded_job(
            sandbox,
            fixture_global_policy(),
            native_validation_fixture_policy(launch_verified=False),
            (),
            trusted.command,
            sampler=lambda _pid: replace(sample, timestamp=time.time()),
            validation_only=True,
            max_runtime_seconds=2,
            validation_context={"source_input_root": str(protected)},
            trusted_validation_entrypoint=trusted,
        )

        self.assertEqual(result, 0)
        self.assertEqual(
            (sandbox / "output" / "inside.txt").read_text(encoding="utf-8"),
            "inside",
        )
        self.assertEqual(protected_file.read_text(encoding="utf-8"), "original\n")

    def test_validation_confinement_forbidden_probe_stays_outside_redirected_tmpdir(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-probe-tmpdir-") as tmp:
            fixture_root = Path(tmp).resolve()
            sandbox = fixture_root / "sandbox"
            source = fixture_root / "source"
            redirected_tmp = sandbox / "logs" / "storage_safety" / "runtime" / "tmp"
            redirected_tmp.mkdir(parents=True)
            source.mkdir()
            real_run = subprocess.run

            def check_probe_paths(argv: list[str], **_: object) -> subprocess.CompletedProcess:
                if argv[0] != str(storage_safety.SANDBOX_EXECUTABLE):
                    return real_run(argv, **_)
                # 本例驗路徑生成；真正 kernel 拒寫由六個 exact-owner 單例實跑。
                allowed, forbidden = (Path(value) for value in argv[-2:])
                self.assertTrue(allowed.is_relative_to(sandbox))
                self.assertFalse(forbidden.is_relative_to(sandbox))
                self.assertTrue(forbidden.is_relative_to(fixture_root))
                allowed.write_text("allowed", encoding="utf-8")
                return subprocess.CompletedProcess(argv, 0)

            with (
                mock.patch.dict(os.environ, {"TMPDIR": str(redirected_tmp)}),
                mock.patch.object(tempfile, "tempdir", None),
                mock.patch.object(storage_safety.subprocess, "run", side_effect=check_probe_paths) as probe,
            ):
                command = storage_safety._validation_spawn_command(
                    sandbox,
                    source,
                    ["/usr/bin/true"],
                )

            self.assertEqual(command[0], "/usr/bin/sandbox-exec")
            self.assertEqual(command[-1], "/usr/bin/true")
            self.assertEqual(
                sum(call.args[0][0] == str(storage_safety.SANDBOX_EXECUTABLE) for call in probe.call_args_list),
                1,
            )

    def test_validation_source_root_must_be_real_directory_without_symlinks(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-source-root-") as tmp:
            root = Path(tmp).resolve()
            missing = root / "missing"
            regular_file = root / "file.txt"
            regular_file.write_text("not a directory\n", encoding="utf-8")
            real = root / "real"
            real.mkdir()
            linked = root / "linked"
            linked.symlink_to(real, target_is_directory=True)

            with self.assertRaises((FileNotFoundError, ValueError)):
                _existing_lexical_directory(missing, "source_input_root")
            with self.assertRaisesRegex(ValueError, "必須是存在的目錄"):
                _existing_lexical_directory(regular_file, "source_input_root")
            with self.assertRaisesRegex(ValueError, "不得包含 symlink"):
                _existing_lexical_directory(linked, "source_input_root")

    def test_validation_entrypoint_contract_rejects_unregistered_and_bad_digest(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-contract-registration-") as tmp:
            sandbox = Path(tmp).resolve()
            contract, marker = validation_contract_fixture(
                sandbox,
                "import time\ntime.sleep(0.1)\n",
            )

            with self.assertRaisesRegex(
                UntrustedValidationEntrypoint,
                "未登記",
            ):
                load_trusted_validation_entrypoint(sandbox, "daily", {}, contract)

            registrations = marker["trusted_entrypoints"]
            assert isinstance(registrations, dict)
            registration = registrations["daily"]
            assert isinstance(registration, dict)
            registration["contract_sha256"] = "0" * 64
            with self.assertRaisesRegex(
                UntrustedValidationEntrypoint,
                "digest 不符",
            ):
                load_trusted_validation_entrypoint(sandbox, "daily", marker, contract)

    def test_validation_rejects_contract_changed_after_verification_before_spawn(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-contract-toctou-") as tmp:
            fixture_root = Path(tmp).resolve()
            sandbox = fixture_root / "sandbox"
            source = fixture_root / "source"
            (sandbox / "output").mkdir(parents=True)
            source.mkdir()
            trusted = trusted_validation_fixture(
                sandbox,
                "from pathlib import Path\nPath('output/spawned').write_text('spawned')\n",
            )
            trusted.contract_path.write_text(
                trusted.contract_path.read_text(encoding="utf-8") + "\n",
                encoding="utf-8",
            )
            sample = Sample(time.time(), 0, 0, 100_000, 50_000, 1024, 0)

            result = run_guarded_job(
                sandbox,
                fixture_global_policy(),
                fixture_job_policy(launch_verified=False),
                (),
                trusted.command,
                sampler=lambda _pid: replace(sample, timestamp=time.time()),
                validation_only=True,
                max_runtime_seconds=2,
                validation_context={"source_input_root": str(source)},
                trusted_validation_entrypoint=trusted,
            )
            receipt = json.loads(
                (sandbox / "logs" / "storage_safety" / "daily_latest.json").read_text(
                    encoding="utf-8"
                )
            )

            self.assertEqual(result, 70)
            self.assertFalse((sandbox / "output" / "spawned").exists())
            self.assertIn("UNTRUSTED_VALIDATION_ENTRYPOINT", receipt["reasons"])

    def test_validation_rejects_python_c_dynamic_command_before_spawn(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-dynamic-command-") as tmp:
            fixture_root = Path(tmp).resolve()
            sandbox = fixture_root / "sandbox"
            source = fixture_root / "source"
            (sandbox / "output").mkdir(parents=True)
            source.mkdir()
            sample = Sample(time.time(), 0, 0, 100_000, 50_000, 1024, 0)

            result = run_guarded_job(
                sandbox,
                fixture_global_policy(),
                fixture_job_policy(launch_verified=False),
                (),
                [
                    sys.executable,
                    "-c",
                    "from pathlib import Path; Path('output/spawned').write_text('spawned')",
                ],
                sampler=lambda _pid: replace(sample, timestamp=time.time()),
                validation_only=True,
                max_runtime_seconds=2,
                validation_context={"source_input_root": str(source)},
            )
            receipt = json.loads(
                (sandbox / "logs" / "storage_safety" / "daily_latest.json").read_text(
                    encoding="utf-8"
                )
            )

            self.assertEqual(result, 70)
            self.assertFalse((sandbox / "output" / "spawned").exists())
            self.assertIn("UNTRUSTED_VALIDATION_ENTRYPOINT", receipt["reasons"])

    def test_validation_confinement_missing_fails_closed_before_spawn(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-no-confinement-") as tmp:
            fixture_root = Path(tmp).resolve()
            sandbox = fixture_root / "sandbox"
            source = fixture_root / "source"
            (sandbox / "output").mkdir(parents=True)
            source.mkdir()
            trusted = trusted_validation_fixture(
                sandbox,
                "from pathlib import Path\nPath('output/spawned').write_text('spawned')\n",
            )
            sample = Sample(time.time(), 0, 0, 100_000, 50_000, 1024, 0)
            with mock.patch(
                "app.storage_safety.SANDBOX_EXECUTABLE",
                fixture_root / "missing-sandbox-exec",
            ):
                result = run_guarded_job(
                    sandbox,
                    fixture_global_policy(),
                    fixture_job_policy(launch_verified=False),
                    (),
                    trusted.command,
                    sampler=lambda _pid: replace(sample, timestamp=time.time()),
                    validation_only=True,
                    max_runtime_seconds=2,
                    validation_context={"source_input_root": str(source)},
                    trusted_validation_entrypoint=trusted,
                )
            receipt = json.loads(
                (sandbox / "logs" / "storage_safety" / "daily_latest.json").read_text(
                    encoding="utf-8"
                )
            )

            self.assertEqual(result, 70)
            self.assertFalse((sandbox / "output" / "spawned").exists())
            self.assertIn("GUARD_INTERNAL_ERROR_RuntimeError", receipt["reasons"])

    def test_validation_confinement_probe_failure_fails_closed_before_spawn(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-bad-confinement-") as tmp:
            fixture_root = Path(tmp).resolve()
            sandbox = fixture_root / "sandbox"
            source = fixture_root / "source"
            (sandbox / "output").mkdir(parents=True)
            source.mkdir()
            trusted = trusted_validation_fixture(
                sandbox,
                "from pathlib import Path\nPath('output/spawned').write_text('spawned')\n",
            )
            sample = Sample(time.time(), 0, 0, 100_000, 50_000, 1024, 0)
            with mock.patch(
                "app.storage_safety._sandbox_profile",
                return_value="(version 1)\n(deny default)",
            ):
                result = run_guarded_job(
                    sandbox,
                    fixture_global_policy(),
                    fixture_job_policy(launch_verified=False),
                    (),
                    trusted.command,
                    sampler=lambda _pid: replace(sample, timestamp=time.time()),
                    validation_only=True,
                    max_runtime_seconds=2,
                    validation_context={"source_input_root": str(source)},
                    trusted_validation_entrypoint=trusted,
                )
            receipt = json.loads(
                (sandbox / "logs" / "storage_safety" / "daily_latest.json").read_text(
                    encoding="utf-8"
                )
            )

            self.assertEqual(result, 70)
            self.assertFalse((sandbox / "output" / "spawned").exists())
            self.assertIn("GUARD_INTERNAL_ERROR_RuntimeError", receipt["reasons"])

    def test_protected_root_snapshot_detects_mutation_and_denies_restart(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-protected-snapshot-") as tmp:
            fixture_root = Path(tmp).resolve()
            sandbox = fixture_root / "sandbox"
            source = fixture_root / "source"
            (sandbox / "output").mkdir(parents=True)
            source.mkdir()
            protected_file = source / "protected.txt"
            protected_file.write_text("before\n", encoding="utf-8")
            trusted = trusted_validation_fixture(
                sandbox,
                "from pathlib import Path\nimport sys\nimport time\nPath(sys.argv[1]).write_text('after')\ntime.sleep(0.1)\n",
                argv=(str(protected_file),),
            )
            sample = Sample(time.time(), 0, 0, 100_000, 50_000, 1024, 0)
            command = list(trusted.command)

            with mock.patch(
                "app.storage_safety._validation_spawn_command",
                return_value=command,
            ):
                result = run_guarded_job(
                    sandbox,
                    fixture_global_policy(),
                    fixture_job_policy(launch_verified=False),
                    (),
                    command,
                    sampler=lambda _pid: replace(sample, timestamp=time.time()),
                    validation_only=True,
                    max_runtime_seconds=2,
                    validation_context={"source_input_root": str(source)},
                    trusted_validation_entrypoint=trusted,
                )
            receipt = json.loads(
                (sandbox / "logs" / "storage_safety" / "daily_latest.json").read_text(
                    encoding="utf-8"
                )
            )

            self.assertEqual(result, 70)
            self.assertIn("PROTECTED_ROOT_MUTATED", receipt["reasons"])
            self.assertEqual(
                receipt["validation_context"]["protected_root_changed_paths"],
                ["protected.txt"],
            )
            self.assertTrue(
                (sandbox / "logs" / "storage_safety" / "restart_denied" / "daily.json").exists()
            )

    def test_validation_cli_rejects_git_checkout_even_with_manual_action(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-git-checkout-") as tmp:
            root = Path(tmp)
            (root / ".git").mkdir()
            marker = root / "validation-marker.json"
            marker.write_text("{}\n", encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "無 .git 的隔離 sandbox"):
                validate_isolated_root(marker, "daily", root=root)

    def test_validation_cli_rejects_dangling_git_symlink(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-git-symlink-") as tmp:
            root = Path(tmp)
            (root / ".git").symlink_to(root / "missing-gitdir")
            marker = root / "validation-marker.json"
            marker.write_text("{}\n", encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "無 .git 的隔離 sandbox"):
                validate_isolated_root(marker, "daily", root=root)

    def test_validation_paths_reject_symlink_components(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-symlink-root-") as tmp:
            root = Path(tmp)
            target = root / "target"
            target.mkdir()
            linked = root / "linked"
            linked.symlink_to(target, target_is_directory=True)

            with self.assertRaisesRegex(ValueError, "不得包含 symlink"):
                _path_under_root(linked, "sandbox_output_root", root=root)
            with self.assertRaises(ValueError):
                _path_under_root(root.parent, "sandbox_output_root", root=root)

    def test_validation_hard_runtime_rejects_non_finite_value(self) -> None:
        with tempfile.TemporaryDirectory(prefix="top10-storage-nonfinite-runtime-") as tmp:
            root = Path(tmp)
            (root / "output").mkdir()
            with self.assertRaisesRegex(ValueError, "必須大於 0"):
                run_guarded_job(
                    root,
                    fixture_global_policy(),
                    fixture_job_policy(),
                    (),
                    ["/usr/bin/true"],
                    max_runtime_seconds=float("nan"),
                )

    def test_validation_hard_runtime_stops_only_target_and_denies_restart(self) -> None:
        root, source = owned_native_validation_fixture()
        (root / "output").mkdir(parents=True)
        trusted = trusted_validation_fixture(
            root,
            "import time\ntime.sleep(30)\n",
        )
        policy = native_validation_fixture_policy(launch_verified=False, sample_interval_seconds=1)
        protected = subprocess.Popen(["/bin/sleep", "30"], start_new_session=True)
        sample = Sample(time.time(), 0, 0, 100_000, 50_000, 1024, 0)
        try:
            result = run_guarded_job(
                root,
                fixture_global_policy(),
                policy,
                (),
                trusted.command,
                sampler=lambda _pid: replace(sample, timestamp=time.time()),
                validation_only=True,
                max_runtime_seconds=0.2,
                validation_context={"source_input_root": str(source)},
                trusted_validation_entrypoint=trusted,
            )
            receipt = json.loads(
                (root / "logs" / "storage_safety" / "daily_latest.json").read_text(
                    encoding="utf-8"
                )
            )
            marker = root / "logs" / "storage_safety" / "restart_denied" / "daily.json"
            denied = run_guarded_job(
                root,
                fixture_global_policy(),
                policy,
                (),
                trusted.command,
                sampler=lambda _pid: replace(sample, timestamp=time.time()),
                validation_only=True,
                max_runtime_seconds=1,
                validation_context={"source_input_root": str(source)},
                trusted_validation_entrypoint=trusted,
            )

            self.assertEqual((result, denied), (70, 75))
            self.assertIn("HARD_RUNTIME_EXCEEDED", receipt["reasons"])
            self.assertTrue(marker.exists())
            self.assertIsNone(protected.poll())
        finally:
            if protected.poll() is None:
                protected.terminate()
                protected.wait(timeout=2)

    def test_all_scheduled_jobs_enter_through_fail_closed_storage_guard(self) -> None:
        for job, (storage_job, original_entrypoint) in SCHEDULED_JOBS.items():
            with self.subTest(job=job):
                path = PROJECT_ROOT / "scripts" / f"com.new-top10.{job}.plist"
                payload = plistlib.loads(path.read_bytes())
                arguments = payload["ProgramArguments"]
                self.assertEqual(arguments[:3], [
                    "/bin/bash",
                    "__PROJECT_DIR__/scripts/run_with_storage_guard.sh",
                    storage_job,
                ])
                self.assertIn(f"__PROJECT_DIR__/scripts/{original_entrypoint}", arguments)
                self.assertEqual(payload["StandardOutPath"], "/dev/null")
                self.assertEqual(payload["StandardErrorPath"], "/dev/null")
                self.assertNotIn("KeepAlive", payload)
                if job == "retrain":
                    self.assertEqual(
                        arguments[3:],
                        [
                            "/bin/bash",
                            "__PROJECT_DIR__/scripts/daily_retrain.sh",
                            "monitor",
                            "--trigger",
                            "scheduled",
                        ],
                    )

        wrapper = (PROJECT_ROOT / "scripts" / "run_with_storage_guard.sh").read_text(encoding="utf-8")
        self.assertNotIn("TOP10_STORAGE_TRIGGER_TYPE:-", wrapper)
        for variable in (
            "TMPDIR",
            "UV_CACHE_DIR",
            "XDG_CACHE_HOME",
            "MPLCONFIGDIR",
            "JOBLIB_TEMP_FOLDER",
        ):
            self.assertNotIn(f"export {variable}=", wrapper)
        self.assertIn('"$PPID" -eq 1', wrapper)
        self.assertIn("--trigger-type", wrapper)
        self.assertIn("--scheduled-at", wrapper)
        self.assertIn("--invocation-id", wrapper)
        self.assertIn('export TOP10_STORAGE_JOB="$JOB"', wrapper)
        self.assertIn('export TOP10_STORAGE_SCHEDULED_AT="$SCHEDULED_AT"', wrapper)
        self.assertIn('export TOP10_STORAGE_INVOCATION_ID="$INVOCATION_ID"', wrapper)
        self.assertIn('if [ "$JOB" = "fog-research-worker" ]', wrapper)
        self.assertIn("TOP10_STORAGE_SCHEDULED_AT:-", wrapper)
        self.assertIn("TOP10_STORAGE_INVOCATION_ID:-", wrapper)
        self.assertNotIn("TOP10_STORAGE_TRIGGER_TYPE=", wrapper)
        self.assertNotIn("TOP10_DAILY_PYTHON", wrapper)

    def test_research_quota_archive_respects_hard_file_limit_across_cycles(self) -> None:
        """重跑研究週期時，封存檔不得無上限累積。"""

        with tempfile.TemporaryDirectory(prefix="top10-storage-red-") as tmp:
            fixture_root = Path(tmp)
            scripts_dir = fixture_root / "scripts"
            scripts_dir.mkdir()
            shutil.copy2(
                PROJECT_ROOT / "scripts" / "run_daily_research_quota.sh",
                scripts_dir / "run_daily_research_quota.sh",
            )
            fake_python = fixture_root / "fake-python"
            fake_python.write_text(
                """#!/bin/bash
set -e
if [[ "$*" == *"--field market_run_date"* ]]; then
  printf '2026-08-03\\n'
  exit 0
fi
output=""
while [ "$#" -gt 0 ]; do
  if [ "$1" = "--output" ] && [ "$#" -gt 1 ]; then
    output="$2"
    shift
  fi
  shift
done
if [ -n "$output" ]; then
  mkdir -p "$(dirname "$output")"
  printf '{"status":"OK"}\\n' > "$output"
  if [[ "$output" == *.json ]]; then
    printf '# fixture\\n' > "${output%.json}.md"
  fi
fi
exit 0
""",
                encoding="utf-8",
            )
            fake_python.chmod(0o755)
            context = fixture_root / "logs" / "fixture-context.json"
            context.parent.mkdir()
            context.write_text("{}\n", encoding="utf-8")
            environment = {
                **os.environ,
                "TOP10_FOG_RUN_CONTEXT": str(context),
                "TOP10_RESEARCH_PYTHON": str(fake_python),
                "TOP10_REFRESH_RESEARCH_MAP": "0",
                "TOP10_RESEARCH_RUN_ARCHIVE_MAX_FILES": "2",
            }

            for cycle in range(2):
                completed = subprocess.run(
                    ["bash", "scripts/run_daily_research_quota.sh"],
                    cwd=fixture_root,
                    env=environment,
                    text=True,
                    capture_output=True,
                    check=False,
                )
                self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
                if cycle == 0:
                    time.sleep(1.05)

            archived = sorted(
                (fixture_root / "artifacts" / "autonomous_research" / "run_outputs").glob("*")
            )

        self.assertLessEqual(
            len(archived),
            2,
            "兩個週期留下四份重複封存，證明現行 wrapper 沒有 max_file_count／輪替回收。",
        )


@pytest.mark.parametrize("free_gib,stops,warns", [(23, True, True), (24, False, True), (30, False, True), (34, False, False)])
def test_boot_volume_24_stop_34_warn_contract(free_gib, stops, warns):
    sample = Sample(0, 0, 0, 100_000, 50_000, 1000, 0,
                    boot_volume_free_bytes=free_gib * 1024**3,
                    boot_volume_raw_free_bytes=(free_gib - 1) * 1024**3)
    for decision in (evaluate_preflight(fixture_global_policy(), fixture_job_policy(), sample),
                     evaluate_runtime(fixture_global_policy(), fixture_job_policy(), [sample])):
        assert decision.triggered is stops
        assert ("BOOT_VOLUME_FREE_SPACE_LOW" in decision.warnings) is warns
        assert ("BOOT_VOLUME_FREE_SPACE_BELOW_THRESHOLD" in decision.reasons) is stops


@pytest.mark.parametrize("missing", ["boot_volume_free_bytes", "boot_volume_raw_free_bytes", "boot_volume_total_bytes", "boot_volume_capacity_source", "boot_volume_path"])
def test_boot_volume_unknown_fails_closed(missing):
    sample = replace(Sample(0, 0, 0, 100_000, 50_000, 1000, 0), **{missing: None})
    for decision in (evaluate_preflight(fixture_global_policy(), fixture_job_policy(), sample),
                     evaluate_runtime(fixture_global_policy(), fixture_job_policy(), [sample])):
        assert "BOOT_VOLUME_CAPACITY_UNAVAILABLE" in decision.reasons


def test_boot_volume_probe_failure_cannot_use_external_free(monkeypatch):
    monkeypatch.setattr(storage_safety, "_measure_boot_volume_capacity", lambda: None)
    monkeypatch.setattr(storage_safety, "_measure_host_capacity", lambda path: (100 * 1024**3, 70 * 1024**3, 80 * 1024**3, "macos_foundation_important_usage"))
    monkeypatch.setattr(storage_safety, "measure_paths", lambda *args, **kwargs: storage_safety.Inventory(0, 0))
    monkeypatch.setattr(storage_safety, "read_swap_bytes", lambda: 0)
    sample = take_sample(PROJECT_ROOT, fixture_job_policy())
    assert sample.host_free_bytes == 80 * 1024**3
    assert sample.boot_volume_free_bytes is None
    assert "BOOT_VOLUME_CAPACITY_UNAVAILABLE" in evaluate_preflight(fixture_global_policy(), fixture_job_policy(), sample).reasons


def test_daily_headroom_is_deducted_from_boot_volume_only():
    gp, policy, _ = load_policy(PROJECT_ROOT / "docs/operations/top10-storage-policy.json", "daily")
    reserve = max(gp.runtime_min_free_bytes, int(100 * 1024**3 * gp.runtime_min_free_percent))
    sample = Sample(0, 0, 0, 100 * 1024**3, int(reserve) + policy.max_bytes, 0, 0,
                    host_capacity_source="macos_foundation_important_usage",
                    boot_volume_free_bytes=26 * 1024**3, boot_volume_raw_free_bytes=25 * 1024**3)
    assert not evaluate_preflight(gp, policy, sample, validation_only=True).triggered
    below = replace(sample, boot_volume_free_bytes=26 * 1024**3 - 1)
    assert "BOOT_VOLUME_START_HEADROOM_INSUFFICIENT" in evaluate_preflight(gp, policy, below, validation_only=True).reasons
    assert "HOST_PEAK_BUDGET_INSUFFICIENT" not in evaluate_preflight(gp, policy, below, validation_only=True).reasons
    for shared in (True, None):
        assert "HOST_PEAK_BUDGET_INSUFFICIENT" in evaluate_preflight(
            gp, policy, replace(sample, host_boot_shared_container=shared), validation_only=True).reasons


def test_missing_footprint_does_not_disable_existing_memory_stops():
    sample = Sample(0, 0, 0, 100_000, 50_000, 10_000_000, 100,
                    process_rss_attribution=(storage_safety.ProcessRssAttribution(1, 0, 10_000_000, "fixture", None),))
    assert "PROCESS_TREE_RSS_BUDGET_EXCEEDED" in evaluate_runtime(fixture_global_policy(), fixture_job_policy(), [sample]).reasons
    missing_swap = replace(sample, rss_bytes=1, swap_bytes=None)
    assert "SWAP_METRIC_UNAVAILABLE" in evaluate_runtime(fixture_global_policy(), fixture_job_policy(), [missing_swap]).reasons
    missing_pressure = [replace(sample, timestamp=i, rss_bytes=i + 1, swap_bytes=i + 1, memory_pressure_level=None) for i in range(3)]
    assert "RSS_AND_SWAP_RISING" in evaluate_runtime(fixture_global_policy(), fixture_job_policy(), missing_pressure).reasons


def test_swap_receipt_separates_peak_from_end_and_footprint_hint():
    samples = [Sample(0, 0, 0, 100_000, 50_000, 0, 100, phase="preflight"),
               Sample(1, 0, 0, 100_000, 50_000, 10, 300,
                      process_rss_attribution=(storage_safety.ProcessRssAttribution(1, 0, 10, "fixture", 500),)),
               Sample(2, 0, 0, 100_000, 50_000, 0, 150, phase="final")]
    payload = storage_safety._receipt_payload(policy=fixture_job_policy(), command=[], status="OK", samples=samples,
        reasons=[], child_exit_code=0, reclaimed=None, validation_only=False, max_runtime_seconds=None,
        unknown_paths=[], validation_context=None)
    assert payload["summary"]["swap_end_delta_bytes"] == 50
    assert payload["summary"]["swap_peak_growth_bytes"] == 200
    assert payload["summary"]["swap_attributable_hint"] == 500
    assert "swap_bytes_delta" not in payload["summary"]


def test_proc_pid_rusage_uses_sdk_v0_phys_footprint(monkeypatch):
    class Probe:
        def __call__(self, pid, flavor, pointer):
            assert (pid, flavor) == (123, 0)
            storage_safety.ctypes.cast(pointer, storage_safety.ctypes.POINTER(storage_safety._RusageInfoV0)).contents.ri_phys_footprint = 987654
            return 0
    monkeypatch.setattr(storage_safety.sys, "platform", "darwin")
    monkeypatch.setattr(storage_safety.ctypes, "CDLL", lambda *args, **kwargs: type("Lib", (), {"proc_pid_rusage": Probe()})())
    assert storage_safety.read_process_phys_footprint(123) == 987654


@pytest.mark.parametrize("vm_identity", [None, ("disk9", True), ("disk3", False)])
def test_boot_probe_requires_vm_and_data_same_internal_container(vm_identity, monkeypatch):
    monkeypatch.setattr(storage_safety.sys, "platform", "darwin")
    monkeypatch.setattr(storage_safety, "_volume_container", lambda path: ("disk3", True) if path == storage_safety._BOOT_VOLUME_PATH else vm_identity)
    with mock.patch.object(storage_safety, "_measure_host_capacity") as admission:
        assert REAL_BOOT_VOLUME_PROBE() is None
        admission.assert_not_called()


def test_boot_probe_reads_data_admission_after_native_identity_check(monkeypatch):
    monkeypatch.setattr(storage_safety.sys, "platform", "darwin")
    monkeypatch.setattr(storage_safety, "_volume_container", lambda path: ("disk3", True))
    expected = (100, 40, 50, "macos_foundation_important_usage")
    with mock.patch.object(storage_safety, "_measure_host_capacity", return_value=expected) as admission:
        assert REAL_BOOT_VOLUME_PROBE() == expected
        admission.assert_called_once_with(storage_safety._BOOT_VOLUME_PATH)


def test_memory_monitor_keeps_capacity_cadence_and_persists_warning(tmp_path, monkeypatch):
    calls = []
    def capacity(root, policy, pid=None):
        calls.append(time.monotonic())
        return Sample(time.time(), 0, 0, 100_000, 50_000, 1000, 0,
                      boot_volume_free_bytes=30 * 1024**3, boot_volume_raw_free_bytes=29 * 1024**3)
    monkeypatch.setattr(storage_safety, "take_sample", capacity)
    monkeypatch.setattr(storage_safety, "_take_memory_sample", lambda sample, pid: replace(
        sample, timestamp=time.time(), capacity_sampled=False))
    gp = replace(fixture_global_policy(), memory_sample_interval_seconds=0.1)
    code = run_guarded_job(tmp_path, gp, fixture_job_policy(sample_interval_seconds=1), (),
                           [sys.executable, "-c", "import time; time.sleep(0.45)"], invocation_id="memory-cadence")
    receipt = json.loads((tmp_path / "logs/storage_safety/daily_latest.json").read_text())
    assert code == 0, receipt["reasons"]
    assert len(calls) == 3  # preflight、啟動、final；沒有跟著記憶體加密掃描。
    memory = [sample for sample in receipt["samples"] if not sample["capacity_sampled"]]
    assert len(memory) >= 3
    assert max(b["timestamp"] - a["timestamp"] for a, b in zip(memory, memory[1:])) <= 0.15
    assert "BOOT_VOLUME_FREE_SPACE_LOW" in receipt["warnings"]


@pytest.mark.parametrize("failure", ["unavailable", "cadence"])
def test_memory_monitor_failure_remains_fail_closed(tmp_path, monkeypatch, failure):
    monkeypatch.setattr(storage_safety, "take_sample", lambda *args, **kwargs: Sample(time.time(), 0, 0, 100_000, 50_000, 1000, 0))
    def memory(sample, pid):
        if failure == "unavailable":
            raise OSError("fixture probe unavailable")
        time.sleep(0.15)
        return replace(sample, timestamp=time.time(), capacity_sampled=False)
    monkeypatch.setattr(storage_safety, "_take_memory_sample", memory)
    gp = replace(fixture_global_policy(), memory_sample_interval_seconds=0.1)
    code = run_guarded_job(tmp_path, gp, fixture_job_policy(sample_interval_seconds=1), (),
                          [sys.executable, "-c", "import time; time.sleep(2)"], invocation_id=f"memory-{failure}")
    receipt = json.loads((tmp_path / "logs/storage_safety/daily_latest.json").read_text())
    assert code == 70
    assert ("MEMORY_SAMPLE_UNAVAILABLE" if failure == "unavailable" else "MEMORY_SAMPLE_CADENCE_EXCEEDED") in receipt["reasons"]
    assert (tmp_path / "logs/storage_safety/restart_denied/daily.json").exists()


def test_shared_source_sampler_also_receives_memory_monitor(tmp_path):
    gp = replace(fixture_global_policy(), memory_sample_interval_seconds=0.1)
    with mock.patch.object(storage_safety, "_take_memory_sample", side_effect=lambda sample, pid: replace(
            sample, timestamp=time.time(), capacity_sampled=False)) as memory:
        code = run_guarded_job(tmp_path, gp, fixture_job_policy(sample_interval_seconds=1), (),
            [sys.executable, "-c", "import time; time.sleep(0.3)"],
            sampler=lambda pid: Sample(time.time(), 0, 0, 100_000, 50_000, 1000, 0), invocation_id="shared-memory")
    assert code == 0
    assert memory.call_count >= 2


if __name__ == "__main__":
    unittest.main()
