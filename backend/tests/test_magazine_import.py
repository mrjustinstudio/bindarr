"""Magazine import path coverage."""

from __future__ import annotations

from pathlib import Path

import pytest

from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.indexers import Release
from bindarr.models import (
    Author,
    Book,
    BookStatus,
    Edition,
    Grab,
    GrabStatus,
    MediaFormat,
)
from bindarr.services.import_pipeline import find_magazine_file, import_grab
from bindarr.services.grab_sweep import pick_release
from bindarr.services.quality import DEFAULT_MAGAZINE_PROFILE


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def test_find_magazine_file_picks_largest_pdf(tmp_path):
    folder = tmp_path / "download"
    folder.mkdir()
    (folder / "preview.pdf").write_bytes(b"x" * 100)
    (folder / "issue.pdf").write_bytes(b"x" * 5_000_000)
    assert find_magazine_file(folder).name == "issue.pdf"


def test_find_magazine_file_skips_audio(tmp_path):
    folder = tmp_path / "download"
    folder.mkdir()
    (folder / "ch01.mp3").write_bytes(b"x" * 5_000_000)
    assert find_magazine_file(folder) is None


def test_pick_release_uses_magazine_profile():
    """Magazine profile prefers pdf over cbz."""
    releases = [
        Release(guid="a", title="National Geographic March 2024 [CBZ]", indexer="t",
                protocol="torrent", size_bytes=20_000_000, seeders=10),
        Release(guid="b", title="National Geographic March 2024 [PDF]", indexer="t",
                protocol="torrent", size_bytes=20_000_000, seeders=2),
    ]
    chosen = pick_release(releases, profile=DEFAULT_MAGAZINE_PROFILE)
    assert chosen.guid == "b"


def test_magazine_import_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)

    download = tmp_path / "downloads" / "NatGeo March 2024"
    download.mkdir(parents=True)
    source = download / "NatGeo-March-2024.pdf"
    source.write_bytes(b"magazine pdf bytes")

    with SessionLocal() as session:
        author = Author(name="National Geographic")
        session.add(author)
        session.flush()
        book = Book(
            title="National Geographic — March 2024",
            author_id=author.id,
            want_ebook=False,
            want_magazine=True,
        )
        session.add(book)
        session.flush()
        grab = Grab(
            book_id=book.id,
            release_title="NatGeo March 2024 [PDF]",
            info_hash="dada" * 10,
            indexer="test",
            format=MediaFormat.MAGAZINE,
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
        assert edition.format == MediaFormat.MAGAZINE
        assert edition.quality == "pdf"
        dest = Path(edition.file_path)
        assert dest.is_file()
        assert dest.read_bytes() == b"magazine pdf bytes"
        # Kavita layout: Magazines/<title>/... (no series here, so straight under Magazines)
        assert "Magazines" in dest.parts
