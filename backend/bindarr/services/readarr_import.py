"""Move over from Readarr (the owner's moving-over standard).

Reads a Readarr, never changes it: either the running app (address + API
key, used once and never saved) or a copy of its readarr.db (opened read
only with the built-in sqlite3). Checked against Readarr's own source,
branch develop, the last code before it was archived (2025-06-27): see
the shared note bindarr-moving-over-readarr.md.

The steps, each a background job (a big Readarr holds tens of thousands
of books), with the state in memory like the folder scan:
1. read(): Readarr's authors, books, book files, quality profiles, root
   folders and tags into a Snapshot (plain data).
2. plan(): what would happen with the chosen options: authors and books
   matched to ones already in Bindarr, added, files recorded in place,
   folders added, and what can't come across and why. Nothing is saved.
3. apply(): the same plan, saved, after a backup. Safe to run twice.

Nothing searches by itself: books keep Readarr's monitored setting, but
with hold_searches (the default) the books and authors brought over get
search_hold = "readarr" and the grab sweep leaves them alone until the
person selects "Start searching for them" (release_hold).
"""

from __future__ import annotations

import contextvars
import csv
import io
import json
import logging
import os
import sqlite3
import threading
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path

import httpx
from sqlalchemy.orm import Session

from ..csvsafe import spreadsheet_cell
from ..models import Author, Book, BookStatus, Edition, LibraryFolder, MediaFormat
from . import book_status, library_folders as lf
from .dates import parse_partial_date
from .folder_scan import Index
from .matching import author_key
from ..words import tr

log = logging.getLogger(__name__)

HOLD = "readarr"
TIMEOUT = httpx.Timeout(120, connect=15)

# Readarr's quality names (src/NzbDrone.Core/Qualities/Quality.cs) to ours.
EBOOK_QUALITIES = {"EPUB": "epub", "AZW3": "azw3", "MOBI": "mobi", "PDF": "pdf"}
AUDIO_QUALITIES = {"M4B": "m4b", "MP3": "mp3", "FLAC": "flac"}
_QUALITY_IDS = {0: "Unknown Text", 1: "PDF", 2: "MOBI", 3: "EPUB", 4: "AZW3",
                10: "MP3", 11: "FLAC", 12: "M4B", 13: "Unknown Audio"}
# Readarr's "monitor new books" to ours (services/author_monitor.py).
MONITOR_NEW = {"all": "all", "none": "none", "new": "future"}


class ReadarrError(RuntimeError):
    """Readarr couldn't be read; the message says why, in plain words."""


# ---- the snapshot -----------------------------------------------------------------


@dataclass
class RFile:
    path: str
    size: int | None
    quality: str  # Readarr's name: "EPUB", "M4B", "Unknown Audio"


@dataclass
class RBook:
    rid: int
    author_rid: int
    title: str
    monitored: bool
    release_date: str | None = None
    isbn13: str | None = None
    files: list[RFile] = field(default_factory=list)


@dataclass
class RAuthor:
    rid: int
    name: str
    monitored: bool
    monitor_new: str | None = None
    path: str | None = None
    tags: list[str] = field(default_factory=list)


@dataclass
class RProfile:
    rid: int
    name: str
    order: list[str]  # Readarr quality names, best first
    cutoff: str | None


@dataclass
class RRoot:
    path: str
    name: str
    calibre: bool = False


@dataclass
class Snapshot:
    source: str  # "api" or "file"
    version: str | None
    authors: list[RAuthor]
    books: list[RBook]
    profiles: list[RProfile]
    roots: list[RRoot]

    def guess_kind(self) -> str:
        """audiobook when Readarr's files or allowed qualities are audio."""
        audio = sum(1 for b in self.books for f in b.files if f.quality in AUDIO_QUALITIES or "Audio" in f.quality)
        text = sum(1 for b in self.books for f in b.files if f.quality in EBOOK_QUALITIES or "Text" in f.quality)
        if audio or text:
            return "audiobook" if audio > text else "ebook"
        allowed = Counter(q for p in self.profiles for q in p.order)
        a = sum(n for q, n in allowed.items() if q in AUDIO_QUALITIES)
        t = sum(n for q, n in allowed.items() if q in EBOOK_QUALITIES)
        return "audiobook" if a > t else "ebook"


