"""FOG source-only 候選；僅主線 GO 後由指定外接 lifecycle 啟動本檔。

本檔兼作最小 staging 入口；不載 M 的 app、conftest 或正式 runtime payload。
容量／mount 感測明示為 fixture，真 flock、原 sample、dirfd/unlink 仍執行。
"""

from __future__ import annotations

from dataclasses import asdict, replace
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest


M = Path("/Users/mattkuo/TOP10new")
BUNDLE = M / ".work/ship-today-rightsize-20261126/full-reclaim-candidate/fog"
OWNER = Path("/Volumes/VibeCode/Development/TOP10-Checks/TOP10-STORAGE-LIFECYCLE-20261118")
JOB = "fog-research-worker"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def owned_root():
    """核對原 parent 的 manifest；不自造 owner／放寬原生命週期 admission。"""
    assert os.environ.get("AI_CORE_TMP_ARTIFACT_ACTIVE") == "1", "必須由原 lifecycle 啟動"
    assert os.environ.get("AI_CORE_EXTERNAL_DEV_REPO") == str(OWNER)
    root = Path(os.environ["TMP_ARTIFACT_ROOT"])
    assert root.is_absolute() and root.resolve(strict=True) == root
    manifest = json.loads((root / ".tmp-artifact-manifest.json").read_text())
    assert manifest["root"] == str(root)
    assert manifest["repo_identity"]["root"] == str(OWNER)
    common = Path(manifest["repo_identity"]["git_common_dir"])
    assert common.stat().st_dev == OWNER.stat().st_dev == root.stat().st_dev
    assert root.stat().st_dev != Path("/System/Volumes/Data").stat().st_dev
    assert 0 < manifest["max_bytes"] <= 838860800
    assert 0 < manifest["max_file_count"] <= 50000
    assert 0 < manifest["expires_at"] - manifest["created_at"] <= 300
    assert time.time() < manifest["expires_at"]
    return root


@pytest.fixture(scope="session")
def modules():
    root = owned_root()
    stage = root / "source-fixture"
    assert Path(__file__).resolve().is_relative_to(stage)
    manifest = json.loads((BUNDLE / "manifest.json").read_text())
    formal = Path(manifest["formal_root"])
    for rel, info in manifest["files"].items():
        assert digest(formal / rel) == info["source_sha256"]
    protected = {name: digest(Path(name)) for name in manifest["references"]}
    assert all(protected[name] == info["sha256"] for name, info in manifest["references"].items())
    staged_hashes = {rel: digest(stage / rel) for rel in manifest["files"]}
    sys.path.insert(0, str(stage))
    spec = importlib.util.spec_from_file_location("fog_candidate_cli", stage / "scripts/storage_safety.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    import app.external_cache as external
    import app.storage_safety as guard
    assert Path(external.__file__).is_relative_to(stage)
    assert Path(guard.__file__).is_relative_to(stage)
    yield cli, external, guard
    for rel, info in manifest["files"].items():
        assert digest(formal / rel) == info["source_sha256"]
        assert digest(stage / rel) == staged_hashes[rel]
    assert {name: digest(Path(name)) for name in protected} == protected


@pytest.fixture
def case(modules, monkeypatch, request):
    cli, external, guard = modules
    name = hashlib.sha256(request.node.nodeid.encode()).hexdigest()[:20]
    root = owned_root() / "pytest" / ("fog-" + name)
    root.mkdir(parents=True)
    monkeypatch.setattr(cli, "PROJECT_ROOT", root)
    lock = root / "logs/storage_safety" / (JOB + ".lock")
    lock.parent.mkdir(parents=True)
    lock.write_text("原穩定鎖")
    marker = lock.parent / "restart_denied" / (JOB + ".json")
    marker.parent.mkdir()
    marker.write_text('{"reason":"fixture-code22-preserve"}')
    gp, jp, _ = cli.load_policy(cli.DEFAULT_POLICY, JOB)
    rules = (
        guard.RetentionRule("output", "output", "*.json", 60, 30, 65536, 0),
        guard.RetentionRule("runtime_workspace", "logs/storage_safety/runtime/" + JOB,
                            "**/*", 60, 30, 65536, 0),
    )
    jp = replace(jp, max_bytes=65536, max_file_count=30)
    monkeypatch.setattr(cli, "load_policy", lambda *a: (gp, jp, rules))
    before, lock_inode = marker.read_bytes(), lock.stat().st_ino
    yield SimpleNamespace(cli=cli, external=external, guard=guard, root=root,
                          lock=lock, marker=marker, rules=rules, jp=jp)
    assert marker.read_bytes() == before
    # 漂移負例會另存原 inode；由該案例自行核對。
    original_lock = lock.with_suffix(".original") if lock.with_suffix(".original").exists() else lock
    assert original_lock.stat().st_ino == lock_inode
    assert original_lock.read_text() == "原穩定鎖"


def invoke(c, *args):
    return c.cli.main(["reclaim", "--job", JOB, *args])


def aged(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"old")
    os.utime(path, (time.time() - 3600,) * 2)
    return path


def held(lock):
    with lock.open() as probe:
        with pytest.raises(BlockingIOError):
            fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)


