"""LazyLibrarian: authors, books (ebook and audiobook), series, magazines and
their issues.

Checked against LazyLibrarian master, commit 5af3463 (2026-12-29),
database version 110: lazylibrarian/api.py and lazylibrarian/dbupgrade.py.

Two ways in:
- Its API (address + key; the read-only key is enough). LazyLibrarian reads
  the key only from the address (?apikey=), so safety.Web keeps it out of
  logs, redirects and errors. Series come only with the database copy (the
  API has no list of them).
- A copy of lazylibrarian.db. Only these tables and columns are read
  (ReadOnlyDb refuses the rest): authors (AuthorID, AuthorName, Status),
  books (AuthorID, BookID, BookName, BookIsbn, BookDate, BookDesc, Status,
  AudioStatus, BookFile, AudioFile), series (SeriesID, SeriesName), member
  (SeriesID, BookID, SeriesNum), magazines (Title, Status), issues (Title,
  IssueID, IssueDate, IssueFile). Never users (its passwords and Hardcover
  tokens), wanted (download links with indexer keys), sync, sent_file,
  subscribers, unauthorised or readinglists. Its own keys live in
  config.ini, which Bindarr never asks for.
"""

from __future__ import annotations

import os
from pathlib import Path

from ...words import tr
from .core import MAuthor, MBook, MFile, MSeries, Snapshot
from .safety import ReadOnlyDb, SourceError, Web

APP = "LazyLibrarian"
HOLD = "lazylibrarian"
CHECKED = "LazyLibrarian master, commit 5af3463 (2026-12-29)"
DB_TABLES = {
    "authors": {"AuthorID", "AuthorName", "Status"},
    "books": {"AuthorID", "BookID", "BookName", "BookIsbn", "BookDate", "BookDesc", "Status", "AudioStatus",
              "BookFile", "AudioFile"},
    "series": {"SeriesID", "SeriesName"},
    "member": {"SeriesID", "BookID", "SeriesNum"},
    "magazines": {"Title", "Status"},
    "issues": {"Title", "IssueID", "IssueDate", "IssueFile"},
}
WANTED = {"Wanted", "Snatched"}
ACTIVE_AUTHOR = {"Active", "Wanted", "Loading"}


def _isbn(v) -> str | None:
    s = "".join(ch for ch in str(v or "") if ch.isdigit())
    return s if len(s) == 13 else None


def _num(v) -> float | None:
    try:
        return float(str(v).strip())
    except (TypeError, ValueError):
        return None


def _book(r: dict) -> MBook:
    wants, files = set(), []
    for status, fname, kind in ((r.get("Status"), r.get("BookFile"), "ebook"),
                                (r.get("AudioStatus"), r.get("AudioFile"), "audiobook")):
        if fname:
            wants.add(kind)
            if kind == "audiobook":
                # Bindarr keeps an audiobook as its folder.
                files.append(MFile(path=os.path.dirname(fname), fmt=kind))
            else:
                files.append(MFile(path=fname, fmt=kind, quality=Path(fname).suffix.lower().lstrip(".") or None))
        elif status in WANTED:
            wants.add(kind)
    monitored = r.get("Status") in WANTED or r.get("AudioStatus") in WANTED
    return MBook(key=f"book:{r.get('BookID')}", title=(r.get("BookName") or "").strip(),
                 author_key=f"author:{r.get('AuthorID')}", isbn13=_isbn(r.get("BookIsbn")),
                 date=r.get("BookDate") or None, description=r.get("BookDesc") or None,
                 monitored=monitored, wants=wants or {"ebook"}, files=files)


def _issue(title: str, r: dict) -> MBook:
    date = str(r.get("IssueDate") or "")
    f = r.get("IssueFile")
    return MBook(key=f"issue:{r.get('IssueID') or title + date}", title=f"{title} {date}".strip(),
                 series_key=f"mag:{title}", issue=date[:10], monitored=False, wants={"magazine"},
                 files=[MFile(path=f, fmt="magazine", quality=Path(f).suffix.lower().lstrip(".") or None)] if f else [])


def _roots(snap: Snapshot) -> None:
    """The folders that hold its files, two levels above each (author/book/file)."""
    tops = set()
    for b in snap.books:
        for f in b.files:
            p = Path(f.path)
            up = p.parent.parent if f.fmt == "audiobook" else p.parent.parent.parent
            if str(up) not in ("", "."):
                tops.add(str(up))
    snap.roots = sorted(tops)[:20]