def _profile_items(items: list, cutoff_id) -> tuple[list[str], str | None]:
    """Readarr stores profile items worst first (its page shows them the
    other way up); groups hold qualities. Returns (allowed best first,
    cutoff quality name)."""
    allowed: list[str] = []
    cutoff = None
    for it in items or []:
        group = it.get("items") or []
        names = [((g.get("quality") or {}).get("name")) for g in group if g.get("allowed", True)] if group else \
            [(it.get("quality") or {}).get("name")]
        names = [n for n in names if n]
        if it.get("allowed"):
            allowed.extend(names)
        ident = it.get("id") if group else (it.get("quality") or {}).get("id")
        if cutoff_id is not None and ident == cutoff_id and names:
            cutoff = names[-1]
    return list(reversed(allowed)), cutoff


def _best_isbn(editions: list[dict]) -> str | None:
    picks = [e for e in editions or [] if e.get("monitored")] + list(editions or [])
    for e in picks:
        isbn = "".join(ch for ch in str(e.get("isbn13") or "") if ch.isdigit())
        if len(isbn) == 13:
            return isbn
    return None


def clean_address(url: str) -> str:
    """scheme://host[:port][/url-base] only: a ?apikey=... or user:password@
    pasted with the address is dropped, so it reaches no request, error
    message or log."""
    from urllib.parse import urlsplit, urlunsplit

    raw = url.strip()
    if not raw.startswith(("http://", "https://")):
        raw = "http://" + raw
    parts = urlsplit(raw)
    host = parts.hostname or ""
    if ":" in host:  # IPv6
        host = f"[{host}]"
    netloc = host + (f":{parts.port}" if parts.port else "")
    return urlunsplit((parts.scheme, netloc, parts.path.rstrip("/"), "", ""))


def from_api(url: str, api_key: str, progress=None) -> Snapshot:
    """Read a running Readarr through its v1 API. The key is used for these
    calls only and never saved or logged."""
    base = clean_address(url)
    headers = {"X-Api-Key": api_key.strip(), "Accept": "application/json"}
    try:
        with httpx.Client(base_url=base, headers=headers, timeout=TIMEOUT) as c:
            def get(path, **params):
                r = c.get(path, params=params or None)
                if r.status_code in (401, 403):
                    raise ReadarrError(tr("Readarr refused the API key. Copy it again from Readarr's Settings → General."))
                if r.status_code == 404:
                    raise ReadarrError(tr("Readarr didn't know {path}. Check the address (and its URL base, if it has one).", path=path))
                r.raise_for_status()
                return r.json()

            version = None
            try:
                status = get("/api/v1/system/status")
                version = status.get("version") if isinstance(status, dict) else None
            except ReadarrError:
                raise
            except Exception:  # noqa: BLE001
                pass
            authors_raw = get("/api/v1/author")
            if not isinstance(authors_raw, list):
                raise ReadarrError(tr("That address answered, but not like Readarr does."))
            books_raw = get("/api/v1/book")
            try:
                tags = {t["id"]: t.get("label") or str(t["id"]) for t in get("/api/v1/tag")}
            except ReadarrError:
                raise
            except Exception:  # noqa: BLE001
                tags = {}
            profiles_raw = get("/api/v1/qualityprofile")
            roots_raw = get("/api/v1/rootfolder")
            files_by_book: dict[int, list[RFile]] = {}
            for n, a in enumerate(authors_raw, 1):
                for f in get("/api/v1/bookfile", authorId=a["id"]):
                    q = ((f.get("quality") or {}).get("quality") or {}).get("name") or "Unknown Text"
                    files_by_book.setdefault(f.get("bookId"), []).append(RFile(f["path"], f.get("size"), q))
                if progress:
                    progress(n, len(authors_raw))
    except ReadarrError:
        raise
    except httpx.HTTPError as e:
        raise ReadarrError(tr("Couldn't reach Readarr at {address}: {reason}. "
                              "Check the address and that Bindarr can reach it.",
                              address=base, reason=e.__class__.__name__)) from e
    authors = [RAuthor(
        rid=a["id"], name=(a.get("authorName") or "").strip(), monitored=bool(a.get("monitored")),
        monitor_new=a.get("monitorNewItems"), path=a.get("path"),
        tags=[tags.get(t, str(t)) for t in a.get("tags") or []],
    ) for a in authors_raw]
    books = [RBook(
        rid=b["id"], author_rid=b.get("authorId"), title=(b.get("title") or "").strip(),
        monitored=bool(b.get("monitored")), release_date=b.get("releaseDate"),
        isbn13=_best_isbn(b.get("editions")), files=files_by_book.get(b["id"], []),
    ) for b in books_raw]
    profiles = []
    for p in profiles_raw:
        order, cutoff = _profile_items(p.get("items"), p.get("cutoff"))
        profiles.append(RProfile(p["id"], p.get("name") or f"Profile {p['id']}", order, cutoff))
    roots = [RRoot(r["path"], r.get("name") or r["path"], bool(r.get("isCalibreLibrary"))) for r in roots_raw]
    return Snapshot("api", version, authors, books, profiles, roots)