@pytest.fixture(params=("image", "directory"))
def cache(case, monkeypatch, request):
    c = case
    volume = c.root / "external-volume"
    volume.mkdir()
    monkeypatch.setenv("AI_CORE_CACHE_MODE", request.param)
    monkeypatch.setenv("AI_CORE_DIR", "/Users/mattkuo/ai-core")
    for field in c.external.FIELDS:
        monkeypatch.setenv(field, str(volume) if field == "AI_CORE_CACHE_VOLUME" else "fixture")
    for field in c.external.MANAGED_FIELDS:
        if field != "AI_CORE_CACHE_VOLUME":
            monkeypatch.setenv(field, "fixture")
    device = volume.stat().st_dev
    mounts = Path.is_mount
    monkeypatch.setattr(Path, "is_mount", lambda p: True if p == volume else mounts(p))
    gates, fds, samples, instances = [], [], [], []

    class Managed:
        """只替身原生卷／容量感測；保留 F sample 的路徑、容量計數與 TTL 檢查。"""
        def __init__(self):
            self.volume = volume
            self.root = volume / "managed"

        @classmethod
        def from_env(cls):
            return cls()

        def sample(self):
            gates.append("fixture-managed-capacity")
            return {"device": device, "volume_uuid": "fixture"}

        def close(self):
            pass

    if request.param == "directory":
        monkeypatch.setitem(sys.modules, "runtime_cache_capacity_gate", SimpleNamespace(ManagedCache=Managed))

    def gate(args, **kwargs):
        gates.append(args)
        assert "runtime_cache_capacity_gate.py" in args[2]
        return SimpleNamespace(returncode=0, stdout=json.dumps({
            "decision": "PASS", "image_contract": {"image_device": device},
            "fixture_capacity_only": True,
        }))

    monkeypatch.setattr(c.external.subprocess, "run", gate)

    class Cache(c.external.ExternalCache):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            instances.append(self)

        def sample(self, *, enforce_retention=True):
            samples.append(enforce_retention)
            return super().sample(enforce_retention=enforce_retention)

        def reclaim_expired_before_child(self, *, exclusive_lock_fd):
            held(c.lock)
            assert os.fstat(exclusive_lock_fd).st_ino == c.lock.stat().st_ino
            fds.append(exclusive_lock_fd)
            return super().reclaim_expired_before_child(exclusive_lock_fd=exclusive_lock_fd)

    monkeypatch.setattr(c.cli, "ExternalCache", Cache)
    obj = Cache(c.root, JOB, 65536, 30, 60)
    return SimpleNamespace(obj=obj, fds=fds, gates=gates, samples=samples, instances=instances)


