"""Audiobook import path coverage.

Two things to lock down:
1. find_ebook_file ignores audio files; has_audiobook_content detects them.
2. import_grab dispatched with format=AUDIOBOOK copies the whole folder and
   creates an AUDIOBOOK Edition with file_path pointing at the destination.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.models import (
    Author,
    Book,
    BookStatus,
    Edition,
    Grab,
    GrabStatus,
    MediaFormat,
)
from bindarr.services.book_status import desired_formats, recompute
from bindarr.services.import_pipeline import (
    find_ebook_file,
    has_audiobook_content,
    import_grab,
)


@pytest.fixture(autouse=True)
def _reset_db_and_library(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def test_find_ebook_file_skips_audio(tmp_path):
    folder = tmp_path / "download"
    folder.mkdir()
    (folder / "ch01.mp3").write_bytes(b"x" * 5_000_000)
    (folder / "ch02.mp3").write_bytes(b"x" * 5_000_000)
    assert find_ebook_file(folder) is None


def test_has_audiobook_content_recurses(tmp_path):
    folder = tmp_path / "audiobook"
    nested = folder / "disc1"
    nested.mkdir(parents=True)
    (nested / "ch01.m4b").write_bytes(b"x")
    assert has_audiobook_content(folder)


def test_has_audiobook_content_false_for_ebook_folder(tmp_path):
    folder = tmp_path / "ebook"
    folder.mkdir()
    (folder / "book.epub").write_bytes(b"x")
    assert not has_audiobook_content(folder)


def test_audiobook_import_copies_whole_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)

    download = tmp_path / "downloads" / "Hyperion Audiobook MP3"
    download.mkdir(parents=True)
    (download / "ch01.mp3").write_bytes(b"chapter 1")
    (download / "ch02.mp3").write_bytes(b"chapter 2")
    (download / "cover.jpg").write_bytes(b"cover")

    with SessionLocal() as session:
        author = Author(name="Dan Simmons")
        session.add(author)
        session.flush()
        book = Book(title="Hyperion", author_id=author.id, want_audiobook=True, want_ebook=False)
        session.add(book)
        session.flush()
        grab = Grab(
            book_id=book.id,
            release_title="Hyperion AB",
            info_hash="aaa" * 13 + "a",
            indexer="test",
            format=MediaFormat.AUDIOBOOK,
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
        assert book.status == BookStatus.DOWNLOADED
        editions = session.query(Edition).filter(Edition.book_id == book_id).all()
        assert len(editions) == 1
        edition = editions[0]
        assert edition.format == MediaFormat.AUDIOBOOK
        assert edition.quality == "mp3"  # dominant
        dest = Path(edition.file_path)
        assert dest.is_dir()
        assert (dest / "ch01.mp3").read_bytes() == b"chapter 1"
        assert (dest / "ch02.mp3").read_bytes() == b"chapter 2"


def test_status_partial_when_only_one_of_two_desired_imported(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)

    download = tmp_path / "downloads" / "Hyperion EPUB"
    download.mkdir(parents=True)
    (download / "Hyperion.epub").write_bytes(b"epub data")

    with SessionLocal() as session:
        author = Author(name="Dan Simmons")
        session.add(author)
        session.flush()
        book = Book(
            title="Hyperion",
            author_id=author.id,
            want_ebook=True,
            want_audiobook=True,
        )
        session.add(book)
        session.flush()
        grab = Grab(
            book_id=book.id,
            release_title="Hyperion EPUB",
            info_hash="bbb" * 13 + "b",
            indexer="test",
            format=MediaFormat.EBOOK,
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
        book = session.get(Book, book_id)
        # Both formats wanted, only ebook acquired → still WANTED, not DOWNLOADED.
        assert book.status == BookStatus.WANTED
        assert {f for f in desired_formats(book)} == {MediaFormat.EBOOK, MediaFormat.AUDIOBOOK}


def test_recompute_with_no_desired_formats_stays_wanted(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        author = Author(name="X")
        session.add(author)
        session.flush()
        book = Book(title="Y", author_id=author.id, want_ebook=False, want_audiobook=False)
        session.add(book)
        session.flush()
        # No grabs, no editions, no desired — recompute keeps it WANTED (the
        # neutral state). Not DOWNLOADED, since there's nothing fulfilled.
        assert recompute(session, book) == BookStatus.WANTED
