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
from types import SimpleNamespace

from ..config import settings
from ..csvsafe import spreadsheet_row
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


def _folders() -> list:
    """The library folders, read fresh (several library folders). When the
    database can't be read (locked, early start, tests without one) it is
    folder 1 alone, at BINDARR_LIBRARY_DIR, so the checks in remove() never
    fall away: a bad path is still kept."""
    try:
        from .. import db
        from ..services import library_folders

        with db.SessionLocal() as session:
            folders = library_folders.all_folders(session)
            session.commit()
            for f in folders:
                session.expunge(f)
            if folders:
                return folders
    except Exception as e:
        log.warning("recycle: couldn't read the library folders (%s); using %s alone", e, settings.library_dir)
    return [SimpleNamespace(id=1, name="Library", path=None, read_only=False)]


def _relative(path: Path, folder=None) -> Path:
    """The path inside its library folder, kept under the dated recycle
    folder so a file's place is easy to see."""
    from ..services import library_folders

    root = library_folders.path_of(folder) if folder is not None else Path(settings.library_dir)
    for here, top in ((path.absolute(), Path(root).absolute()), (path.resolve(), Path(root).resolve())):
        try:
            return here.relative_to(top)
        except (ValueError, OSError):
            continue
    return Path(path.name)


def _forms(path) -> tuple[str, str]:
    """A path as written and with links resolved, both in the case Windows
    compares (normcase), so a library folder that is a link, a stored path
    that is the real one, and different capitals all match."""
    written = os.path.normcase(os.path.abspath(str(path)))
    try:
        real = os.path.normcase(os.path.realpath(str(path)))
    except (OSError, ValueError):
        real = written
    return written, real


def _within(path: str, top: str) -> bool:
    """`path` is `top` or inside it (both in the same form)."""
    try:
        return os.path.commonpath([path, top]) == top
    except ValueError:  # another drive (Windows), or relative and absolute
        return False


def _is_link(path: Path) -> bool:
    """A symlink or a Windows junction. Not every reparse point: OneDrive and
    deduplicated files carry that mark too, and they are ordinary books."""
    isjunction = getattr(os.path, "isjunction", None)  # Python 3.12+
    return path.is_symlink() or bool(isjunction and isjunction(path))


def _remove_link(path: Path) -> None:
    """Remove the link itself, never what it points to."""
    try:
        os.unlink(path)
    except OSError:
        os.rmdir(path)  # a junction, or a link to a folder on Windows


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
        w.writerow(spreadsheet_row(row))


def remove(path: Path | str, reason: str) -> str:
    """Recycle (or, with no recycle bin set, delete) a file or folder.
    Returns "recycled", "deleted", "missing", or "kept" when it was left where it
    is: in a read-only library folder, outside every library folder (a book 0.7.0
    filed outside stays there), or a library folder or a folder holding one. Raises
    if the move fails, so the caller keeps the file rather than losing it."""
    path = Path(path)
    from ..services import library_folders

    folders = _folders()
    here = _forms(path)
    tops = [(f, _forms(library_folders.path_of(f))) for f in folders]
    # The deepest folder holding it, as written or with both sides resolved.
    homes = [(len(top[0]), f) for f, top in tops if _within(here[0], top[0]) or _within(here[1], top[1])]
    where = max(homes, key=lambda h: h[0])[1] if homes else None
    if where is not None and where.read_only:
        log.info("recycle: left %s alone; its folder %s is read-only (%s)", path, where.name, reason)
        return "kept"
    if not path.exists() and not path.is_symlink():
        return "missing"
    if where is None:
        log.warning("recycle: left %s where it is; it is in no library folder (%s)", path, reason)
        return "kept"
    # Never a library folder itself, or a folder holding one: a bad path
    # (a book once filed at its folder's root) must not take the library.
    for f, top in tops:
        if _within(top[0], here[0]) or _within(top[1], here[1]):
            log.warning("recycle: refused to remove %s; it is or holds the library folder %s (%s)",
                        path, f.path, reason)
            return "kept"
    if _is_link(path):
        # A linked author or book folder: the files it points to may be
        # anywhere (another drive), so only the link goes.
        _remove_link(path)
        log.info("recycle: removed the link %s, not what it points to (%s)", path, reason)
        return "deleted"
    root = bin_path()
    if root is None:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
        return "deleted"
    size, files = _size_and_count(path)
    dest = _free_name(root / f"Bindarr {datetime.now():%Y-%m-%d}" / _relative(path, where))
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