# 先反例：before 的真 busy 仍會刪除，僅此案例作症狀 RED。
def test_busy_lock_refuses_zero_deletion(case):
    c = case
    old = aged(c.root / "output/old.json")
    with c.lock.open() as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert invoke(c, "--execute") != 0
        assert old.exists()


@pytest.mark.parametrize("when", ["open", "flock"])
def test_lock_inode_drift_refuses(case, monkeypatch, when):
    c = case
    old = aged(c.root / "output/old.json")
    original_open, original_flock = os.open, fcntl.flock
    def swap():
        c.lock.rename(c.lock.with_suffix(".original"))
        c.lock.write_text("replacement")
    def opening(path, flags, *args, **kwargs):
        if path == c.lock.name and when == "open":
            swap()
        return original_open(path, flags, *args, **kwargs)
    def flock(fd, flags):
        result = original_flock(fd, flags)
        if flags == fcntl.LOCK_EX | fcntl.LOCK_NB and when == "flock":
            swap()
        return result
    monkeypatch.setattr(os, "open", opening)
    monkeypatch.setattr(fcntl, "flock", flock)
    assert invoke(c, "--execute", "--include-external-cache") != 0
    assert old.exists() and c.lock.with_suffix(".original").read_text() == "原穩定鎖"


@pytest.mark.parametrize("path", ["tmp/lightgbm_tmp_x", "tmp/.top10-tempguard-x",
                                 "tmp/unknown", "cache/uv/x", "cache/pnpm/x"])
def test_project_missing_f_protection_refuses_before_any_delete(case, path, capsys):
    c = case
    old = aged(c.root / "output/old.json")
    unknown = aged(c.root / "logs/storage_safety/runtime" / JOB / path)
    assert invoke(c, "--execute", "--include-external-cache") != 0
    payload = json.loads(capsys.readouterr().out)
    assert "UNOWNED_PRESERVED" in payload["project"]["error"]["reason"]
    assert "SKIPPED" in payload["external"]["error"]["reason"]
    assert old.exists() and unknown.exists()


@pytest.mark.parametrize("path", ["tmp/unknown-empty", "tmp/lightgbm_tmp_empty",
                                 "tmp/.top10-tempguard-empty", "tmp/unknown/empty-child",
                                 "cache/uv", "cache/pnpm-store"])
def test_project_unknown_empty_directory_preserved_before_any_delete(case, path, capsys):
    c = case
    old = aged(c.root / "output/old.json")
    unknown = c.root / "logs/storage_safety/runtime" / JOB / path
    unknown.mkdir(parents=True)
    assert invoke(c, "--execute", "--include-external-cache") != 0
    payload = json.loads(capsys.readouterr().out)
    assert "UNOWNED_PRESERVED" in payload["project"]["error"]["reason"]
    assert "SKIPPED" in payload["external"]["error"]["reason"]
    assert old.exists() and unknown.is_dir()


def test_project_ttl_crossing_keeps_unknown_with_same_observed_at(case, monkeypatch, capsys):
    """16 份較新保護檔之外，未知檔跨 86400 秒仍沿同次 preview 保留。"""
    c = case
    observed_at = float(int(time.time()))
    runtime = c.root / "logs/storage_safety/runtime" / JOB
    protected = []
    for index in range(16):
        path = runtime / "cache/matplotlib" / f"fontlist-v{index + 100}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"protected")
        os.utime(path, (observed_at - index - 1,) * 2)
        protected.append(path)
    unknown = runtime / "tmp/unknown.bin"
    unknown.parent.mkdir(parents=True)
    unknown.write_bytes(b"unknown-preserved")
    os.utime(unknown, (observed_at - 86400 + 0.5,) * 2)
    old = aged(c.root / "output/old.json")
    runtime_rule = replace(c.rules[1], retention_seconds=86400, protect_newest=16)
    gp, jp, _ = c.cli.load_policy(None, None)
    monkeypatch.setattr(c.cli, "load_policy", lambda *a: (gp, jp, (c.rules[0], runtime_rule)))
    clock, calls = [observed_at], []
    original = c.cli.reclaim_allowlisted

    def reclaim(root, rules, *, execute, now=None):
        result = original(root, rules, execute=execute, now=now)
        calls.append((execute, now, result.removed_paths))
        if not execute:
            # 真 F API 完成 preview 後跨 TTL，不改路徑、mtime 或任何檔案。
            clock[0] = observed_at + 2
        return result

    monkeypatch.setattr(time, "time", lambda: clock[0])
    monkeypatch.setattr(c.cli, "reclaim_allowlisted", reclaim)
    assert invoke(c, "--execute") == 0
    assert unknown.exists(), "preview 後跨 TTL 不得擴大到未知檔"
    assert unknown.read_bytes() == b"unknown-preserved"
    assert all(path.read_bytes() == b"protected" for path in protected)
    assert not old.exists() and clock[0] - unknown.stat().st_mtime > 86400
    assert calls == [(False, observed_at, ("output/old.json",)),
                     (True, observed_at, ("output/old.json",))]
    payload = json.loads(capsys.readouterr().out)
    assert payload["removed_paths"] == ["output/old.json"] and payload["dry_run"] is False


