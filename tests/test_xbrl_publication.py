"""由外接 lifecycle 提供 tmp_path；驗證受控回復及共同 writer 邊界。"""

import argparse
from contextlib import contextmanager
from io import BytesIO
import json
import os
from pathlib import Path
import signal
import sys
import threading
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from app.data.fundamental_repository import FundamentalRepository
from app.fundamentals import mops_xbrl as download
from scripts import import_mops_xbrl_fundamentals as importer


def interrupt_main_thread():
    """在 ownership 臨界區送真實 TERM，避免 libedit 吞掉程序級 pending signal。"""
    assert threading.current_thread() is threading.main_thread()
    assert signal.SIGTERM in signal.pthread_sigmask(signal.SIG_BLOCK, set())
    signal.pthread_kill(threading.get_ident(), signal.SIGTERM)
    assert signal.SIGTERM in signal.sigpending()


@pytest.fixture
def publication(tmp_path, monkeypatch):
    output = tmp_path / "output"
    output.mkdir()
    raw = tmp_path / "raw"
    raw.mkdir()
    stream = BytesIO()
    with ZipFile(stream, "w") as archive:
        archive.writestr("sample.txt", "bounded-input")
    zip_path = raw / "tifrs-2026Q2.zip"
    zip_path.write_bytes(stream.getvalue())
    repository = FundamentalRepository(output)
    repository.write_cached("1101", {"batch": "old", "stock": "1101"})
    repository.write_cached("1102", {"batch": "old", "stock": "1102"})
    summary = output / "artifacts/summary.json"
    summary.parent.mkdir()
    summary.write_text('{"batch": "old"}', encoding="utf-8")
    originals = {path.relative_to(output): path.read_bytes() for path in output.rglob("*.json")}
    @contextmanager
    def gate(*paths, reserve_bytes=0):
        yield SimpleNamespace(volume=tmp_path, device=tmp_path.stat().st_dev)
    monkeypatch.setattr(importer, "external_paths", gate)
    monkeypatch.setattr(importer, "owned_validation_paths", lambda *args: None)
    monkeypatch.setattr(importer, "_stock_universe", lambda path: {"1101", "1102", "1103"})
    monkeypatch.setattr(importer, "parse_xbrl_zip", lambda *args, **kwargs: {
        "1101": {"new": 1}, "1102": {"new": 2}, "1103": {"new": 3}})
    monkeypatch.setattr(importer, "build_cache_payload", lambda stock_id, **kwargs: {
        "batch": "new", "stock": stock_id})
    args = argparse.Namespace(start_period="2026Q2", end_period="2026Q2", download_dir=str(raw),
                              output_root=str(output), summary_path="artifacts/summary.json",
                              features_path="unused", offline=True)
    return SimpleNamespace(output=output, raw=raw, zip_path=zip_path, args=args,
                           originals=originals, raw_bytes=zip_path.read_bytes(), repository=repository)


def assert_restored(case):
    assert {p.relative_to(case.output): p.read_bytes() for p in case.output.rglob("*.json")} == case.originals
    for path in case.output.rglob("*.json"):
        assert json.loads(path.read_text())["batch"] == "old"
        assert path.stat().st_nlink == 1
    assert not list(case.output.rglob(".*.old-*"))
    assert not list(case.output.rglob(".*.part-*"))
    assert case.zip_path.read_bytes() == case.raw_bytes
    assert list(case.raw.iterdir()) == [case.zip_path]


@pytest.mark.parametrize("target", ["1101.json", "1103.json", "summary.json"])
def test_sigterm_after_publish_restores_old_batch(publication, monkeypatch, target):
    case = publication
    replace = os.replace
    fired = False
    def interrupt(source, destination, **kwargs):
        nonlocal fired
        result = replace(source, destination, **kwargs)
        if ".part-" in str(source) and destination == target and not fired:
            fired = True
            interrupt_main_thread()
        return result
    monkeypatch.setattr(os, "replace", interrupt)
    monkeypatch.setattr(sys, "argv", ["import", "--start-period", "2026Q2", "--end-period", "2026Q2",
                                     "--download-dir", str(case.raw), "--output-root", str(case.output),
                                     "--summary-path", "artifacts/summary.json", "--offline"])
    with pytest.raises(InterruptedError):
        importer.main()
    assert fired
    assert_restored(case)
    # 回復後共同鎖已釋放，原 API 可繼續寫入。
    case.repository.write_cached("1101", {"batch": "retry"})


