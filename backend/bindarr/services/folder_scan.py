"""Scan a library folder in place (several library folders, part 2).

The scan walks a folder, records what it finds in scan_items and matches
each item against the books already in Bindarr. The admin then confirms
matches in bulk, and confirming records an Edition at the file's present
path. Nothing here ever moves, renames or deletes a file.

Built for big, messy archives (several TB, no item limit):
- It runs in a background thread, one job per folder, with progress, Stop,
  and a rescan that only looks again at new or changed files (size, time).
- Every directory listing has a time limit (LIST_SECONDS) in its own small
  thread pool. A share that stops answering ends the scan with a plain
  note; it never holds up a page or another folder.
- Links are never followed (symlinks and Windows junctions are skipped), and
  a directory seen twice (same device and inode) is skipped, so there are
  no loops and nothing outside the folder is read.
- Another library folder inside this one is skipped (it has its own scan).
- A file changed in the last STABLE_SECONDS is still being copied: it is
  left for the next scan.
- One folder of audio files is one audiobook; every ebook, comic or
  magazine file is one item.
- A book that already has this format recorded elsewhere becomes a
  "second copy": shown, never put in place of the recorded file.

"Look up the rest" searches the metadata providers for items with no match
in the library, one a second (lookup job). Manga and magazine items only
match books already in Bindarr (their providers list series, not files).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import threading
import time
from collections import Counter
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field, fields
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import func

from ..models import Author, Book, Edition, LibraryFolder, MediaFormat, ScanItem
from ..organize import epub_meta
from ..organize.library_scan import AUDIO_EXTS
from . import library_folders as lf
from .matching import author_key, folder_title, normalize_title
from ..words import tr

log = logging.getLogger(__name__)

STABLE_SECONDS = 300
LIST_SECONDS = 30.0
BATCH = 200
LOOKUP_PAUSE = 1.0

EBOOK_EXTS = {".epub", ".mobi", ".azw", ".azw3", ".kepub", ".fb2"}
COMIC_EXTS = {".cbz", ".cbr", ".cb7"}
# NAS housekeeping folders that never hold books.
SKIP_DIRS = {"@eaDir", "#recycle", "#snapshot", ".@__thumb", "@Recycle", "$RECYCLE.BIN",
             "System Volume Information", ".snapshots", "lost+found"}
LOOKUP_FORMATS = {"ebook", "audiobook", "comic"}
OPEN = ("matched", "unsure", "unmatched", "second_copy")

_stuck_lists: dict[str, threading.Thread] = {}
_stuck_lock = threading.Lock()


class ShareTimeout(RuntimeError):
    """A directory listing didn't answer within LIST_SECONDS."""


@dataclass
class Job:
    folder_id: int
    kind: str  # scan | lookup | confirm
    state: str = "running"  # running | done | stopped | failed
    found: int = 0
    new: int = 0
    settling: int = 0
    links_skipped: int = 0
    dirs: int = 0
    done: int = 0
    total: int = 0
    error: str | None = None
    started_at: str = field(default_factory=lambda: _now().isoformat())
    finished_at: str | None = None
    stop: threading.Event = field(default_factory=threading.Event, repr=False)

    def public(self) -> dict:
        return {f.name: getattr(self, f.name) for f in fields(self) if f.name != "stop"}


_jobs: dict[int, Job] = {}
_jobs_lock = threading.Lock()


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def job(folder_id: int) -> Job | None:
    return _jobs.get(folder_id)


def _begin(folder_id: int, kind: str) -> Job:
    with _jobs_lock:
        cur = _jobs.get(folder_id)
        if cur is not None and cur.state == "running":
            raise lf.FolderError("Something is already running for this folder. Wait for it or stop it.")
        j = Job(folder_id=folder_id, kind=kind)
        _jobs[folder_id] = j
        return j


def stop(folder_id: int) -> bool:
    j = _jobs.get(folder_id)
    if j is None or j.state != "running":
        return False
    j.stop.set()
    return True