@pytest.mark.parametrize("unknown", ["unknown.bin", "cache/uv/x", "cache/pnpm-store/x",
                                    "tmp/unknown", "tmp/lightgbm_tmp_x"])
def test_unknown_expired_external_preserves_entire_batch(case, cache, unknown, capsys):
    old = aged(cache.obj.root / "cache/matplotlib/fontlist-v3.11.json")
    other = aged(cache.obj.root / unknown)
    assert invoke(case, "--execute", "--include-external-cache") != 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["project"]["dry_run"] is False and "result" in payload["project"]
    assert payload["external"]["dry_run"] is False
    assert "RETENTION_UNOWNED" in payload["external"]["error"]["reason"]
    assert old.exists() and other.exists()


def test_external_rejects_unheld_fd(case, cache):
    old = aged(cache.obj.root / "cache/matplotlib/fontlist-v1.json")
    with case.lock.open() as unlocked:
        with pytest.raises(case.external.ExternalCacheError, match="NOT_EXCLUSIVE"):
            # 直接呼叫原 API，避免測試 subclass 的持鎖 assertion 遮蔽產品結果。
            case.external.ExternalCache.reclaim_expired_before_child(
                cache.obj, exclusive_lock_fd=unlocked.fileno())
    assert old.exists() and cache.gates == []


@pytest.mark.parametrize("kind", ["hardlink", "symlink", "too-many", "device"])
def test_external_identity_and_limit_refuse(case, cache, monkeypatch, kind):
    old = aged(cache.obj.root / "cache/matplotlib/fontlist-v1.json")
    if kind == "hardlink":
        os.link(old, old.with_name("fontlist-v2.json"))
    elif kind == "symlink":
        old.with_name("alias.json").symlink_to(old)
    elif kind == "too-many":
        for i in range(2, 18):
            aged(old.with_name(f"fontlist-v{i}.json"))
    else:
        cache.obj.device = old.stat().st_dev + 1
        monkeypatch.setattr(case.cli, "ExternalCache", lambda *a: cache.obj)
    assert invoke(case, "--execute", "--include-external-cache") != 0
    assert old.exists()


def test_retention_default_and_false_still_checks_symlinks(case, cache):
    old = aged(cache.obj.root / "cache/matplotlib/fontlist-v1.json")
    with pytest.raises(case.external.ExternalCacheError, match="RETENTION_EXPIRED"):
        cache.obj.sample()
    assert cache.gates
    # false 只能出現在已持原 job lock 的 prechild 回收內。
    link = old.with_name("alias.json")
    link.symlink_to(old)
    with case.cli._reclaim_job_lock(case.root, JOB) as (fd, verify):
        verify()
        with pytest.raises(case.external.ExternalCacheError, match="SYMLINK_DRIFT"):
            cache.obj.reclaim_expired_before_child(exclusive_lock_fd=fd)
    assert old.exists()