def test_summary_failure_restores_every_cache_and_preserves_raw(publication, monkeypatch):
    replace = os.replace
    def fail_summary(source, destination, **kwargs):
        if ".part-" in str(source) and destination == "summary.json":
            raise OSError("summary publish failed")
        return replace(source, destination, **kwargs)
    monkeypatch.setattr(os, "replace", fail_summary)
    with pytest.raises(OSError, match="summary publish"):
        importer._run(publication.args)
    assert_restored(publication)
    monkeypatch.setattr(os, "replace", replace)
    assert importer._run(publication.args) == 0
    assert json.loads((publication.output / "artifacts/summary.json").read_text())["coverage"] == 1.0
    for path in publication.output.rglob("*.json"):
        assert path.stat().st_nlink == 1
    assert not list(publication.output.rglob(".*.old-*"))
    assert not list(publication.output.rglob(".*.part-*"))
    assert publication.zip_path.read_bytes() == publication.raw_bytes


def test_staging_failure_keeps_old_json_valid(publication, monkeypatch):
    fsync = os.fsync
    fired = False
    def fail_once(fd):
        nonlocal fired
        if not fired:
            fired = True
            raise OSError("staging interrupted")
        return fsync(fd)
    monkeypatch.setattr(os, "fsync", fail_once)
    with pytest.raises(OSError, match="staging interrupted"):
        importer._run(publication.args)
    assert fired
    assert_restored(publication)


def test_replacement_is_same_directory_and_readers_see_valid_json(publication, monkeypatch):
    replace = os.replace
    observed = []
    def observe(source, destination, **kwargs):
        if ".part-" in str(source):
            assert kwargs["src_dir_fd"] == kwargs["dst_dir_fd"]
            try:
                fd = os.open(destination, os.O_RDONLY, dir_fd=kwargs["dst_dir_fd"])
            except FileNotFoundError:
                pass
            else:
                with os.fdopen(fd, "r") as stream:
                    assert json.load(stream)["batch"] == "old"
            observed.append(destination)
        return replace(source, destination, **kwargs)
    monkeypatch.setattr(os, "replace", observe)
    assert importer._run(publication.args) == 0
    assert observed == ["1101.json", "1102.json", "1103.json", "summary.json"]
    assert publication.zip_path.read_bytes() == publication.raw_bytes
    assert not list(publication.output.rglob(".*.old-*"))


def test_other_repository_writer_stops_but_reader_continues(publication):
    other = FundamentalRepository(publication.output)
    with publication.repository.locked_output():
        assert other.load_cached("1101")["batch"] == "old"
        with pytest.raises(BlockingIOError):
            other.write_cached("1101", {"batch": "forbidden"})
        with pytest.raises(BlockingIOError):
            publication.repository.write_cached("1102", {"batch": "forbidden"})
    assert_restored(publication)


def test_different_download_roots_same_output_refused(publication, monkeypatch):
    case = publication
    second_raw = case.raw.with_name("raw-second")
    second_raw.mkdir()
    (second_raw / case.zip_path.name).write_bytes(case.raw_bytes)
    second_args = argparse.Namespace(**{**vars(case.args), "download_dir": str(second_raw)})
    parse = importer.parse_xbrl_zip
    checked = False
    def competing_import(*args, **kwargs):
        nonlocal checked
        with pytest.raises(BlockingIOError):
            importer._run(second_args)
        checked = True
        return parse(*args, **kwargs)
    monkeypatch.setattr(importer, "parse_xbrl_zip", competing_import)
    assert importer._run(case.args) == 0
    assert checked


