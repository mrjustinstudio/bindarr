"""Several library folders (Radarr's root folders).

Folder 1 is the install's own library folder. Its path is None in the
database and follows BINDARR_LIBRARY_DIR (or <data>/library), as before, so
an install that never adds a folder works exactly as it always has.

Where a new file goes, first match wins (target_for): the book's own
choice, its series (series, manga series and magazine titles are all
Series rows), its author, the default for its kind (setting
library_folder_<kind>), then folder 1. A read-only or unknown choice is
skipped. Changing a choice never moves files that are already there.

An edition's folder comes from its file path (folder_of): the folder with
the longest path the file sits under. No edition row records it.

A folder is offline when its path can't be listed, or is empty although
its last scan found items there (an unmounted share often shows as an
empty folder). While a folder is offline its books are not missing: the
audit, the clean-up and the rescan leave them alone, and imports aimed at
it wait (OfflineFolder).
"""

from __future__ import annotations

import logging
import os
import shutil
import threading
import time
from concurrent.futures import Future, wait
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, object_session

from .. import runtime_config
from ..config import settings
from ..models import Book, Edition, LibraryFolder, MediaFormat
from ..words import tr

log = logging.getLogger(__name__)

KINDS = tuple(f.value for f in MediaFormat)
DEFAULT_KEY = "library_folder_{kind}"
MAIN_ID = 1


class OfflineFolder(RuntimeError):
    """The folder a file should go to can't be reached right now."""


class FolderError(ValueError):
    """A folder choice or change that can't be made; the message says why."""


def path_of(folder: LibraryFolder) -> Path:
    return Path(folder.path) if folder.path else Path(settings.library_dir)


def ensure_main(session: Session) -> LibraryFolder:
    """Folder 1, made if it isn't there (a new install skips the migration)."""
    main = session.get(LibraryFolder, MAIN_ID)
    if main is None:
        main = LibraryFolder(id=MAIN_ID, name="Library", path=None, read_only=False)
        session.add(main)
        session.flush()
    return main


def all_folders(session: Session) -> list[LibraryFolder]:
    ensure_main(session)
    return list(session.scalars(select(LibraryFolder).order_by(LibraryFolder.id)))