def test_parent_drift_before_pin_refuses(case, cache, monkeypatch):
    old = aged(cache.obj.root / "cache/matplotlib/fontlist-v1.json")
    original = os.open
    swapped = []
    def opening(path, flags, *a, **k):
        if path == "matplotlib" and not swapped:
            parent = old.parent
            parent.rename(parent.with_name("matplotlib.original"))
            parent.mkdir()
            old.write_bytes(b"replacement")
            swapped.append(True)
        return original(path, flags, *a, **k)
    monkeypatch.setattr(os, "open", opening)
    assert invoke(case, "--execute", "--include-external-cache") != 0
    assert swapped and (old.parent.with_name("matplotlib.original") / old.name).exists()
    assert old.read_bytes() == b"replacement"


@pytest.mark.parametrize("failure", ["project", "sample", "close"])
def test_partial_failure_nonzero_and_unlock(case, cache, monkeypatch, capsys, failure):
    c = case
    if failure == "project":
        def fail(*a, **k):
            raise OSError("fixture-project")
        monkeypatch.setattr(c.cli, "reclaim_allowlisted", fail)
    else:
        def fail(*a, **k):
            raise OSError("fixture-" + failure)
        monkeypatch.setattr(type(cache.obj), failure, fail)
    assert invoke(c, "--execute", "--include-external-cache") != 0
    payload = json.loads(capsys.readouterr().out)
    part = "project" if failure == "project" else "external"
    assert payload[part]["dry_run"] is False
    assert payload[part]["error"]["reason"] == "fixture-" + failure
    with c.lock.open() as probe:
        fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
    for fd in cache.fds:
        with pytest.raises(OSError):
            os.fstat(fd)


# GREEN 正例最後：真刪白名單、fresh/unknown/marker/source 保留與 consumer JSON 對稱。
def test_project_fresh_unknown_and_known_empty_joblib_keep_original_behavior(case):
    c = case
    old = aged(c.root / "output/old.json")
    runtime = c.root / "logs/storage_safety/runtime" / JOB
    known = runtime / "tmp/joblib"
    known.mkdir(parents=True)
    unknown = runtime / "tmp/unknown/fresh.bin"
    unknown.parent.mkdir()
    unknown.write_bytes(b"fresh-unknown")
    assert invoke(c, "--execute") == 0
    assert not old.exists() and not known.exists()
    assert unknown.read_bytes() == b"fresh-unknown"


def test_known_expired_true_unlink_same_fd_consumer_contract(case, cache, monkeypatch, capsys):
    c = case
    project = aged(c.root / "output/old.json")
    old = aged(cache.obj.root / "cache/matplotlib/fontlist-v3.11.0.json")
    fresh = old.with_name("fontlist-v3.12.json")
    fresh.write_bytes(b"active")
    unknown = old.with_name("unknown.bin")
    unknown.write_bytes(b"fresh-unknown")
    original_unlink = os.unlink
    removed = []
    def unlink(path, *args, **kwargs):
        held(c.lock)
        removed.append(str(path))
        return original_unlink(path, *args, **kwargs)
    monkeypatch.setattr(os, "unlink", unlink)
    assert invoke(c, "--execute", "--include-external-cache") == 0
    payload = json.loads(capsys.readouterr().out)
    # 固定同批 Core consumer 的實際序列化條件。
    assert all(payload[p].get("dry_run") is False and "error" not in payload[p]
               and "result" in payload[p] for p in ("project", "external"))
    assert payload["external"]["result"] == {"files": 1, "bytes": 3}
    assert payload["project"]["result"]["dry_run"] is False
    assert not project.exists() and not old.exists() and old.name in removed
    assert fresh.read_bytes() == b"active" and unknown.read_bytes() == b"fresh-unknown"
    assert cache.samples == [False, True] and cache.gates
    assert len(cache.fds) == 1
    instance = cache.instances[-1]
    assert (instance.max_bytes, instance.max_files, instance.retention_seconds) == (65536, 30, 60)
    with pytest.raises(OSError):
        os.fstat(cache.fds[0])
    with c.lock.open() as probe:
        fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)


