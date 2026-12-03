"""基本面 cache repository。

API 只讀本地 cache；外部 Goodinfo/MOPS 抓取流程應在離線任務中寫入 cache。
"""

from __future__ import annotations

from contextlib import contextmanager, ExitStack
import fcntl
import json
import os
import signal
import stat
import uuid
import re
from functools import lru_cache
from pathlib import Path
from typing import Any


class FundamentalRepository:
    def __init__(self, project_root: Path):
        self.project_root = project_root
        self.cache_dir = project_root / "data" / "fundamentals"

    def cache_path(self, stock_id: str) -> Path:
        safe_id = self._safe_stock_id(stock_id)
        path = (self.cache_dir / f"{safe_id}.json").resolve()
        if self.cache_dir.resolve() not in path.parents:
            raise ValueError(f"非法基本面 cache 路徑：{stock_id}")
        return path

    @lru_cache(maxsize=512)
    def load_cached(self, stock_id: str) -> dict[str, Any] | None:
        path = self.cache_path(stock_id)
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def write_cached(self, stock_id: str, payload: dict[str, Any]) -> Path:
        relative = Path("data/fundamentals") / f"{self._safe_stock_id(stock_id)}.json"
        with self.locked_output() as root_fd:
            self._publish_json(root_fd, [(relative, payload)])
        self.load_cached.cache_clear()
        return self.project_root / relative

    @contextmanager
    def locked_output(self):
        """所有基本面 writer 共用實體 output root 鎖；唯讀 API 不取鎖。"""
        root_fd = os.open(self.project_root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(root_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield root_fd
        finally:
            os.close(root_fd)

    def write_xbrl_batch(self, root_fd, payloads, summary_path, summary, before_write):
        """呼叫者須持有 locked_output；summary 與 cache 同批受控回復。"""
        entries = [(Path("data/fundamentals") / f"{self._safe_stock_id(key)}.json", value)
                   for key, value in payloads.items()]
        entries.append((Path(summary_path), summary))
        self._publish_json(root_fd, entries, before_write)
        self.load_cached.cache_clear()

    def _publish_json(self, root_fd, entries, before_write=lambda: None):
        # FD 固定根與子目錄；路徑替換不能導向新根。只處理本批 JSON。
        undo = []
        cleanup = []
        committed = False
        with ExitStack() as directories:
            parents = {Path("."): root_fd}
            try:
                seen = set()
                for relative, payload in entries:
                    if relative.is_absolute() or ".." in relative.parts or not relative.name:
                        raise ValueError("JSON 輸出須位於 output root 內")
                    if relative in seen:
                        raise ValueError("JSON 輸出路徑重複")
                    seen.add(relative)
                    before_write()
                    parent = root_fd
                    prefix = Path(".")
                    for part in relative.parent.parts:
                        prefix = prefix / part
                        if prefix not in parents:
                            with _defer_interrupts():
                                try:
                                    os.mkdir(part, mode=0o700, dir_fd=parent)
                                except FileExistsError:
                                    pass
                                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                                dir_fd=parent)
                                directories.callback(os.close, child)
                                parents[prefix] = child
                        parent = parents[prefix]
                    name = relative.name
                    data = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
                    temporary = f".{name}.part-{uuid.uuid4().hex}"
                    backup = f".{name}.old-{uuid.uuid4().hex}"
                    descriptor = None
                    try:
                        with _defer_interrupts():
                            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL
                                                 | os.O_NOFOLLOW, 0o600, dir_fd=parent)
                            cleanup.append((parent, temporary))
                        # fd 始終由 finally 關閉，避免 fdopen 前後的訊號漏關。
                        with os.fdopen(descriptor, "wb", closefd=False) as stream:
                            stream.write(data)
                            stream.flush()
                            os.fsync(stream.fileno())
                    finally:
                        if descriptor is not None:
                            os.close(descriptor)
                    before_write()
                    with _defer_interrupts():
                        try:
                            old = os.stat(name, dir_fd=parent, follow_symlinks=False)
                        except FileNotFoundError:
                            old = None
                        if old is not None:
                            if not stat.S_ISREG(old.st_mode) or old.st_nlink != 1:
                                raise ValueError("JSON 目標不是獨立普通檔")
                            os.link(name, backup, src_dir_fd=parent, dst_dir_fd=parent,
                                    follow_symlinks=False)
                            undo.append((parent, name, backup))
                        else:
                            undo.append((parent, name, None))
                        os.replace(temporary, name, src_dir_fd=parent, dst_dir_fd=parent)
                        os.fsync(parent)
                before_write()
                committed = True
            except BaseException:
                # 屏蔽後續 TERM/INT 至回復完成；失敗時不刪尚存舊版。
                with _defer_interrupts():
                    for parent, name, backup in reversed(undo):
                        if backup is None:
                            try:
                                os.unlink(name, dir_fd=parent)
                            except FileNotFoundError:
                                pass
                        else:
                            os.replace(backup, name, src_dir_fd=parent, dst_dir_fd=parent)
                            # 尚未發布時兩名稱仍為同 inode；rename 成功可能是 no-op。
                            try:
                                os.unlink(backup, dir_fd=parent)
                            except FileNotFoundError:
                                pass
                        os.fsync(parent)
                raise
            finally:
                with _defer_interrupts():
                    if committed:
                        cleanup.extend((parent, backup) for parent, _, backup in undo if backup)
                    for parent, name in cleanup:
                        try:
                            os.unlink(name, dir_fd=parent)
                        except OSError:
                            # 已發布或回復結果不因清理殘留再次翻轉。
                            pass

    def clear_cache(self) -> None:
        self.load_cached.cache_clear()

    def _safe_stock_id(self, stock_id: str) -> str:
        safe_id = str(stock_id).strip()
        if not re.fullmatch(r"[0-9A-Za-z._-]{1,20}", safe_id):
            raise ValueError(f"非法股票代號：{stock_id}")
        return safe_id


@contextmanager
def _defer_interrupts():
    """只在取得 ownership、rename 與回復臨界區延後可處理訊號。"""
    previous = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT, signal.SIGTERM})
    try:
        yield
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, previous)