def _norm(path: Path | str) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _under(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def folder_of(path: str | Path | None, folders: list[LibraryFolder]) -> LibraryFolder | None:
    """The folder `path` sits in (the deepest one, if folders nest)."""
    if not path:
        return None
    p = _norm(path)
    best: tuple[int, LibraryFolder] | None = None
    for f in folders:
        root = _norm(path_of(f))
        if _under(p, root) and (best is None or len(root) > best[0]):
            best = (len(root), f)
    return best[1] if best else None


def has_files(session: Session, folder: LibraryFolder) -> bool:
    """True when this folder is known to hold books: a scan found items,
    or an edition's file is recorded under it."""
    if folder.last_scan_items:
        return True
    root = str(path_of(folder)).rstrip("/\\")
    hit = session.scalar(
        select(Edition.id).where(
            (Edition.file_path == root) | Edition.file_path.startswith(root + "/", autoescape=True) | Edition.file_path.startswith(root + "\\", autoescape=True)
        ).limit(1)
    )
    return hit is not None


# A share whose server is off can make a plain stat or listing hang for a
# long time (a hard CIFS/NFS mount). Probes run in their own threads with
# a short wait, so no caller (the watcher, the Status page) ever blocks on
# one; a probe that doesn't answer in time counts as offline, and while it
# is still stuck no second one is started for the same path.
PROBE_SECONDS = 3.0
_stuck: dict[str, Future] = {}
_stuck_lock = threading.Lock()


PROBE_FRESH = 10.0
_recent: dict[str, tuple[float, object]] = {}


def _submit(root: Path, fn) -> tuple[str, Future | None]:
    """Start a probe unless one for this path is still running."""
    key = f"{fn.__name__}:{_norm(root)}"
    with _stuck_lock:
        fut = _stuck.get(key)
        if fut is not None and not fut.done():
            return key, None  # still stuck from before: don't pile up
        fut = Future()
        _stuck[key] = fut

    def run():
        try:
            fut.set_result(fn(root))
        except BaseException as e:  # noqa: BLE001
            fut.set_exception(e)

    # Its own thread: a hung share holds only its own probe, never a shared
    # pool that healthy folders wait behind. At most one per path and kind.
    threading.Thread(target=run, name="folder-probe", daemon=True).start()
    return key, fut


def _probe(root: Path, fn, default):
    key = f"{fn.__name__}:{_norm(root)}"
    hit = _recent.get(key)
    if hit is not None and time.monotonic() - hit[0] < PROBE_FRESH:
        return hit[1]
    key, fut = _submit(root, fn)
    if fut is None:
        return default
    try:
        value = fut.result(timeout=PROBE_SECONDS)
    except FutureTimeout:
        log.warning("library folder %s doesn't answer; treating it as offline", root)
        return default
    except Exception:  # noqa: BLE001
        return default
    _recent[key] = (time.monotonic(), value)
    return value


def warm(folders: list[LibraryFolder]) -> None:
    """Probe every folder at once, waiting PROBE_SECONDS in all (not per
    folder), so a page listing several folders never waits on them one by
    one. The answers are kept PROBE_FRESH seconds for _probe."""
    started = []
    for f in folders:
        for fn in (_lists_something, _usage):
            key, fut = _submit(path_of(f), fn)
            if fut is not None:
                started.append((key, fut))
    if not started:
        return
    wait([fut for _, fut in started], timeout=PROBE_SECONDS)
    now = time.monotonic()
    for key, fut in started:
        if fut.done() and fut.exception() is None:
            _recent[key] = (now, fut.result())


def _lists_something(root: Path) -> bool | None:
    """True: has entries. False: empty. None: can't be listed."""
    try:
        with os.scandir(root) as it:
            return next(it, None) is not None
    except OSError:
        return None


def _usage(root: Path):
    try:
        u = shutil.disk_usage(root)
    except OSError:
        return None, None
    return u.free, u.total


def online(folder: LibraryFolder, session: Session | None = None) -> bool:
    """False when a folder known to hold books can't be listed, shows
    empty (an unmounted share) or doesn't answer in time. A folder with
    nothing in it yet counts as online: Bindarr makes it on the first import."""
    root = path_of(folder)
    seen = _probe(root, _lists_something, "hung")
    if seen is True:
        return True
    if seen == "hung":
        return False
    if session is None:
        return not folder.last_scan_items
    return not has_files(session, folder)


def space(folder: LibraryFolder) -> tuple[int | None, int | None]:
    """(free, total) bytes, or (None, None) when the folder can't be read."""
    return _probe(path_of(folder), _usage, (None, None))


@dataclass
class FolderState:
    """Which folders are offline, worked out once per sweep."""

    folders: list[LibraryFolder]
    offline_ids: set[int]

    def offline_path(self, path: str | Path | None) -> bool:
        f = folder_of(path, self.folders)
        return f is not None and f.id in self.offline_ids

    def read_only_path(self, path: str | Path | None) -> bool:
        f = folder_of(path, self.folders)
        return f is not None and f.read_only


def state(session: Session) -> FolderState:
    folders = all_folders(session)
    warm(folders)
    return FolderState(folders, {f.id for f in folders if not online(f, session)})


# ---- where new files go ----------------------------------------------------


def default_id(kind: str) -> int | None:
    raw = runtime_config.get(DEFAULT_KEY.format(kind=kind))
    try:
        return int(raw) if raw not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _usable(session: Session, folder_id: int | None) -> LibraryFolder | None:
    if not folder_id:
        return None
    f = session.get(LibraryFolder, folder_id)
    return f if f is not None and not f.read_only else None


def target_for(session: Session, book: Book, fmt: MediaFormat | str) -> LibraryFolder:
    kind = fmt.value if isinstance(fmt, MediaFormat) else str(fmt)
    for choice in (
        book.library_folder_id,
        book.series.library_folder_id if book.series_id and book.series else None,
        book.author.library_folder_id if book.author_id and book.author else None,
        default_id(kind),
    ):
        f = _usable(session, choice)
        if f is not None:
            return f
    return ensure_main(session)


def target_dir(book: Book, fmt: MediaFormat | str) -> Path:
    """The library folder a new file of this book goes into. Without a
    session (a book that isn't saved) that's folder 1."""
    session = object_session(book)
    if session is None:
        return Path(settings.library_dir)
    return path_of(target_for(session, book, fmt))


def rename_base(session: Session, path: str | Path) -> Path | None:
    """Rename keeps a file in its own library folder: that folder's path
    (None for a file outside every folder: it goes to the book's folder).
    Raises FolderError for a read-only folder."""
    f = folder_of(path, all_folders(session))
    if f is None:
        return None
    if f.read_only:
        raise FolderError(tr("“{name}” is read-only, so Bindarr doesn't rename files there.", name=f.name))
    return path_of(f)


def check_writable(session: Session, folder_id: int | None) -> LibraryFolder | None:
    """For a choice sent by the UI or Requestarr: None clears the choice;
    otherwise the folder must exist and not be read-only."""
    if folder_id in (None, 0):
        return None
    f = session.get(LibraryFolder, folder_id)
    if f is None:
        raise FolderError(tr("There's no library folder {folder_id}.", folder_id=folder_id))
    if f.read_only:
        raise FolderError(tr("“{name}” is read-only, so Bindarr can't put new files there.", name=f.name))
    return f


def effective_default(session: Session, kind: str) -> int:
    """The folder a new file of this kind goes to when nothing more
    specific is chosen."""
    f = _usable(session, default_id(kind))
    return f.id if f is not None else MAIN_ID


def set_choice(session: Session, obj, data: dict) -> None:
    """Apply `library_folder_id` from a request body (a PATCH's set fields
    or an add) to a book, series or author. Raises FolderError (answered
    400) for an unknown or read-only folder."""
    if "library_folder_id" not in data:
        return
    f = check_writable(session, data["library_folder_id"])
    obj.library_folder_id = f.id if f is not None else None


def as_dict(folder: LibraryFolder, *, admin: bool, session: Session) -> dict:
    """The answer for GET /api/library-folders. A User gets no paths."""
    out = {"id": folder.id, "name": folder.name, "online": online(folder, session)}
    if not admin:
        return out
    free, total = space(folder)
    out.update(
        path=str(path_of(folder)),
        from_env=folder.path is None,
        read_only=bool(folder.read_only),
        free_bytes=free,
        total_bytes=total,
        default_for=[k for k in KINDS if effective_default(session, k) == folder.id],
        last_scan_items=folder.last_scan_items,
    )
    return out