def from_db(path: Path) -> Snapshot:
    """Read a copy of readarr.db. Opened read only; nothing is written.

    readarr.db also holds Readarr's API key, its users and its download
    clients' passwords: only the tables and columns below are read (Tags,
    Authors, AuthorMetadata, Books, Editions, BookFiles, QualityProfiles and
    RootFolders' path and name), and nothing from it is logged."""
    uri = Path(path).resolve().as_uri() + "?mode=ro&immutable=1"
    try:
        conn = sqlite3.connect(uri, uri=True)
        conn.row_factory = sqlite3.Row
        conn.execute("SELECT 1 FROM Authors LIMIT 1")
    except sqlite3.DatabaseError as e:
        raise ReadarrError(tr("That file isn't a Readarr database (readarr.db).")) from e

    def rows(sql: str) -> list[sqlite3.Row]:
        try:
            return conn.execute(sql).fetchall()
        except sqlite3.DatabaseError:
            return []

    def cols(table: str) -> set[str]:
        return {r[1] for r in rows(f"PRAGMA table_info({table})")}

    def ids(raw) -> list[int]:
        try:
            v = json.loads(raw) if raw else []
            return [int(x) for x in v] if isinstance(v, list) else []
        except (ValueError, TypeError):
            return []

    try:
        tags = {r["Id"]: r["Label"] for r in rows("SELECT Id, Label FROM Tags")}
        acols = cols("Authors")
        monitor_new = ", a.MonitorNewItems AS MonitorNewItems" if "MonitorNewItems" in acols else ""
        authors_rows = rows(
            "SELECT a.Id, a.Path, a.Monitored, a.Tags, a.AuthorMetadataId, m.Name" + monitor_new +
            " FROM Authors a JOIN AuthorMetadata m ON m.Id = a.AuthorMetadataId")
        by_meta = {r["AuthorMetadataId"]: r["Id"] for r in authors_rows}
        authors = [RAuthor(
            rid=r["Id"], name=(r["Name"] or "").strip(), monitored=bool(r["Monitored"]),
            monitor_new={0: "all", 1: "none", 2: "new"}.get(r["MonitorNewItems"], r["MonitorNewItems"])
            if monitor_new else None,
            path=r["Path"], tags=[tags.get(t, str(t)) for t in ids(r["Tags"])],
        ) for r in authors_rows]
        editions: dict[int, list[dict]] = {}
        edition_book: dict[int, int] = {}
        for r in rows("SELECT Id, BookId, Isbn13, Monitored FROM Editions"):
            editions.setdefault(r["BookId"], []).append({"isbn13": r["Isbn13"], "monitored": r["Monitored"]})
            edition_book[r["Id"]] = r["BookId"]
        files: dict[int, list[RFile]] = {}
        for r in rows("SELECT EditionId, Path, Size, Quality FROM BookFiles"):
            book_id = edition_book.get(r["EditionId"])
            if book_id is None:
                continue
            try:
                q = json.loads(r["Quality"] or "{}").get("quality")
                q = _QUALITY_IDS.get(q, str(q)) if isinstance(q, int) else (q or {}).get("name", "Unknown Text")
            except (ValueError, AttributeError):
                q = "Unknown Text"
            files.setdefault(book_id, []).append(RFile(r["Path"], r["Size"], q))
        books = [RBook(
            rid=r["Id"], author_rid=by_meta.get(r["AuthorMetadataId"]), title=(r["Title"] or "").strip(),
            monitored=bool(r["Monitored"]), release_date=r["ReleaseDate"],
            isbn13=_best_isbn(editions.get(r["Id"])), files=files.get(r["Id"], []),
        ) for r in rows("SELECT Id, AuthorMetadataId, Title, Monitored, ReleaseDate FROM Books")]
        profiles = []
        for r in rows("SELECT Id, Name, Cutoff, Items FROM QualityProfiles"):
            try:
                items = json.loads(r["Items"] or "[]")
            except ValueError:
                items = []
            # The database keeps quality ids where the API gives names.
            for it in items:
                for x in [it] + list(it.get("items") or []):
                    q = x.get("quality")
                    if isinstance(q, int):
                        x["quality"] = {"id": q, "name": _QUALITY_IDS.get(q, str(q))}
            order, cutoff = _profile_items(items, r["Cutoff"])
            profiles.append(RProfile(r["Id"], r["Name"], order, cutoff))
        # Only these columns: RootFolders also keeps Readarr's Calibre login.
        calibre = ", IsCalibreLibrary" if "IsCalibreLibrary" in cols("RootFolders") else ""
        roots = [RRoot(r["Path"], r["Name"] or r["Path"], bool(r["IsCalibreLibrary"]) if calibre else False)
                 for r in rows("SELECT Path, Name" + calibre + " FROM RootFolders")]
    finally:
        conn.close()
    return Snapshot("file", None, authors, books, profiles, roots)