def test_output_root_swap_is_fd_bound(publication, monkeypatch):
    case = publication
    moved = case.output.with_name("original-output")
    parse = importer.parse_xbrl_zip
    def swap(*args, **kwargs):
        case.output.rename(moved)
        case.output.mkdir()
        (case.output / "sentinel").write_text("unrelated", encoding="utf-8")
        return parse(*args, **kwargs)
    monkeypatch.setattr(importer, "parse_xbrl_zip", swap)
    assert importer._run(case.args) == 0
    assert [p.name for p in case.output.iterdir()] == ["sentinel"]
    assert json.loads((moved / "data/fundamentals/1101.json").read_text())["batch"] == "new"


def test_symlink_output_child_cannot_redirect(publication, tmp_path):
    case = publication
    outside = tmp_path / "foreign"
    outside.mkdir()
    (case.output / "artifacts/summary.json").unlink()
    (case.output / "artifacts").rmdir()
    (case.output / "artifacts").symlink_to(outside, target_is_directory=True)
    with pytest.raises(OSError):
        importer._run(case.args)
    assert list(outside.iterdir()) == []
    for relative, data in case.originals.items():
        if relative.parts[0] == "data":
            assert (case.output / relative).read_bytes() == data
    assert not (case.output / "data/fundamentals/1103.json").exists()


def test_reused_zip_crc_failure_preserves_original(publication, monkeypatch):
    case = publication
    corrupt = case.raw_bytes.replace(b"bounded-input", b"damaged-input")
    assert corrupt != case.raw_bytes
    case.zip_path.write_bytes(corrupt)
    monkeypatch.setattr(download.requests, "get", lambda *args, **kwargs: pytest.fail("離線不得下載"))
    with importer.download_directory(case.raw) as (fd, check):
        with pytest.raises(FileNotFoundError):
            download.download_xbrl_zip("2026Q2", case.raw, directory_fd=fd, before_write=check, offline=True)
    assert case.zip_path.read_bytes() == corrupt
    assert list(case.raw.iterdir()) == [case.zip_path]


def test_sigterm_between_temp_open_and_ownership_cleans_download(publication, monkeypatch):
    case = publication
    real_open = os.open
    fired = False
    def interrupt_open(path, flags, *args, **kwargs):
        nonlocal fired
        descriptor = real_open(path, flags, *args, **kwargs)
        if ".part-" in str(path) and not fired:
            fired = True
            interrupt_main_thread()
        return descriptor
    monkeypatch.setattr(os, "open", interrupt_open)
    monkeypatch.setattr(download.requests, "get", lambda *args, **kwargs: SimpleNamespace(
        raise_for_status=lambda: None, iter_content=lambda **kwargs: iter([case.raw_bytes]), close=lambda: None))
    def interrupted(signum, frame):
        raise InterruptedError("signal ownership window")
    previous = signal.signal(signal.SIGTERM, interrupted)
    try:
        with importer.download_directory(case.raw) as (fd, check):
            with pytest.raises(InterruptedError):
                download.download_xbrl_zip("2026Q3", case.raw, directory_fd=fd, before_write=check)
    finally:
        signal.signal(signal.SIGTERM, previous)
    assert fired
    assert_restored(case)


def test_sigterm_between_cache_temp_open_and_ownership_preserves_old(publication, monkeypatch):
    case = publication
    real_open = os.open
    fired = False
    def interrupt_open(path, flags, *args, **kwargs):
        nonlocal fired
        descriptor = real_open(path, flags, *args, **kwargs)
        if ".part-" in str(path) and not fired:
            fired = True
            interrupt_main_thread()
        return descriptor
    monkeypatch.setattr(os, "open", interrupt_open)
    monkeypatch.setattr(sys, "argv", ["import", "--start-period", "2026Q2", "--end-period", "2026Q2",
                                     "--download-dir", str(case.raw), "--output-root", str(case.output),
                                     "--summary-path", "artifacts/summary.json", "--offline"])
    with pytest.raises(InterruptedError):
        importer.main()
    assert fired
    assert_restored(case)