def stop_all(wait_seconds: float = 30.0) -> None:
    """Ask every running job to stop after its current item, and wait for
    them (at most wait_seconds). Used before a restart or shut down."""
    running = [j for j in list(_jobs.values()) if j.state == "running"]
    for j in running:
        j.stop.set()
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline and any(j.state == "running" for j in running):
        time.sleep(0.2)


def _finish(j: Job, error: str | None = None) -> None:
    j.state = "failed" if error else ("stopped" if j.stop.is_set() else "done")
    j.error = error
    j.finished_at = _now().isoformat()


def _start_thread(j: Job, target, *args) -> Job:
    def run():
        try:
            target(j, *args)
            _finish(j)
        except ShareTimeout as e:
            _finish(j, str(e))
        except Exception as e:  # noqa: BLE001
            log.exception("library folder %s: %s failed", j.folder_id, j.kind)
            _finish(j, str(e) or e.__class__.__name__)

    threading.Thread(target=run, name=f"folder-{j.kind}-{j.folder_id}", daemon=True).start()
    return j


# ---- walking ----------------------------------------------------------------


def _list(path: str, root: str | None = None) -> list[os.DirEntry]:
    """List one directory in its own thread with a time limit. A listing
    that hangs holds only its own thread, never one healthy folders need;
    while one is stuck for a folder, that folder's scans stop at once."""
    key = lf._norm(root or path)
    with _stuck_lock:
        old = _stuck_lists.get(key)
        if old is not None and old.is_alive():
            raise ShareTimeout(_TIMEOUT.format(name=Path(path).name))
    fut: Future = Future()

    def read():
        try:
            with os.scandir(path) as it:
                fut.set_result(list(it))
        except BaseException as e:  # noqa: BLE001
            fut.set_exception(e)

    t = threading.Thread(target=read, name="folder-scan-list", daemon=True)
    t.start()
    try:
        return fut.result(timeout=LIST_SECONDS)
    except FutureTimeout as e:
        with _stuck_lock:
            _stuck_lists[key] = t
        raise ShareTimeout(_TIMEOUT.format(name=Path(path).name)) from e


_TIMEOUT = ("The folder stopped answering while reading {name}. "
            "Scan again once it's reachable; what was found so far is kept.")


def _format_for(rel_parts: tuple[str, ...], ext: str) -> str | None:
    hint = " ".join(rel_parts[:-1]).lower()
    if ext in EBOOK_EXTS:
        return "ebook"
    if ext == ".pdf":
        return "magazine" if "magazine" in hint else "ebook"
    if ext in COMIC_EXTS:
        return "manga" if "manga" in hint else "comic"
    return None


@dataclass
class Found:
    rel_path: str
    format: str
    size: int
    mtime: float


