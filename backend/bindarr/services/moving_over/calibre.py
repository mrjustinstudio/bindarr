"""Calibre: a library folder (its metadata.db and the book files beside it).

Checked against Calibre 9.21 (src/calibre/constants.py numeric_version
(9, 21, 100); database user_version 28): resources/metadata_sqlite.sql and
src/calibre/db/backend.py.

Calibre may be open while this runs, so metadata.db is never read in place:
safety.consistent_copy() takes SQLite's own backup from a read-only
connection (refused while Calibre's -journal says it is half way through a
write), and checks the copy before anything reads it.

Only these tables and columns are read (ReadOnlyDb refuses the rest): books
(id, title, pubdate, series_index, path), authors (id, name),
books_authors_link (id, book, author), data (book, format,
uncompressed_size, name), identifiers (book, type, val), series (id, name),
books_series_link (book, series), comments (book, text). Never preferences,
feeds, books_plugin_data, conversion_options, annotations or reading
positions.

A file's path is <library>/<books.path>/<data.name>.<format in lower case>;
books.path and data.name are Calibre's text and are checked like any other
path: one that leaves the library is left out, never opened. The library is
added as a read-only library folder: Bindarr records the files where they
are and never writes into it.
"""

from __future__ import annotations

import re
import tempfile
from pathlib import Path

from ...words import tr
from .core import MAuthor, MBook, MFile, MSeries, Snapshot
from .safety import ReadOnlyDb, SourceError, consistent_copy

APP = "Calibre"
HOLD = "calibre"
CHECKED = "Calibre 9.21"
DB_TABLES = {
    "books": {"id", "title", "pubdate", "series_index", "path"},
    "authors": {"id", "name"},
    "books_authors_link": {"id", "book", "author"},
    "data": {"book", "format", "uncompressed_size", "name"},
    "identifiers": {"book", "type", "val"},
    "series": {"id", "name"},
    "books_series_link": {"book", "series"},
    "comments": {"book", "text"},
}
# Best first: Bindarr keeps one file of each kind per book.
EBOOK_FORMATS = ["EPUB", "KEPUB", "AZW3", "MOBI", "AZW", "PDF"]
_TAGS = re.compile(r"<[^>]+>")


def _date(v) -> str | None:
    s = str(v or "")[:10]
    try:
        return s if int(s[:4]) > 101 else None  # Calibre's "no date" is year 101
    except ValueError:
        return None


def _isbn(v) -> str | None:
    s = "".join(ch for ch in str(v or "") if ch.isdigit())
    return s if len(s) == 13 else None


def from_library(folder: str, workdir: Path) -> Snapshot:
    lib = Path(folder)
    if not lib.is_dir():
        raise SourceError(tr("Bindarr can't see that folder. Check the path, as Bindarr sees it."))
    workdir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=workdir) as tmp:
        copy = Path(tmp) / "metadata.db"
        consistent_copy(lib / "metadata.db", copy, APP)
        db = ReadOnlyDb(copy, DB_TABLES, APP)
        try:
            if not db.columns("books") or not db.columns("data"):
                raise SourceError(tr("That folder isn't a {app} library (no {name}).", app=APP, name="metadata.db"))
            return _read(db, lib)
        finally:
            db.close()


def _read(db: ReadOnlyDb, lib: Path) -> Snapshot:
    snap = Snapshot(app=APP, hold=HOLD, source="file", version=None, roots=[str(lib)])
    names = {r["id"]: (r["name"] or "").strip() for r in db.rows("SELECT id, name FROM authors")}
    first: dict[int, int] = {}
    for r in db.rows("SELECT id, book, author FROM books_authors_link ORDER BY id"):
        first.setdefault(r["book"], r["author"])
    for aid in sorted(set(first.values())):
        snap.authors.append(MAuthor(key=f"author:{aid}", name=names.get(aid, ""), monitored=True))
    isbns = {}
    if db.columns("identifiers"):
        for r in db.rows("SELECT book, type, val FROM identifiers"):
            if (r["type"] or "").lower() == "isbn" and _isbn(r["val"]):
                isbns.setdefault(r["book"], _isbn(r["val"]))
    notes = {}
    if db.columns("comments"):
        notes = {r["book"]: _TAGS.sub(" ", r["text"] or "").strip()[:8000] or None
                 for r in db.rows("SELECT book, text FROM comments")}
    series_of = {}
    if db.columns("series") and db.columns("books_series_link"):
        snames = {r["id"]: (r["name"] or "").strip() for r in db.rows("SELECT id, name FROM series")}
        made = set()
        for r in db.rows("SELECT book, series FROM books_series_link"):
            aid = first.get(r["book"])
            name = snames.get(r["series"])
            if aid is None or not name:
                continue
            key = f"series:{r['series']}:{aid}"
            if key not in made:
                made.add(key)
                snap.series.append(MSeries(key=key, name=name, kind="book", author_key=f"author:{aid}"))
            series_of[r["book"]] = key
    files: dict[int, list] = {}
    for r in db.rows("SELECT book, format, uncompressed_size, name FROM data"):
        files.setdefault(r["book"], []).append(r)
    for r in db.rows("SELECT id, title, pubdate, series_index, path FROM books"):
        aid = first.get(r["id"])
        b = MBook(key=f"book:{r['id']}", title=(r["title"] or "").strip(),
                  author_key=f"author:{aid}" if aid is not None else None,
                  series_key=series_of.get(r["id"]),
                  position=r["series_index"] if series_of.get(r["id"]) else None,
                  isbn13=isbns.get(r["id"]), date=_date(r["pubdate"]), description=notes.get(r["id"]),
                  monitored=True, wants={"ebook"})
        if aid is None:
            snap.left_out.append({"what": tr("Book"), "name": b.title, "why": tr("Calibre has no author for it.")})
            continue
        have = sorted((d for d in files.get(r["id"], [])),
                      key=lambda d: EBOOK_FORMATS.index(d["format"].upper())
                      if (d["format"] or "").upper() in EBOOK_FORMATS else 99)
        for n, d in enumerate(have):
            fmt = (d["format"] or "").upper()
            where = f"{r['path']}/{d['name']}.{fmt.lower()}"
            if fmt not in EBOOK_FORMATS:
                snap.left_out.append({"what": tr("File"), "name": where,
                                      "why": tr("Bindarr doesn't bring {format} files from Calibre.", format=fmt)})
            elif n > 0:
                snap.left_out.append({"what": tr("File"), "name": where,
                                      "why": tr("Another copy of this book; Bindarr keeps the {format} one.",
                                                format=have[0]["format"].upper())})
            else:
                b.files.append(MFile(path=str(lib.joinpath(*where.replace("\\", "/").split("/"))), fmt="ebook",
                                     size=d["uncompressed_size"], quality=fmt.lower()))
        snap.books.append(b)
    return snap