# ---- the plan --------------------------------------------------------------------


@dataclass
class Options:
    kind: str = "ebook"  # what this Readarr holds: ebook | audiobook
    path_from: str = ""  # Readarr's path ...
    path_to: str = ""  # ... as Bindarr sees it
    profile_id: int | None = None  # copy this quality profile; None keeps Bindarr's
    hold_searches: bool = True
    folders: bool = True  # add Readarr's root folders as library folders


@dataclass
class Plan:
    authors_new: int = 0
    authors_matched: int = 0
    books_new: int = 0
    books_matched: int = 0
    books_gain_format: int = 0
    files_recorded: int = 0
    files_known: int = 0
    folders_new: list[str] = field(default_factory=list)
    folders_known: list[str] = field(default_factory=list)
    profile: dict | None = None
    left_out: list[dict] = field(default_factory=list)  # {what, name, why}
    held: int = 0
    sample: list[dict] = field(default_factory=list)  # first books, for the preview table

    def public(self) -> dict:
        d = asdict(self)
        d["left_out_count"] = len(self.left_out)
        d["left_out"] = self.left_out[:200]
        return d


def map_path(p: str | None, o: Options) -> str | None:
    if not p:
        return p
    if o.path_from and o.path_to:
        a = o.path_from.rstrip("/\\")
        norm = p.replace("\\", "/")
        if norm == a.replace("\\", "/") or norm.startswith(a.replace("\\", "/") + "/"):
            rest = norm[len(a):].lstrip("/")
            return str(Path(o.path_to) / rest) if rest else o.path_to
    return p


def _formats(kind: str) -> dict[str, str]:
    return AUDIO_QUALITIES if kind == "audiobook" else EBOOK_QUALITIES


def _file_format(rf: RFile, path: str, kind: str) -> MediaFormat | None:
    want = MediaFormat.AUDIOBOOK if kind == "audiobook" else MediaFormat.EBOOK
    audio = rf.quality in AUDIO_QUALITIES or "Audio" in rf.quality
    if (want == MediaFormat.AUDIOBOOK) != audio:
        return None
    return want


