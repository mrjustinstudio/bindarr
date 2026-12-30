"""Recycle bin, like Sonarr/Radarr's "Recycling Bin" setting.

When `recycle_bin_path` is set, files Bindarr would delete (an older copy replaced
by an upgrade, or a book/edition deleted with "delete files") are moved there
instead, under "Bindarr YYYY-MM-DD/<path inside the library>", and a row is added
to the folder's `_moves_log.csv` (the same log the operator's other set-aside moves
use: when,status,from,to,gb,files,reason,original_kept_at). Nothing is ever
deleted from the recycle bin by Bindarr. With the setting empty, files are deleted
as before.
"""

from __future__ import annotations

import csv
import logging
import os
import shutil
from datetime import datetime
from pathlib import Path

from ..config import settings
from ..services import knobs

log = logging.getLogger(__name__)

LOG_NAME = "_moves_log.csv"
LOG_HEADER = ["when", "status", "from", "to", "gb", "files", "reason", "original_kept_at"]


def bin_path() -> Path | None:
    raw = knobs.get_str("recycle_bin_path").strip()
    return Path(raw) if raw else None


def _size_and_count(path: Path) -> tuple[int, int]:
    if path.is_file():
        return path.stat().st_size, 1
    total = count = 0
    for dirpath, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += (Path(dirpath) / f).stat().st_size
                count += 1
            except OSError:
                pass
    return total, count


def _relative(path: Path) -> Path:
    try:
        return path.resolve().relative_to(Path(settings.library_dir).resolve())
    except (ValueError, OSError, AttributeError):
        return Path(path.name)


def _free_name(dest: Path) -> Path:
    if not dest.exists():
        return dest
    stem, suffix = (dest.stem, dest.suffix) if dest.suffix and not dest.is_dir() else (dest.name, "")
    n = 2
    while True:
        cand = dest.with_name(f"{stem} ({n}){suffix}")
        if not cand.exists():
            return cand
        n += 1


def _copy_file_no_chmod(src: Path, dst: Path) -> None:
    # Contents and times only: no chmod, so the recycle folder's Synology ACL
    # inheritance stays intact (a chmod, as rsync/copy2 do, breaks it).
    shutil.copyfile(src, dst)
    st = src.stat()
    os.utime(dst, (st.st_atime, st.st_mtime))


def _move(src: Path, dst: Path) -> None:
    """Rename when on the same filesystem; otherwise copy (without changing
    permissions) and remove the original only after the whole copy worked."""
    try:
        os.rename(src, dst)
        return
    except OSError:
        pass
    if src.is_dir() and not src.is_symlink():
        for dirpath, dirnames, filenames in os.walk(src):
            rel = Path(dirpath).relative_to(src)
            (dst / rel).mkdir(parents=True, exist_ok=True)
            for name in filenames:
                _copy_file_no_chmod(Path(dirpath) / name, dst / rel / name)
        shutil.rmtree(src)
    else:
        _copy_file_no_chmod(src, dst)
        src.unlink()


def _log(root: Path, row: list) -> None:
    log_file = root / LOG_NAME
    new = not log_file.exists()
    with open(log_file, "a", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(LOG_HEADER)
        w.writerow(row)


def remove(path: Path | str, reason: str) -> str:
    """Recycle (or, with no recycle bin set, delete) a file or folder.
    Returns "recycled", "deleted", "kept" or "missing". Raises if the move fails, so the
    caller keeps the file rather than losing it. "kept" means it was left where it is: it
    is the library folder, holds it, or is outside it (a book 0.7.0 filed outside the
    library stays there, and Bindarr never removes it)."""
    path = Path(path)
    if not path.exists() and not path.is_symlink():
        return "missing"
    # Never the library folder itself, or a folder holding it: a bad path
    # (a book once filed at the folder's root) must not take the library.
    here = os.path.abspath(path)
    top = os.path.abspath(settings.library_dir)
    try:
        holds = os.path.commonpath([here, top]) == here
    except ValueError:  # another drive (Windows)
        holds = False
    if holds:
        log.warning("recycle: refused to remove %s; it is or holds the library folder (%s)", path, reason)
        return "kept"
    try:
        inside = os.path.commonpath([here, top]) == top
    except ValueError:  # another drive (Windows)
        inside = False
    if not inside:
        log.warning("recycle: left %s where it is; it is outside the library folder %s (%s)", path, top, reason)
        return "kept"
    root = bin_path()
    if root is None:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
        return "deleted"
    size, files = _size_and_count(path)
    dest = _free_name(root / f"Bindarr {datetime.now():%Y-%m-%d}" / _relative(path))
    dest.parent.mkdir(parents=True, exist_ok=True)
    _move(path, dest)
    try:
        _log(root, [
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "moved", str(path), str(dest),
            f"{size / 1e9:.3f}", files, f"Bindarr: {reason}", "",
        ])
    except OSError as e:
        log.warning("recycle: moved %s but could not write the log: %s", path, e)
    log.info("recycle: %s -> %s (%s)", path, dest, reason)
    return "recycled"
