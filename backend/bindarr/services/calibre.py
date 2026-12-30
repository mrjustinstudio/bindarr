"""Calibre library importer.

Reads a Calibre library's metadata.db and surfaces / imports the
books into Bindarr. Calibre's layout:

  <library_root>/
    metadata.db                    # SQLite catalog
    <author dir>/
      <title> (<book_id>)/
        <name>.epub
        <name>.azw3
        cover.jpg
        metadata.opf

`books.path` already holds "<author dir>/<title (id)>" — joined with
library_root and a `data` row's `<name>.<format.lower()>` it produces
the absolute file path.

Two surfaces:

  scan_calibre_library(path)   — read-only preview (count + sample)
  import_calibre_library(path) — register Author/Book/Edition rows

Both live behind their own API endpoints so the operator can preview
before committing. Bindarr never moves or copies the underlying files
— file_path stays pointed at the Calibre library, just like the
manual file linker does.
"""

from __future__ import annotations

import logging
import os
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .. import db
from ..models import Author, Book, Edition, MediaFormat
from . import book_status
from .moving_over.safety import inside
from ..words import tr

log = logging.getLogger(__name__)

# Calibre formats we map cleanly to Bindarr formats. Anything not in
# this map gets skipped during import — operators with niche formats
# can register them via the manual file linker.
_FORMAT_TO_BINDARR = {
    "EPUB": MediaFormat.EBOOK,
    "AZW3": MediaFormat.EBOOK,
    "AZW": MediaFormat.EBOOK,
    "MOBI": MediaFormat.EBOOK,
    "PDF": MediaFormat.EBOOK,
    "KEPUB": MediaFormat.EBOOK,
    "CBZ": MediaFormat.COMIC,
    "CBR": MediaFormat.COMIC,
    "M4B": MediaFormat.AUDIOBOOK,
    "MP3": MediaFormat.AUDIOBOOK,
}


@dataclass
class CalibreBook:
    calibre_id: int
    title: str
    authors: list[str]
    series: str | None
    series_position: float | None
    isbn: str | None
    description: str | None
    pubdate: str | None  # ISO string from metadata.db
    formats: list[tuple[str, Path]] = field(default_factory=list)


def _connect(library_root: Path) -> sqlite3.Connection:
    db_path = library_root / "metadata.db"
    # metadata.db in the folder an admin chose (see api/system.py calibre_scan).
    # codeql[py/path-injection]
    if not db_path.is_file():
        raise FileNotFoundError(tr("metadata.db not found at {path}", path=db_path))
    # Read only: Bindarr never writes to a Calibre library.
    # Opened read only, in the folder an admin chose.
    # codeql[py/path-injection]
    conn = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _fetch_books(library_root: Path) -> list[CalibreBook]:
    """Read metadata.db and assemble CalibreBook records.

    Joins the catalog tables Calibre uses for author / series /
    identifier / comment / format data. We don't trust formats Calibre
    knows about but whose underlying file is missing — those get
    filtered out so we don't register Editions whose file_path 404s.
    """
    library_root = Path(os.path.abspath(library_root))
    out: dict[int, CalibreBook] = {}
    with _connect(library_root) as conn:
        cursor = conn.execute(
            """
            SELECT id, title, path, series_index, pubdate
            FROM books
            ORDER BY id
            """
        )
        for row in cursor:
            out[row["id"]] = CalibreBook(
                calibre_id=row["id"],
                title=row["title"] or "",
                authors=[],
                series=None,
                series_position=row["series_index"]
                if row["series_index"] not in (None, 1.0)
                else None,
                isbn=None,
                description=None,
                pubdate=row["pubdate"],
            )

        # Authors.
        for row in conn.execute(
            """
            SELECT bal.book, a.name
            FROM books_authors_link bal
            JOIN authors a ON a.id = bal.author
            ORDER BY bal.id
            """
        ):
            book = out.get(row["book"])
            if book is not None and row["name"]:
                book.authors.append(row["name"])

        # Series — Calibre supports at most one series per book.
        for row in conn.execute(
            """
            SELECT bsl.book, s.name
            FROM books_series_link bsl
            JOIN series s ON s.id = bsl.series
            """
        ):
            book = out.get(row["book"])
            if book is not None:
                book.series = row["name"]

        # ISBN.
        for row in conn.execute(
            """
            SELECT book, val
            FROM identifiers
            WHERE type = 'isbn'
            """
        ):
            book = out.get(row["book"])
            if book is not None and row["val"]:
                book.isbn = row["val"]

        # Description.
        for row in conn.execute(
            "SELECT book, text FROM comments"
        ):
            book = out.get(row["book"])
            if book is not None:
                book.description = row["text"]

        # Format → file resolution.
        for row in conn.execute(
            "SELECT book, format, name FROM data"
        ):
            book = out.get(row["book"])
            if book is None:
                continue
            # books.path is "<author>/<title (id)>"; data.name is the
            # filename without extension. Calibre lower-cases the
            # extension when writing the file; we mirror that.
            book_path = _book_path(library_root, book.calibre_id, conn)
            if book_path is None:
                continue
            ext = (row["format"] or "").lower()
            # metadata.db's names are data: a file only counts when it is
            # inside the library (no .., no link out of it).
            safe = inside(str(book_path / f"{row['name']}.{ext}"), [str(library_root)])
            # safe is inside the library (inside() follows links and refuses ..).
            # codeql[py/path-injection]
            if safe and os.path.isfile(safe):
                book.formats.append((row["format"], Path(safe)))

    # Drop books with no on-disk formats — they'd produce Editions
    # whose file_path is broken from the start.
    return [b for b in out.values() if b.formats]