def run(session: Session, snap: Snapshot, o: Options, *, save: bool) -> Plan:
    """Work out (and with save=True, make) every change. One code path for
    the preview and the real thing, so the preview tells the truth."""
    plan = Plan()
    fmt_kind = "audiobook" if o.kind == "audiobook" else "ebook"
    fmt = MediaFormat.AUDIOBOOK if fmt_kind == "audiobook" else MediaFormat.EBOOK
    hold = HOLD if o.hold_searches else None
    folders = lf.all_folders(session)

    # Root folders.
    for r in snap.roots:
        p = map_path(r.path, o)
        mine = lf.folder_of(p, folders) if p else None
        if mine is not None:
            plan.folders_known.append(p)
        elif not o.folders:
            plan.left_out.append({"what": tr("Root folder"), "name": r.path, "why": tr("Left out (your choice).")})
        elif not p or not os.path.isdir(p):
            plan.left_out.append({"what": tr("Root folder"), "name": r.path,
                                  "why": tr("Bindarr can't see this folder. Mount it, or set the path swap.")})
        elif any(lf._under(lf._norm(lf.path_of(f)), lf._norm(p)) for f in folders):
            plan.left_out.append({"what": tr("Root folder"), "name": r.path,
                                  "why": tr("It holds a Bindarr library folder; folders can't overlap.")})
        else:
            plan.folders_new.append(p)
            if save:
                f = LibraryFolder(name=(r.name or Path(p).name)[:128], path=p)
                session.add(f)
                session.flush()
                folders.append(f)
        if r.calibre:
            plan.left_out.append({"what": tr("Calibre link"), "name": r.path,
                                  "why": tr("Readarr's Calibre server settings aren't brought; the folder is a plain folder.")})

    # Quality profile.
    if o.profile_id is not None:
        p = next((p for p in snap.profiles if p.rid == o.profile_id), None)
        names = _formats(fmt_kind)
        order = [names[q] for q in (p.order if p else []) if q in names]
        if p and order:
            cutoff = names.get(p.cutoff) if p.cutoff in names else None
            # Saved by save_profile() after the session commits:
            # runtime_config writes on its own connection.
            plan.profile = {"kind": fmt_kind, "name": p.name, "format_order": order, "cutoff": cutoff}
        else:
            plan.left_out.append({"what": tr("Quality profile"), "name": p.name if p else str(o.profile_id),
                                  "why": tr("It allows no audiobook quality Bindarr knows.") if fmt_kind == "audiobook"
                                  else tr("It allows no ebook quality Bindarr knows.")})

    # Authors.
    by_key = {author_key(a.name): a for a in session.query(Author)}
    author_of: dict[int, Author | None] = {}
    for ra in snap.authors:
        if not ra.name:
            plan.left_out.append({"what": tr("Author"), "name": tr("Readarr author {id}", id=ra.rid), "why": tr("No name.")})
            continue
        if ra.tags:
            plan.left_out.append({"what": tr("Tags"), "name": ra.name, "why": tr("Bindarr has no tags yet: {tags}", tags=", ".join(ra.tags))})
        a = by_key.get(author_key(ra.name))
        if a is not None:
            plan.authors_matched += 1
        else:
            plan.authors_new += 1
            if save:
                a = Author(name=ra.name[:255], monitored=ra.monitored,
                           monitor_new=MONITOR_NEW.get(ra.monitor_new or "", None))
                if a.monitor_new == "future":
                    a.monitor_since = date.today()
                if hold and ra.monitored:
                    a.search_hold = hold
                folder = lf.folder_of(map_path(ra.path, o), folders)
                if folder is not None and folder.path is not None:
                    a.library_folder_id = folder.id
                session.add(a)
                session.flush()
                by_key[author_key(ra.name)] = a
        author_of[ra.rid] = a

    # Books, and their files.
    index = Index(session)
    recorded = {lf._norm(p) for (p,) in session.query(Edition.file_path).filter(Edition.file_path.isnot(None))}
    names = {x.rid: x.name for x in snap.authors}
    for rb in snap.books:
        if not rb.title or rb.author_rid not in author_of:
            plan.left_out.append({"what": tr("Book"), "name": rb.title or tr("Readarr book {id}", id=rb.rid),
                                  "why": tr("No title.") if not rb.title else tr("Its author didn't come across.")})
            continue
        a = author_of[rb.author_rid]
        author_name = a.name if a is not None else names.get(rb.author_rid)
        book_id, sure = index.find(rb.title, author_name, rb.isbn13)
        book = session.get(Book, book_id) if (book_id is not None and sure) else None
        if book is not None:
            plan.books_matched += 1
            if not getattr(book, f"want_{fmt_kind}"):
                plan.books_gain_format += 1
                if hold and book.monitored:
                    # Waits too (with its other format) until the go-ahead.
                    plan.held += 1
                if save:
                    setattr(book, f"want_{fmt_kind}", True)
                    if hold and book.monitored:
                        book.search_hold = hold
        else:
            plan.books_new += 1
            if hold and rb.monitored:
                plan.held += 1
            if len(plan.sample) < 50:
                plan.sample.append({"title": rb.title, "author": author_name, "monitored": rb.monitored,
                                    "files": len(rb.files)})
            if save:
                book = Book(
                    title=rb.title[:512], author_id=a.id if a is not None else None,
                    isbn13=rb.isbn13, published_date=parse_partial_date((rb.release_date or "")[:10] or None),
                    monitored=rb.monitored, status=BookStatus.WANTED,
                    want_ebook=fmt_kind == "ebook", want_audiobook=fmt_kind == "audiobook",
                )
                if hold and rb.monitored:
                    book.search_hold = hold
                session.add(book)
                session.flush()
                index.by_pair.setdefault((_nt(rb.title), author_key(author_name)), book.id)
                if rb.isbn13:
                    index.by_isbn.setdefault(rb.isbn13, book.id)
        for rf in rb.files:
            p = map_path(rf.path, o)
            if _file_format(rf, p or "", fmt_kind) is None:
                plan.left_out.append({"what": tr("File"), "name": rf.path,
                                      "why": tr("It's not an audiobook file (import the other kind in its own run).") if fmt_kind == "audiobook"
                                      else tr("It's not an ebook file (import the other kind in its own run).")})
                continue
            if p and lf._norm(p) in recorded:
                plan.files_known += 1
                continue
            if not p or not os.path.exists(p):
                plan.left_out.append({"what": tr("File"), "name": rf.path,
                                      "why": tr("Bindarr can't see this file. Mount its folder, or set the path swap.")})
                continue
            plan.files_recorded += 1
            recorded.add(lf._norm(p))
            if save and book is not None:
                q = _formats(fmt_kind).get(rf.quality) or Path(p).suffix.lower().lstrip(".") or None
                ed = next((e for e in book.editions if e.format == fmt and not e.file_path), None)
                if ed is None and any(e.format == fmt and e.file_path for e in book.editions):
                    plan.left_out.append({"what": tr("File"), "name": rf.path,
                                          "why": tr("Bindarr already has this book's file elsewhere; it isn't replaced.")})
                    plan.files_recorded -= 1
                    continue
                if ed is None:
                    ed = Edition(book_id=book.id, format=fmt)
                    session.add(ed)
                    book.editions.append(ed)
                ed.file_path, ed.quality, ed.size_bytes, ed.source = p, q, rf.size, "Readarr"
        if save and book is not None:
            book_status.recompute(session, book)
    return plan


