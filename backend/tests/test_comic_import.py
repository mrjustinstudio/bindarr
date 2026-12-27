"""Comic import path coverage."""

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
from bindarr.services.import_pipeline import find_comic_file, import_grab
from bindarr.services.quality import (
    DEFAULT_COMIC_PROFILE,
    QualityProfile,
)
from bindarr.services.grab_sweep import detect_format, pick_release
from bindarr.indexers import Release


@pytest.fixture(autouse=True)
def _reset_db_and_library(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def test_find_comic_file_picks_largest_cbz(tmp_path):
    folder = tmp_path / "download"
    folder.mkdir()
    (folder / "cover.jpg").write_bytes(b"x" * 100)
    (folder / "v1.cbz").write_bytes(b"x" * 5_000_000)
    (folder / "preview.cbz").write_bytes(b"x" * 100_000)
    assert find_comic_file(folder).name == "v1.cbz"


def test_find_comic_file_skips_audio(tmp_path):
    folder = tmp_path / "download"
    folder.mkdir()
    (folder / "ch01.mp3").write_bytes(b"x" * 5_000_000)
    assert find_comic_file(folder) is None


def test_detect_format_recognizes_cbz_cbr():
    assert detect_format("Saga (2012) [CBZ]") == "cbz"
    assert detect_format("Watchmen.cbr") == "cbr"
    assert detect_format("Sandman v1 (cb7)") == "cb7"


def test_pick_release_uses_comic_profile():
    """Comic profile prefers cbz over pdf."""
    releases = [
        Release(guid="a", title="Saga V1 [PDF]", indexer="t", protocol="torrent",
                size_bytes=50_000_000, seeders=10),
        Release(guid="b", title="Saga V1 [CBZ]", indexer="t", protocol="torrent",
                size_bytes=50_000_000, seeders=2),
    ]
    chosen = pick_release(releases, profile=DEFAULT_COMIC_PROFILE)
    assert chosen.guid == "b"


def test_comic_profile_rejects_undersize():
    """Default min size is 0.5 MB — half-MB gets through, 100KB doesn't."""
    p = QualityProfile(format_order=["cbz"], min_size_mb=0.5, max_size_mb=100)
    releases = [
        Release(guid="a", title="X [CBZ]", indexer="t", protocol="torrent",
                size_bytes=100_000, seeders=10),
    ]
    assert pick_release(releases, profile=p) is None


def test_comic_import_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)

    download = tmp_path / "downloads" / "Saga V01"
    download.mkdir(parents=True)
    source = download / "Saga V01.cbz"
    source.write_bytes(b"comic data here")

    with SessionLocal() as session:
        author = Author(name="Brian K. Vaughan")
        session.add(author)
        session.flush()
        book = Book(
            title="Saga, Volume 1",
            author_id=author.id,
            want_ebook=False,
            want_comic=True,
        )
        session.add(book)
        session.flush()
        grab = Grab(
            book_id=book.id,
            release_title="Saga V01 [CBZ]",
            info_hash="cafe" * 10,
            indexer="test",
            format=MediaFormat.COMIC,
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
        assert edition.format == MediaFormat.COMIC
        assert edition.quality == "cbz"
        # Comics land under <library>/<author>/comics/<title>.cbz
        dest = Path(edition.file_path)
        assert dest.is_file()
        assert dest.read_bytes() == b"comic data here"
        assert "comics" in dest.parts
