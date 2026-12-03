"""原 reclaim 入口的真 flock 與隔離回收驗收。"""

import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import time
from dataclasses import asdict, replace

import pytest

from app.external_cache import ExternalCache, FIELDS
from app.storage_safety import RetentionRule


@pytest.fixture
def tmp_path(tmp_path_factory, request):
    """不建立 pytest current symlink，沿用原有八個額度。"""
    return tmp_path_factory.mktemp(
        "pytest-reclaim-" + hashlib.sha256(request.node.nodeid.encode()).hexdigest()[:20],
        numbered=False,
    )


@pytest.fixture
def cli(tmp_path, monkeypatch):
    source = Path(__file__).parents[1] / "scripts/storage_safety.py"
    spec = importlib.util.spec_from_file_location("reclaim_cli", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "PROJECT_ROOT", tmp_path)
    lock = tmp_path / "logs/storage_safety/daily.lock"
    lock.parent.mkdir(parents=True)
    lock.write_text("原穩定鎖", encoding="utf-8")
    marker = lock.parent / "restart_denied/daily.json"
    marker.parent.mkdir()
    marker.write_text('{"reason":"fixture"}', encoding="utf-8")
    gp, jp, _ = module.load_policy(module.DEFAULT_POLICY, "daily")
    rules = (RetentionRule("runtime_workspace", "output", "*.json", 60, 4, 4096, 0),)
    jp = replace(jp, max_bytes=2048, max_file_count=3)
    monkeypatch.setattr(module, "load_policy", lambda *a: (gp, jp, rules))
    return module, lock, marker


def invoke(module, *options):
    return module.main(["reclaim", "--job", "daily", *options])


@pytest.mark.parametrize("include", [False, True])
def test_busy_lock_refuses_zero_deletion(cli, monkeypatch, include):
    module, lock, marker = cli
    deleted = []
    original = module.reclaim_allowlisted
    def reclaim(root, rules, **kwargs):
        deleted.append(kwargs)
        return original(root, rules, execute=False)
    monkeypatch.setattr(module, "reclaim_allowlisted", reclaim)
    monkeypatch.setattr(module, "ExternalCache", lambda *a, **k: pytest.fail("busy 不得進入外接軌"))
    with lock.open() as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert invoke(module, "--execute", *(["--include-external-cache"] if include else [])) != 0
    assert deleted == []
    assert lock.read_text() == "原穩定鎖" and marker.exists()


def assert_held(lock):
    with lock.open() as probe:
        with pytest.raises(BlockingIOError):
            fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)


def assert_released(lock):
    with lock.open() as probe:
        fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)


def aged(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"old")
    old = time.time() - 120
    os.utime(path, (old, old))
    return path


@pytest.mark.parametrize("problem", ["missing", "symlink", "parent-symlink", "directory", "hardlink", "owner"])
def test_invalid_lock_refuses_zero_deletion(cli, monkeypatch, problem):
    module, lock, marker = cli
    if problem in {"missing", "symlink", "directory"}:
        lock.unlink()
    if problem == "symlink":
        lock.symlink_to(marker)
    elif problem == "parent-symlink":
        moved = lock.parent.with_name("saved")
        lock.parent.rename(moved)
        lock.parent.symlink_to(moved, target_is_directory=True)
    elif problem == "directory":
        lock.mkdir()
    elif problem == "hardlink":
        os.link(lock, lock.with_suffix(".alias"))
    elif problem == "owner":
        # 不改實體 owner，以不同 caller uid 驗證原 inode 拒絕。
        monkeypatch.setattr(os, "getuid", lambda: lock.stat().st_uid + 1)
    calls = []
    monkeypatch.setattr(module, "reclaim_allowlisted", lambda *a, **k: calls.append(k))
    assert invoke(module, "--execute") != 0
    assert calls == []
    if problem == "missing":
        assert not lock.exists()
    else:
        assert lock.exists()
    assert marker.exists()


@pytest.mark.parametrize("when", ["open", "flock", "parent"])
def test_identity_drift_refuses_zero_deletion(cli, monkeypatch, when):
    module, lock, marker = cli
    original_open, original_flock = os.open, fcntl.flock
    def swap():
        if when == "parent":
            saved = lock.parent.with_name("saved")
            lock.parent.rename(saved)
            lock.parent.mkdir()
            lock.write_text("replacement")
        else:
            lock.rename(lock.with_suffix(".original"))
            lock.write_text("replacement")
    def opening(path, flags, *a, **k):
        if path == lock.name and when == "open":
            swap()
        return original_open(path, flags, *a, **k)
    def flock(fd, flags):
        result = original_flock(fd, flags)
        if flags == fcntl.LOCK_EX | fcntl.LOCK_NB and when != "open":
            swap()
        return result
    monkeypatch.setattr(os, "open", opening)
    monkeypatch.setattr(fcntl, "flock", flock)
    calls = []
    monkeypatch.setattr(module, "reclaim_allowlisted", lambda *a, **k: calls.append(k))
    assert invoke(module, "--execute") != 0
    assert calls == []
    if when == "parent":
        assert (lock.parent.with_name("saved") / "restart_denied/daily.json").exists()
    else:
        assert marker.exists() and lock.with_suffix(".original").exists()


