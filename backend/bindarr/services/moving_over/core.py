"""The snapshot every reader fills, and run(): the one place that writes.

run(save=False) is the preview, run(save=True) the real thing, by the same
code, so the preview tells the truth. Safe to run twice: authors match by
name, comic runs by their ComicVine id (else name), issues by ComicVine id
(else number), magazines by title and issue date, books by ISBN or title and
author, files by path.
"""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy.orm import Session

from ...models import Author, Book, BookStatus, Edition, LibraryFolder, MediaFormat, Series
from ...words import tr
from .. import book_status, library_folders as lf, magazines, serial_names
from ..dates import parse_partial_date
from ..folder_scan import Index
from ..matching import author_key, normalize_title
from ..sweep import COMICVINE, COMICVINE_PER_SWEEP
from .safety import inside, swap

FORMATS = {
    "ebook": MediaFormat.EBOOK,
    "audiobook": MediaFormat.AUDIOBOOK,
    "comic": MediaFormat.COMIC,
    "magazine": MediaFormat.MAGAZINE,
}
# The discovery sweep refreshes at most COMICVINE_PER_SWEEP ComicVine runs
# each time (ComicVine allows about 200 calls an hour); runs brought over
# start spread over SPREAD_HOURS (one sweep, by default) per hundred.
SPREAD_HOURS = 6


@dataclass
class MFile:
    path: str
    fmt: str  # ebook | audiobook | comic | magazine
    size: int | None = None
    quality: str | None = None  # "epub", "m4b", "cbz" ...


@dataclass
class MAuthor:
    key: str
    name: str
    monitored: bool = False


@dataclass
class MSeries:
    key: str
    name: str
    kind: str  # comic | magazine | book (a book series, with its author)
    monitored: bool = False
    author_key: str | None = None
    comicvine_id: str | None = None
    publisher: str | None = None
    year: int | None = None


@dataclass
class MBook:
    key: str
    title: str
    author_key: str | None = None
    series_key: str | None = None
    position: float | None = None
    issue: str | None = None  # a magazine issue's date, "2024-05"
    comicvine_id: str | None = None
    isbn13: str | None = None
    date: str | None = None
    description: str | None = None
    monitored: bool = False
    wants: set[str] = field(default_factory=set)
    files: list[MFile] = field(default_factory=list)


@dataclass
class Snapshot:
    app: str  # "LazyLibrarian"
    hold: str  # search_hold value: "lazylibrarian"
    source: str  # "api" | "file"
    version: str | None
    authors: list[MAuthor] = field(default_factory=list)
    series: list[MSeries] = field(default_factory=list)
    books: list[MBook] = field(default_factory=list)
    roots: list[str] = field(default_factory=list)  # the app's own library folders
    left_out: list[dict] = field(default_factory=list)  # found while reading
    extra_csv: list[dict] = field(default_factory=list)  # e.g. story arcs in reading order


@dataclass
class Options:
    path_from: str = ""  # the app's folder ...
    path_to: str = ""  # ... as Bindarr sees it (also the folder files must be in)
    hold_searches: bool = True
    folders: bool = True  # add the app's folders as library folders
    read_only_folders: bool = False  # Calibre's folder: Bindarr never writes into it
    follow_authors: bool = True  # Calibre: off by default