def save_profile(plan: Plan) -> None:
    if plan.profile:
        from . import quality

        k = plan.profile["kind"]
        prof = quality.get_profile(k).model_copy(
            update={"format_order": plan.profile["format_order"], "cutoff": plan.profile["cutoff"]})
        quality.set_profile(k, prof)


def _nt(title: str) -> str:
    from .matching import normalize_title

    return normalize_title(title)


def left_out_csv(plan: Plan) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["What", "Name", "Why"])
    for row in plan.left_out:
        w.writerow([spreadsheet_cell(row["what"]), spreadsheet_cell(row["name"]), spreadsheet_cell(row["why"])])
    return buf.getvalue()


def release_hold(session: Session, source: str = HOLD) -> int:
    """The "tick": let Bindarr search for the books brought over."""
    n = session.query(Book).filter(Book.search_hold == source).update(
        {"search_hold": None}, synchronize_session=False)
    session.query(Author).filter(Author.search_hold == source).update(
        {"search_hold": None}, synchronize_session=False)
    return n


def held_count(session: Session, source: str = HOLD) -> int:
    return session.query(Book).filter(Book.search_hold == source).count()


# ---- background jobs ----------------------------------------------------------------


@dataclass
class State:
    phase: str = "idle"  # idle | reading | ready | saving | done | error
    progress: int = 0
    total: int = 0
    error: str | None = None
    version: str | None = None
    source: str | None = None
    found: dict | None = None
    kind_guess: str | None = None
    profiles: list[dict] | None = None
    plan: dict | None = None
    options: dict | None = None


_lock = threading.Lock()
_state = State()
_snapshot: Snapshot | None = None
_last_plan: Plan | None = None
# Tests: run jobs straight away instead of on a thread.
SYNC = False


def current() -> dict:
    return asdict(_state)


def _set(**kw) -> None:
    for k, v in kw.items():
        setattr(_state, k, v)