def walk(root: Path, skip_roots: set[str], j: Job):
    """Yield what's in `root`, never following links. Raises ShareTimeout."""
    stack = [str(root)]
    seen: set[tuple[int, int]] = set()
    done_books: set[str] = set()
    now = time.time()
    top = str(root)

    def under_done(path: str) -> bool:
        # A folder inside an audiobook already found belongs to it (CD 2).
        # Walks up the path (a few steps) rather than filtering the stack
        # after each audiobook, which grew with the square of the folders.
        while True:
            parent = os.path.dirname(path)
            if parent == path or len(parent) < len(top):
                return False
            if parent in done_books:
                return True
            path = parent

    while stack and not j.stop.is_set():
        d = stack.pop()
        if under_done(d):
            continue
        try:
            st = os.stat(d)
            key = (st.st_dev, st.st_ino)
            if st.st_ino and key in seen:
                continue
            seen.add(key)
        except OSError:
            continue
        try:
            entries = _list(d, str(root))
        except OSError:
            continue  # unreadable subfolder (permissions): skip it, carry on
        j.dirs += 1
        files: list[os.DirEntry] = []
        for e in entries:
            try:
                if e.is_symlink() or (hasattr(e, "is_junction") and e.is_junction()):
                    j.links_skipped += 1
                    continue
                if e.is_dir(follow_symlinks=False):
                    if e.name in SKIP_DIRS or e.name.startswith(".") or lf._norm(e.path) in skip_roots:
                        continue
                    stack.append(e.path)
                elif e.is_file(follow_symlinks=False):
                    files.append(e)
            except OSError:
                continue
        rel_dir = os.path.relpath(d, root)
        rel_dir_parts = () if rel_dir == "." else Path(rel_dir).parts
        audio = [f for f in files if os.path.splitext(f.name)[1].lower() in AUDIO_EXTS]
        if audio and rel_dir_parts and _DISC.match(rel_dir_parts[-1]) and len(rel_dir_parts) > 1:
            # "Title/CD 1": the book is the folder above, with all its discs.
            d = os.path.dirname(d)
            rel_dir_parts = rel_dir_parts[:-1]
            rel_dir = os.path.join(*rel_dir_parts)
            if d in done_books:
                audio = []
            else:
                audio = list(_audio_below(d, j))
        if audio and rel_dir_parts:
            # One folder of audio files is one audiobook; its subfolders
            # (CD 1, CD 2) belong to it.
            done_books.add(d)
            stats = [_stat(f) for f in audio]
            stats = [s for s in stats if s is not None]
            if stats:
                newest = max(s.st_mtime for s in stats)
                if now - newest < STABLE_SECONDS:
                    j.settling += 1
                else:
                    yield Found(Path(rel_dir).as_posix(), "audiobook", sum(s.st_size for s in stats), newest)
        for f in files:
            ext = os.path.splitext(f.name)[1].lower()
            fmt = _format_for(rel_dir_parts + (f.name,), ext)
            if fmt is None:
                continue
            s = _stat(f)
            if s is None:
                continue
            if now - s.st_mtime < STABLE_SECONDS:
                j.settling += 1
                continue
            rel = f.name if not rel_dir_parts else Path(rel_dir, f.name).as_posix()
            yield Found(rel, fmt, s.st_size, s.st_mtime)


_DISC = re.compile(r"^(cd|disc|disk|part)\s*\d+$", re.IGNORECASE)


def _audio_below(top: str, j: Job):
    """Audio files in `top` and its subfolders, never following links."""
    stack = [top]
    while stack:
        d = stack.pop()
        for e in _list(d, top):
            try:
                if e.is_symlink() or (hasattr(e, "is_junction") and e.is_junction()):
                    continue
                if e.is_dir(follow_symlinks=False):
                    stack.append(e.path)
                elif os.path.splitext(e.name)[1].lower() in AUDIO_EXTS:
                    yield e
            except OSError:
                continue


def _stat(e: os.DirEntry):
    try:
        return e.stat(follow_symlinks=False)
    except OSError:
        return None


# ---- guessing and matching ----------------------------------------------------

_BRACKETS = re.compile(r"[\[(][^\])]*[\])]")
_SPACES = re.compile(r"[\s_.]+")


def _clean(name: str) -> str:
    return _SPACES.sub(" ", _BRACKETS.sub(" ", name)).strip(" -")


# Folder names that sort files rather than name a person.
_NOT_AUTHORS = {
    "books", "book", "ebooks", "ebook", "e-books", "e-book", "audiobooks", "audiobook",
    "audio books", "audio", "comics", "comic", "manga", "magazines", "magazine", "library",
    "media", "downloads", "download", "unsorted", "misc", "other", "others", "new", "epub",
    "epubs", "pdf", "pdfs", "mobi", "azw3", "cbz", "fiction", "nonfiction", "non-fiction",
    "calibre library", "kindle", "completed", "complete", "english", "archive", "to sort",
}