def from_api(address: str, key: str, progress=None, transport=None) -> Snapshot:
    web = Web(APP, address, key, key_param="apikey", transport=transport)

    def call(cmd: str, **params):
        body = web.get("/api", cmd=cmd, **params)
        if isinstance(body, dict) and body.get("Success") is False:
            raise SourceError(tr("{app} said no: {why}", app=APP, why=str(body.get("Error") or body.get("error")
                                                                          or "?")[:200]))
        return body

    v = call("getVersion")
    snap = Snapshot(app=APP, hold=HOLD, source="api",
                    version=v.get("current_version") if isinstance(v, dict) else None)
    authors = call("getIndex")
    if not isinstance(authors, list):
        raise SourceError(tr("That address answered, but not like {app} does.", app=APP))
    for n, a in enumerate(authors, 1):
        snap.authors.append(MAuthor(key=f"author:{a.get('AuthorID')}", name=(a.get("AuthorName") or "").strip(),
                                    monitored=a.get("Status") in ACTIVE_AUTHOR))
        detail = call("getAuthor", id=a.get("AuthorID"))
        for b in (detail.get("books") if isinstance(detail, dict) else None) or []:
            snap.books.append(_book(b))
        if progress:
            progress(n, len(authors))
    for m in call("getMagazines") or []:
        title = (m.get("Title") or "").strip()
        if not title:
            continue
        snap.series.append(MSeries(key=f"mag:{title}", name=title, kind="magazine",
                                   monitored=m.get("Status") == "Active"))
        got = call("getIssues", name=title)
        for i in (got.get("issues") if isinstance(got, dict) else None) or []:
            snap.books.append(_issue(title, i))
    snap.left_out.append({"what": tr("Series"), "name": APP,
                          "why": tr("LazyLibrarian's API doesn't list series. To bring them too, use a copy of "
                                    "lazylibrarian.db.")})
    _roots(snap)
    return snap


def from_db(path: Path) -> Snapshot:
    db = ReadOnlyDb(path, DB_TABLES, APP)
    try:
        if not db.columns("authors") or not db.columns("books"):
            raise SourceError(tr("That file isn't a {app} database ({name}).", app=APP, name="lazylibrarian.db"))
        snap = Snapshot(app=APP, hold=HOLD, source="file", version=None)
        for r in db.rows("SELECT AuthorID, AuthorName, Status FROM authors"):
            snap.authors.append(MAuthor(key=f"author:{r['AuthorID']}", name=(r["AuthorName"] or "").strip(),
                                        monitored=r["Status"] in ACTIVE_AUTHOR))
        books = {}
        for r in db.rows("SELECT AuthorID, BookID, BookName, BookIsbn, BookDate, BookDesc, Status, AudioStatus, "
                         "BookFile, AudioFile FROM books"):
            b = _book(dict(r))
            books[str(r["BookID"])] = b
            snap.books.append(b)
        if db.columns("series") and db.columns("member"):
            names = {str(r["SeriesID"]): (r["SeriesName"] or "").strip()
                     for r in db.rows("SELECT SeriesID, SeriesName FROM series")}
            made: set[tuple[str, str]] = set()
            for r in db.rows("SELECT SeriesID, BookID, SeriesNum FROM member"):
                b = books.get(str(r["BookID"]))
                name = names.get(str(r["SeriesID"]))
                if b is None or not name or b.series_key:
                    continue
                key = f"series:{r['SeriesID']}:{b.author_key}"
                if (key, b.author_key) not in made:
                    made.add((key, b.author_key))
                    snap.series.append(MSeries(key=key, name=name, kind="book", author_key=b.author_key))
                b.series_key, b.position = key, _num(r["SeriesNum"])
        if db.columns("magazines"):
            for m in db.rows("SELECT Title, Status FROM magazines"):
                title = (m["Title"] or "").strip()
                if title:
                    snap.series.append(MSeries(key=f"mag:{title}", name=title, kind="magazine",
                                               monitored=m["Status"] == "Active"))
            if db.columns("issues"):
                for r in db.rows("SELECT Title, IssueID, IssueDate, IssueFile FROM issues"):
                    if (r["Title"] or "").strip():
                        snap.books.append(_issue(r["Title"].strip(), dict(r)))
        _roots(snap)
        return snap
    finally:
        db.close()