@dataclass
class Plan:
    authors_new: int = 0
    authors_matched: int = 0
    series_new: int = 0
    series_matched: int = 0
    comicvine_series: int = 0
    books_new: int = 0
    books_matched: int = 0
    books_gain_format: int = 0
    files_recorded: int = 0
    files_known: int = 0
    folders_new: list[str] = field(default_factory=list)
    folders_known: list[str] = field(default_factory=list)
    left_out: list[dict] = field(default_factory=list)  # {what, name, why}
    held: int = 0
    follow_authors: int = 0  # how many authors "Follow these authors" means
    sample: list[dict] = field(default_factory=list)

    def public(self) -> dict:
        d = asdict(self)
        d["left_out_count"] = len(self.left_out)
        d["left_out"] = self.left_out[:200]
        if self.comicvine_series:
            d["comicvine_hours"] = max(1, -(-self.comicvine_series // COMICVINE_PER_SWEEP)) * SPREAD_HOURS
        return d


def _out(plan: Plan, what: str, name: str, why: str) -> None:
    plan.left_out.append({"what": what, "name": name, "why": why})


def _roots(o: Options, folders: list[LibraryFolder]) -> list[str]:
    """Where files may be: the folder the person chose, else the library
    folders Bindarr already has."""
    if o.path_to:
        return [o.path_to]
    return [lf.path_of(f) for f in folders if lf.path_of(f)]


def run(session: Session, snap: Snapshot, o: Options, *, save: bool) -> Plan:  # noqa: C901
    plan = Plan(left_out=list(snap.left_out))
    hold = snap.hold if o.hold_searches else None
    folders = lf.all_folders(session)

    # The app's folders.
    for root in snap.roots:
        p = swap(root, o.path_from, o.path_to)
        mine = lf.folder_of(p, folders) if p else None
        if mine is not None:
            plan.folders_known.append(p)
            if save and o.read_only_folders and not mine.read_only and lf._norm(lf.path_of(mine)) == lf._norm(p):
                mine.read_only = True
        elif not o.folders:
            _out(plan, tr("Folder"), root, tr("Left out (your choice)."))
        elif not p or not os.path.isdir(p):
            _out(plan, tr("Folder"), root, tr("Bindarr can't see this folder. Mount it, or set the path swap."))
        elif any(lf._under(lf._norm(lf.path_of(f)), lf._norm(p)) for f in folders if lf.path_of(f)):
            _out(plan, tr("Folder"), root, tr("It holds a Bindarr library folder; folders can't overlap."))
        else:
            plan.folders_new.append(p)
            if save:
                f = LibraryFolder(name=(Path(p).name or p)[:128], path=p, read_only=o.read_only_folders)
                session.add(f)
                session.flush()
                folders.append(f)
    roots = _roots(o, folders) + [p for p in plan.folders_new]

    # Authors.
    by_key = {author_key(a.name): a for a in session.query(Author)}
    author_of: dict[str, Author | None] = {}
    names: dict[str, str] = {}
    follow = o.follow_authors
    for ma in snap.authors:
        if not ma.name.strip():
            _out(plan, tr("Author"), ma.key, tr("No name."))
            continue
        names[ma.key] = ma.name
        a = by_key.get(author_key(ma.name))
        if a is not None:
            plan.authors_matched += 1
        else:
            plan.authors_new += 1
            if ma.monitored:
                plan.follow_authors += 1  # what "Follow these authors" means, ticked or not
            if save:
                a = Author(name=ma.name.strip()[:255], monitored=bool(follow and ma.monitored))
                if hold and a.monitored:
                    a.search_hold = hold
                session.add(a)
                session.flush()
                by_key[author_key(ma.name)] = a
        author_of[ma.key] = a

    # Comic runs and magazine titles.
    series_of: dict[str, Series | None] = {}
    start = datetime.now()
    for n, ms in enumerate(snap.series):
        s = None
        if ms.kind == "comic" and ms.comicvine_id:
            s = (session.query(Series)
                 .filter(Series.metadata_provider == COMICVINE, Series.foreign_id == str(ms.comicvine_id)).first())
        elif ms.kind == "magazine":
            s = magazines.find_title(session, ms.name)
        elif ms.kind == "book":
            if ms.author_key not in author_of:
                _out(plan, tr("Series"), ms.name, tr("Its author didn't come across."))
                continue
            a = author_of[ms.author_key]
            if a is not None and a.id is not None:
                s = session.query(Series).filter(Series.name == ms.name[:255], Series.author_id == a.id).first()
        if s is None and ms.kind == "comic":
            s = session.query(Series).filter(Series.name == ms.name[:255], Series.kind.is_(None)).first() \
                if not ms.comicvine_id else None
        if s is not None:
            plan.series_matched += 1
        else:
            plan.series_new += 1
            if ms.kind == "comic" and ms.comicvine_id:
                plan.comicvine_series += 1
            if save:
                if ms.kind == "magazine":
                    s = magazines.add_title(session, ms.name, publisher=ms.publisher)
                    s.monitored = ms.monitored
                elif ms.kind == "book":
                    s = Series(name=ms.name.strip()[:255], author_id=author_of[ms.author_key].id, monitored=False)
                    session.add(s)
                    session.flush()
                else:
                    name = ms.name.strip()[:255] or tr("Unknown series")
                    author = session.query(Author).filter(Author.name == name).first()
                    if author is None:
                        author = Author(name=name)
                        session.add(author)
                        session.flush()
                    s = Series(name=name, author_id=author.id, monitored=ms.monitored)
                    if ms.comicvine_id:
                        s.metadata_provider, s.foreign_id = COMICVINE, str(ms.comicvine_id)
                        # Spread the first ComicVine refresh out: it arrives
                        # with its issues, so it looks refreshed, a few
                        # minutes apart, oldest first in the sweep.
                        s.last_refreshed_at = start - timedelta(days=7) + timedelta(
                            minutes=(n * SPREAD_HOURS * 60) // max(1, COMICVINE_PER_SWEEP))
                    session.add(s)
                    session.flush()
        series_of[ms.key] = s

    # Books, issues and their files.
    index = Index(session)
    recorded = {(lf._norm(p), bid) for (p, bid) in
                session.query(Edition.file_path, Edition.book_id).filter(Edition.file_path.isnot(None))}
    recorded_paths = {p for p, _ in recorded}
    series_kind = {ms.key: ms.kind for ms in snap.series}
    for mb in snap.books:
        kind = series_kind.get(mb.series_key or "")
        title = (mb.title or "").strip()
        if not title:
            _out(plan, tr("Book"), mb.key, tr("No title."))
            continue
        book = None
        s = series_of.get(mb.series_key) if mb.series_key else None
        if kind == "magazine":
            issue = serial_names.parse_issue_key(mb.issue or "") or serial_names.issue_date(mb.issue or title)
            if issue is None:
                _out(plan, tr("Magazine issue"), title, tr("Bindarr couldn't read the issue's date."))
                continue
            if s is not None and s.id is not None:
                book = next((b for have, b in magazines._issues(session, s) if have.same_issue(issue)), None)
            if book is not None:
                plan.books_matched += 1
            else:
                plan.books_new += 1
                if hold and mb.monitored:
                    plan.held += 1
                if save and s is not None:
                    book, _ = magazines.add_issue(session, s, issue, mb.monitored)
                    if hold and mb.monitored:
                        book.search_hold = hold
        elif kind == "comic":
            if s is not None and s.id is not None:
                q = session.query(Book).filter(Book.series_id == s.id)
                if mb.comicvine_id:
                    book = q.filter(Book.foreign_id == str(mb.comicvine_id)).first()
                if book is None and mb.position is not None:
                    book = q.filter(Book.series_position == mb.position).first()
            if book is not None:
                plan.books_matched += 1
                if not book.want_comic:
                    plan.books_gain_format += 1
                    if save:
                        book.want_comic = True
            else:
                plan.books_new += 1
                if hold and mb.monitored:
                    plan.held += 1
                if save and s is not None:
                    book = Book(
                        title=title[:512], author_id=s.author_id, series_id=s.id, series_position=mb.position,
                        foreign_id=str(mb.comicvine_id) if mb.comicvine_id else None,
                        metadata_provider=COMICVINE if mb.comicvine_id else None,
                        published_date=parse_partial_date((mb.date or "")[:10] or None),
                        monitored=mb.monitored, status=BookStatus.WANTED,
                        want_ebook=False, want_comic=True,
                    )
                    if hold and mb.monitored:
                        book.search_hold = hold
                    session.add(book)
                    session.flush()
        else:
            a = author_of.get(mb.author_key or "")
            if mb.author_key not in author_of:
                _out(plan, tr("Book"), title, tr("Its author didn't come across."))
                continue
            author_name = a.name if a is not None else names.get(mb.author_key or "")
            book_id, sure = index.find(title, author_name, mb.isbn13)
            book = session.get(Book, book_id) if (book_id is not None and sure) else None
            wants = mb.wants or {f.fmt for f in mb.files} or {"ebook"}
            if book is not None:
                plan.books_matched += 1
                gain = [w for w in wants if not getattr(book, f"want_{w}")]
                if gain:
                    plan.books_gain_format += 1
                    if hold and book.monitored:
                        plan.held += 1
                    if save:
                        for w in gain:
                            setattr(book, f"want_{w}", True)
                        if hold and book.monitored:
                            book.search_hold = hold
            else:
                plan.books_new += 1
                if hold and mb.monitored:
                    plan.held += 1
                if save:
                    book = Book(
                        title=title[:512], author_id=a.id if a is not None else None,
                        isbn13=mb.isbn13, description=mb.description,
                        published_date=parse_partial_date((mb.date or "")[:10] or None),
                        monitored=mb.monitored, status=BookStatus.WANTED,
                        **{f"want_{k}": (k in wants) for k in ("ebook", "audiobook", "comic", "magazine")},
                    )
                    if s is not None and kind == "book":
                        book.series_id, book.series_position = s.id, mb.position
                    if hold and mb.monitored:
                        book.search_hold = hold
                    session.add(book)
                    session.flush()
                    index.by_pair.setdefault((normalize_title(title), author_key(author_name)), book.id)
                    if mb.isbn13:
                        index.by_isbn.setdefault(mb.isbn13, book.id)
        if len(plan.sample) < 50 and book is None:
            plan.sample.append({"title": title, "author": names.get(mb.author_key or "") or
                                (s.name if s is not None else None), "monitored": mb.monitored,
                                "files": len(mb.files)})

        for mf in mb.files:
            p = swap(mf.path, o.path_from, o.path_to)
            safe = inside(p, roots)
            if safe is None:
                _out(plan, tr("File"), mf.path,
                     tr("It isn't inside the folder you chose, or its path has .. in it, so it wasn't opened."))
                continue
            key_any = lf._norm(safe)
            if book is not None and book.id is not None and (key_any, book.id) in recorded:
                plan.files_known += 1
                continue
            if book is None and key_any in recorded_paths:
                plan.files_known += 1
                continue
            if not os.path.exists(safe):
                _out(plan, tr("File"), mf.path, tr("Bindarr can't see this file. Mount its folder, or set the path swap."))
                continue
            plan.files_recorded += 1
            recorded_paths.add(key_any)
            if save and book is not None:
                fmt = FORMATS[mf.fmt]
                ed = next((e for e in book.editions if e.format == fmt and not e.file_path), None)
                if ed is None and any(e.format == fmt and e.file_path for e in book.editions):
                    _out(plan, tr("File"), mf.path, tr("Bindarr already has this book's file elsewhere; it isn't replaced."))
                    plan.files_recorded -= 1
                    continue
                if ed is None:
                    ed = Edition(book_id=book.id, format=fmt)
                    session.add(ed)
                    book.editions.append(ed)
                if not getattr(book, f"want_{mf.fmt}"):
                    setattr(book, f"want_{mf.fmt}", True)
                ed.file_path, ed.size_bytes, ed.source = safe, mf.size, snap.app
                ed.quality = mf.quality or Path(safe).suffix.lower().lstrip(".") or None
                recorded.add((key_any, book.id))
        if save and book is not None:
            book_status.recompute(session, book)
    return plan