def test_default_dryrun_json_unchanged_no_lock(case, monkeypatch, capsys):
    c = case
    old = aged(c.root / "output/old.json")
    expected = json.loads(json.dumps(asdict(c.cli.reclaim_allowlisted(c.root, c.rules, execute=False))))
    def forbidden(*a, **k):
        pytest.fail("default dry-run 不得試鎖／刪除")
    monkeypatch.setattr(fcntl, "flock", forbidden)
    monkeypatch.setattr(os, "unlink", forbidden)
    assert invoke(c) == 0
    assert json.loads(capsys.readouterr().out) == expected and old.exists()


def test_include_dryrun_keeps_default_retention(case, cache, capsys):
    old = aged(cache.obj.root / "cache/matplotlib/fontlist-v1.json")
    assert invoke(case, "--include-external-cache") != 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["project"]["dry_run"] is True and payload["external"]["dry_run"] is True
    assert "RETENTION_EXPIRED" in payload["external"]["error"]["reason"]
    assert cache.samples == [True] and not cache.fds and old.exists()


def stage_and_run():
    """每次獨立 lifecycle：before/busy RED、封存候選/TTL RED、修後全部 GREEN。"""
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--variant", choices=("before", "reviewed", "after"), required=True)
    args = parser.parse_args()
    root = owned_root()
    stage = root / "source-fixture"
    stage.mkdir()
    manifest = json.loads((BUNDLE / "manifest.json").read_text())
    assert digest(Path(__file__)) == manifest["test"]["sha256"]
    archive = BUNDLE.parent / "static-review-01"
    archive_manifest = archive / "source-review-manifest.json"
    archive_hashes = json.loads(archive_manifest.read_text())["files"]
    assert all(digest(archive / rel) == expected for rel, expected in archive_hashes.items())
    staged_hashes = {}
    for rel, info in manifest["files"].items():
        group = "context-only" if info["role"] == "context-only" else (
            "after" if args.variant == "reviewed" else args.variant)
        source = (archive / "fog" if args.variant == "reviewed" else BUNDLE) / group / rel
        expected = (archive_hashes["fog/" + group + "/" + rel] if args.variant == "reviewed"
                    else info["candidate_sha256"] if group == "after" else info["source_sha256"])
        assert digest(source) == expected
        staged_hashes[rel] = expected
        dest = stage / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)
    test = stage / "tests/test_fog_reclaim_candidate.py"
    test.parent.mkdir()
    shutil.copyfile(Path(__file__), test)
    evidence = root / "validation_evidence"
    evidence.mkdir()
    command = [sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider",
               "--confcutdir", str(stage), "--basetemp", str(root / "pytest-runtime"), str(test)]
    if args.variant == "before":
        command += ["-k", "test_busy_lock_refuses_zero_deletion"]
    elif args.variant == "reviewed":
        command += ["-k", "test_project_ttl_crossing_keeps_unknown_with_same_observed_at"]
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}
    env.pop("PYTEST_ADDOPTS", None)
    env.pop("PYTEST_PLUGINS", None)
    with (evidence / "pytest.log").open("w") as output:
        result = subprocess.run(command, cwd=stage, env=env, stdout=output,
                                stderr=subprocess.STDOUT, timeout=240)
    (evidence / "source-contract.json").write_text(json.dumps({
        "variant": args.variant, "manifest_sha256": digest(BUNDLE / "manifest.json"),
        "test_sha256": digest(Path(__file__)), "pytest_exit": result.returncode,
        "staged_sha256": staged_hashes, "archive_manifest_sha256": digest(archive_manifest),
        "archive_25_source_hashes_unchanged": all(
            digest(archive / rel) == expected for rel, expected in archive_hashes.items()),
        "limits": "fixture capacity/mount sensing; real flock/sample/dirfd/unlink; no production proof",
    }, ensure_ascii=False, indent=2) + "\n")
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(stage_and_run())