def test_project_delete_seam_holds_lock_and_preserves_fresh_unknown(cli, monkeypatch, capsys):
    module, lock, marker = cli
    inode, content = lock.stat().st_ino, marker.read_bytes()
    old = aged(module.PROJECT_ROOT / "output/old.json")
    fresh = old.with_name("fresh.json")
    fresh.write_bytes(b"fresh")
    unknown = aged(old.with_name("unknown.bin"))
    original_unlink = Path.unlink
    removed = []
    def unlink(path, *a, **k):
        if path == old:
            assert_held(lock)
            removed.append(path)
        return original_unlink(path, *a, **k)
    monkeypatch.setattr(Path, "unlink", unlink)
    assert invoke(module, "--execute") == 0
    result = json.loads(capsys.readouterr().out)
    assert set(result) == {"bytes_before", "bytes_after", "file_count_before", "file_count_after", "removed_paths", "dry_run"}
    assert result["dry_run"] is False and result["removed_paths"] == ["output/old.json"]
    assert removed == [old] and not old.exists()
    assert fresh.exists() and unknown.exists()
    assert lock.stat().st_ino == inode and marker.read_bytes() == content
    assert_released(lock)


@pytest.mark.parametrize("failure", [False, True])
def test_fd_closed_on_success_and_failure_marker_unchanged(cli, monkeypatch, failure):
    module, lock, marker = cli
    inode, content = lock.stat().st_ino, marker.read_bytes()
    fds = []
    original_flock, original_reclaim = fcntl.flock, module.reclaim_allowlisted
    def flock(fd, flags):
        result = original_flock(fd, flags)
        fds.append(fd)
        return result
    def reclaim(*a, **k):
        assert_held(lock)
        if failure:
            raise RuntimeError("fixture deletion failure")
        return original_reclaim(*a, **k)
    monkeypatch.setattr(fcntl, "flock", flock)
    monkeypatch.setattr(module, "reclaim_allowlisted", reclaim)
    assert invoke(module, "--execute") == int(failure)
    for fd in fds:
        with pytest.raises(OSError):
            os.fstat(fd)
    assert lock.stat().st_ino == inode and marker.read_bytes() == content
    assert_released(lock)


@pytest.fixture
def external(cli, monkeypatch):
    """僅原生容量准入用 fixture；原 API 的 lock／allowlist／dirfd 實刪照跑。"""
    module, lock, marker = cli
    volume = module.PROJECT_ROOT / "external"
    volume.mkdir()
    monkeypatch.setenv("AI_CORE_CACHE_MODE", "image")
    monkeypatch.setenv("AI_CORE_DIR", "/Users/mattkuo/ai-core")
    for field in FIELDS:
        monkeypatch.setenv(field, str(volume) if field == "AI_CORE_CACHE_VOLUME" else "fixture")
    instances, fds, samples = [], [], []
    class Cache(ExternalCache):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self.device = volume.stat().st_dev
            instances.append(self)

        def sample(self, *, enforce_retention=True):
            samples.append(enforce_retention)
            return {"fixture_capacity": True, "enforce_retention": enforce_retention}

        def reclaim_expired_before_child(self, *, exclusive_lock_fd):
            fds.append(exclusive_lock_fd)
            assert_held(lock)
            assert os.fstat(exclusive_lock_fd).st_ino == lock.stat().st_ino
            return super().reclaim_expired_before_child(exclusive_lock_fd=exclusive_lock_fd)

    monkeypatch.setattr(module, "ExternalCache", Cache)
    cache = Cache(module.PROJECT_ROOT, "daily", 2048, 3, 60)
    return cache, instances, fds, samples