def guess(rel_path: str, fmt: str, root: Path) -> tuple[str, str | None, str | None]:
    """(title, author, isbn13) from the file itself (EPUB) or its path."""
    parts = Path(rel_path).parts
    if fmt == "ebook" and rel_path.lower().endswith(".epub"):
        meta = epub_meta.read(root / rel_path)
        if meta is not None and meta.title:
            isbn = sorted(meta.isbns)[0] if meta.isbns else None
            return meta.title, (meta.authors[0] if meta.authors else None), isbn
    stem = parts[-1] if fmt == "audiobook" else os.path.splitext(parts[-1])[0]
    stem = _clean(stem)
    # The author is the first folder that isn't a kind or holding folder:
    # "Ebooks/Author/Book.pdf" and "Unsorted/Audiobooks/Author/Title/".
    folders = parts[:-1]
    author = next((_clean(f) for f in folders if f.strip().lower() not in _NOT_AUTHORS), None)
    title = stem
    if " - " in stem:
        left, right = (s.strip() for s in stem.split(" - ", 1))
        if author and author_key(left) == author_key(author):
            title = right
        elif author and author_key(right) == author_key(author):
            title = left
        elif not author:
            author, title = left, right
        else:
            title = right if normalize_title(left) == normalize_title(author) else stem
    # "Author/Title/Title.epub" or "Author/Series/Book 2 - Title"
    return folder_title(title) or title, author, None


class Index:
    """Books in Bindarr by ISBN, by (title, author) and by title alone."""

    def __init__(self, session) -> None:
        self.by_isbn: dict[str, int] = {}
        self.by_pair: dict[tuple[str, str], int] = {}
        self.by_title: dict[str, list[int]] = {}
        rows = session.query(Book.id, Book.title, Book.isbn13, Author.name).outerjoin(
            Author, Book.author_id == Author.id)
        for book_id, title, isbn, author in rows:
            if isbn:
                self.by_isbn.setdefault(isbn, book_id)
            t = normalize_title(title)
            if t:
                self.by_pair.setdefault((t, author_key(author)), book_id)
                self.by_title.setdefault(t, []).append(book_id)

    def find(self, title: str | None, author: str | None, isbn: str | None) -> tuple[int | None, bool]:
        """(book id, sure)."""
        if isbn and isbn in self.by_isbn:
            return self.by_isbn[isbn], True
        t = normalize_title(title)
        if not t:
            return None, False
        if author and (t, author_key(author)) in self.by_pair:
            return self.by_pair[(t, author_key(author))], True
        ids = self.by_title.get(t) or []
        return (ids[0], False) if len(ids) == 1 else (None, False)


def _recorded(session) -> tuple[dict[str, int], dict[tuple[int, str], str]]:
    """Paths already recorded (normalized) -> book id, and (book, format) ->
    the recorded path."""
    by_path: dict[str, int] = {}
    by_book: dict[tuple[int, str], str] = {}
    for book_id, fmt, path in session.query(Edition.book_id, Edition.format, Edition.file_path).filter(
            Edition.file_path.isnot(None)):
        by_path[lf._norm(path)] = book_id
        by_book[(book_id, fmt.value if isinstance(fmt, MediaFormat) else str(fmt))] = path
    return by_path, by_book


_KEEP = object()


def verdict(v: dict, root: Path, index: Index, by_path: dict, by_book: dict, *, rematch=True):
    """(status, book_id, note) for an item's values, from the library as it
    is now; note is _KEEP when it stays as it was. Pure: the scan uses it to
    skip rows whose answer hasn't changed without loading them."""
    status, book_id, note = v["status"], v["book_id"], _KEEP
    abs_path = lf._norm(root / v["rel_path"])
    if abs_path in by_path:
        return "known", by_path[abs_path], None
    if rematch and book_id is None:
        book_id, sure = index.find(v["guess_title"], v["guess_author"], v["isbn13"])
        if book_id is not None:
            status = "matched" if sure else "unsure"
        elif v["candidate"]:
            status = "unsure"
        else:
            status = "unmatched"
    if book_id is not None:
        elsewhere = by_book.get((book_id, v["format"]))
        if elsewhere and lf._norm(elsewhere) != abs_path:
            status = "second_copy"
            note = f"This book's {v['format']} is already recorded at {elsewhere}."
        elif status == "second_copy":
            status, note = "matched", None
    return status, book_id, note


_VALUES = ("rel_path", "format", "status", "book_id", "guess_title", "guess_author", "isbn13", "candidate")


def judge(item: ScanItem, root: Path, index: Index, by_path: dict, by_book: dict, *, rematch=True) -> None:
    """Set an item's status (and book) from the library as it is now."""
    status, book_id, note = verdict({k: getattr(item, k) for k in _VALUES}, root, index, by_path, by_book,
                                    rematch=rematch)
    item.status, item.book_id = status, book_id
    if note is not _KEEP:
        item.note = note


