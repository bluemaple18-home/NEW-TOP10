"""XBRL 原始檔外接入口：缺卷、容量、半途失敗及 writer 競爭。"""

from contextlib import contextmanager
from io import BytesIO
import os
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from app.fundamentals import mops_xbrl as download
from scripts import import_mops_xbrl_fundamentals as importer


def archive_bytes() -> bytes:
    stream = BytesIO()
    with ZipFile(stream, "w") as archive:
        archive.writestr("sample.txt", "bounded-input")
    return stream.getvalue()


def response(monkeypatch, chunks):
    state = {"closed": False}
    def close():
        state["closed"] = True
    monkeypatch.setattr(download.requests, "get", lambda *args, **kwargs: SimpleNamespace(
        raise_for_status=lambda: None, iter_content=lambda **kwargs: iter(chunks), close=close,
    ))
    return state


@pytest.fixture
def volume(tmp_path, monkeypatch):
    root = tmp_path / "volume"
    root.mkdir()
    @contextmanager
    def gate(*paths, reserve_bytes=0):
        for path in paths:
            importer.lexical_path(path, root, root.stat().st_dev)
        yield SimpleNamespace(volume=root, device=root.stat().st_dev)
    monkeypatch.setattr(importer, "external_paths", gate)
    return root


def test_default_uses_machine_external_volume_not_project(monkeypatch):
    monkeypatch.setattr(importer, "core_module", lambda name: SimpleNamespace(
        load_environment=lambda env: {"AI_CORE_CACHE_VOLUME": "/Volumes/VibeCode"}))
    assert importer.default_download_directory() == Path("/Volumes/VibeCode/Projects/TOP10-data/fundamental_xbrl")


def test_missing_volume_stops_before_any_directory_or_network(tmp_path, monkeypatch):
    @contextmanager
    def missing(*args, **kwargs):
        raise ValueError("missing volume")
        yield
    monkeypatch.setattr(importer, "external_paths", missing)
    target = tmp_path / "missing" / "downloads"
    with pytest.raises(ValueError, match="missing volume"), importer.download_directory(target):
        pytest.fail("不得進入 writer")
    assert not target.exists()


def test_override_cannot_fallback_to_internal(volume, tmp_path):
    with pytest.raises(ValueError), importer.download_directory(tmp_path / "internal"):
        pytest.fail("不得接受內建 fallback")
    assert not (tmp_path / "internal").exists()


def test_symlink_target_refused_before_write(volume, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (volume / "link").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError), importer.download_directory(volume / "link" / "downloads"):
        pytest.fail("不得寫入 symlink")
    assert list(outside.iterdir()) == []


def test_single_writer_lock(volume):
    target = volume / "downloads"
    with importer.download_directory(target):
        with pytest.raises(BlockingIOError), importer.download_directory(target):
            pytest.fail("不得並行寫入同一資料根")


def test_new_quarter_and_existing_reuse_are_external(volume, monkeypatch):
    data = archive_bytes()
    state = response(monkeypatch, [data])
    target = volume / "downloads"
    with importer.download_directory(target) as (fd, check):
        out = download.download_xbrl_zip("2026Q2", target, directory_fd=fd, before_write=check)
        assert out.read_bytes() == data
        monkeypatch.setattr(download.requests, "get", lambda *args, **kwargs: pytest.fail("有效檔不得再下載"))
        assert download.download_xbrl_zip("2026Q2", target, directory_fd=fd, before_write=check, offline=True) == out
    assert state["closed"]
    assert [x.name for x in target.iterdir()] == ["tifrs-2026Q2.zip"]


def test_oversize_download_leaves_no_final_or_partial(volume, monkeypatch):
    state = response(monkeypatch, [b"a" * 5, b"b" * 5])
    target = volume / "downloads"
    with importer.download_directory(target) as (fd, check):
        with pytest.raises(ValueError, match="單檔上限"):
            download.download_xbrl_zip("2026Q2", target, directory_fd=fd, before_write=check, max_download_bytes=8)
    assert list(target.iterdir()) == [] and state["closed"]


def test_interrupted_transfer_preserves_old_and_cleans_owned_partial(volume, monkeypatch):
    def chunks():
        yield b"partial"
        raise InterruptedError("stopped")
    state = response(monkeypatch, chunks())
    target = volume / "downloads"
    with importer.download_directory(target) as (fd, check):
        old = target / "tifrs-2026Q2.zip"
        old.write_bytes(b"invalid-old-but-preserve")
        with pytest.raises(InterruptedError):
            download.download_xbrl_zip("2026Q2", target, directory_fd=fd, before_write=check)
        assert old.read_bytes() == b"invalid-old-but-preserve"
    assert len(list(target.iterdir())) == 1 and state["closed"]


def test_directory_swap_does_not_redirect_write(volume, monkeypatch):
    target = volume / "downloads"
    def chunks():
        target.rename(volume / "original")
        target.mkdir()
        yield archive_bytes()
    response(monkeypatch, chunks())
    with importer.download_directory(target) as (fd, check):
        with pytest.raises(ValueError, match="已替換"):
            download.download_xbrl_zip("2026Q2", target, directory_fd=fd, before_write=check)
    assert list(target.iterdir()) == []
    assert list((volume / "original").iterdir()) == []


def test_offline_missing_does_not_download(volume, monkeypatch):
    monkeypatch.setattr(download.requests, "get", lambda *args, **kwargs: pytest.fail("離線不得下載"))
    target = volume / "downloads"
    with importer.download_directory(target) as (fd, check), pytest.raises(FileNotFoundError):
        download.download_xbrl_zip("2026Q2", target, directory_fd=fd, before_write=check, offline=True)
    assert list(target.iterdir()) == []


def test_directory_budget_stops_without_deleting_history(volume, monkeypatch):
    target = volume / "downloads"
    with importer.download_directory(target) as (fd, check):
        old = target / "history.zip"
        old.write_bytes(b"12345")
        monkeypatch.setattr(importer, "MAX_DIRECTORY_BYTES", 4)
        with pytest.raises(ValueError, match="預算"):
            check()
        assert old.read_bytes() == b"12345"