def _book_path(library_root: Path, book_id: int, conn: sqlite3.Connection) -> Path | None:
    """Return the per-book directory under library_root."""
    row = conn.execute(
        "SELECT path FROM books WHERE id = ?", (book_id,)
    ).fetchone()
    if row is None or not row["path"]:
        return None
    # books.path comes from metadata.db: keep it inside the library.
    safe = inside(str(library_root / row["path"]), [str(library_root)])
    # safe is inside the library (inside() follows links and refuses ..).
    # codeql[py/path-injection]
    return Path(safe) if safe and os.path.isdir(safe) else None


def scan_calibre_library(library_root: Path) -> dict:
    """Read-only preview. Returns total books + a small sample of
    titles so the operator can verify they pointed at the right
    directory before triggering the import."""
    books = _fetch_books(library_root)
    sample = [
        {
            "calibre_id": b.calibre_id,
            "title": b.title,
            "authors": b.authors,
            "formats": [f[0] for f in b.formats],
        }
        for b in books[:10]
    ]
    return {
        "total": len(books),
        "sample": sample,
        "library_root": str(library_root),
    }


def import_calibre_library(library_root: Path) -> dict:
    """Register Author/Book/Edition rows for every Calibre book whose
    files we can resolve on disk. Source field on each Edition is set
    to "calibre" so /system/stats and the breakdowns can distinguish.
    Files are not moved — Bindarr just records the on-disk path.
    """
    books = _fetch_books(library_root)
    imported = 0
    skipped = 0
    affected_book_ids: list[int] = []
    with db.SessionLocal() as session:
        # Cache author name → row to avoid duplicate Authors when the
        # Calibre library has hundreds of books by the same author.
        authors: dict[str, Author] = {}
        for cb in books:
            primary_author = cb.authors[0] if cb.authors else "Unknown"
            author = authors.get(primary_author)
            if author is None:
                author = (
                    session.query(Author)
                    .filter(Author.name == primary_author)
                    .first()
                )
                if author is None:
                    author = Author(name=primary_author)
                    session.add(author)
                    session.flush()
                authors[primary_author] = author

            book = Book(
                title=cb.title or "Untitled",
                author_id=author.id,
                isbn13=cb.isbn,
                description=cb.description,
                series_position=cb.series_position,
                # No metadata_provider/foreign_id: Calibre's IDs aren't
                # globally unique like Google Books or ComicVine, and
                # we want to avoid the unique-constraint trap.
            )
            session.add(book)
            session.flush()
            affected_book_ids.append(book.id)

            any_edition = False
            for fmt_str, file_path in cb.formats:
                bindarr_fmt = _FORMAT_TO_BINDARR.get(fmt_str.upper())
                if bindarr_fmt is None:
                    continue
                # Set the want_<format> flag on the Book so the import
                # registers as an "acquired" intent rather than a
                # bystander.
                if bindarr_fmt == MediaFormat.EBOOK:
                    book.want_ebook = True
                elif bindarr_fmt == MediaFormat.AUDIOBOOK:
                    book.want_audiobook = True
                elif bindarr_fmt == MediaFormat.COMIC:
                    book.want_comic = True
                elif bindarr_fmt == MediaFormat.MAGAZINE:
                    book.want_magazine = True
                edition = Edition(
                    book_id=book.id,
                    format=bindarr_fmt,
                    file_path=str(file_path),
                    quality=fmt_str.lower(),
                    source="calibre",
                    size_bytes=file_path.stat().st_size if file_path.exists() else None,
                    downloaded_at=datetime.now(),
                )
                session.add(edition)
                any_edition = True

            if any_edition:
                imported += 1
            else:
                skipped += 1

        session.flush()
        for book_id in affected_book_ids:
            book = session.get(Book, book_id)
            if book is not None:
                book_status.recompute(session, book)
        session.commit()
    return {
        "imported": imported,
        "skipped": skipped,
        "library_root": str(library_root),
    }