# ---- the scan job ----------------------------------------------------------------


def start_scan(folder_id: int) -> Job:
    from .. import db

    with db.SessionLocal() as session:
        folder = session.get(LibraryFolder, folder_id)
        if folder is None:
            raise lf.FolderError(tr("There's no library folder {folder_id}.", folder_id=folder_id))
        if not lf.online(folder, session):
            raise lf.FolderError(tr("“{name}” can't be reached right now, so it can't be scanned.", name=folder.name))
    return _start_thread(_begin(folder_id, "scan"), _scan)


def _scan(j: Job) -> None:
    from .. import db

    with db.SessionLocal() as session:
        folders = lf.all_folders(session)
        session.commit()  # folder 1 may have just been made: no write held during the walk
        folder = next(f for f in folders if f.id == j.folder_id)
        root = lf.path_of(folder)
        skip = {lf._norm(lf.path_of(f)) for f in folders if f.id != folder.id}
        folder_id = folder.id
        # Small tuples, not rows: a 10 TB archive can hold hundreds of
        # thousands of items. Rows are loaded only to change them, and the
        # session is emptied after each batch.
        existing = {rel: (i, size, mtime, status) for i, rel, size, mtime, status in session.query(
            ScanItem.id, ScanItem.rel_path, ScanItem.size_bytes, ScanItem.mtime, ScanItem.status,
        ).filter(ScanItem.folder_id == folder_id)}
        index = Index(session)
        by_path, by_book = _recorded(session)
        seen: set[str] = set()
        pending = 0
        for found in walk(root, skip, j):
            j.found += 1
            seen.add(found.rel_path)
            old = existing.get(found.rel_path)
            if old is not None and old[1] == found.size and old[2] == found.mtime:
                continue  # unchanged on disk; matched again below
            if old is None:
                row = ScanItem(folder_id=folder_id, rel_path=found.rel_path)
                session.add(row)
                j.new += 1
            else:
                row = session.get(ScanItem, old[0])
                if row.status == "confirmed":
                    row.size_bytes, row.mtime = found.size, found.mtime
                    pending += 1
                    continue
            row.format, row.size_bytes, row.mtime = found.format, found.size, found.mtime
            if row.status != "ignored":
                row.guess_title, row.guess_author, row.isbn13 = guess(found.rel_path, found.format, root)
                row.book_id, row.candidate, row.note = None, None, None
                judge(row, root, index, by_path, by_book)
            pending += 1
            if pending >= BATCH:
                session.commit()
                session.expunge_all()
                pending = 0
        if not j.stop.is_set():
            # Gone since the last scan, and never recorded: forget them.
            gone = [v[0] for rel, v in existing.items() if rel not in seen and v[3] != "confirmed"]
            del existing, seen
            for i in range(0, len(gone), 500):
                session.query(ScanItem).filter(ScanItem.id.in_(gone[i:i + 500])).delete(synchronize_session=False)
            session.get(LibraryFolder, folder_id).last_scan_items = j.found
            session.commit()
            _rematch(session, folder_id, root, index, by_path, by_book)
        session.commit()


def _rematch(session, folder_id: int, root: Path, index: Index, by_path: dict, by_book: dict) -> None:
    """Match the folder's open items again against the library as it is now
    (a book added since, an edition removed). Streams the rows and writes
    only the ones whose answer changed, so memory stays small."""
    changes = []
    q = session.query(ScanItem.id, *[getattr(ScanItem, k) for k in _VALUES]).filter(
        ScanItem.folder_id == folder_id, ScanItem.status.in_(OPEN + ("known",)),
    ).execution_options(yield_per=2000)
    for r in q:
        v = dict(zip(_VALUES, r[1:]))
        v["candidate"] = bool(v["candidate"])
        before = (v["status"], v["book_id"])
        if v["status"] in ("unmatched", "known") and not v["candidate"]:
            v["book_id"] = None
        status, book_id, note = verdict(v, root, index, by_path, by_book, rematch=v["book_id"] is None)
        if (status, book_id) != before or (note is not _KEEP and status in ("second_copy", "known")):
            changes.append((r[0], status, book_id, note))
    for n, (item_id, status, book_id, note) in enumerate(changes, 1):
        values = {"status": status, "book_id": book_id}
        if note is not _KEEP:
            values["note"] = note
        session.query(ScanItem).filter(ScanItem.id == item_id).update(values, synchronize_session=False)
        if n % BATCH == 0:
            session.commit()
    session.commit()