def _thread(fn) -> None:
    def wrapped():
        try:
            fn()
        except ReadarrError as e:
            _set(phase="error", error=str(e))
        except Exception as e:  # noqa: BLE001
            log.exception("readarr import failed")
            _set(phase="error", error=tr("Something went wrong: {reason}. The log has the details.", reason=e.__class__.__name__))

    if SYNC:
        wrapped()
    else:
        # In the language of the person who started it (words.LANGUAGE).
        ctx = contextvars.copy_context()
        threading.Thread(target=ctx.run, args=(wrapped,), name="readarr-import", daemon=True).start()


def busy() -> bool:
    return _state.phase in ("reading", "saving")


def any_busy() -> bool:
    """This move-over or another one (LazyLibrarian, Mylar3, ...) is reading
    or saving: only one writes to the library at a time."""
    from .moving_over import jobs

    return jobs.busy()


def start_read(reader) -> None:
    """reader(progress) -> Snapshot. Then a first preview with defaults."""
    global _snapshot
    with _lock:
        if any_busy():
            raise ReadarrError(tr("An import is already running."))
        _snapshot = None
        _set(phase="reading", progress=0, total=0, error=None, plan=None, found=None)

    def job():
        global _snapshot
        snap = reader(lambda n, t: _set(progress=n, total=t))
        _snapshot = snap
        kind = snap.guess_kind()
        _set(version=snap.version, source=snap.source, kind_guess=kind,
             found={"authors": len(snap.authors), "books": len(snap.books),
                    "files": sum(len(b.files) for b in snap.books), "folders": len(snap.roots),
                    "profiles": len(snap.profiles)},
             profiles=[{"id": p.rid, "name": p.name, "order": p.order, "cutoff": p.cutoff} for p in snap.profiles])
        preview(Options(kind=kind))
        _set(phase="ready")

    _thread(job)


def preview(o: Options) -> dict:
    """A plan with these options; nothing saved. Quick: no outside calls."""
    global _last_plan
    from .. import db

    if _snapshot is None:
        raise ReadarrError(tr("Read a Readarr first."))
    with db.SessionLocal() as session:
        plan = run(session, _snapshot, o, save=False)
        session.rollback()
    _last_plan = plan
    _set(plan=plan.public(), options=asdict(o))
    return plan.public()


def start_apply(o: Options) -> None:
    global _last_plan
    with _lock:
        if any_busy():
            raise ReadarrError(tr("An import is already running."))
        if _snapshot is None:
            raise ReadarrError(tr("Read a Readarr first."))
        _set(phase="saving", error=None)

    def job():
        global _last_plan
        from .. import db
        from . import backup

        backup.run_backup("before-readarr-import")
        with db.SessionLocal() as session:
            plan = run(session, _snapshot, o, save=True)
            session.commit()
        save_profile(plan)
        _last_plan = plan
        _set(phase="done", plan=plan.public(), options=asdict(o))

    _thread(job)


def last_left_out_csv() -> str | None:
    return left_out_csv(_last_plan) if _last_plan is not None else None


def reset() -> None:
    """Cancel / start again: forget what was read, and remove any uploaded
    copy still waiting."""
    global _snapshot, _last_plan, _state
    with _lock:
        if any_busy():
            raise ReadarrError(tr("An import is running."))
        _snapshot, _last_plan, _state = None, None, State()
    remove_uploads()


# ---- uploaded readarr.db copies ------------------------------------------------------

# A readarr.db copy is at most this big (a Readarr with a very large library
# stays well under it).
MAX_UPLOAD = 2 * 1024**3


def upload_dir() -> Path:
    """Where uploaded copies wait to be read: a folder of the data folder
    that backups never include (they copy the database file only), private
    to Bindarr's user where the system allows it."""
    from ..config import settings

    d = settings.data_dir / "tmp" / "moving-over"
    d.mkdir(parents=True, exist_ok=True)
    try:
        # Reviewed: 0o700 is narrower than the rule's own 0o644 (only Bindarr's user).
        # nosemgrep: python.lang.security.audit.insecure-file-permissions.insecure-file-permissions
        os.chmod(d, 0o700)
    except OSError:
        pass
    return d


def remove_uploads() -> int:
    """Delete every uploaded copy: after a run, on Cancel, and at start-up
    (in case Bindarr stopped between upload and reading)."""
    n = 0
    try:
        for p in upload_dir().glob("readarr-*"):
            try:
                p.unlink()
                n += 1
            except OSError:
                log.warning("moving over: couldn't remove an uploaded copy")
    except OSError:
        pass
    return n
