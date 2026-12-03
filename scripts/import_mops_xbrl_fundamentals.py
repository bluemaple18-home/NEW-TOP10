"""MOPS 季度匯入：大型原始 ZIP 預設外接，小型基本面 cache 留在專案。"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import signal
import stat
import sys

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.data.fundamental_repository import FundamentalRepository
from app.fundamentals.mops_xbrl import (
    build_cache_payload, completed_periods, download_xbrl_zip, parse_xbrl_zip,
)
from scripts.storage_validation.boundary import (
    core_module, external_paths, lexical_path, owned_validation_paths,
)

MAX_DOWNLOAD_BYTES = 256 * 1024**2
MAX_DIRECTORY_BYTES = 4 * 1024**3
MAX_DIRECTORY_FILES = 64
DEFAULT_DATA_SUBDIR = Path("Projects/TOP10-data/fundamental_xbrl")


def default_download_directory() -> Path:
    """沿既有機器設定取卷；缺設定不回退到內建。"""
    env = core_module("cache_tool").load_environment(dict(os.environ))
    return Path(env["AI_CORE_CACHE_VOLUME"]) / DEFAULT_DATA_SUBDIR


@contextmanager
def download_directory(path: Path):
    """沿既有卷 gate 准入，FD 固定實體目錄；同一匯入根只允許一個 writer。"""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with external_paths(path, reserve_bytes=MAX_DOWNLOAD_BYTES) as cache:
        volume_fd = os.open(cache.volume, flags)
        directory_fd = os.dup(volume_fd)
        try:
            volume_identity = os.fstat(volume_fd)
            if volume_identity.st_dev != cache.device:
                raise ValueError("XBRL 外接卷在准入後變動")
            for part in path.relative_to(cache.volume).parts:
                try:
                    child = os.open(part, flags, dir_fd=directory_fd)
                except FileNotFoundError:
                    os.mkdir(part, mode=0o700, dir_fd=directory_fd)
                    os.fsync(directory_fd)
                    child = os.open(part, flags, dir_fd=directory_fd)
                os.close(directory_fd)
                directory_fd = child
                if os.fstat(directory_fd).st_dev != cache.device:
                    raise ValueError("XBRL 目錄跨越外接卷")
            fcntl.flock(directory_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            identity = os.fstat(directory_fd)

            def check(extra_bytes: int = 0) -> None:
                current_volume = cache.volume.lstat()
                if (current_volume.st_dev, current_volume.st_ino) != (
                        volume_identity.st_dev, volume_identity.st_ino):
                    raise ValueError("XBRL 外接卷已卸載或被替換")
                lexical_path(path, cache.volume, cache.device)
                current = path.lstat()
                if (current.st_dev, current.st_ino) != (identity.st_dev, identity.st_ino):
                    raise ValueError("XBRL 目錄已替換")
                total = count = 0
                for name in os.listdir(directory_fd):
                    info = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                        raise ValueError("XBRL 目錄含非普通檔或硬連結；保留原件並停止")
                    total += info.st_size
                    count += 1
                if total + extra_bytes > MAX_DIRECTORY_BYTES or count > MAX_DIRECTORY_FILES:
                    raise ValueError("XBRL 目錄超過 4 GiB／64 檔預算；不自動刪歷史")
                capacity = os.fstatvfs(directory_fd)
                free = capacity.f_bavail * capacity.f_frsize
                reserve = max(20 * 1024**3, capacity.f_blocks * capacity.f_frsize // 10)
                if free - extra_bytes < reserve:
                    raise ValueError("XBRL 外接卷剩餘容量不足")

            check()
            yield directory_fd, check
        finally:
            os.close(directory_fd)
            os.close(volume_fd)


def _stock_universe(features_path: Path) -> set[str]:
    if not features_path.exists():
        raise FileNotFoundError(f"找不到 features：{features_path}")
    features = pd.read_parquet(features_path, columns=["stock_id"])
    return set(features["stock_id"].astype(str).str.strip().unique())


def _run(args: argparse.Namespace) -> int:
    periods = completed_periods(args.start_period, args.end_period)
    if len(periods) > 32:
        raise ValueError("單次 XBRL 匯入最多 32 季；請縮小期間")
    download_root = Path(args.download_dir).expanduser() if args.download_dir else default_download_directory()
    output_root = PROJECT_ROOT
    if args.output_root:
        output_root = Path(args.output_root)
        owned_validation_paths(output_root)
    summary_relative = Path(args.summary_path)
    if summary_relative.is_absolute() or ".." in summary_relative.parts:
        raise ValueError("summary-path 必須位於 output root 內")
    universe = _stock_universe(PROJECT_ROOT / args.features_path)
    records: dict[str, list[dict]] = {}
    period_results = []
    repository = FundamentalRepository(output_root)
    with repository.locked_output() as output_fd, download_directory(download_root) as (directory_fd, check):
        for period in periods:
            check()
            zip_path = download_xbrl_zip(
                period, download_root, directory_fd=directory_fd,
                before_write=check, max_download_bytes=MAX_DOWNLOAD_BYTES, offline=args.offline,
            )
            descriptor = os.open(zip_path.name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory_fd)
            with os.fdopen(descriptor, "rb") as stream:
                parsed = parse_xbrl_zip(stream, universe=universe)
            check()
            for stock_id, metric in parsed.items():
                records.setdefault(stock_id, []).append(metric)
            period_results.append({"period": period, "zip_path": str(zip_path), "matched_stocks": len(parsed)})
            print(f"MOPS_XBRL_PERIOD period={period} matched={len(parsed)}")

        covered = len(records)
        summary = {
            "source": "MOPS XBRL", "periods": periods,
            "universe_stocks": len(universe), "covered_stocks": covered,
            "coverage": round(covered / len(universe), 4) if universe else 0.0,
            "period_results": period_results, "availability_policy": "statutory_conservative",
            "revision_limit": "官方整批檔可能反映後續更補正版本，不是逐版本歷史快照。",
        }
        if summary["coverage"] < 0.8:
            raise ValueError("XBRL 覆蓋不足 80%；不寫入基本面 cache")
        check()
        payloads = {stock_id: build_cache_payload(stock_id, metrics=metrics, source_periods=periods)
                    for stock_id, metrics in records.items()}
        repository.write_xbrl_batch(output_fd, payloads, summary_relative, summary, check)
        summary_path = output_root / summary_relative
    print(f"MOPS_XBRL_IMPORT covered={covered}/{len(universe)} coverage={summary['coverage']:.2%} summary={summary_path}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Import MOPS quarterly XBRL fundamentals")
    parser.add_argument("--start-period", default="2024Q4")
    parser.add_argument("--end-period", default="2026Q1")
    parser.add_argument("--features-path", default="data/clean/features.parquet")
    parser.add_argument("--download-dir", default=None, help="預設使用已驗證外接卷的 Projects/TOP10-data/fundamental_xbrl；不得回寫內建")
    parser.add_argument("--summary-path", default="artifacts/mops_xbrl_import_summary.json")
    parser.add_argument("--output-root", help="僅供既有 lifecycle 管理的隔離驗證輸出")
    parser.add_argument("--offline", action="store_true", help="只重用有效 ZIP；缺檔拒絕，不下載")
    args = parser.parse_args()
    def interrupted(_signum, _frame):
        raise InterruptedError("XBRL 匯入已中斷；保留既有資料")
    previous = signal.signal(signal.SIGTERM, interrupted)
    try:
        return _run(args)
    finally:
        signal.signal(signal.SIGTERM, previous)


if __name__ == "__main__":
    raise SystemExit(main())