# ---- look up the rest ------------------------------------------------------------


def start_lookup(folder_id: int) -> Job:
    return _start_thread(_begin(folder_id, "lookup"), _lookup)


def _lookup(j: Job) -> None:
    from .. import db
    from .import_lists import ListEntry, find_candidate

    with db.SessionLocal() as session:
        folder = session.get(LibraryFolder, j.folder_id)
        root = lf.path_of(folder)
        ids = [i for (i,) in session.query(ScanItem.id).filter(
            ScanItem.folder_id == j.folder_id, ScanItem.status == "unmatched",
            ScanItem.format.in_(LOOKUP_FORMATS), ScanItem.candidate.is_(None))]
        j.total = len(ids)
        index = Index(session)
        by_path, by_book = _recorded(session)
        for item_id in ids:
            if j.stop.is_set():
                break
            item = session.get(ScanItem, item_id)
            try:
                cand = asyncio.run(find_candidate(
                    ListEntry(key="", title=item.guess_title or "", author=item.guess_author,
                              isbn13=item.isbn13), item.format))
            except Exception:  # noqa: BLE001
                log.warning("scan lookup failed for %s", item.rel_path, exc_info=True)
                cand = None
            if cand is not None:
                book_id, _sure = index.find(cand.title, (cand.authors or [None])[0], cand.isbn13)
                if book_id is not None:
                    item.book_id = book_id
                else:
                    item.candidate = cand.model_dump_json()
                item.status = "unsure"
                item.note = "Found by look-up; check it before confirming."
                judge(item, root, index, by_path, by_book, rematch=False)
            j.done += 1
            session.commit()
            time.sleep(LOOKUP_PAUSE)


# ---- confirm, ignore, assign -----------------------------------------------------


def _select(session, folder_id: int, ids: list[int] | None, status: str | None):
    q = session.query(ScanItem).filter(ScanItem.folder_id == folder_id)
    if ids is not None:
        q = q.filter(ScanItem.id.in_(ids))
    elif status in OPEN:
        q = q.filter(ScanItem.status == status)
    else:
        raise lf.FolderError("Choose the items, or a whole group.")
    return q


def start_confirm(folder_id: int, ids: list[int] | None, status: str | None, monitored: bool) -> Job:
    if status is not None and status not in ("matched", "unsure"):
        raise lf.FolderError("Only matches can be confirmed.")
    return _start_thread(_begin(folder_id, "confirm"), _confirm, ids, status, monitored)


def _confirm(j: Job, ids, status, monitored: bool) -> None:
    from .. import db

    with db.SessionLocal() as session:
        folder = session.get(LibraryFolder, j.folder_id)
        root = lf.path_of(folder)
        item_ids = [i.id for i in _select(session, j.folder_id, ids, status).filter(
            ScanItem.status.in_(("matched", "unsure")))]
        j.total = len(item_ids)
        for n, item_id in enumerate(item_ids, 1):
            if j.stop.is_set():
                break
            confirm_one(session, session.get(ScanItem, item_id), root, monitored)
            j.done = n
            if n % 50 == 0:
                session.commit()
        session.commit()


