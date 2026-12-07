#!/usr/bin/env python3
"""以 bounded transaction 切換指定核心 launchd 排程到獨立 runtime checkout。"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import importlib.util
import json
import os
import plistlib
import re
import signal
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Sequence, TextIO

import yaml


SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
if str(SCRIPT_DIR.parent) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR.parent))

from validate_runtime_checkout import RuntimeCheckoutError, validate_runtime_checkout  # noqa: E402


SCHEMA_VERSION = "top10.automation-runtime-activation.v1"
MAX_RECORDED_SIGNALS = 2
SAME_ROOT_RECOVERABLE_REASONS = ["EXTERNAL_CACHE_MANAGED_ADMISSION_DENIED"]
# 僅限本事故；不把 cadence 加入通用可恢復 reason。
DAILY_CADENCE_RECOVERY_ROOT = Path("/Volumes/VibeCode/Development/TOP10-Runtimes/TOP10-runtime-automation-bbd32b4")
DAILY_CADENCE_RECOVERY_INVOCATION = "daily-20261126T104633Z-17932"
DAILY_CADENCE_RECOVERY_MARKER_SHA256 = "bb3da87e710e1a97942893682c5395a9bdec389849ec31d25a083365102d9dd9"
DAILY_CADENCE_RECOVERY_ARCHIVE_SHA256 = "7a6422bc9ae1fc81d8dae509da3824ac9ff26f33d5151a09bed4ea3c11cbfbd6"
DAILY_CADENCE_REPAIR_GUARD_SHA256 = "edd3a96ebe331c763d91a3ccb21b83960c4500dc832f9df5cdfb3a700566fa20"
# 12/1 的去重停損只可在同一故障 root，用這批已審檔案恢復。
DAILY_DEDUP_RECOVERY_ROOT = DAILY_CADENCE_RECOVERY_ROOT
DAILY_DEDUP_RECOVERY_INVOCATION = "daily-20261201T120505Z-96391"
DAILY_DEDUP_RECOVERY_MARKER_SHA256 = "195b27494337fbbba962364c46b562f4e01a91b8297378c4ad4680e0b26185f3"
DAILY_DEDUP_RECOVERY_ARCHIVE_SHA256 = "c0bc90d4079a12f6569cf214fb58d9f1516232763480e84a3351306455ab1045"
DAILY_DEDUP_REPAIR_SHA256 = {
    "app/storage_safety.py": "2bfa3fb0e4d52c6463529931f5e8477f1ae4504fe8d5766ea57b704ec0371203",
    "scripts/run_daily_publish.sh": "a9b7bccff992d0d9033f47712a2114026df33ea846f3af829924c783365519e2",
    "scripts/record_top10_publish_event.py": "30110220a74f1ac9ac7ef413a49eae5167d2c84a09d6f539c0bd625b3b154468",
}
LEGACY_DEFAULT_TARGET_JOBS = (
    "daily",
    "external-review-preflight",
    "fog-research-worker",
)
DORMANT_TARGET_JOBS = {"retrain-monitor", "external-review"}
TARGET_JOBS = (
    ("daily", "com.new-top10.daily", "com.new-top10.daily.plist"),
    (
        "external-review-preflight",
        "com.new-top10.external-review-preflight",
        "com.new-top10.external-review-preflight.plist",
    ),
    (
        "fog-research-worker",
        "com.new-top10.fog-research-worker",
        "com.new-top10.fog-research-worker.plist",
    ),
    ("retrain-monitor", "com.new-top10.retrain", "com.new-top10.retrain.plist"),
    ("external-review", "com.new-top10.external-review", "com.new-top10.external-review.plist"),
)


class ActivationError(RuntimeError):
    """activation transaction 無法安全完成。"""


class RollbackVerificationError(ActivationError):
    """rollback 後外部狀態無法證明已回復。"""


class ReceiptDurabilityError(ActivationError):
    """receipt 已 rename，但 parent directory durability 尚未確認。"""


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str = ""
    stderr: str = ""


CommandRunner = Callable[[Sequence[str]], CommandResult]
FaultHook = Callable[[str, str | None], None]


@dataclass
class JobState:
    guard_name: str
    old_storage_identity: str
    new_storage_identity: str
    label: str
    template_name: str
    installed_path: Path
    staged_path: Path
    old_bytes: bytes
    old_sha256: str
    new_bytes: bytes
    new_sha256: str
    old_root: Path
    pre_loaded: bool
    pre_running: bool
    pre_print_sha256: str | None
    pre_disabled: bool | None
    old_denial_sha256: str | None
    new_denial_sha256: str | None
    snapshot_path: Path | None = None
    # 以下旗標代表「rollback obligation 已武裝」，必須早於可能的外部 mutation 設定。
    # 它們不是 mutation 已成功完成的 receipt；rollback 會再 probe 真實狀態後才決定是否反向操作。
    denial_mirrored_sha256: str | None = None
    denial_mirrored_identity: tuple[int, int] | None = None
    denial_cleared: bool = False
    booted_out: bool = False
    replaced: bool = False
    bootstrapped: bool = False
    disabled_state_restore_armed: bool = False
    disabled_state_mutated: bool = False


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def default_command_runner(command: Sequence[str]) -> CommandResult:
    completed = subprocess.run(
        list(command),
        text=True,
        capture_output=True,
        check=False,
    )
    return CommandResult(completed.returncode, completed.stdout, completed.stderr)


def noop_fault_hook(event: str, job: str | None) -> None:
    del event, job


class ActivationTransaction:
    """只處理允許清單內的核心 job；未指定時維持三條全選。"""

    def __init__(
        self,
        *,
        source_root: Path,
        runtime_root: Path,
        accepted_commit: str,
        launch_agents_dir: Path,
        expected_old_root: Path,
        receipt_path: Path,
        environment_root: Path | None = None,
        launchctl_bin: str = "/bin/launchctl",
        plutil_bin: str = "/usr/bin/plutil",
        domain: str | None = None,
        command_runner: CommandRunner = default_command_runner,
        fault_hook: FaultHook = noop_fault_hook,
        target_jobs: Sequence[str] | None = None,
        allow_dormant_target_activation: bool = False,
        allow_enabled_unloaded_target_activation: bool = False,
        previous_commit: str | None = None,
        allow_same_root_daily_denial_recovery: bool = False,
        cadence_recovery_reviewed_commit: str | None = None,
        cadence_recovery_core_gate_sha256: str | None = None,
        allow_exact_daily_dedup_recovery: bool = False,
    ) -> None:
        requested_jobs = (
            LEGACY_DEFAULT_TARGET_JOBS
            if target_jobs is None
            else tuple(target_jobs)
        )
        if not requested_jobs:
            raise ActivationError("target_jobs 不得為空")
        if len(set(requested_jobs)) != len(requested_jobs):
            raise ActivationError("target_jobs 不得重複")
        allowed_jobs = {guard_name for guard_name, _, _ in TARGET_JOBS}
        unknown_jobs = sorted(set(requested_jobs) - allowed_jobs)
        if unknown_jobs:
            raise ActivationError(f"未知 target_jobs: {', '.join(unknown_jobs)}")
        requested_set = set(requested_jobs)
        dormant_requested = requested_set & DORMANT_TARGET_JOBS
        if dormant_requested and not allow_dormant_target_activation:
            raise ActivationError(
                "dormant target activation 需要 --allow-dormant-target-activation"
            )
        if allow_dormant_target_activation and (
            len(requested_set) != 1 or not requested_set <= DORMANT_TARGET_JOBS
        ):
            raise ActivationError("dormant target activation 只允許單選 retrain-monitor 或 external-review")
        if allow_enabled_unloaded_target_activation and target_jobs is None:
            raise ActivationError(
                "enabled/unloaded target activation 必須明確指定 --job"
            )
        if allow_enabled_unloaded_target_activation and dormant_requested:
            raise ActivationError(
                "enabled/unloaded target activation 不接受 dormant target"
            )
        self.target_jobs = tuple(
            job for job in TARGET_JOBS if job[0] in requested_set
        )
        self.allow_dormant_target_activation = allow_dormant_target_activation
        self.allow_enabled_unloaded_target_activation = (
            allow_enabled_unloaded_target_activation
        )
        self.source_root = source_root.resolve()
        self.runtime_root = runtime_root.resolve()
        self.accepted_commit = accepted_commit
        self.environment_root = environment_root
        self.launch_agents_dir = launch_agents_dir.resolve()
        self.expected_old_root = expected_old_root.resolve()
        self.receipt_path = receipt_path.resolve()
        self.allow_same_root_daily_denial_recovery = allow_same_root_daily_denial_recovery
        self.cadence_recovery_reviewed_commit = cadence_recovery_reviewed_commit
        self.cadence_recovery_core_gate_sha256 = cadence_recovery_core_gate_sha256
        self.allow_exact_daily_dedup_recovery = allow_exact_daily_dedup_recovery
        if allow_exact_daily_dedup_recovery and (
            not allow_same_root_daily_denial_recovery
            or cadence_recovery_reviewed_commit is not None
            or cadence_recovery_core_gate_sha256 is not None
            or self.runtime_root != DAILY_DEDUP_RECOVERY_ROOT
        ):
            raise ActivationError("12/1 去重恢復僅允許原 same-root 恢復入口與指定 runtime")
        if cadence_recovery_reviewed_commit is not None or cadence_recovery_core_gate_sha256 is not None:
            if (not allow_same_root_daily_denial_recovery
                    or not re.fullmatch(r"[0-9a-f]{40}", cadence_recovery_reviewed_commit or "")
                    or cadence_recovery_reviewed_commit != accepted_commit
                    or not re.fullmatch(r"[0-9a-f]{64}", cadence_recovery_core_gate_sha256 or "")):
                raise ActivationError("cadence recovery 須同時明示已審完整 commit 與 Core gate SHA，且沿原恢復入口")
        self.recovery_evidence: dict = {}
        self._recovery_parents: dict[Path, tuple[int, int]] = {}
        self._recovery_clear_armed = False
        if allow_same_root_daily_denial_recovery and (
            requested_jobs != ("daily",) or self.runtime_root != self.expected_old_root
            or previous_commit is not None or environment_root is not None
            or allow_dormant_target_activation or allow_enabled_unloaded_target_activation
            or self.receipt_path.is_relative_to(self.runtime_root)
        ):
            raise ActivationError("same-root recovery 僅允許明示單選 daily、原生環境且不切換 source，receipt 須位於 root 外")
        if allow_same_root_daily_denial_recovery and not self.receipt_path.parent.is_dir():
            # 此窄入口不建立 evidence 祖先；只在既存父目錄下建立並同步本輪備份。
            raise ActivationError("same-root recovery receipt 父目錄必須預先存在")
        self.launchctl_bin = launchctl_bin
        self.plutil_bin = plutil_bin
        self.domain = domain or f"gui/{os.getuid()}"
        self.command_runner = command_runner
        self.fault_hook = fault_hook
        self.jobs: list[JobState] = []
        self.staging_paths: list[Path] = []
        self.out_of_scope_plists_before: dict[str, str] = {}
        self.events: list[dict[str, object]] = []
        self.rollback_errors: list[str] = []
        self.new_denial_preserved: list[dict[str, str]] = []
        self._denial_lock_handles: dict[str, TextIO] = {}
        self._old_denial_lock_handles: dict[str, TextIO] = {}
        self.armed = False
        self._rollback_in_progress = False
        self._old_signal_handlers: dict[int, object] = {}
        self._original_signal_handlers: dict[int, object] = {}
        self._old_signal_mask: set[signal.Signals] | None = None
        self._original_signal_mask: set[signal.Signals] | None = None
        self._first_signal: int | None = None
        self._last_signal: int | None = None
        self._signal_count = 0
        self._signal_saturated = False
        self._receipt_seal_attempted = False
        self._receipt_renamed = False
        self._receipt_durable = False
        self._receipt_sealed = False
        self._receipt_seal_cutoff: str | None = None
        self._receipt_signal_snapshot: dict[str, int | bool | None] | None = None
        self._receipt_path_conflict = False
        self._mask_restore_errors: list[str] = []
        self._pending_signal_mask_restore: set[signal.Signals] | None = None
        self.status = "INITIALIZING"
        self.failure: str | None = None
        self.canonical_commit: str | None = None
        # 僅明示 same-root 切換才承擔 source 回退；一般 activation 不使用這些狀態。
        self.previous_commit = previous_commit
        self.source_jobs: dict[str, dict] = {}
        self.source_fingerprint: dict[str, str] = {}
        self._source_locks: dict[str, TextIO] = {}
        self._source_mutation_armed = False
        self._source_checkout_attempted = False
        self._source_checkout_failed = False

    def _source_git(self, *args: str) -> str:
        result = self._run(["git", "-C", str(self.runtime_root), *args])
        if result.returncode != 0:
            raise ActivationError(f"source Git {args[0]} failed: {result.stderr.strip()}")
        return result.stdout.strip()

    def _source_code_fingerprint(self) -> dict[str, str]:
        if self._source_git("diff", "HEAD", "--name-only"):
            raise ActivationError("same-root tracked source dirty；禁止覆寫")
        result = {}
        for name in self._source_git("ls-files", "-z").split("\0"):
            if not name or Path(name).parts[0] in {"data", "models", "artifacts", "logs"}:
                continue
            path = self.runtime_root / name
            data = os.readlink(path).encode() if path.is_symlink() else path.read_bytes()
            result[name] = sha256_bytes(data)
        return result

    def _checkout_source(self, commit: str) -> None:
        from scripts.storage_validation.boundary import external_paths

        # 每個 Git writer 都重新沿既有外接卷契約取樣；不能沿用先前 admission 的卷身分。
        with external_paths(self.runtime_root):
            self._source_git("checkout", "--detach", "--no-overwrite-ignore", commit)

    @staticmethod
    def _live_script_roots(text: str) -> set[Path]:
        roots = {Path(value.strip(' "')).resolve() for value in
                 re.findall(r"(/[^{\n}]*?)/(?:scripts/|\.venv/bin/)", text)}
        # python -m 沒有 /scripts；沿 launchctl 原生欄位辨識同 root helper。
        roots.update(Path(value.strip(' "')).resolve() for value in
                     re.findall(r"(?m)^\s*working directory\s*=\s*(/[^\n}]+)", text))
        return roots

    def _assert_source_inventory(self) -> None:
        result = self._run([self.launchctl_bin, "print", self.domain])
        if result.returncode != 0:
            raise ActivationError("無法列出 live service inventory")
        services = re.search(r"(?ms)^\s*services\s*=\s*\{[^\n]*\n(.*?)^\s*\}", result.stdout)
        if services is None:
            raise ActivationError("live services inventory 格式未知")
        labels = set()
        for line in services[1].splitlines():
            if not line.strip():
                continue
            row = re.fullmatch(r"\s*(?:-|\d+)\s+(?:-|-?\d+|\(pe\))\s+(\S+)\s*", line)
            if row is None:
                raise ActivationError("live services inventory 不完整，拒絕猜 label")
            labels.add(row[1])
        labels.update(label for _, label, _ in TARGET_JOBS)
        for label in sorted(labels | self.source_jobs.keys()):
            loaded, _, text = self._probe(label)
            if not loaded:
                continue
            roots = self._live_script_roots(text)
            if label in self.source_jobs:
                if roots != {self.runtime_root}:
                    raise ActivationError(f"snapshot/live owner drift: {label}")
            elif self.runtime_root in roots:
                raise ActivationError(f"live same-root job 缺 installed snapshot: {label}")

    def _lock_source_jobs(self) -> None:
        for state in self.source_jobs.values():
            identity = state["identity"]
            if identity in self._source_locks:
                if not self._source_locks[identity].closed:
                    fcntl.flock(self._source_locks[identity].fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    continue
                del self._source_locks[identity]
            path = self.runtime_root / "logs/storage_safety" / f"{identity}.lock"
            path.parent.mkdir(parents=True, exist_ok=True)
            handle = path.open("a+")
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BaseException:
                handle.close()
                raise
            self._source_locks[identity] = handle

    def _source_groups_quiescent(self) -> None:
        # 沿既有 guard receipt 與 observer；缺少可驗身分不把 unloaded 當作靜止證明。
        if str(SCRIPT_DIR.parent) not in sys.path:
            sys.path.insert(0, str(SCRIPT_DIR.parent))
        from app.storage_safety import (
            ProcessGroupIdentity, process_group_is_quiescent, _unresolved_invocation_archive,
        )

        self._lock_source_jobs()
        self._assert_source_inventory()
        for label, state in self.source_jobs.items():
            path = self.runtime_root / "logs/storage_safety" / f"{state['identity']}_latest.json"
            receipt_raw = path.read_bytes()
            receipt = json.loads(receipt_raw)
            if receipt.get("job") != state["identity"]:
                raise ActivationError(f"source guard receipt identity 不符: {path}")
            identity = receipt.get("process_group_identity")
            if _unresolved_invocation_archive(path.parent, state["identity"]) is not None:
                raise ActivationError(f"source guard 存在未完成 invocation: {path}")
            if identity is None:
                # 僅接納原 hold 阻止 spawn 的既有 receipt；不是一般無 PG 的通行證。
                marker = self._denial_path(self.runtime_root, state["identity"])
                hold_raw = marker.read_bytes()
                hold = json.loads(hold_raw)
                loaded, running, _ = self._probe(label)
                reasons = hold.get("reasons")
                if not (
                    state["loaded"] and not running
                    and (loaded or self._source_mutation_armed)
                    and state.get("hold_sha256") == sha256_bytes(hold_raw)
                    and state.get("receipt_sha256") == sha256_bytes(receipt_raw)
                    and hold.get("schema_version") == "top10-storage-restart-denied.v1"
                    and hold.get("job") == state["identity"]
                    and hold.get("automatic_clear_allowed") is False
                    and not any(key in hold for key in (
                        "root_invocation_id", "root_receipt_path", "root_receipt_sha256"))
                    and isinstance(reasons, list) and reasons
                    and all(isinstance(reason, str) and reason in receipt.get("reasons", [])
                            for reason in reasons)
                    and receipt.get("schema_version") == "top10-storage-guard-receipt.v1"
                    and receipt.get("status") == "RESTART_DENIED"
                    and receipt.get("restart_denied") is True
                    and receipt.get("child_spawned") is False
                    and all(key in receipt and receipt[key] is None for key in (
                        "process_group_identity", "child_pid", "child_exit_code", "child_terminal_status"))
                    and receipt.get("lock_owner_status") == "HELD"
                    and receipt.get("launch_verified") is True
                    and isinstance(receipt.get("invocation_id"), str)
                    and bool(receipt["invocation_id"])
                    and "PERSISTENT_RESTART_DENIED_MARKER" in receipt.get("reasons", [])
                ):
                    raise ActivationError(f"source guard no-child 證據不足: {path}")
                continue
            if not process_group_is_quiescent(ProcessGroupIdentity(**identity)):
                raise ActivationError(f"source guard/child PG 尚未靜止: {path}")

    def _prepare_source_transition(self) -> None:
        if self.receipt_path.exists():
            self._receipt_path_conflict = True
            raise ActivationError("source transition receipt 必須為新路徑")
        if (self.runtime_root != self.expected_old_root or self.source_root == self.runtime_root
                or self.receipt_path.is_relative_to(self.runtime_root)
                or self.environment_root is not None
                or tuple(row[0] for row in self.target_jobs) != ("daily",)):
            raise ActivationError("previous-commit 僅允許原生環境、same-root、單選 daily，receipt 位於 root 外")
        if any(not re.fullmatch(r"[0-9a-f]{40}", value or "")
               for value in (self.previous_commit, self.accepted_commit)):
            raise ActivationError("source transition 必須指定兩個完整 SHA")
        validate_runtime_checkout(self.source_root, self.runtime_root, self.previous_commit)
        if (self.runtime_root / ".venv").is_symlink():
            raise ActivationError("same-root 必須保留既有原生 .venv")
        if self._source_git("rev-parse", "--verify", f"{self.accepted_commit}^{{commit}}") != self.accepted_commit:
            raise ActivationError("accepted commit 身分不符")
        if self.previous_commit == self.accepted_commit:
            raise ActivationError("source transition 不接受相同 SHA")
        if self._source_git("diff", "--name-only", self.previous_commit, self.accepted_commit,
                            "--", "data", "models", "artifacts", "logs", ".venv", "uv.lock", "pyproject.toml"):
            raise ActivationError("source transition 不得變更共用資料或環境依賴")
        self.source_fingerprint = self._source_code_fingerprint()
        known = {label: guard for guard, label, _ in TARGET_JOBS}
        for path in sorted(self.launch_agents_dir.glob("*.plist")):
            data = path.read_bytes()
            try:
                project_root = self._plist_project_root(data)
            except Exception as exc:
                if path.name.startswith("com.new-top10."):
                    raise ActivationError(f"無法判定 plist owner: {path}") from exc
                continue
            # /Users 舊入口可能是外接 R 的 alias；owner 只依解析後的實體 root 判定。
            if project_root != self.runtime_root:
                continue
            payload = plistlib.loads(data)
            label = payload["Label"]
            if label not in known or path.name != f"{label}.plist":
                raise ActivationError(f"未知 same-root job，拒絕擴張 activation: {path}")
            identity = self._old_plist_storage_identity(data, label=label, old_root=self.runtime_root)
            if not re.fullmatch(r"[a-z][a-z0-9-]*", identity):
                raise ActivationError("source storage identity 無效")
            loaded, running, live_text = self._probe(label)
            disabled, _ = self._probe_disabled(label)
            if running:
                raise ActivationError(f"source transition 拒絕 running job: {label}")
            if loaded and self._live_script_roots(live_text) != {self.runtime_root}:
                raise ActivationError(f"snapshot/live owner drift: {label}")
            if loaded and disabled:
                raise ActivationError(f"source transition 拒絕 loaded/disabled 混合 prestate: {label}")
            marker = self._denial_path(self.runtime_root, identity)
            latest = self.runtime_root / "logs/storage_safety" / f"{identity}_latest.json"
            self.source_jobs[label] = {
                "guard": known[label], "identity": identity, "path": str(path),
                "plist_hex": data.hex(), "loaded": loaded, "disabled": disabled,
                "hold_sha256": sha256_file(marker) if marker.is_file() else None,
                "receipt_sha256": sha256_file(latest) if latest.is_file() else None,
            }
        if "com.new-top10.daily" not in self.source_jobs:
            raise ActivationError("缺少 same-root daily snapshot")
        if self.source_jobs["com.new-top10.daily"]["hold_sha256"] is not None:
            raise ActivationError("same-root daily 已有 hold；禁止清除後啟用")
        self._source_groups_quiescent()
        snapshot = self.receipt_path.parent / f"{self.receipt_path.stem}.source-prestate.json"
        if snapshot.exists():
            raise ActivationError("source snapshot collision")
        self._atomic_write(snapshot, json.dumps({
            "previous_commit": self.previous_commit, "accepted_commit": self.accepted_commit,
            "runtime_root": str(self.runtime_root), "fingerprint": self.source_fingerprint,
            "jobs": self.source_jobs,
        }, sort_keys=True).encode())
        self._fsync_parent_directory(snapshot)
        self._safe_point("before_source_quiesce")
        # 此旗標先於第一個 bootout，涵蓋 syscall 成功但 bookkeeping 尚未完成的窄窗。
        self._source_mutation_armed = True
        self._unload_source_jobs()
        self.fault_hook("after_source_quiesce", None)
        self._safe_point("after_source_quiesce")
        self._source_groups_quiescent()
        if self._source_code_fingerprint() != self.source_fingerprint:
            raise ActivationError("source snapshot 後內容改變")
        self._source_checkout_attempted = True
        try:
            self._checkout_source(self.accepted_commit)
        except Exception:
            self._source_checkout_failed = True
            raise
        self.fault_hook("after_source_checkout", None)
        self._safe_point("after_source_checkout")

    def _unload_source_jobs(self) -> None:
        errors = []
        for label, state in self.source_jobs.items():
            try:
                loaded, running, text = self._probe(label)
                if loaded and self._live_script_roots(text) != {self.runtime_root}:
                    raise ActivationError(f"bootout 前 live owner drift: {label}")
                if running and not self._rollback_in_progress:
                    raise ActivationError(f"source snapshot 後 job 已啟動: {label}")
                if loaded:
                    result = self._run([self.launchctl_bin, "bootout", self.domain, state["path"]])
                    self.fault_hook("after_source_bootout", state["guard"])
                    if result.returncode != 0:
                        raise ActivationError(f"source bootout failed: {label}")
                if self._probe(label)[0]:
                    raise ActivationError(f"source job 仍 loaded: {label}")
            except Exception as exc:
                errors.append(f"{label}: {exc}")
        if errors:
            raise RollbackVerificationError("; ".join(errors))

    def _restore_source_jobs(self, *, include_daily: bool) -> None:
        for label, state in self.source_jobs.items():
            if not include_daily and state["guard"] == "daily":
                continue
            path = Path(state["path"])
            expected = bytes.fromhex(state["plist_hex"])
            if path.read_bytes() != expected:
                if not include_daily:
                    raise ActivationError(f"非目標 plist drift: {label}")
                self._atomic_write(path, expected)
                self._fsync_parent_directory(path)
            disabled, _ = self._probe_disabled(label)
            if disabled != state["disabled"]:
                op = "disable" if state["disabled"] else "enable"
                if self._run([self.launchctl_bin, op, f"{self.domain}/{label}"]).returncode:
                    raise ActivationError(f"source disabled restore failed: {label}")
            loaded, running, _ = self._probe(label)
            if loaded != state["loaded"]:
                op = "bootstrap" if state["loaded"] else "bootout"
                if self._run([self.launchctl_bin, op, self.domain, str(path)]).returncode:
                    raise ActivationError(f"source topology restore failed: {label}")
            loaded, running, _ = self._probe(label)
            if loaded != state["loaded"] or running or self._probe_disabled(label)[0] != state["disabled"]:
                raise ActivationError(f"source restore readback failed: {label}")
            # 從不寫回 hold bytes；新 failure marker 必須原樣保留。
            marker = self._denial_path(self.runtime_root, state["identity"])
            digest = sha256_file(marker) if marker.is_file() else None
            if digest != state["hold_sha256"]:
                if not include_daily:
                    raise ActivationError(f"非目標 hold drift: {label}")
                self.new_denial_preserved.append({"job": state["guard"], "path": str(marker), "sha256": digest})

    def _rollback_source_transition(self) -> None:
        if not self._source_mutation_armed:
            return
        # 所有新拓樸先停；任何步驟未知時不退 SHA、更不 bootstrap 舊拓樸。
        self._unload_source_jobs()
        self._source_groups_quiescent()
        if self._source_checkout_failed:
            raise RollbackVerificationError("source checkout 失敗，保持停止待人工核對")
        if self._source_checkout_attempted:
            self._checkout_source(self.previous_commit)
        if (self._source_git("rev-parse", "HEAD") != self.previous_commit
                or self._source_code_fingerprint() != self.source_fingerprint):
            raise RollbackVerificationError("source rollback fingerprint/SHA 不符，保持停止")
        try:
            self._restore_source_jobs(include_daily=True)
        except Exception:
            self._unload_source_jobs()
            raise
        self._event("source_rollback_verified")

    def _finish_source_transition(self) -> None:
        errors = []
        try:
            cleanup_error_index = len(self.rollback_errors)
            self._cleanup_staging(record_errors=True)
            self._release_all_denial_locks()
            if len(self.rollback_errors) > cleanup_error_index:
                raise ActivationError("; ".join(self.rollback_errors[cleanup_error_index:]))
            for identity, handle in tuple(self._source_locks.items()):
                handle.close()
                del self._source_locks[identity]
            # lock teardown 已完成，但此處仍持有 handler；真 signal 必須可進入補償。
            self.fault_hook("after_source_teardown", None)
            if self._first_signal is not None and self.status == "ACTIVATED_PARTIAL_ACCEPTANCE_PENDING":
                raise ActivationError("source transition 收尾前收到 signal")
            # 最後才交回 signal ownership；成功後不再執行可失敗的 I/O 或 hook。
            if not self._disarm():
                raise ActivationError("source transition signal teardown 未確認")
        except Exception as exc:
            errors.append(str(exc))
            # teardown 可能已交還原 handler；補償期間 block watched signals，使用同一 rollback。
            try:
                signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT, signal.SIGTERM})
            except Exception as mask_exc:
                errors.append(f"補償 signal block failed: {mask_exc}")
            self._rollback_in_progress = True
            try:
                self._rollback_source_transition()
                self.status = "ROLLED_BACK_NO_GO"
            except Exception as rollback_exc:
                self.status = "ROLLBACK_VERIFICATION_FAILED"
                errors.append(str(rollback_exc))
        finally:
            for identity, handle in tuple(self._source_locks.items()):
                try:
                    handle.close()
                    del self._source_locks[identity]
                except Exception as exc:
                    errors.append(str(exc))
            if errors:
                try:
                    if not self._disarm():
                        errors.append("signal teardown still unconfirmed")
                except Exception as exc:
                    errors.append(f"signal teardown still failed: {exc}")
                self.failure = f"{self.failure or ''}; source finalization: {'; '.join(errors)}"

    def _event(
        self,
        name: str,
        *,
        job: str | None = None,
        result: str = "OK",
        detail: str | None = None,
    ) -> None:
        payload: dict[str, object] = {
            "at": utc_now(),
            "name": name,
            "result": result,
        }
        if job is not None:
            payload["job"] = job
        if detail:
            payload["detail"] = detail
        self.events.append(payload)

    def _run(self, command: Sequence[str]) -> CommandResult:
        return self.command_runner(command)

    def _probe(self, label: str) -> tuple[bool, bool, str]:
        result = self._run(
            [self.launchctl_bin, "print", f"{self.domain}/{label}"]
        )
        text = result.stdout + result.stderr
        if result.returncode != 0:
            service_not_found = re.search(
                rf'Could not find service "{re.escape(label)}" '
                rf'in domain for user gui:\s*\d+',
                text,
            )
            if result.returncode == 113 and service_not_found is not None:
                return False, False, text
            raise ActivationError(
                "launchctl print 無法判定 service state: "
                f"label={label} exit={result.returncode} "
                f"detail={(result.stderr or result.stdout).strip()}"
            )
        running = bool(re.search(r"(?m)^\s*state\s*=\s*running\s*$", text))
        return True, running, text

    def _probe_disabled(self, label: str) -> tuple[bool, str]:
        result = self._run([self.launchctl_bin, "print-disabled", self.domain])
        text = result.stdout + result.stderr
        if result.returncode != 0:
            raise ActivationError(
                f"launchctl print-disabled failed: {(result.stderr or result.stdout).strip()}"
            )
        match = re.search(
            rf'(?m)^\s*"?{re.escape(label)}"?\s*=>\s*([^\s]+)\s*$',
            text,
        )
        if match is None:
            raise ActivationError(f"print-disabled 缺少 target label: {label}")
        value = match.group(1)
        states = {
            "disabled": True,
            "enabled": False,
            "true": True,
            "false": False,
        }
        if value not in states:
            raise ActivationError(f"print-disabled 未知 disabled state: {label}: {value}")
        return states[value], text

    @staticmethod
    def _plist_project_root(data: bytes) -> Path:
        payload = plistlib.loads(data)
        arguments = payload.get("ProgramArguments")
        if not isinstance(arguments, list):
            raise ActivationError("installed plist 缺 ProgramArguments")
        roots: set[Path] = set()
        for raw in arguments:
            if not isinstance(raw, str) or "/scripts/" not in raw:
                continue
            roots.add(Path(raw.split("/scripts/", 1)[0]).resolve())
        if len(roots) != 1:
            raise ActivationError(
                f"installed plist 無法唯一判定 scheduler project root: {sorted(map(str, roots))}"
            )
        return next(iter(roots))

    @staticmethod
    def _plist_storage_identity(data: bytes) -> str:
        payload = plistlib.loads(data)
        arguments = payload.get("ProgramArguments")
        if not isinstance(arguments, list):
            raise ActivationError("installed plist 缺 ProgramArguments")
        guard_indexes = [
            index
            for index, raw in enumerate(arguments)
            if isinstance(raw, str) and raw.endswith("/scripts/run_with_storage_guard.sh")
        ]
        if len(guard_indexes) != 1 or guard_indexes[0] + 1 >= len(arguments):
            raise ActivationError("plist 無法唯一判定 storage identity")
        identity = arguments[guard_indexes[0] + 1]
        if not isinstance(identity, str) or not identity:
            raise ActivationError("plist storage identity 無效")
        return identity

    @classmethod
    def _old_plist_storage_identity(
        cls,
        data: bytes,
        *,
        label: str,
        old_root: Path,
    ) -> str:
        """只接納已確認的 retrain-monitor 與 Review 舊入口。"""

        payload = plistlib.loads(data)
        arguments = payload.get("ProgramArguments")
        legacy_retrain_arguments = [
            "/bin/bash",
            str(old_root / "scripts" / "daily_retrain.sh"),
            "monitor",
            "--trigger",
            "scheduled",
        ]
        if label == "com.new-top10.retrain":
            guarded_retrain_arguments = [
                "/bin/bash",
                str(old_root / "scripts" / "run_with_storage_guard.sh"),
                "retrain",
                "/bin/bash",
                str(old_root / "scripts" / "daily_retrain.sh"),
                "monitor",
                "--trigger",
                "scheduled",
            ]
            if arguments in (legacy_retrain_arguments, guarded_retrain_arguments):
                return "retrain"
            raise ActivationError("retrain plist prestate argv 未核准")
        if label == "com.new-top10.external-review":
            legacy_review_arguments = [
                "/bin/bash",
                str(old_root / "scripts" / "run_external_review_host_runner.sh"),
            ]
            guarded_review_arguments = [
                "/bin/bash",
                str(old_root / "scripts" / "run_with_storage_guard.sh"),
                "external-review",
                *legacy_review_arguments,
            ]
            if payload.get("Label") == label and arguments in (
                legacy_review_arguments, guarded_review_arguments,
            ):
                return "external-review"
            raise ActivationError("external-review plist prestate argv 未核准")
        return cls._plist_storage_identity(data)

    def _render_and_validate_plist(
        self,
        *,
        label: str,
        template_name: str,
    ) -> bytes:
        template_path = self.runtime_root / "scripts" / template_name
        if not template_path.is_file():
            raise ActivationError(f"runtime template 不存在: {template_path}")
        rendered = template_path.read_text(encoding="utf-8").replace(
            "__PROJECT_DIR__", str(self.runtime_root)
        )
        if "__PROJECT_DIR__" in rendered:
            raise ActivationError(f"plist placeholder 未完全替換: {template_name}")
        rendered_bytes = rendered.encode("utf-8")
        payload = plistlib.loads(rendered_bytes)
        if payload.get("Label") != label:
            raise ActivationError(
                f"plist label mismatch: expected={label} actual={payload.get('Label')}"
            )
        arguments = payload.get("ProgramArguments")
        if not isinstance(arguments, list):
            raise ActivationError(f"plist ProgramArguments 無效: {template_name}")
        script_args = [item for item in arguments if isinstance(item, str) and "/scripts/" in item]
        if not script_args or any(
            not item.startswith(f"{self.runtime_root}/scripts/") for item in script_args
        ):
            raise ActivationError(
                f"plist runtime path 未全部指向 accepted runtime: {template_name}"
            )
        if label == "com.new-top10.retrain":
            expected_arguments = [
                "/bin/bash",
                str(self.runtime_root / "scripts" / "run_with_storage_guard.sh"),
                "retrain-monitor",
                "/bin/bash",
                str(self.runtime_root / "scripts" / "daily_retrain.sh"),
                "monitor",
                "--trigger",
                "scheduled",
            ]
            if arguments != expected_arguments:
                raise ActivationError(
                    f"retrain-monitor ProgramArguments drift: {arguments!r}"
                )
        if label == "com.new-top10.external-review":
            expected_arguments = [
                "/bin/bash",
                str(self.runtime_root / "scripts" / "run_with_storage_guard.sh"),
                "external-review",
                "/bin/bash",
                str(self.runtime_root / "scripts" / "run_external_review_host_runner.sh"),
            ]
            if arguments != expected_arguments:
                raise ActivationError(f"external-review ProgramArguments drift: {arguments!r}")
            for name in ("run_with_storage_guard.sh", "run_external_review_host_runner.sh"):
                if not (self.runtime_root / "scripts" / name).is_file():
                    raise ActivationError(f"external-review runtime 缺受管 wrapper: {name}")
            # 只讀 accepted runtime 的來源政策；不能以 activation 代替代表性驗收。
            from app.storage_safety import load_policy

            _, policy, _ = load_policy(
                self.runtime_root / "docs" / "operations" / "top10-storage-policy.json",
                "external-review",
            )
            if not policy.launch_verified:
                raise ActivationError("external-review source policy 未完成 launch 驗證")
        return rendered_bytes

    def _snapshot_out_of_scope_plists(self) -> dict[str, str]:
        target_names = {f"{label}.plist" for _, label, _ in self.target_jobs}
        return {
            path.name: sha256_file(path)
            for path in sorted(self.launch_agents_dir.glob("com.new-top10.*.plist"))
            if path.name not in target_names and path.is_file()
        }

    def _denial_path(self, root: Path, guard_name: str) -> Path:
        return root / "logs" / "storage_safety" / "restart_denied" / f"{guard_name}.json"

    def _prepare(self) -> None:
        self.status = "PREPARING"
        if self.receipt_path.exists():
            self._receipt_path_conflict = True
            raise ActivationError(f"receipt path 必須為 fresh invocation path: {self.receipt_path}")
        if self.environment_root is not None:
            from prepare_runtime_checkout import validate_runtime_environment

            prepared = validate_runtime_environment(
                self.source_root, self.runtime_root, self.accepted_commit,
                self.environment_root,
            )
            self.canonical_commit = prepared["commit"]
        else:
            if (self.runtime_root / ".venv").is_symlink():
                raise ActivationError("重用 .venv 連結須明示 environment_root 並核對依賴")
            self.canonical_commit = validate_runtime_checkout(
                self.source_root, self.runtime_root, self.accepted_commit,
            )
        runtime_python = self.runtime_root / ".venv" / "bin" / "python"
        if not runtime_python.is_file() or not os.access(runtime_python, os.X_OK):
            raise ActivationError("runtime checkout 缺可執行 .venv/bin/python")
        if any(guard_name == "daily" for guard_name, _, _ in self.target_jobs):
            config_path = self.runtime_root / "config" / "automation.yaml"
            if not config_path.is_file():
                raise ActivationError(f"Daily runtime 缺設定檔: {config_path}")
            config = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
            daily = config.get("daily", {})
            if daily.get("market_coverage_enabled", True):
                helper_path = self.runtime_root / "scripts" / "daily_market_reference.py"
                if not helper_path.is_file():
                    raise ActivationError(f"Daily runtime 缺市場參考驗證器: {helper_path}")
                spec = importlib.util.spec_from_file_location(
                    "candidate_daily_market_reference", helper_path
                )
                if spec is None or spec.loader is None:
                    raise ActivationError(f"Daily runtime 無法載入市場參考驗證器: {helper_path}")
                helper = importlib.util.module_from_spec(spec)
                # 本輪由 helper 新建的 native threads 須繼承 blocked mask；
                # arm 前還原主線原 mask，不改市場計數或已有 threads 的責任邊界。
                helper_mask = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT, signal.SIGTERM})
                try:
                    spec.loader.exec_module(helper)
                    required = [
                        str(market).strip().lower()
                        for market in daily.get("required_market_types", ["twse", "tpex"])
                        if str(market).strip()
                    ]
                    expected = helper.expected_market_counts(self.runtime_root, required)
                finally:
                    signal.pthread_sigmask(signal.SIG_SETMASK, helper_mask)
                if not required or any(expected.get(market, 0) <= 0 for market in required):
                    raise ActivationError("Daily runtime 缺必要市場參考檔或必要市場無有效股票")
        if not self.launch_agents_dir.is_dir():
            raise ActivationError(f"LaunchAgents 目錄不存在: {self.launch_agents_dir}")

        self.out_of_scope_plists_before = self._snapshot_out_of_scope_plists()
        self.jobs.clear()
        self.staging_paths.clear()
        for guard_name, label, template_name in self.target_jobs:
            installed_path = self.launch_agents_dir / f"{label}.plist"
            if not installed_path.is_file():
                raise ActivationError(f"缺少既有 installed plist: {installed_path}")
            old_bytes = installed_path.read_bytes()
            old_root = self._plist_project_root(old_bytes)
            old_storage_identity = self._old_plist_storage_identity(
                old_bytes,
                label=label,
                old_root=old_root,
            )
            if old_root != self.expected_old_root:
                raise ActivationError(
                    f"舊 scheduler root drift: job={guard_name} expected={self.expected_old_root} actual={old_root}"
                )

            loaded, running, print_text = self._probe(label)
            if self.previous_commit is not None:
                before = self.source_jobs[label]
                if loaded or running:
                    raise ActivationError(f"source transition 後 job 應維持 unloaded: {label}")
                loaded = before["loaded"]
            pre_disabled: bool | None = None
            if guard_name in DORMANT_TARGET_JOBS:
                if loaded:
                    raise ActivationError(f"dormant target 必須維持 unloaded prestate: {label}")
                pre_disabled, _ = self._probe_disabled(label)
                if not pre_disabled:
                    raise ActivationError(f"dormant target 並非 disabled: {label}")
            elif not loaded:
                if not self.allow_enabled_unloaded_target_activation:
                    raise ActivationError(f"A4 前置拓樸不符：{label} 目前未載入")
                pre_disabled, _ = self._probe_disabled(label)
                if pre_disabled:
                    raise ActivationError(
                        f"enabled/unloaded target 實際為 disabled: {label}"
                    )
            if running:
                raise ActivationError(f"A4 拒絕中斷正在執行的 job: {label}")

            staged_path = self.launch_agents_dir / f".{label}.a4-stage-{os.getpid()}.plist"
            if staged_path.exists():
                raise ActivationError(f"staging path 已存在: {staged_path}")
            self.staging_paths.append(staged_path)
            new_bytes = self._render_and_validate_plist(
                label=label,
                template_name=template_name,
            )
            new_storage_identity = self._plist_storage_identity(new_bytes)
            if self.allow_same_root_daily_denial_recovery:
                if old_storage_identity != "daily" or new_storage_identity != "daily":
                    raise ActivationError("same-root recovery 禁止 storage identity 遷移")
                # 恢復只重載既有 actor；不把模板或環境更新偷渡成 recovery。
                new_bytes = old_bytes

            old_denial = self._denial_path(old_root, old_storage_identity)
            new_denial = self._denial_path(self.runtime_root, new_storage_identity)
            old_denial_sha256 = sha256_file(old_denial) if old_denial.is_file() else None
            new_denial_sha256 = sha256_file(new_denial) if new_denial.is_file() else None
            self.jobs.append(
                JobState(
                    guard_name=guard_name,
                    old_storage_identity=old_storage_identity,
                    new_storage_identity=new_storage_identity,
                    label=label,
                    template_name=template_name,
                    installed_path=installed_path,
                    staged_path=staged_path,
                    old_bytes=old_bytes,
                    old_sha256=sha256_bytes(old_bytes),
                    new_bytes=new_bytes,
                    new_sha256=sha256_bytes(new_bytes),
                    old_root=old_root,
                    pre_loaded=loaded,
                    pre_running=running,
                    pre_print_sha256=sha256_bytes(print_text.encode("utf-8")),
                    pre_disabled=pre_disabled,
                    old_denial_sha256=old_denial_sha256,
                    new_denial_sha256=new_denial_sha256,
                )
            )
            if old_storage_identity != new_storage_identity and old_denial_sha256 is not None:
                raise ActivationError(
                    "舊 storage identity 已有 restart-denied；禁止 identity 遷移時清除: "
                    f"{old_storage_identity} sha256={old_denial_sha256}"
                )
            if new_denial.exists() and not self.allow_same_root_daily_denial_recovery:
                raise ActivationError(
                    f"accepted runtime 已有 restart-denied；拒絕覆寫或隱藏新證據: {new_denial}"
                )
            self._acquire_old_identity_lock(self.jobs[-1])
            if self.allow_same_root_daily_denial_recovery:
                _, marker_identity = self._read_recovery_file(new_denial)
                self.recovery_evidence = {
                    "root_identity": self._path_identity(self.runtime_root),
                    "marker_identity": marker_identity,
                    "marker_sha256": old_denial_sha256,
                    "attestation": "REQUIRES_PROCESS_EXIT_STATUS_AND_LIVE_TOPOLOGY",
                }

        self._event("preflight_complete", detail=f"commit={self.canonical_commit}")

    def _safe_point(self, point: str) -> None:
        if self._first_signal is not None:
            raise ActivationError(
                f"received signal {self._first_signal} at safe point {point}"
            )

    def _stage_and_lint_plists(self) -> None:
        for job in self.jobs:
            self._safe_point(f"before_stage_plist:{job.guard_name}")
            with job.staged_path.open("wb") as handle:
                handle.write(job.new_bytes)
                handle.flush()
                os.fsync(handle.fileno())
            lint = self._run([self.plutil_bin, "-lint", str(job.staged_path)])
            self._safe_point(f"after_stage_plist_write:{job.guard_name}")
            if lint.returncode != 0:
                raise ActivationError(
                    f"plutil lint 失敗: {job.template_name}: "
                    f"{(lint.stderr or lint.stdout).strip()}"
                )
            self._event("staged_plist_validated", job=job.guard_name)

    def _persist_prestate_evidence(self) -> None:
        self._safe_point("before_prestate_evidence")
        snapshot_dir = self.receipt_path.parent / f"{self.receipt_path.stem}.prestate"
        snapshot_dir.mkdir(parents=True, exist_ok=True)
        for job in self.jobs:
            self._safe_point(f"before_prestate_snapshot:{job.guard_name}")
            snapshot_path = snapshot_dir / f"{job.label}.plist"
            if snapshot_path.exists() and snapshot_path.read_bytes() != job.old_bytes:
                raise ActivationError(f"prestate snapshot collision: {snapshot_path}")
            self._atomic_write(snapshot_path, job.old_bytes)
            if sha256_file(snapshot_path) != job.old_sha256:
                raise ActivationError(f"prestate snapshot hash mismatch: {job.label}")
            job.snapshot_path = snapshot_path
            self._safe_point(f"after_prestate_snapshot:{job.guard_name}")
        self.status = "PREPARED_NO_MUTATION"
        self._event("prestate_evidence_persisted")

    def _signal_abort(self, signum: int, frame: object) -> None:
        del frame
        # Python handler 只能寫 bounded scalar state；不得在非同步路徑執行 I/O、
        # append receipt event 或 raise。abort 只會在主控制流的 safe point 發生。
        if self._first_signal is None:
            self._first_signal = signum
        self._last_signal = signum
        if self._signal_count < MAX_RECORDED_SIGNALS:
            self._signal_count += 1
        else:
            self._signal_saturated = True

    def _signal_state_snapshot(self) -> dict[str, int | bool | None]:
        return {
            "count": self._signal_count,
            "first": self._first_signal,
            "last": self._last_signal,
            "saturated": self._signal_saturated,
        }

    def _drain_pending_watched_signals(
        self, watched: tuple[signal.Signals, signal.Signals]
    ) -> None:
        """Durability NO-GO teardown 最多同步消耗每個 watched signal 一次。"""

        if not hasattr(signal, "sigpending") or not hasattr(signal, "sigwait"):
            return
        pending = signal.sigpending()
        for signum in watched:
            if signum in pending:
                self._signal_abort(signal.sigwait({signum}), None)

    def _arm(self) -> None:
        watched = (signal.SIGINT, signal.SIGTERM)
        pthread_sigmask = getattr(signal, "pthread_sigmask", None)
        old_mask: set[signal.Signals] | None = None
        if callable(pthread_sigmask):
            old_mask = pthread_sigmask(signal.SIG_BLOCK, set(watched))
            self._old_signal_mask = old_mask
            self._original_signal_mask = old_mask
        try:
            for signum in watched:
                original_handler = signal.getsignal(signum)
                self._original_signal_handlers[signum] = original_handler
                self._old_signal_handlers[signum] = original_handler
                signal.signal(signum, self._signal_abort)
            self.armed = True
            self._event("rollback_handler_armed")
        except Exception as exc:
            try:
                self._handoff_signal_handlers()
            except ActivationError as restore_exc:
                self._mask_restore_errors.append(f"arm handler restore incomplete: {restore_exc}")
            if old_mask is not None and not self._old_signal_handlers:
                try:
                    pthread_sigmask(signal.SIG_SETMASK, old_mask)
                except Exception as restore_exc:  # noqa: BLE001 - 不得覆蓋 arm failure。
                    self._mask_restore_errors.append(
                        f"arm mask restore failed: {type(restore_exc).__name__}: {restore_exc}"
                    )
            raise exc
        if old_mask is not None:
            pthread_sigmask(signal.SIG_SETMASK, old_mask)

    def _disarm(self) -> bool:
        watched = (signal.SIGINT, signal.SIGTERM)
        pthread_sigmask = getattr(signal, "pthread_sigmask", None)
        if callable(pthread_sigmask):
            try:
                pthread_sigmask(signal.SIG_BLOCK, set(watched))
            except Exception as exc:  # noqa: BLE001 - teardown 必須繼續 restore handlers。
                self._mask_restore_errors.append(
                    f"disarm mask block failed: {type(exc).__name__}: {exc}"
                )
                if self.previous_commit is not None:
                    raise ActivationError("source teardown 無法 block watched signals") from exc
        if self.previous_commit is not None:
            self._drain_pending_watched_signals(watched)
            if self._first_signal is not None and self.status == "ACTIVATED_PARTIAL_ACCEPTANCE_PENDING":
                raise ActivationError("source teardown 前收到 signal，必須回退")
        if self.status == "ACTIVATED_RECEIPT_DURABILITY_UNCONFIRMED_NO_GO":
            try:
                self._drain_pending_watched_signals(watched)
            except Exception as exc:  # noqa: BLE001 - cleanup 已完成，仍須 exact restore。
                self._mask_restore_errors.append(
                    f"durability no-go pending drain failed: {type(exc).__name__}: {exc}"
                )
        for _ in range(2):
            if not self._old_signal_handlers:
                break
            for signum, handler in tuple(self._old_signal_handlers.items()):
                try:
                    signal.signal(signum, handler)
                except Exception as exc:  # noqa: BLE001 - 逐一嘗試 exact restore。
                    self._mask_restore_errors.append(
                        f"disarm handler restore failed {signum}: "
                        f"{type(exc).__name__}: {exc}"
                    )
                else:
                    self._old_signal_handlers.pop(signum, None)

        handlers_confirmed = True
        for signum, expected_handler in self._original_signal_handlers.items():
            try:
                current_handler = signal.getsignal(signum)
            except Exception as exc:  # noqa: BLE001 - readback failure即未確認。
                self._mask_restore_errors.append(
                    f"disarm handler readback failed {signum}: "
                    f"{type(exc).__name__}: {exc}"
                )
                handlers_confirmed = False
                self._old_signal_handlers[signum] = expected_handler
                continue
            if current_handler != expected_handler:
                handlers_confirmed = False
                self._old_signal_handlers[signum] = expected_handler
        self.armed = bool(self._old_signal_handlers)

        restore_mask = self._original_signal_mask
        mask_confirmed = restore_mask is None
        if restore_mask is not None and handlers_confirmed:
            if self.previous_commit is not None:
                self._drain_pending_watched_signals(watched)
                if self._first_signal is not None and self.status == "ACTIVATED_PARTIAL_ACCEPTANCE_PENDING":
                    raise ActivationError("source handler handoff 前收到 signal，必須回退")
            # pending signals 在此點交給 exact restored handler；此前 staging、locks
            # 與 transaction-owned handler 都已釋放，故不會中斷 rollback/cleanup。
            for _ in range(2):
                try:
                    pthread_sigmask(signal.SIG_SETMASK, restore_mask)
                except Exception as exc:  # noqa: BLE001 - 不得覆蓋既有 transaction failure。
                    self._mask_restore_errors.append(
                        f"disarm mask restore failed: {type(exc).__name__}: {exc}"
                    )
                else:
                    break
        if callable(pthread_sigmask) and self._original_signal_mask is not None:
            try:
                observed_mask = pthread_sigmask(signal.SIG_BLOCK, set())
            except Exception as exc:  # noqa: BLE001 - readback failure即未確認。
                self._mask_restore_errors.append(
                    f"disarm mask readback failed: {type(exc).__name__}: {exc}"
                )
                mask_confirmed = False
            else:
                mask_confirmed = observed_mask == self._original_signal_mask
                if mask_confirmed:
                    self._old_signal_mask = None
                    self._pending_signal_mask_restore = None
                else:
                    self._old_signal_mask = self._original_signal_mask
        return handlers_confirmed and mask_confirmed

    def _handoff_signal_handlers(self) -> None:
        """在 watched signals blocked 時把 ownership 逐一交回原 handler。"""

        restore_errors: list[str] = []
        for signum, handler in tuple(self._old_signal_handlers.items()):
            try:
                signal.signal(signum, handler)
            except Exception as exc:  # noqa: BLE001 - 未完成項目保留為 teardown obligation。
                restore_errors.append(
                    f"handler handoff failed {signum}: {type(exc).__name__}: {exc}"
                )
            else:
                self._old_signal_handlers.pop(signum, None)
        if restore_errors:
            raise ActivationError("; ".join(restore_errors))

    def _atomic_write(self, path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, raw_tmp = tempfile.mkstemp(prefix=f".{path.name}.a4-", dir=str(path.parent))
        tmp = Path(raw_tmp)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, path)
        finally:
            if tmp.exists():
                tmp.unlink()

    @staticmethod
    def _fsync_parent_directory(path: Path) -> None:
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)

    def _stage_receipt_payload(self, data: bytes) -> Path:
        """先寫入同目錄 staging；只有 _commit_receipt 才是 authoritative receipt write。"""

        self.receipt_path.parent.mkdir(parents=True, exist_ok=True)
        fd, raw_tmp = tempfile.mkstemp(
            prefix=f".{self.receipt_path.name}.a4-seal-",
            dir=str(self.receipt_path.parent),
        )
        staged = Path(raw_tmp)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
        except Exception:
            if staged.exists():
                staged.unlink()
            raise
        return staged

    def _commit_receipt(self, staged: Path) -> None:
        os.replace(staged, self.receipt_path)
        self._receipt_renamed = True
        try:
            directory_fd = os.open(self.receipt_path.parent, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except Exception as exc:
            raise ReceiptDurabilityError(
                "receipt authoritative rename 完成，但 parent directory fsync 未確認"
            ) from exc
        self._receipt_durable = True

    def _create_owned_denial_mirror(self, job: JobState, path: Path, data: bytes) -> None:
        """以 no-replace hard-link 建立 mirror，並在 mutation 前武裝 inode ownership。"""

        path.parent.mkdir(parents=True, exist_ok=True)
        fd, raw_tmp = tempfile.mkstemp(prefix=f".{path.name}.a4-", dir=str(path.parent))
        tmp = Path(raw_tmp)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            stat_result = tmp.stat()
            job.denial_mirrored_identity = (stat_result.st_dev, stat_result.st_ino)
            os.link(tmp, path)
        finally:
            if tmp.exists():
                tmp.unlink()

    @staticmethod
    def _path_identity(path: Path) -> tuple[int, int] | None:
        try:
            stat_result = path.stat()
        except FileNotFoundError:
            return None
        return stat_result.st_dev, stat_result.st_ino

    def _acquire_old_identity_lock(self, job: JobState) -> None:
        if job.old_storage_identity == job.new_storage_identity:
            return
        lock_path = (
            job.old_root
            / "logs"
            / "storage_safety"
            / f"{job.old_storage_identity}.lock"
        )
        if not lock_path.is_file():
            return
        handle = lock_path.open("r+")
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            handle.close()
            raise ActivationError(
                f"舊 storage identity lock 正被持有: {job.old_storage_identity}"
            ) from exc
        self._old_denial_lock_handles[job.guard_name] = handle

    def _acquire_denial_locks(self) -> None:
        if self.previous_commit is not None:
            self._lock_source_jobs()
            return
        self._safe_point("before_denial_lock_directory")
        runtime_dir = self.runtime_root / "logs" / "storage_safety"
        runtime_dir.mkdir(parents=True, exist_ok=True)
        for job in self.jobs:
            self._safe_point(f"before_denial_lock:{job.guard_name}")
            lock_path = runtime_dir / f"{job.new_storage_identity}.lock"
            if self.allow_same_root_daily_denial_recovery:
                self._recovery_path(lock_path)
                handle = os.fdopen(os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600), "r+")
            else:
                handle = lock_path.open("a+")
            self._denial_lock_handles[job.guard_name] = handle
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                self._denial_lock_handles.pop(job.guard_name, None)
                handle.close()
                raise ActivationError(
                    f"accepted runtime storage guard lock 正被持有: {job.guard_name}"
                ) from exc
            new_marker = self._denial_path(
                self.runtime_root, job.new_storage_identity
            )
            if self.allow_same_root_daily_denial_recovery:
                self.recovery_evidence["lock_identity"] = self._path_identity(lock_path)
                self._validate_recovery(job)
            elif new_marker.exists():
                raise ActivationError(
                    f"accepted runtime denial 在 preflight 後出現，拒絕覆寫: {job.guard_name}"
                )
            self._safe_point(f"after_denial_lock:{job.guard_name}")
        self._event("denial_writer_locks_acquired")

    def _recovery_path(self, path: Path) -> Path:
        from app.storage_safety import _safe_root_path
        if self.runtime_root.resolve(strict=True) != self.runtime_root:
            raise ActivationError("same-root recovery root／ancestor symlink 漂移")
        current = self.runtime_root
        for part in ("", *path.relative_to(self.runtime_root).parts[:-1]):
            current = current / part
            info = current.lstat()
            identity = (info.st_dev, info.st_ino)
            if (not stat.S_ISDIR(info.st_mode)
                    or info.st_dev != self.runtime_root.stat().st_dev
                    or self._recovery_parents.setdefault(current, identity) != identity):
                raise ActivationError("same-root recovery pinned parent 漂移")
        return _safe_root_path(self.runtime_root, str(path.relative_to(self.runtime_root)))

    def _read_recovery_file(self, path: Path) -> tuple[bytes, tuple[int, int]]:
        self._recovery_path(path)
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > 4 * 1024**2:
                raise ActivationError("recovery evidence 必須為有界普通檔")
            raw = handle.read(4 * 1024**2 + 1)
            identity = (info.st_dev, info.st_ino)
            self._recovery_path(path)
            final = path.lstat()
            if len(raw) > 4 * 1024**2 or (final.st_dev, final.st_ino) != identity:
                raise ActivationError("recovery evidence 讀取中漂移")
            return raw, identity

    def _validate_cadence_repair_source(self, job: JobState) -> None:
        """驗已部署 source 的實體 bytes 與 commit；參數是審查 pin，不是外部 PASS。"""
        validate_runtime_checkout(self.source_root, self.runtime_root, self.cadence_recovery_reviewed_commit)
        guard_raw, guard_identity = self._read_recovery_file(self.runtime_root / "app/storage_safety.py")
        if sha256_bytes(guard_raw) != DAILY_CADENCE_REPAIR_GUARD_SHA256:
            raise ActivationError("cadence recovery 尚未部署精確修復 guard")
        env = plistlib.loads(job.old_bytes).get("EnvironmentVariables", {})
        core = Path(env.get("AI_CORE_DIR", ""))
        gate = core / "scripts/runtime_cache_capacity_gate.py"
        if not core.is_absolute() or gate.resolve(strict=True) != gate:
            raise ActivationError("cadence recovery Core source 路徑不明或 symlink")
        fd = os.open(gate, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > 4 * 1024**2:
                raise ActivationError("cadence recovery Core gate 必須為有界普通檔")
            raw = handle.read(4 * 1024**2 + 1)
        final = gate.lstat()
        if (len(raw) > 4 * 1024**2 or (info.st_dev, info.st_ino) != (final.st_dev, final.st_ino)
                or sha256_bytes(raw) != self.cadence_recovery_core_gate_sha256):
            raise ActivationError("cadence recovery Core gate source 漂移")
        source = {"reviewed_commit": self.cadence_recovery_reviewed_commit,
                  "guard_sha256": sha256_bytes(guard_raw), "guard_identity": guard_identity,
                  "core_gate_path": str(gate), "core_gate_sha256": sha256_bytes(raw),
                  "core_gate_identity": (info.st_dev, info.st_ino)}
        if self.recovery_evidence.setdefault("cadence_repair_source", source) != source:
            raise ActivationError("cadence recovery 已審 source 身分漂移")

    def _validate_recovery_lock(self, job: JobState) -> None:
        lock = self.runtime_root / "logs/storage_safety/daily.lock"
        self._recovery_path(lock)
        held = os.fstat(self._denial_lock_handles[job.guard_name].fileno())
        expected = self.recovery_evidence["lock_identity"]
        if (held.st_dev, held.st_ino) != expected or self._path_identity(lock) != expected:
            raise ActivationError("same-root recovery guard lock 漂移")

    def _validate_special_recovery_source(self, job: JobState) -> None:
        if self.cadence_recovery_reviewed_commit is not None:
            self._validate_cadence_repair_source(job)
        if not self.allow_exact_daily_dedup_recovery:
            return
        self._validate_recovery_lock(job)
        lock = self.runtime_root / "logs/storage_safety/daily.lock"
        with lock.open("rb") as observer:
            info = os.fstat(observer.fileno())
            if (info.st_dev, info.st_ino) != self.recovery_evidence["lock_identity"]:
                raise ActivationError("去重恢復 guard lock 讀回身分漂移")
            try:
                fcntl.flock(observer.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                pass
            else:
                raise ActivationError("去重恢復 guard lock 已失去排他保護")
        validate_runtime_checkout(self.source_root, self.runtime_root, self.accepted_commit)
        repair_files = {}
        for relative, expected in DAILY_DEDUP_REPAIR_SHA256.items():
            contents, identity = self._read_recovery_file(self.runtime_root / relative)
            if sha256_bytes(contents) != expected:
                raise ActivationError(f"12/1 去重修復檔尚未部署或已漂移: {relative}")
            repair_files[relative] = {"sha256": expected, "identity": identity}
        if self.recovery_evidence.setdefault("daily_dedup_repair_files", repair_files) != repair_files:
            raise ActivationError("12/1 去重修復檔身分漂移")

    def _validate_recovery(self, job: JobState) -> tuple[Path, bytes]:
        """每次清除前驗同一 root／鎖／原 marker／STOPPED PG；不接受 shell PASS。"""
        from app.storage_safety import (
            ProcessGroupIdentity, process_group_is_quiescent, _unresolved_invocation_archive,
            _marker_root_receipt_path, _receipt_matches_denial_marker,
        )
        evidence = self.recovery_evidence
        validate_runtime_checkout(self.source_root, self.runtime_root, self.accepted_commit)
        if ((self.runtime_root / ".venv").is_symlink()
                or self._path_identity(self.runtime_root) != evidence["root_identity"]
                or job.installed_path.read_bytes() != job.old_bytes):
            raise ActivationError("same-root recovery root／actor 漂移")
        self._validate_recovery_lock(job)
        marker = self._denial_path(self.runtime_root, "daily")
        raw, identity = self._read_recovery_file(marker)
        if identity != evidence["marker_identity"] or sha256_bytes(raw) != evidence["marker_sha256"]:
            raise ActivationError("same-root recovery marker inode／hash 漂移")
        denial = json.loads(raw)
        reasons = SAME_ROOT_RECOVERABLE_REASONS
        if self.allow_exact_daily_dedup_recovery:
            if (sha256_bytes(raw) != DAILY_DEDUP_RECOVERY_MARKER_SHA256
                    or denial.get("root_invocation_id") != DAILY_DEDUP_RECOVERY_INVOCATION
                    or denial.get("root_receipt_path") != (
                        f"logs/storage_safety/receipts/daily/{DAILY_DEDUP_RECOVERY_INVOCATION}.json")
                    or denial.get("root_receipt_sha256") != DAILY_DEDUP_RECOVERY_ARCHIVE_SHA256):
                raise ActivationError("12/1 去重恢復的 marker／invocation／archive 不符")
            reasons = ["MISSING_VALID_LIVE_RESOURCE_SAMPLE"]
        if self.cadence_recovery_reviewed_commit is not None:
            if (self.runtime_root != DAILY_CADENCE_RECOVERY_ROOT
                    or sha256_bytes(raw) != DAILY_CADENCE_RECOVERY_MARKER_SHA256
                    or denial.get("root_invocation_id") != DAILY_CADENCE_RECOVERY_INVOCATION
                    or denial.get("root_receipt_path") != (
                        f"logs/storage_safety/receipts/daily/{DAILY_CADENCE_RECOVERY_INVOCATION}.json")
                    or denial.get("root_receipt_sha256") != DAILY_CADENCE_RECOVERY_ARCHIVE_SHA256):
                raise ActivationError("cadence recovery 非指定事故 marker／invocation／archive")
            reasons = ["LIVE_SAMPLE_CADENCE_EXCEEDED"]
        self._validate_special_recovery_source(job)
        if (denial.get("schema_version") != "top10-storage-restart-denied.v1"
                or denial.get("job") != "daily" or denial.get("automatic_clear_allowed") is not False
                or denial.get("reasons") != reasons
                or denial.get("unknown_changed_paths") or denial.get("registered_unmetered_changed_paths")):
            raise ActivationError("same-root recovery 不允許此 denial／OWNER_HOLD")
        receipt_path = _marker_root_receipt_path(self.runtime_root, denial)
        if receipt_path is None:
            raise ActivationError("same-root recovery 缺 root receipt binding")
        receipt_raw, receipt_identity = self._read_recovery_file(receipt_path)
        if (self.cadence_recovery_reviewed_commit is not None
                and sha256_bytes(receipt_raw) != DAILY_CADENCE_RECOVERY_ARCHIVE_SHA256):
            raise ActivationError("cadence recovery archive 實體 hash 不符")
        receipt = _receipt_matches_denial_marker(receipt_raw, denial)
        if (receipt is None or receipt.get("schema_version") != "top10-storage-guard-receipt.v1"
                or receipt.get("reasons") != reasons
                or receipt.get("final_process_group_quiescent") is not True
                or receipt.get("child_spawned") is not True or receipt.get("restart_denied") is not True
                or not receipt.get("process_group_identity")
                or ("root_receipt" in denial and denial["root_receipt"] != receipt)):
            raise ActivationError("same-root recovery STOPPED receipt 證據不足")
        if self.allow_exact_daily_dedup_recovery and (
            sha256_bytes(receipt_raw) != DAILY_DEDUP_RECOVERY_ARCHIVE_SHA256
            or receipt.get("child_exit_code") != 2
            or receipt.get("command") != ["/bin/bash", str(self.runtime_root / "scripts/run_daily_publish.sh")]
            or not receipt.get("samples")
            or any(sample.get("phase") == "live" for sample in receipt["samples"])
        ):
            raise ActivationError("12/1 去重恢復的原 Daily 子程序／量測證據不符")
        if evidence.get("receipt_identity", receipt_identity) != receipt_identity:
            raise ActivationError("same-root recovery root receipt inode 漂移")
        evidence.update(root_receipt_sha256=sha256_bytes(receipt_raw), receipt_identity=receipt_identity)
        if _unresolved_invocation_archive(receipt_path.parents[2], "daily") is not None:
            raise ActivationError("same-root recovery 存在 unresolved invocation")
        loaded, running, text = self._probe(job.label)
        if loaded != job.pre_loaded or running or (loaded and self._live_script_roots(text) != {self.runtime_root}):
            raise ActivationError("same-root recovery service running／owner 漂移")
        if not process_group_is_quiescent(ProcessGroupIdentity(**receipt["process_group_identity"])):
            raise ActivationError("same-root recovery 原生 PG 尚未靜止")
        return receipt_path, receipt_raw

    def _recovery_capacity_check(self, job: JobState) -> None:
        # 在原 runtime Python 內使用原 guard policy 與既有 ManagedCache；只量測，不 spawn payload。
        code = '''import json,os,sys
from pathlib import Path
root=Path(sys.argv[1]); env=json.loads(sys.argv[2]); os.environ.update(env)
sys.path.insert(0,str(root))
from app.storage_safety import load_policy,take_sample,evaluate_preflight
gp,jp,_=load_policy(root/'docs/operations/top10-storage-policy.json','daily')
sample=take_sample(root,jp); decision=evaluate_preflight(gp,jp,sample)
if env.get('AI_CORE_CACHE_MODE')!='directory': raise RuntimeError('managed cache required')
sys.path.insert(0,str(Path(env['AI_CORE_DIR'])/'scripts'))
from runtime_cache_capacity_gate import ManagedCache
cache=ManagedCache.from_env(env)
try: managed=cache.sample()
finally: cache.close()
print(json.dumps({'decision':'PASS' if not decision.triggered and managed['decision']=='PASS' else 'FAIL',
 'guard_stop':decision.triggered,'managed_decision':managed['decision'],
 'guard_sample':sample.to_dict(),'guard_reasons':list(decision.reasons),'managed_receipt':managed}))
'''
        env = plistlib.loads(job.old_bytes).get("EnvironmentVariables", {})
        result = self._run([str(self.runtime_root / ".venv/bin/python"), "-B", "-c", code,
                            str(self.runtime_root), json.dumps(env)])
        if result.returncode or len(result.stdout.encode()) > 256 * 1024:
            raise ActivationError("same-root recovery fresh capacity 准入失敗")
        measured = json.loads(result.stdout)
        if (measured.get("decision") != "PASS" or measured.get("guard_stop") is not False
                or measured.get("managed_decision") != "PASS"):
            raise ActivationError("same-root recovery fresh capacity／managed cache 拒絕")
        self.recovery_evidence["fresh_admission"] = measured

    def _clear_recovery_denial(self, job: JobState) -> None:
        _, receipt_raw = self._validate_recovery(job)
        marker = self._denial_path(self.runtime_root, "daily")
        backup_dir = self.receipt_path.parent / f"{self.receipt_path.stem}.prestate"
        backup = backup_dir / "daily.denial.json"
        receipt_backup = backup_dir / "daily.root-receipt.json"
        self.recovery_evidence.update(marker_backup=str(backup), receipt_backup=str(receipt_backup))
        # hard-link 保留原 marker inode，先 durable 備份才武裝 clear；不覆寫既有 backup。
        os.link(marker, backup, follow_symlinks=False)
        with backup.open("rb") as handle:
            os.fsync(handle.fileno())
        self._fsync_parent_directory(backup)
        with receipt_backup.open("xb") as handle:
            handle.write(receipt_raw)
            handle.flush()
            os.fsync(handle.fileno())
        self._fsync_parent_directory(receipt_backup)
        # 備份內容與目錄項都落盤後才可移走正式 marker；父項同步失敗即停止。
        self._fsync_parent_directory(backup_dir)
        if sha256_file(backup) != job.old_denial_sha256 or sha256_file(receipt_backup) != sha256_bytes(receipt_raw):
            raise ActivationError("same-root recovery durable backup 驗證失敗")
        self._recovery_capacity_check(job)
        captured = backup_dir / "daily.cleared-denial.json"
        self.recovery_evidence["captured_marker"] = str(captured)
        if not self.allow_exact_daily_dedup_recovery:
            self._capture_recovery_denial(job)

    def _capture_recovery_denial(self, job: JobState) -> None:
        marker = self._denial_path(self.runtime_root, "daily")
        captured = Path(self.recovery_evidence["captured_marker"])
        self.fault_hook("before_denial_clear", job.guard_name)
        self._validate_recovery(job)
        self._safe_point("before_same_root_denial_clear")
        if os.path.lexists(captured):
            raise ActivationError("same-root recovery capture collision")
        self._recovery_clear_armed = True
        # 先原子接管名稱，再驗移入物；絕不以 check→unlink 刪到窄窗內的新 denial。
        os.rename(marker, captured)
        self._fsync_parent_directory(marker)
        self._fsync_parent_directory(captured)
        info = captured.lstat()
        if (not stat.S_ISREG(info.st_mode)
                or (info.st_dev, info.st_ino) != self.recovery_evidence["marker_identity"]
                or sha256_file(captured) != job.old_denial_sha256):
            raise ActivationError("same-root recovery captured 新 denial，保留並停止")
        job.denial_cleared = True
        self._event("denial_explicitly_cleared_for_activation", job=job.guard_name)
        self.fault_hook("after_denial_clear", job.guard_name)

    def _restore_recovery_denial(self, job: JobState) -> bool:
        if not self._recovery_clear_armed:
            return True
        marker = self._denial_path(self.runtime_root, "daily")
        backup = Path(self.recovery_evidence["marker_backup"])
        self._recovery_path(marker)
        captured = Path(self.recovery_evidence["captured_marker"])
        if os.path.lexists(captured):
            info = captured.lstat()
            if (not stat.S_ISREG(info.st_mode)
                    or (info.st_dev, info.st_ino) != self.recovery_evidence["marker_identity"]
                    or sha256_file(captured) != job.old_denial_sha256):
                # rename 窄窗接到新證據時只作 no-replace 回放；競爭者再寫入也兩份都保留。
                try:
                    os.link(captured, marker, follow_symlinks=False)
                    self._fsync_parent_directory(marker)
                except FileExistsError:
                    pass
                self.new_denial_preserved.append({"job": "daily", "path": str(captured),
                    "sha256": sha256_file(captured) if stat.S_ISREG(info.st_mode) else "UNKNOWN"})
                return False
        if os.path.lexists(marker):
            raw, identity = self._read_recovery_file(marker)
            if identity == self.recovery_evidence["marker_identity"] and sha256_bytes(raw) == job.old_denial_sha256:
                return True
            self.new_denial_preserved.append({"job": "daily", "path": str(marker), "sha256": sha256_bytes(raw)})
            return False
        info = backup.lstat()
        if (not stat.S_ISREG(info.st_mode)
                or (info.st_dev, info.st_ino) != self.recovery_evidence["marker_identity"]
                or sha256_file(backup) != job.old_denial_sha256):
            raise ActivationError("same-root recovery backup 漂移，保持停止")
        try:
            os.link(backup, marker, follow_symlinks=False)
        except FileExistsError:
            # concurrent writer 已放入新 marker；有界停止，不覆蓋，也不重試搶回名稱。
            raw, _ = self._read_recovery_file(marker)
            self.new_denial_preserved.append({"job": "daily", "path": str(marker), "sha256": sha256_bytes(raw)})
            return False
        self._fsync_parent_directory(marker)
        return True

    def _unload_exact_daily_actor(self, job: JobState) -> None:
        self._run([self.launchctl_bin, "bootout", self.domain, str(job.installed_path)])
        loaded, running, _ = self._probe(job.label)
        if loaded or running:
            raise ActivationError("去重恢復的 Daily 仍已載入或執行")

    def _protect_exact_daily_recovery(self, job: JobState) -> None:
        if not self._recovery_clear_armed:
            return
        try:
            if not self._restore_recovery_denial(job):
                raise ActivationError("去重恢復回退無法驗證原 marker")
            self._fsync_parent_directory(self._denial_path(self.runtime_root, "daily"))
        except Exception:
            # marker 無法證實已回復時先嘗試卸載；不讓首次 print 失敗跳過保護。
            self._unload_exact_daily_actor(job)
            raise

    def _release_denial_lock(self, job: JobState) -> None:
        handle = self._denial_lock_handles.get(job.guard_name)
        if handle is None:
            return
        release_errors: list[str] = []
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except Exception as exc:  # noqa: BLE001 - close 仍可能釋放 process-owned lock。
            release_errors.append(f"unlock {type(exc).__name__}: {exc}")
        try:
            handle.close()
        except Exception as exc:  # noqa: BLE001 - 其他 job 與 signal teardown 仍須執行。
            release_errors.append(f"close {type(exc).__name__}: {exc}")
        finally:
            self._denial_lock_handles.pop(job.guard_name, None)
        if release_errors:
            raise ActivationError(
                f"denial lock release failed {job.guard_name}: "
                + "; ".join(release_errors)
            )
        self._event("denial_writer_lock_released", job=job.guard_name)

    def _release_all_denial_locks(self) -> None:
        release_errors: list[str] = []
        for job in self.jobs:
            try:
                self._release_denial_lock(job)
            except Exception as exc:  # noqa: BLE001 - 每個 lock 都必須嘗試釋放。
                release_errors.append(f"{job.guard_name}: {type(exc).__name__}: {exc}")
        for guard_name, handle in tuple(self._old_denial_lock_handles.items()):
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                handle.close()
            except Exception as exc:  # noqa: BLE001 - 其餘 lock 仍須釋放。
                release_errors.append(
                    f"old {guard_name}: {type(exc).__name__}: {exc}"
                )
            finally:
                self._old_denial_lock_handles.pop(guard_name, None)
        if release_errors:
            raise ActivationError("; ".join(release_errors))

    def _mirror_and_clear_denials(self) -> None:
        for job in self.jobs:
            self._safe_point(f"before_denial_mirror:{job.guard_name}")
            if self.allow_same_root_daily_denial_recovery:
                self._clear_recovery_denial(job)
                continue
            old_marker = self._denial_path(job.old_root, job.old_storage_identity)
            if not old_marker.is_file():
                continue
            old_bytes = old_marker.read_bytes()
            old_hash = sha256_bytes(old_bytes)
            if old_hash != job.old_denial_sha256:
                raise ActivationError(
                    f"舊 denial marker 在 transaction snapshot 後改變: {job.guard_name}"
                )
            new_marker = self._denial_path(self.runtime_root, job.new_storage_identity)
            self.fault_hook("before_denial_mirror", job.guard_name)
            self._safe_point(f"before_denial_mirror_write:{job.guard_name}")
            # accepted runtime 在 _prepare() 已驗證 marker 不存在；先登記 ownership，避免
            # atomic write 完成後、Python bookkeeping 前收到 signal 時遺失 rollback 責任。
            job.denial_mirrored_sha256 = old_hash
            try:
                self._create_owned_denial_mirror(job, new_marker, old_bytes)
            except FileExistsError as exc:
                raise ActivationError(
                    f"accepted runtime denial 在 preflight 後出現，拒絕覆寫: {job.guard_name}"
                ) from exc
            self.fault_hook(
                "after_denial_mirror_write_before_verify", job.guard_name
            )
            self._safe_point(f"after_denial_mirror_write:{job.guard_name}")
            self._event("denial_mirrored", job=job.guard_name, detail=f"sha256={old_hash}")
            self.fault_hook("after_denial_mirror", job.guard_name)
            self._safe_point(f"after_denial_mirror:{job.guard_name}")
            if self._path_identity(new_marker) != job.denial_mirrored_identity:
                raise ActivationError(f"denial mirror ownership changed: {job.guard_name}")
            if sha256_file(new_marker) != old_hash:
                raise ActivationError(f"denial mirror hash mismatch: {job.guard_name}")
            self.fault_hook("before_denial_clear", job.guard_name)
            if self._path_identity(new_marker) != job.denial_mirrored_identity:
                raise ActivationError(
                    f"new denial ownership changed before explicit clear: {job.guard_name}"
                )
            if sha256_file(new_marker) != old_hash:
                raise ActivationError(
                    f"new denial evidence appeared before explicit clear: {job.guard_name}"
                )
            self._safe_point(f"before_denial_clear:{job.guard_name}")
            new_marker.unlink()
            job.denial_cleared = True
            self._safe_point(f"after_denial_clear:{job.guard_name}")
            self._event(
                "denial_explicitly_cleared_for_activation",
                job=job.guard_name,
                detail=f"preserved_old_sha256={old_hash}",
            )
            self.fault_hook("after_denial_clear", job.guard_name)

    def _bootout(self, job: JobState) -> None:
        self._safe_point(f"before_bootout:{job.guard_name}")
        self.fault_hook("before_bootout", job.guard_name)
        self._safe_point(f"before_bootout_mutation:{job.guard_name}")
        # 先武裝 restore obligation；若 signal 落在 launchctl mutation 與 probe 之間，
        # rollback 仍會依真實 loaded state 決定是否需要 bootstrap 舊 job。
        job.booted_out = True
        result = self._run(
            [self.launchctl_bin, "bootout", self.domain, str(job.installed_path)]
        )
        self.fault_hook("after_bootout_mutation_before_probe", job.guard_name)
        self._safe_point(f"after_bootout_mutation:{job.guard_name}")
        loaded_after, _, _ = self._probe(job.label)
        if result.returncode != 0:
            raise ActivationError(
                f"bootout failed: {job.label}: {(result.stderr or result.stdout).strip()}"
            )
        if loaded_after:
            raise ActivationError(f"bootout returned success but job still loaded: {job.label}")
        self._event("bootout_complete", job=job.guard_name)
        self.fault_hook("after_bootout", job.guard_name)

    def _replace_plist(self, job: JobState) -> None:
        self._safe_point(f"before_plist_replace:{job.guard_name}")
        self.fault_hook("before_plist_replace", job.guard_name)
        self._safe_point(f"before_plist_replace_mutation:{job.guard_name}")
        # 先武裝 exact-bytes restore obligation。即使 os.replace 尚未 mutation 就失敗，
        # rollback 也會先比對 hash，old bytes 未變時不做多餘 rewrite。
        job.replaced = True
        os.replace(job.staged_path, job.installed_path)
        self._fsync_parent_directory(job.installed_path)
        self.fault_hook(
            "after_plist_replace_mutation_before_verify", job.guard_name
        )
        self._safe_point(f"after_plist_replace_mutation:{job.guard_name}")
        if sha256_file(job.installed_path) != job.new_sha256:
            raise ActivationError(f"atomic plist replace hash mismatch: {job.label}")
        self._event("plist_replace_complete", job=job.guard_name, detail=f"sha256={job.new_sha256}")
        self.fault_hook("after_plist_replace", job.guard_name)

    def _enable_dormant_target(self, job: JobState) -> None:
        self._safe_point(f"before_enable:{job.guard_name}")
        self.fault_hook("before_enable", job.guard_name)
        self._safe_point(f"before_enable_mutation:{job.guard_name}")
        # launchctl 可能先 mutation 再回傳錯誤；呼叫前即武裝 disabled restore obligation。
        job.disabled_state_restore_armed = True
        result = self._run(
            [self.launchctl_bin, "enable", f"{self.domain}/{job.label}"]
        )
        self.fault_hook("after_enable_mutation_before_probe", job.guard_name)
        self._safe_point(f"after_enable_mutation:{job.guard_name}")
        disabled_after, _ = self._probe_disabled(job.label)
        job.disabled_state_mutated = disabled_after != job.pre_disabled
        if result.returncode != 0:
            raise ActivationError(
                f"enable failed: {job.label}: {(result.stderr or result.stdout).strip()}"
            )
        if disabled_after:
            raise ActivationError(f"enable returned success but job remains disabled: {job.label}")
        self._event("disabled_state_enabled", job=job.guard_name)
        self.fault_hook("after_enable", job.guard_name)

    def _bootstrap(self, job: JobState) -> None:
        self._safe_point(f"before_bootstrap:{job.guard_name}")
        self.fault_hook("before_bootstrap", job.guard_name)
        self._safe_point(f"before_bootstrap_mutation:{job.guard_name}")
        # 在 fault hook 之後、每次 bootstrap syscall 前 fresh 驗精確 source／Core。
        self._validate_special_recovery_source(job)
        # 與 bootout 相同：先登記 rollback obligation，再做外部 mutation。
        job.bootstrapped = True
        result = self._run(
            [self.launchctl_bin, "bootstrap", self.domain, str(job.installed_path)]
        )
        self.fault_hook("after_bootstrap_mutation_before_probe", job.guard_name)
        self._safe_point(f"after_bootstrap_mutation:{job.guard_name}")
        loaded_after, _, print_text = self._probe(job.label)
        if result.returncode != 0:
            raise ActivationError(
                f"bootstrap failed: {job.label}: {(result.stderr or result.stdout).strip()}"
            )
        if not loaded_after:
            raise ActivationError(f"bootstrap returned success but job not loaded: {job.label}")
        if str(self.runtime_root) not in print_text:
            raise ActivationError(
                f"launchctl owner path 未指向 accepted runtime: {job.label}"
            )
        self._event("bootstrap_complete", job=job.guard_name)
        self.fault_hook("after_bootstrap", job.guard_name)

    def _verify_success(self) -> None:
        for job in self.jobs:
            self._validate_special_recovery_source(job)
            if sha256_file(job.installed_path) != job.new_sha256:
                raise ActivationError(f"installed plist hash drift after bootstrap: {job.label}")
            loaded, _, print_text = self._probe(job.label)
            if not loaded or str(self.runtime_root) not in print_text:
                raise ActivationError(f"post-activation topology mismatch: {job.label}")
            if job.pre_disabled is not None:
                disabled, _ = self._probe_disabled(job.label)
                if disabled:
                    raise ActivationError(
                        f"post-activation disabled state mismatch: {job.label}"
                    )
            if self.allow_exact_daily_dedup_recovery:
                # 重載及 signal 交還期間仍有原 marker。最後才在同一 guard lock 下接管。
                self._validate_recovery(job)
                continue
            old_marker = self._denial_path(job.old_root, job.old_storage_identity)
            current_old_hash = sha256_file(old_marker) if old_marker.is_file() else None
            if current_old_hash != (None if self.allow_same_root_daily_denial_recovery else job.old_denial_sha256):
                raise ActivationError(f"old denial evidence changed during activation: {job.guard_name}")
            new_marker = self._denial_path(
                self.runtime_root, job.new_storage_identity
            )
            if new_marker.exists() or (self.allow_same_root_daily_denial_recovery and os.path.lexists(new_marker)):
                raise ActivationError(
                    f"accepted runtime 在 activation 期間出現新 denial: {job.guard_name}"
                )
        if self._snapshot_out_of_scope_plists() != self.out_of_scope_plists_before:
            raise ActivationError("out-of-scope launchd plist changed during bounded activation")
        self._event("activation_verification_complete")

    def _rollback_job(self, job: JobState) -> None:
        if job.bootstrapped:
            loaded_now, _, _ = self._probe(job.label)
            if loaded_now:
                result = self._run(
                    [self.launchctl_bin, "bootout", self.domain, str(job.installed_path)]
                )
                loaded_after, _, _ = self._probe(job.label)
                if result.returncode != 0 and loaded_after:
                    self.rollback_errors.append(
                        f"rollback bootout failed and job remains loaded: {job.label}"
                    )
                elif not loaded_after:
                    job.bootstrapped = False
            else:
                job.bootstrapped = False

        if self.allow_same_root_daily_denial_recovery:
            try:
                if not self._restore_recovery_denial(job):
                    raise ActivationError("new daily denial preserved；保持停止，不覆蓋新證據")
            except Exception:
                loaded_now, _, _ = self._probe(job.label)
                if loaded_now:
                    self._run([self.launchctl_bin, "bootout", self.domain, str(job.installed_path)])
                raise

        if job.replaced:
            try:
                current_hash = (
                    sha256_file(job.installed_path)
                    if job.installed_path.is_file()
                    else None
                )
                if current_hash != job.old_sha256:
                    self._atomic_write(job.installed_path, job.old_bytes)
                    self._fsync_parent_directory(job.installed_path)
                job.replaced = False
            except Exception as exc:  # noqa: BLE001 - rollback 要繼續收集所有 failure state。
                self.rollback_errors.append(f"restore plist failed {job.label}: {exc}")

        if job.disabled_state_restore_armed and job.pre_disabled is not None:
            try:
                disabled_now, _ = self._probe_disabled(job.label)
                job.disabled_state_mutated = (
                    job.disabled_state_mutated or disabled_now != job.pre_disabled
                )
                if disabled_now != job.pre_disabled:
                    operation = "disable" if job.pre_disabled else "enable"
                    result = self._run(
                        [self.launchctl_bin, operation, f"{self.domain}/{job.label}"]
                    )
                    disabled_after, _ = self._probe_disabled(job.label)
                    if result.returncode != 0 or disabled_after != job.pre_disabled:
                        self.rollback_errors.append(
                            f"restore disabled state failed: {job.label}"
                        )
                    else:
                        job.disabled_state_restore_armed = False
                else:
                    job.disabled_state_restore_armed = False
            except Exception as exc:  # noqa: BLE001 - rollback 仍須繼續驗證其他狀態。
                self.rollback_errors.append(
                    f"restore disabled state exception {job.label}: {exc}"
                )

        if job.booted_out:
            loaded_now, _, _ = self._probe(job.label)
            if not loaded_now:
                # 原 marker 已先補償；source 漂移時保持停止，不為 loaded prestate 載入未知程式。
                self._validate_special_recovery_source(job)
                result = self._run(
                    [self.launchctl_bin, "bootstrap", self.domain, str(job.installed_path)]
                )
                loaded_after, _, _ = self._probe(job.label)
                if result.returncode != 0 or not loaded_after:
                    self.rollback_errors.append(f"restore bootstrap failed: {job.label}")
                else:
                    job.booted_out = False
            else:
                job.booted_out = False

        if job.pre_running:
            loaded_now, running_now, _ = self._probe(job.label)
            if loaded_now and not running_now:
                result = self._run(
                    [self.launchctl_bin, "kickstart", f"{self.domain}/{job.label}"]
                )
                if result.returncode != 0:
                    self.rollback_errors.append(f"restore running state failed: {job.label}")

        new_marker = self._denial_path(self.runtime_root, job.new_storage_identity)
        if new_marker.is_file() and job.denial_mirrored_identity and not job.denial_cleared:
            if self._path_identity(new_marker) == job.denial_mirrored_identity:
                new_marker.unlink()
                self._event("transaction_denial_mirror_removed_on_rollback", job=job.guard_name)

    def _verify_rollback(self) -> None:
        self.fault_hook("before_rollback_verification", None)
        mismatches: list[str] = []
        for job in self.jobs:
            if not job.installed_path.is_file() or sha256_file(job.installed_path) != job.old_sha256:
                mismatches.append(f"plist:{job.label}")
            loaded, running, print_text = self._probe(job.label)
            if loaded != job.pre_loaded:
                mismatches.append(f"loaded:{job.label}")
            if running != job.pre_running:
                mismatches.append(f"running:{job.label}")
            if loaded and str(job.old_root) not in print_text:
                mismatches.append(f"root:{job.label}")
            if job.pre_disabled is not None:
                try:
                    disabled, _ = self._probe_disabled(job.label)
                except Exception as exc:  # noqa: BLE001 - readback failure 即無法證明 rollback。
                    mismatches.append(f"disabled-readback:{job.label}:{exc}")
                else:
                    if disabled != job.pre_disabled:
                        mismatches.append(f"disabled:{job.label}")

            old_marker = self._denial_path(job.old_root, job.old_storage_identity)
            current_old_hash = sha256_file(old_marker) if old_marker.is_file() else None
            if current_old_hash != job.old_denial_sha256:
                mismatches.append(f"old-denial:{job.guard_name}")
            if self.allow_same_root_daily_denial_recovery and self._recovery_clear_armed:
                try:
                    _, identity = self._read_recovery_file(old_marker)
                    if identity != self.recovery_evidence["marker_identity"]:
                        mismatches.append("old-denial-inode:daily")
                except (OSError, ValueError, ActivationError):
                    mismatches.append("old-denial-unverifiable:daily")

            new_marker = self._denial_path(
                self.runtime_root, job.new_storage_identity
            )
            if new_marker.is_file():
                preserved_hash = sha256_file(new_marker)
                self.new_denial_preserved.append(
                    {"job": job.guard_name, "sha256": preserved_hash, "path": str(new_marker)}
                )
                self._event(
                    "new_denial_preserved_during_rollback",
                    job=job.guard_name,
                    detail=f"sha256={preserved_hash}",
                )

        if self._snapshot_out_of_scope_plists() != self.out_of_scope_plists_before:
            mismatches.append("out-of-scope-plists")
        for staged_path in self.staging_paths:
            if staged_path.exists():
                mismatches.append(f"staging-residue:{staged_path.name}")
        if self.rollback_errors:
            mismatches.extend(f"rollback-error:{item}" for item in self.rollback_errors)
        if mismatches:
            raise RollbackVerificationError(
                "ROLLBACK_VERIFICATION_FAILED: " + ", ".join(mismatches)
            )
        self._event("rollback_verification_complete")

    def _rollback(self) -> None:
        self._rollback_in_progress = True
        self.status = "ROLLING_BACK"
        self._event("rollback_started")
        self.fault_hook("rollback_started", None)
        if self.previous_commit is not None:
            self._rollback_source_transition()
            self._cleanup_staging(record_errors=True)
            self.status = "ROLLED_BACK_NO_GO"
            return
        for job in reversed(self.jobs):
            try:
                self._rollback_job(job)
            except Exception as exc:  # noqa: BLE001 - 後續 job 仍要盡力 restore。
                self.rollback_errors.append(f"rollback exception {job.label}: {exc}")
        self._cleanup_staging(record_errors=True)
        self._verify_rollback()
        self.status = "ROLLED_BACK_NO_GO"

    def _cleanup_staging(self, *, record_errors: bool = False) -> None:
        for staged_path in self.staging_paths:
            if staged_path.exists():
                try:
                    staged_path.unlink()
                except OSError as exc:
                    if record_errors:
                        self.rollback_errors.append(
                            f"staging cleanup failed {staged_path.name}: {exc}"
                        )

    def _receipt_payload(self) -> dict[str, object]:
        sealed_status = self.status
        if self.status == "ACTIVATED_PARTIAL_ACCEPTANCE_PENDING":
            # 封存後仍可能回退。沿既有 CLI 結果與 live 查驗契約裁決。
            if self.previous_commit is not None:
                sealed_status = "SOURCE_TRANSITION_FINALIZATION_PENDING"
            elif self.allow_same_root_daily_denial_recovery:
                sealed_status = "RECOVERY_ATTEMPTED_NOT_ACCEPTED"
        return {
            "schema_version": SCHEMA_VERSION,
            "status": sealed_status,
            "failure": self.failure,
            "source_root": str(self.source_root),
            "runtime_root": str(self.runtime_root),
            "accepted_commit": self.accepted_commit,
            "canonical_commit": self.canonical_commit,
            **({"same_root_recovery": self.recovery_evidence}
               if self.allow_same_root_daily_denial_recovery else {}),
            **({"source_transition": {
                "previous_commit": self.previous_commit,
                "previous_fingerprint": self.source_fingerprint,
                "shared_jobs": self.source_jobs,
                "checkout_attempted": self._source_checkout_attempted,
                "checkout_failed": self._source_checkout_failed,
                "attestation": "REQUIRES_PROCESS_EXIT_STATUS_AND_LIVE_SHA_TOPOLOGY",
                "post_seal_failure_policy": "unload all shared jobs; prove PG quiescence; restore old source before topology",
            }} if self.previous_commit is not None else {}),
            "domain": self.domain,
            "target_labels": [label for _, label, _ in self.target_jobs],
            "jobs": {
                job.guard_name: {
                    "label": job.label,
                    "installed_path": str(job.installed_path),
                    "old_sha256": job.old_sha256,
                    "new_sha256": job.new_sha256,
                    "old_root": str(job.old_root),
                    "pre_loaded": job.pre_loaded,
                    "pre_running": job.pre_running,
                    "pre_disabled": job.pre_disabled,
                    "disabled_state_mutated": job.disabled_state_mutated,
                    "old_storage_identity": job.old_storage_identity,
                    "new_storage_identity": job.new_storage_identity,
                    "old_denial_sha256": job.old_denial_sha256,
                    "old_storage_marker_sha256": job.old_denial_sha256,
                    "new_storage_marker_sha256": job.new_denial_sha256,
                    "snapshot_path": str(job.snapshot_path) if job.snapshot_path else None,
                }
                for job in self.jobs
            },
            "out_of_scope_plists_before": self.out_of_scope_plists_before,
            "rollback_errors": self.rollback_errors,
            "new_denial_preserved": self.new_denial_preserved,
            "mask_restore_errors": self._mask_restore_errors,
            "events": self.events,
            "signal_state": self._receipt_signal_snapshot,
            "signal_teardown": {
                "attestation": "REQUIRES_PROCESS_EXIT_STATUS",
                "confirmed_in_receipt": False,
            },
            "receipt_seal": {
                "cutoff": self._receipt_seal_cutoff,
                "commit_point": "authoritative rename plus parent directory fsync",
                "fresh_invocation_path_required": True,
                "post_seal_signal_policy": (
                    "signals are captured only in bounded in-memory state and are excluded "
                    "from the sealed receipt"
                ),
            },
            "finished_at": utc_now(),
        }

    def _write_receipt(self) -> None:
        if self._receipt_seal_attempted:
            raise ActivationError("terminal receipt seal 已嘗試；不得重寫")
        watched = (signal.SIGINT, signal.SIGTERM)
        pthread_sigmask = getattr(signal, "pthread_sigmask", None)
        old_mask: set[signal.Signals] | None = None
        staged_receipt: Path | None = None
        try:
            if callable(pthread_sigmask):
                old_mask = pthread_sigmask(signal.SIG_BLOCK, set(watched))
                # prepare 在 arm 前失敗時仍會寫 terminal receipt；這次 block
                # 也須登記給 outer teardown，避免把 pending signal 留到下一筆。
                if self._original_signal_mask is None:
                    self._original_signal_mask = old_mask
                    self._old_signal_mask = old_mask
                self._pending_signal_mask_restore = (
                    self._old_signal_mask
                    if self._old_signal_mask is not None
                    else old_mask
                )
            if self.status == "ACTIVATED_PARTIAL_ACCEPTANCE_PENDING":
                # Mask block 是 cutoff transition 的起點。先同步處理已捕獲或已
                # pending 的 signal；此後新到訊號在 restore mask 時才交給 handler，
                # 屬於 receipt 明示的 post-seal policy。
                pending = signal.sigpending() if hasattr(signal, "sigpending") else set()
                for signum in watched:
                    if signum in pending:
                        self._signal_abort(signum, None)
                self._safe_point("before_receipt_seal_cutoff")
            self.receipt_path.parent.mkdir(parents=True, exist_ok=True)
            self._receipt_seal_cutoff = utc_now()
            self._receipt_signal_snapshot = self._signal_state_snapshot()
            payload = json.dumps(
                self._receipt_payload(),
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            ).encode("utf-8") + b"\n"
            staged_receipt = self._stage_receipt_payload(payload)
            if self.status == "ACTIVATED_PARTIAL_ACCEPTANCE_PENDING" and self.previous_commit is None:
                for attempt in range(2):
                    try:
                        self._handoff_signal_handlers()
                    except ActivationError:
                        if attempt == 1:
                            raise
                    else:
                        break
            self._receipt_seal_attempted = True
            self._commit_receipt(staged_receipt)
            staged_receipt = None
            self._receipt_sealed = True
        finally:
            if staged_receipt is not None and staged_receipt.exists():
                staged_receipt.unlink()

    def _finish_exact_daily_recovery(self, teardown_confirmed: bool, errors: list[str]) -> None:
        job = self.jobs[0] if self.jobs else None

        def protect() -> None:
            if job is not None:
                try:
                    self._protect_exact_daily_recovery(job)
                except Exception as exc:
                    errors.append(f"daily denial restore: {type(exc).__name__}: {exc}")

        if job is None or self.status != "ACTIVATED_PARTIAL_ACCEPTANCE_PENDING" or not teardown_confirmed or errors:
            self._release_exact_daily_lock(errors)
            return

        watched = (signal.SIGINT, signal.SIGTERM)
        prior_mask = None
        committed = False
        try:
            if not self._receipt_durable:
                raise ActivationError("去重恢復收據尚未持久化")
            if not all(callable(getattr(signal, name, None))
                       for name in ("pthread_sigmask", "sigpending", "sigwait")):
                raise ActivationError("去重恢復缺少訊號交接所需的原生接點")
            self._recovery_capacity_check(job)
            # 先在原 marker 還在時關閉原 handle。dup 共用同一個 flock，
            # 原 handle 即使關閉後才報錯，guard 仍取不到鎖。
            original = self._denial_lock_handles[job.guard_name]
            duplicate = os.dup(original.fileno())
            try:
                self._denial_lock_handles[job.guard_name] = os.fdopen(duplicate, "rb")
            except BaseException:
                os.close(duplicate)
                raise
            original.close()
            prior_mask = signal.pthread_sigmask(signal.SIG_BLOCK, set(watched))
            self._drain_pending_watched_signals(watched)
            self._safe_point("before_daily_recovery_commit")
            self._capture_recovery_denial(job)
            self._validate_special_recovery_source(job)
            self._drain_pending_watched_signals(watched)
            self._safe_point("before_daily_guard_admission")
            # 到這裡 marker 已持久接管，來源與鎖都已讀回，後續不得再要求回退。
            committed = True
        except BaseException as exc:
            errors.append(f"daily recovery final pin: {type(exc).__name__}: {exc}")
            protect()
            if self._recovery_clear_armed:
                try:
                    self._validate_special_recovery_source(job)
                except Exception:
                    try:
                        self._unload_exact_daily_actor(job)
                    except Exception as unload_exc:
                        errors.append(f"daily recovery unload: {type(unload_exc).__name__}: {unload_exc}")
        finally:
            release_errors: list[str] = []
            try:
                self._release_exact_daily_lock(release_errors)
            finally:
                if prior_mask is not None:
                    try:
                        signal.pthread_sigmask(signal.SIG_SETMASK, prior_mask)
                    except BaseException as exc:
                        release_errors.append(f"daily recovery signal mask: {type(exc).__name__}: {exc}")
                if committed and release_errors:
                    self.status = "DAILY_RECOVERY_COMMITTED_RELEASE_UNCONFIRMED"
                errors.extend(release_errors)

    def _release_exact_daily_lock(self, errors: list[str]) -> None:
        # close 是唯一的釋放動作，沒有 LOCK_UN 成功後再執行 close 的空窗。
        for guard_name, handle in tuple(self._denial_lock_handles.items()):
            del self._denial_lock_handles[guard_name]
            try:
                handle.close()
            except BaseException as exc:
                errors.append(f"denial lock close {guard_name}: {type(exc).__name__}: {exc}")

    def run(self) -> str:
        teardown_confirmed = True
        protection_release_errors: list[str] = []
        try:
            if self.previous_commit is not None:
                self._arm()
                self._safe_point("before_source_transition")
                self._prepare_source_transition()
            self._prepare()
            if self.previous_commit is None:
                self._arm()
            self._safe_point("after_arm")
            self._persist_prestate_evidence()
            self._stage_and_lint_plists()
            self._acquire_denial_locks()
            self._safe_point("after_denial_locks")
            self._mirror_and_clear_denials()
            self._safe_point("after_denial_mirror")
            for job in self.jobs:
                if job.pre_loaded and self.previous_commit is None:
                    self._bootout(job)
                self._replace_plist(job)
                if job.pre_disabled:
                    self._enable_dormant_target(job)
                self._bootstrap(job)
                self._safe_point(f"after_job_mutations:{job.guard_name}")
            if self.previous_commit is not None:
                self._restore_source_jobs(include_daily=False)
                self._safe_point("after_source_sibling_restore")
            self._verify_success()
            self._safe_point("before_success_commit")
            self.status = "ACTIVATED_PARTIAL_ACCEPTANCE_PENDING"
            self._event("source_transition_verified_before_finalization"
                        if self.previous_commit is not None else "transaction_committed")
            self._write_receipt()
            if self.previous_commit is not None:
                self._safe_point("after_source_receipt_seal")
        except Exception as exc:  # noqa: BLE001 - transaction boundary 必須統一進 rollback。
            # 必須先於 armed 判斷武裝，避免 truth-test 本身收到第二 signal。
            self._rollback_in_progress = True
            if self.armed:
                # exception handler 一接手即保護 restore，封住呼叫 _rollback() 前的 signal 窄窗。
                self.status = "ROLLING_BACK"
            self.failure = f"{type(exc).__name__}: {exc}"
            if (isinstance(exc, ReceiptDurabilityError) and self._receipt_renamed
                    and self.previous_commit is None and not self.allow_same_root_daily_denial_recovery):
                # rename 已可見但 durability 未確認；one-seal 下不得 rollback 成
                # success receipt／舊拓撲。CLI 維持 NO-GO，拓撲保持與 receipt 一致。
                self.status = "ACTIVATED_RECEIPT_DURABILITY_UNCONFIRMED_NO_GO"
            elif self.armed:
                try:
                    self._rollback()
                except RollbackVerificationError as rollback_exc:
                    self.status = "ROLLBACK_VERIFICATION_FAILED"
                    self.failure = f"{self.failure}; {rollback_exc}"
                except Exception as rollback_exc:  # noqa: BLE001
                    self.status = "ROLLBACK_VERIFICATION_FAILED"
                    self.failure = (
                        f"{self.failure}; rollback exception: "
                        f"{type(rollback_exc).__name__}: {rollback_exc}"
                    )
            else:
                self.status = "PRECHECK_FAILED"
            if not self._receipt_path_conflict and not self._receipt_seal_attempted:
                try:
                    self._write_receipt()
                except Exception as receipt_exc:  # noqa: BLE001 - receipt failure 只能 NO-GO。
                    self.failure = (
                        f"{self.failure}; terminal receipt seal failed: "
                        f"{type(receipt_exc).__name__}: {receipt_exc}"
                    )
        finally:
            if self.previous_commit is not None:
                self._finish_source_transition()
            # B4 各步驟使用獨立 exception boundary；前一步失敗不得跳過後續
            # lock release 或 signal ownership teardown。
            for name, release in (() if self.previous_commit is not None else (
                ("staging cleanup", self._cleanup_staging),
                *(() if self.allow_exact_daily_dedup_recovery else (
                    ("denial lock release", self._release_all_denial_locks),
                )),
            )):
                try:
                    release()
                except Exception as exc:  # noqa: BLE001 - 收斂後統一由 CLI fail closed。
                    protection_release_errors.append(
                        f"{name}: {type(exc).__name__}: {exc}"
                    )
            if self.previous_commit is None and (self.armed or self._old_signal_handlers or self._old_signal_mask is not None):
                try:
                    teardown_confirmed = self._disarm()
                except Exception as exc:  # noqa: BLE001 - 不得讓 teardown exception 冒充成功。
                    teardown_confirmed = False
                    protection_release_errors.append(
                        f"signal teardown: {type(exc).__name__}: {exc}"
                    )
            if self.allow_exact_daily_dedup_recovery:
                self._finish_exact_daily_recovery(teardown_confirmed, protection_release_errors)
        if not teardown_confirmed:
            self.status = "SIGNAL_TEARDOWN_UNCONFIRMED_NO_GO"
        if protection_release_errors:
            raise ActivationError(
                "protection release failed after topology result "
                f"{self.status}: {'; '.join(protection_release_errors)}"
            )
        return self.status


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runtime-root", type=Path, required=True)
    parser.add_argument("--accepted-commit", required=True)
    parser.add_argument("--previous-commit", help="明示 same-root daily source transition 的舊完整 SHA；預設不切換 source")
    parser.add_argument("--environment-root", type=Path,
                        help="prepare 入口重用的既有外接 .venv；啟用前重驗依賴契約")
    parser.add_argument("--expected-old-root", type=Path, required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument(
        "--launch-agents-dir",
        type=Path,
        default=Path.home() / "Library" / "LaunchAgents",
    )
    parser.add_argument(
        "--job",
        dest="target_jobs",
        action="append",
        choices=[guard_name for guard_name, _, _ in TARGET_JOBS],
        help="只切換指定 job；可重複傳入，未指定時維持三條全選。",
    )
    parser.add_argument(
        "--allow-dormant-target-activation",
        action="store_true",
        help="明確允許單選 disabled/unloaded retrain-monitor 或 external-review 並由 transaction enable/bootstrap。",
    )
    parser.add_argument(
        "--allow-enabled-unloaded-target-activation",
        action="store_true",
        help="明確允許已指定且經 print-disabled 證明為 enabled 的 unloaded target 由 transaction bootstrap。",
    )
    parser.add_argument("--activate", action="store_true")
    parser.add_argument("--allow-same-root-daily-denial-recovery", action="store_true",
                        help="明示只恢復同 root daily 已知 managed-cache denial；不切換 source、不 kickstart。")
    parser.add_argument("--cadence-recovery-reviewed-commit",
                        help="僅本次 daily cadence 事故：已審且已部署的完整 TOP10 commit，須等於 accepted-commit")
    parser.add_argument("--cadence-recovery-core-gate-sha256",
                        help="與上述 commit 成對提供的已審 Core gate 實體 SHA256；缺值拒絕")
    parser.add_argument("--allow-exact-daily-dedup-recovery", action="store_true",
                        help="允許原 same-root 恢復入口處理固定的 12/1 日報去重停損")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if not args.activate:
        print("A4_ACTIVATION_NO_GO: 缺 --activate 明確 mutation flag", file=sys.stderr)
        return 64
    try:
        source_root = SCRIPT_DIR.parent
        transaction = ActivationTransaction(
            source_root=source_root,
            runtime_root=args.runtime_root,
            accepted_commit=args.accepted_commit,
            previous_commit=getattr(args, "previous_commit", None),
            allow_same_root_daily_denial_recovery=getattr(args, "allow_same_root_daily_denial_recovery", False),
            cadence_recovery_reviewed_commit=getattr(args, "cadence_recovery_reviewed_commit", None),
            cadence_recovery_core_gate_sha256=getattr(args, "cadence_recovery_core_gate_sha256", None),
            allow_exact_daily_dedup_recovery=getattr(args, "allow_exact_daily_dedup_recovery", False),
            environment_root=getattr(args, "environment_root", None),
            launch_agents_dir=args.launch_agents_dir,
            expected_old_root=args.expected_old_root,
            receipt_path=args.receipt,
            target_jobs=getattr(args, "target_jobs", None),
            allow_dormant_target_activation=getattr(
                args, "allow_dormant_target_activation", False
            ),
            allow_enabled_unloaded_target_activation=getattr(
                args, "allow_enabled_unloaded_target_activation", False
            ),
        )
        status = transaction.run()
    except RuntimeCheckoutError as exc:
        print(f"A4_ACTIVATION_NO_GO: {exc}", file=sys.stderr)
        return 64
    except Exception as exc:  # noqa: BLE001 - CLI 不得讓 teardown exception 冒充成功退出。
        print(f"A4_ACTIVATION_NO_GO: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 75
    print(status)
    if status == "ACTIVATED_PARTIAL_ACCEPTANCE_PENDING":
        return 0
    if status == "ROLLBACK_VERIFICATION_FAILED":
        return 74
    return 75


if __name__ == "__main__":
    raise SystemExit(main())
