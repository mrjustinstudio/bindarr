"""Pipeline tests.

extract_info_hash + find_ebook_file are pure and tested directly. The full
import_grab path is exercised against a temp library directory; we don't need
a running qBittorrent because import_grab takes the content_path directly.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.models import Author, Book, BookStatus, Edition, Grab, GrabStatus
from bindarr.services.import_pipeline import (
    extract_info_hash,
    find_ebook_file,
    import_grab,
)


@pytest.fixture(autouse=True)
def _reset_db_and_library(tmp_path, monkeypatch):
    # Point Bindarr at a throwaway data dir so the test never touches dev state.
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def test_extract_info_hash_from_magnet():
    magnet = (
        "magnet:?xt=urn:btih:1234567890abcdef1234567890abcdef12345678"
        "&dn=Some+Book&tr=udp://tracker.example.com:80"
    )
    assert extract_info_hash(magnet, None) == "1234567890abcdef1234567890abcdef12345678"


def test_extract_info_hash_handles_uppercase():
    magnet = "magnet:?xt=urn:btih:ABCDEF1234567890ABCDEF1234567890ABCDEF12"
    assert extract_info_hash(magnet, None) == "abcdef1234567890abcdef1234567890abcdef12"


def test_extract_info_hash_returns_none_for_torrent_url():
    assert extract_info_hash(None, "https://indexer.example/release.torrent") is None


def test_find_ebook_file_picks_largest_with_allowed_ext(tmp_path):
    folder = tmp_path / "download"
    folder.mkdir()
    (folder / "cover.jpg").write_bytes(b"x" * 100)
    (folder / "sample.epub").write_bytes(b"x" * 50)
    (folder / "book.epub").write_bytes(b"x" * 5_000)
    (folder / "readme.txt").write_bytes(b"junk")

    assert find_ebook_file(folder).name == "book.epub"


def test_find_ebook_file_handles_single_file(tmp_path):
    f = tmp_path / "lone.epub"
    f.write_bytes(b"data")
    assert find_ebook_file(f) == f


def test_find_ebook_file_returns_none_when_no_match(tmp_path):
    folder = tmp_path / "junk"
    folder.mkdir()
    (folder / "thing.zip").write_bytes(b"x")
    assert find_ebook_file(folder) is None


def test_import_grab_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)

    download = tmp_path / "downloads" / "Hyperion (1989) [EPUB]"
    download.mkdir(parents=True)
    source = download / "Hyperion.epub"
    source.write_bytes(b"epub content here")

    with SessionLocal() as session:
        author = Author(name="Dan Simmons")
        session.add(author)
        session.flush()
        book = Book(title="Hyperion", author_id=author.id)
        session.add(book)
        session.flush()
        grab = Grab(
            book_id=book.id,
            release_title="Hyperion (1989) [EPUB]",
            info_hash="deadbeef" * 5,
            indexer="prowlarr-test",
            status=GrabStatus.GRABBED,
        )
        session.add(grab)
        session.commit()
        grab_id = grab.id
        book_id = book.id

    with SessionLocal() as session:
        grab = session.get(Grab, grab_id)
        assert import_grab(session, grab, download) is True

    with SessionLocal() as session:
        grab = session.get(Grab, grab_id)
        book = session.get(Book, book_id)
        assert grab.status == GrabStatus.IMPORTED
        assert grab.imported_at is not None
        assert book.status == BookStatus.DOWNLOADED
        editions = session.query(Edition).filter(Edition.book_id == book_id).all()
        assert len(editions) == 1
        edition = editions[0]
        assert edition.quality == "epub"
        assert edition.source == "prowlarr-test"
        # File landed under the configured library root.
        imported = Path(edition.file_path)
        assert imported.exists()
        assert imported.read_bytes() == b"epub content here"
        assert str(settings.library_dir) in str(imported)


def test_import_grab_marks_failed_when_no_ebook(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)

    download = tmp_path / "downloads" / "junk"
    download.mkdir(parents=True)
    (download / "readme.txt").write_bytes(b"no ebook here")

    with SessionLocal() as session:
        author = Author(name="X")
        session.add(author)
        session.flush()
        book = Book(title="Y", author_id=author.id)
        session.add(book)
        session.flush()
        grab = Grab(
            book_id=book.id,
            release_title="junk",
            info_hash="cafe" * 10,
            status=GrabStatus.GRABBED,
        )
        session.add(grab)
        session.commit()
        grab_id = grab.id
        book_id = book.id

    with SessionLocal() as session:
        grab = session.get(Grab, grab_id)
        assert import_grab(session, grab, download) is False

    with SessionLocal() as session:
        grab = session.get(Grab, grab_id)
        book = session.get(Book, book_id)
        assert grab.status == GrabStatus.FAILED
        assert "ebook" in (grab.error or "").lower()
        assert book.status == BookStatus.WANTED  # unchanged