@pytest.mark.parametrize("unknown", [None, "unknown.bin", "cache/uv/entry", "cache/pnpm/entry", "tmp/LightGBM-unknown"])
def test_include_calls_original_api_same_held_fd_and_policy(cli, external, unknown, capsys, monkeypatch):
    module, lock, marker = cli
    cache, instances, fds, samples = external
    old = aged(cache.root / "cache/matplotlib/fontlist-v3.11.0.json")
    fresh = old.with_name("fontlist-v3.12.0.json")
    fresh.write_bytes(b"fresh")
    extra = aged(cache.root / unknown) if unknown else None
    # 專案軌也真刪，外接失敗仍須如實回報專案已完成的部分。
    project_old = aged(module.PROJECT_ROOT / "output/old.json")
    acquired = []
    original = fcntl.flock
    def flock(fd, flags):
        result = original(fd, flags)
        if flags == fcntl.LOCK_EX | fcntl.LOCK_NB:
            acquired.append(fd)
        return result
    monkeypatch.setattr(fcntl, "flock", flock)
    assert invoke(module, "--execute", "--include-external-cache") == int(unknown is not None)
    payload = json.loads(capsys.readouterr().out)
    assert payload["project"]["dry_run"] is False
    assert payload["project"]["result"]["removed_paths"] == ["output/old.json"]
    assert not project_old.exists() and fresh.exists()
    assert fds == acquired[:1]
    assert (instances[-1].max_bytes, instances[-1].max_files, instances[-1].retention_seconds) == (2048, 3, 60)
    assert payload["external"]["dry_run"] is False
    if unknown:
        assert "RETENTION_UNOWNED" in payload["external"]["error"]["reason"]
        assert old.exists() and extra.exists()
    else:
        assert payload["external"]["result"] == {"files": 1, "bytes": 3}
        assert not old.exists()
    with pytest.raises(OSError):
        os.fstat(fds[0])
    assert marker.exists() and lock.read_text() == "原穩定鎖"
    assert_released(lock)


@pytest.mark.parametrize("include", [False, True])
def test_dry_run_zero_delete_default_json_compatible(cli, external, monkeypatch, capsys, include):
    module, lock, marker = cli
    cache, _, fds, samples = external
    old = aged(module.PROJECT_ROOT / "output/old.json")
    external_old = aged(cache.root / "cache/matplotlib/fontlist-v1.json")
    _, _, rules = module.load_policy(None, None)
    expected = json.loads(json.dumps(asdict(module.reclaim_allowlisted(module.PROJECT_ROOT, rules, execute=False))))
    lock.unlink()
    def forbidden(*a, **k):
        pytest.fail("dry-run 不得取得 job lock 或刪除")
    monkeypatch.setattr(os, "unlink", forbidden)
    monkeypatch.setattr(fcntl, "flock", forbidden)
    assert invoke(module, *(["--include-external-cache"] if include else [])) == 0
    payload = json.loads(capsys.readouterr().out)
    if include:
        assert payload["project"] == {"dry_run": True, "result": expected}
        assert payload["external"]["dry_run"] is True
        assert payload["external"]["result"]["enforce_retention"] is False
        assert samples == [False] and fds == []
    else:
        assert payload == expected and samples == [] and fds == []
    assert old.exists() and external_old.exists() and marker.exists() and not lock.exists()


def test_marker_absent_does_not_gate_reclaim(cli):
    module, lock, marker = cli
    marker.unlink()
    assert invoke(module, "--execute") == 0
    assert not marker.exists() and lock.exists()
    assert_released(lock)


def test_project_failure_skips_external_and_keeps_marker(cli, monkeypatch, capsys):
    module, lock, marker = cli
    def fail(*a, **k):
        assert_held(lock)
        raise OSError("fixture project failure")
    monkeypatch.setattr(module, "reclaim_allowlisted", fail)
    monkeypatch.setattr(module, "ExternalCache", lambda *a, **k: pytest.fail("專案失敗不得進入外接軌"))
    assert invoke(module, "--execute", "--include-external-cache") != 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["project"]["error"]["reason"] == "fixture project failure"
    assert "SKIPPED" in payload["external"]["error"]["reason"]
    assert marker.exists()
    assert_released(lock)


@pytest.mark.parametrize("failure", ["sample", "close"])
def test_external_failure_nonzero_releases_fd_preserves_marker(cli, external, monkeypatch, capsys, failure):
    module, lock, marker = cli
    _, instances, fds, _ = external
    closed = []
    cache_type = type(instances[0])
    def close(self):
        assert_held(lock)
        closed.append(self)
        if failure == "close":
            raise OSError("fixture close failure")
    monkeypatch.setattr(cache_type, "close", close)
    if failure == "sample":
        def sample(self, **k):
            raise OSError("fixture sample failure")
        monkeypatch.setattr(cache_type, "sample", sample)
    assert invoke(module, "--execute", "--include-external-cache") != 0
    payload = json.loads(capsys.readouterr().out)
    assert "result" in payload["project"]
    assert payload["external"]["error"]["reason"] == f"fixture {failure} failure"
    assert closed == [instances[-1]]
    with pytest.raises(OSError):
        os.fstat(fds[0])
    assert marker.exists() and lock.exists()
    assert_released(lock)


def test_default_dry_run_preserves_error_semantics(cli, monkeypatch):
    module, _, _ = cli
    def fail(*a, **k):
        raise OSError("fixture read failure")
    monkeypatch.setattr(module, "reclaim_allowlisted", fail)
    with pytest.raises(OSError, match="fixture read failure"):
        invoke(module)