def confirm_one(session, item: ScanItem, root: Path, monitored: bool) -> bool:
    """Record one item where it is. True when an Edition was recorded."""
    from ..api import _library
    from ..metadata.base import BookCandidate
    from . import book_status

    path = root / item.rel_path
    if not path.exists():
        item.note = "The file is gone; scan again."
        return False
    fmt = MediaFormat(item.format)
    book = session.get(Book, item.book_id) if item.book_id else None
    if book is None and item.candidate:
        cand = BookCandidate.model_validate_json(item.candidate)
        newest = session.query(func.max(Book.id)).scalar() or 0
        book = _library.add_book(session, item.format, _library.CandidateIn(**cand.model_dump()))
        if book.id > newest:
            # Books a scan adds are monitored only when the admin chose that:
            # by default a big archive starts no searches. A book add_book
            # found already in Bindarr keeps its own setting.
            book.monitored = monitored
    if book is None:
        return False
    setattr(book, f"want_{fmt.value}", True)
    edition = next((e for e in book.editions if e.format == fmt), None)
    if edition is not None and edition.file_path and lf._norm(edition.file_path) != lf._norm(path):
        if Path(edition.file_path).exists() or lf.state(session).offline_path(edition.file_path):
            item.book_id = book.id
            item.status = "second_copy"
            item.note = f"This book's {fmt.value} is already recorded at {edition.file_path}."
            return False
    if edition is None:
        edition = Edition(book_id=book.id, format=fmt)
        session.add(edition)
        book.editions.append(edition)
    edition.file_path = str(path)
    edition.size_bytes = item.size_bytes
    edition.quality = _quality(path, fmt)
    edition.source = "Library scan"
    edition.downloaded_at = datetime.fromtimestamp(item.mtime) if item.mtime else None
    item.book_id = book.id
    item.status = "confirmed"
    item.note = None
    book_status.recompute(session, book)
    return True


def _quality(path: Path, fmt: MediaFormat) -> str:
    if fmt == MediaFormat.AUDIOBOOK:
        exts = Counter(p.suffix.lower().lstrip(".") for p in path.rglob("*") if p.suffix.lower() in AUDIO_EXTS)
        return exts.most_common(1)[0][0] if exts else "audiobook"
    return path.suffix.lower().lstrip(".")


def ignore(session, folder_id: int, ids: list[int] | None, status: str | None) -> int:
    n = 0
    for item in _select(session, folder_id, ids, status).filter(ScanItem.status.in_(OPEN)):
        item.status = "ignored"
        n += 1
    session.commit()
    return n


def assign(session, folder_id: int, ids: list[int], book_id: int | None) -> int:
    """"This is…": point items at a book (or, with None, back to a fresh match)."""
    folder = session.get(LibraryFolder, folder_id)
    root = lf.path_of(folder)
    if book_id is not None and session.get(Book, book_id) is None:
        raise lf.FolderError(tr("There's no book {book_id}.", book_id=book_id))
    index = Index(session)
    by_path, by_book = _recorded(session)
    n = 0
    for item in _select(session, folder_id, ids, None).filter(ScanItem.status != "confirmed"):
        item.candidate, item.note = None, None
        item.book_id = book_id
        item.status = "matched" if book_id is not None else "unmatched"
        judge(item, root, index, by_path, by_book, rematch=book_id is None)
        n += 1
    session.commit()
    return n


def counts(session, folder_id: int) -> dict[str, int]:
    rows = session.query(ScanItem.status, func.count()).filter(ScanItem.folder_id == folder_id).group_by(
        ScanItem.status)
    out = {s: 0 for s in (*OPEN, "confirmed", "ignored", "known")}
    out.update({s: n for s, n in rows})
    return out


def item_dict(item: ScanItem, books: dict[int, Book]) -> dict:
    book = books.get(item.book_id) if item.book_id else None
    cand = None
    if item.candidate:
        try:
            c = json.loads(item.candidate)
            cand = {"title": c.get("title"), "authors": c.get("authors") or [], "provider": c.get("provider"),
                    "cover_url": c.get("cover_url")}
        except ValueError:
            cand = None
    return {
        "id": item.id, "rel_path": item.rel_path, "format": item.format, "size_bytes": item.size_bytes,
        "status": item.status, "guess_title": item.guess_title, "guess_author": item.guess_author,
        "book": ({"id": book.id, "title": book.title, "author": book.author.name if book.author else None}
                 if book else None),
        "candidate": cand, "note": item.note,
    }
