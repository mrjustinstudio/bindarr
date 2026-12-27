"""Quality cutoff + upgrade flow tests.

`is_below_cutoff` is pure and tested directly. `pick_release(min_format=...)`
verifies the picker rejects same-or-worse releases. The end-to-end import
upgrade test exercises _import_ebook against an existing Edition, asserting
the row is reused, the new file is in place, and the old file is removed.
"""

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
from bindarr.services.grab_sweep import pick_release
from bindarr.services.import_pipeline import import_grab
from bindarr.services.quality import QualityProfile


# ---- is_below_cutoff -------------------------------------------------------

def _profile(cutoff):
    return QualityProfile(
        format_order=["epub", "kepub", "mobi", "azw3", "pdf"],
        min_size_mb=0,
        max_size_mb=200,
        cutoff=cutoff,
    )


def test_is_below_cutoff_disabled_when_none():
    p = _profile(None)
    assert p.is_below_cutoff("pdf") is False
    assert p.is_below_cutoff("epub") is False
    assert p.is_below_cutoff(None) is False


def test_is_below_cutoff_at_threshold():
    p = _profile("mobi")
    assert p.is_below_cutoff("epub") is False     # better
    assert p.is_below_cutoff("kepub") is False    # better
    assert p.is_below_cutoff("mobi") is False     # at cutoff
    assert p.is_below_cutoff("azw3") is True      # worse
    assert p.is_below_cutoff("pdf") is True       # worse


def test_is_below_cutoff_unknown_format():
    p = _profile("mobi")
    assert p.is_below_cutoff("doc") is True   # not in order — counts as worse
    assert p.is_below_cutoff(None) is True


def test_is_below_cutoff_invalid_cutoff_treated_as_disabled():
    p = QualityProfile(format_order=["epub"], cutoff="mobi")  # cutoff not in order
    assert p.is_below_cutoff("pdf") is False


# ---- pick_release with min_format -----------------------------------------

def _r(**kw) -> Release:
    base = dict(
        guid=kw.pop("guid", "g"),
        title=kw.pop("title", "x"),
        indexer=kw.pop("indexer", "test"),
        protocol=kw.pop("protocol", "torrent"),
        size_bytes=kw.pop("size_bytes", 5 * 1024 * 1024),
        seeders=kw.pop("seeders", 5),
    )
    base.update(kw)
    return Release(**base)


def test_pick_release_min_format_picks_strictly_better():
    p = _profile("mobi")
    releases = [
        _r(guid="a", title="Book [PDF]"),
        _r(guid="b", title="Book [MOBI]"),
        _r(guid="c", title="Book [EPUB]"),
    ]
    chosen = pick_release(releases, profile=p, min_format="pdf")
    # PDF is min — must be strictly better. EPUB beats MOBI.
    assert chosen.guid == "c"


def test_pick_release_min_format_returns_none_when_no_improvement():
    p = _profile("mobi")
    releases = [
        _r(guid="a", title="Book [PDF]"),
        _r(guid="b", title="Book (random)"),  # unknown format
    ]
    # Existing PDF, no better release → None.
    assert pick_release(releases, profile=p, min_format="pdf") is None


def test_pick_release_min_format_excludes_same_quality():
    p = _profile("mobi")
    releases = [_r(guid="a", title="Book [MOBI]", seeders=100)]
    # Existing MOBI; same quality doesn't count as upgrade even with more seeders.
    assert pick_release(releases, profile=p, min_format="mobi") is None


# ---- end-to-end upgrade import ---------------------------------------------

@pytest.fixture(autouse=True)
def _reset_db_and_library(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def test_import_grab_upgrade_replaces_in_place(tmp_path, monkeypatch):
    """Existing PDF Edition gets upgraded to EPUB; old file removed."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)

    # Set up a book with an existing PDF Edition pointing at a real file.
    library_pdf_dir = tmp_path / "library" / "Dan Simmons"
    library_pdf_dir.mkdir(parents=True)
    old_file = library_pdf_dir / "Hyperion.pdf"
    old_file.write_bytes(b"old pdf bytes")

    download = tmp_path / "downloads" / "Hyperion EPUB"
    download.mkdir(parents=True)
    new_source = download / "Hyperion.epub"
    new_source.write_bytes(b"new epub bytes")

    with SessionLocal() as session:
        author = Author(name="Dan Simmons")
        session.add(author)
        session.flush()
        book = Book(title="Hyperion", author_id=author.id)
        session.add(book)
        session.flush()
        existing = Edition(
            book_id=book.id,
            format=MediaFormat.EBOOK,
            quality="pdf",
            source="prowlarr",
            file_path=str(old_file),
        )
        session.add(existing)
        grab = Grab(
            book_id=book.id,
            release_title="Hyperion EPUB upgrade",
            info_hash="up" * 20,
            indexer="prowlarr-test",
            format=MediaFormat.EBOOK,
            status=GrabStatus.GRABBED,
        )
        session.add(grab)
        session.commit()
        grab_id = grab.id
        book_id = book.id
        existing_id = existing.id

    with SessionLocal() as session:
        grab = session.get(Grab, grab_id)
        assert import_grab(session, grab, download) is True

    with SessionLocal() as session:
        # Same Edition row reused — upgrade is in-place.
        editions = session.query(Edition).filter(Edition.book_id == book_id).all()
        assert len(editions) == 1
        edition = editions[0]
        assert edition.id == existing_id
        assert edition.quality == "epub"

        new_path = Path(edition.file_path)
        assert new_path.exists()
        assert new_path.read_bytes() == b"new epub bytes"
        # Old file is gone.
        assert not old_file.exists()

        book = session.get(Book, book_id)
        assert book.status == BookStatus.DOWNLOADED


def test_failed_upgrade_keeps_old_file(tmp_path, monkeypatch):
    """If the new release has no ebook file, the old file must survive."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)

    library_dir = tmp_path / "library" / "Dan Simmons"
    library_dir.mkdir(parents=True)
    old_file = library_dir / "Hyperion.pdf"
    old_file.write_bytes(b"keep me")

    download = tmp_path / "downloads" / "junk"
    download.mkdir(parents=True)
    (download / "readme.txt").write_bytes(b"no ebook here")

    with SessionLocal() as session:
        author = Author(name="Dan Simmons")
        session.add(author)
        session.flush()
        book = Book(title="Hyperion", author_id=author.id)
        session.add(book)
        session.flush()
        existing = Edition(
            book_id=book.id,
            format=MediaFormat.EBOOK,
            quality="pdf",
            source="prowlarr",
            file_path=str(old_file),
        )
        session.add(existing)
        grab = Grab(
            book_id=book.id,
            release_title="botched upgrade",
            info_hash="ba" * 20,
            indexer="prowlarr-test",
            format=MediaFormat.EBOOK,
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
        # Old file still there.
        assert old_file.exists()
        assert old_file.read_bytes() == b"keep me"
        # Edition's file_path unchanged.
        edition = session.query(Edition).filter(Edition.book_id == book_id).one()
        assert edition.file_path == str(old_file)
        assert edition.quality == "pdf"
        # Book remains DOWNLOADED — we still have the old edition.
        book = session.get(Book, book_id)
        assert book.status == BookStatus.DOWNLOADED
        # Grab marked failed.
        grab = session.get(Grab, grab_id)
        assert grab.status == GrabStatus.FAILED
