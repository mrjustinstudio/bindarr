"""Calibre library importer."""

from __future__ import annotations

import sqlite3

import pytest

from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.models import Author, Book, Edition, MediaFormat
from bindarr.services.calibre import import_calibre_library, scan_calibre_library


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def _build_calibre_library(root):
    """Construct a tiny but complete Calibre layout under `root`:

      metadata.db
      Dan Simmons/
        Hyperion (1)/
          hyperion.epub
          hyperion.azw3

    Schema is the minimal subset Bindarr's importer reads."""
    root.mkdir(parents=True)
    db_path = root / "metadata.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript("""
        CREATE TABLE books (
            id INTEGER PRIMARY KEY,
            title TEXT,
            path TEXT,
            series_index REAL DEFAULT 1.0,
            pubdate TEXT
        );
        CREATE TABLE authors (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE books_authors_link (
            id INTEGER PRIMARY KEY, book INTEGER, author INTEGER
        );
        CREATE TABLE series (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE books_series_link (
            id INTEGER PRIMARY KEY, book INTEGER, series INTEGER
        );
        CREATE TABLE identifiers (
            id INTEGER PRIMARY KEY, book INTEGER, type TEXT, val TEXT
        );
        CREATE TABLE comments (book INTEGER, text TEXT);
        CREATE TABLE data (
            id INTEGER PRIMARY KEY, book INTEGER, format TEXT, name TEXT,
            uncompressed_size INTEGER
        );
    """)
    conn.execute(
        "INSERT INTO books (id, title, path, series_index, pubdate) "
        "VALUES (1, 'Hyperion', 'Dan Simmons/Hyperion (1)', 1.0, '1989-05-26')"
    )
    conn.execute("INSERT INTO authors (id, name) VALUES (1, 'Dan Simmons')")
    conn.execute("INSERT INTO books_authors_link VALUES (1, 1, 1)")
    conn.execute("INSERT INTO series (id, name) VALUES (1, 'Hyperion Cantos')")
    conn.execute("INSERT INTO books_series_link VALUES (1, 1, 1)")
    conn.execute(
        "INSERT INTO identifiers VALUES (1, 1, 'isbn', '9780553283686')"
    )
    conn.execute("INSERT INTO comments VALUES (1, 'Pilgrims travel to the Time Tombs.')")
    conn.execute("INSERT INTO data VALUES (1, 1, 'EPUB', 'hyperion', 100)")
    conn.execute("INSERT INTO data VALUES (2, 1, 'AZW3', 'hyperion', 100)")
    conn.commit()
    conn.close()

    book_dir = root / "Dan Simmons" / "Hyperion (1)"
    book_dir.mkdir(parents=True)
    (book_dir / "hyperion.epub").write_bytes(b"x" * 100)
    (book_dir / "hyperion.azw3").write_bytes(b"y" * 200)


def test_scan_returns_count_and_sample(tmp_path):
    library = tmp_path / "calibre"
    _build_calibre_library(library)

    out = scan_calibre_library(library)

    assert out["total"] == 1
    assert len(out["sample"]) == 1
    assert out["sample"][0]["title"] == "Hyperion"
    assert out["sample"][0]["authors"] == ["Dan Simmons"]
    assert "EPUB" in out["sample"][0]["formats"]


def test_scan_drops_books_with_missing_files(tmp_path):
    """A Calibre row whose files have been deleted on disk shouldn't
    surface — registering those Editions would create immediate
    library-audit warnings."""
    library = tmp_path / "calibre"
    _build_calibre_library(library)
    # Delete one of the actual files; the row is still in metadata.db.
    (library / "Dan Simmons" / "Hyperion (1)" / "hyperion.epub").unlink()
    (library / "Dan Simmons" / "Hyperion (1)" / "hyperion.azw3").unlink()

    out = scan_calibre_library(library)
    assert out["total"] == 0


def test_import_creates_author_book_and_editions(tmp_path):
    library = tmp_path / "calibre"
    _build_calibre_library(library)

    result = import_calibre_library(library)

    assert result["imported"] == 1
    assert result["skipped"] == 0

    with SessionLocal() as session:
        author = session.query(Author).filter(Author.name == "Dan Simmons").one()
        book = session.query(Book).filter(Book.author_id == author.id).one()
        editions = session.query(Edition).filter(Edition.book_id == book.id).all()
        assert book.title == "Hyperion"
        assert book.isbn13 == "9780553283686"
        assert "Time Tombs" in (book.description or "")
        assert book.want_ebook is True
        # Both EPUB and AZW3 map to ebook format — we get two ebook
        # editions on the same book. Operator can prune via the
        # existing remove-edition flow if they only want one.
        assert len(editions) == 2
        for ed in editions:
            assert ed.source == "calibre"
            assert ed.format == MediaFormat.EBOOK
            assert ed.file_path.startswith(str(library))


def test_import_404_when_metadata_db_missing(tmp_path):
    bogus = tmp_path / "not-a-calibre-library"
    bogus.mkdir()
    with pytest.raises(FileNotFoundError):
        scan_calibre_library(bogus)


def test_paths_in_metadata_db_never_leave_the_library(tmp_path):
    """metadata.db is data: a books.path or data.name with .. in it must not
    register a file outside the library (Bindarr could later move it)."""
    library = tmp_path / "calibre"
    _build_calibre_library(library)
    outside = tmp_path / "secret"
    outside.mkdir()
    (outside / "keys.epub").write_bytes(b"z")
    conn = sqlite3.connect(str(library / "metadata.db"))
    conn.execute("UPDATE books SET path = '../secret' WHERE id = 1")
    conn.commit()
    conn.close()
    assert scan_calibre_library(library)["total"] == 0

    conn = sqlite3.connect(str(library / "metadata.db"))
    conn.execute("UPDATE books SET path = 'Dan Simmons/Hyperion (1)' WHERE id = 1")
    conn.execute("UPDATE data SET name = '../../../secret/keys' WHERE id = 1")
    conn.execute("DELETE FROM data WHERE id = 2")
    conn.commit()
    conn.close()
    assert scan_calibre_library(library)["total"] == 0


def test_the_library_is_opened_read_only(tmp_path):
    library = tmp_path / "calibre"
    _build_calibre_library(library)
    before = (library / "metadata.db").read_bytes()
    scan_calibre_library(library)
    assert (library / "metadata.db").read_bytes() == before
    assert not (library / "metadata.db-journal").exists()
