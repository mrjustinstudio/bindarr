"""Manual import + retry endpoint coverage."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.main import app
from bindarr.models import (
    Author,
    Book,
    BookStatus,
    Edition,
    Grab,
    GrabStatus,
    MediaFormat,
)


@pytest.fixture(autouse=True)
def _reset_db_and_library(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


# ---- /import/scan ---------------------------------------------------------

def test_scan_returns_individual_ebook_files(tmp_path):
    folder = tmp_path / "downloads"
    folder.mkdir()
    (folder / "book.epub").write_bytes(b"x" * 1000)
    (folder / "other.mobi").write_bytes(b"x" * 500)
    (folder / "ignore.txt").write_bytes(b"junk")

    with TestClient(app) as c:
        r = c.post("/api/import/scan", json={"path": str(folder)})
        assert r.status_code == 200
        out = r.json()
        names = sorted(c["name"] for c in out["candidates"])
        assert names == ["book.epub", "other.mobi"]
        formats = {c["name"]: c["format"] for c in out["candidates"]}
        assert formats["book.epub"] == "ebook"
        assert formats["other.mobi"] == "ebook"


def test_scan_groups_audiobook_folder(tmp_path):
    """A folder with multiple audio files becomes a single audiobook candidate;
    individual chapter files are not listed."""
    root = tmp_path / "downloads"
    root.mkdir()
    audio_dir = root / "Hyperion Audiobook"
    audio_dir.mkdir()
    (audio_dir / "ch01.mp3").write_bytes(b"x" * 100)
    (audio_dir / "ch02.mp3").write_bytes(b"x" * 100)
    # A standalone ebook at the same level
    (root / "Hyperion.epub").write_bytes(b"x" * 100)

    with TestClient(app) as c:
        r = c.post("/api/import/scan", json={"path": str(root)})
        assert r.status_code == 200
        out = r.json()
        cands = out["candidates"]
        # We expect exactly 2: the audiobook folder + the epub file.
        assert len(cands) == 2
        by_format = {x["format"]: x for x in cands}
        assert by_format["audiobook"]["is_dir"] is True
        assert by_format["audiobook"]["name"] == "Hyperion Audiobook"
        assert by_format["ebook"]["name"] == "Hyperion.epub"


def test_scan_pdf_defaults_to_ebook(tmp_path):
    f = tmp_path / "single.pdf"
    f.write_bytes(b"x" * 100)

    with TestClient(app) as c:
        r = c.post("/api/import/scan", json={"path": str(f)})
        out = r.json()
        assert len(out["candidates"]) == 1
        assert out["candidates"][0]["format"] == "ebook"


def test_scan_404_for_missing_path():
    with TestClient(app) as c:
        r = c.post("/api/import/scan", json={"path": "/nope/doesnt/exist/abc"})
        assert r.status_code == 400


# ---- /import/run ----------------------------------------------------------

def test_run_imports_a_single_ebook(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)

    source = tmp_path / "Hyperion.epub"
    source.write_bytes(b"epub bytes")

    # Set up a Book that doesn't yet want ebooks (manual import flips the flag).
    with SessionLocal() as session:
        author = Author(name="Dan Simmons")
        session.add(author)
        session.flush()
        book = Book(title="Hyperion", author_id=author.id, want_ebook=False)
        session.add(book)
        session.commit()
        book_id = book.id

    with TestClient(app) as c:
        r = c.post(
            "/api/import/run",
            json={"path": str(source), "book_id": book_id, "format": "ebook"},
        )
        assert r.status_code == 200, r.text

    with SessionLocal() as session:
        book = session.get(Book, book_id)
        assert book.want_ebook is True  # auto-flipped on
        editions = session.query(Edition).filter(Edition.book_id == book_id).all()
        assert len(editions) == 1
        edition = editions[0]
        assert edition.format == MediaFormat.EBOOK
        assert edition.quality == "epub"
        assert Path(edition.file_path).exists()
        # Synthetic Grab is recorded with indexer="manual"
        grabs = session.query(Grab).filter(Grab.book_id == book_id).all()
        assert len(grabs) == 1
        assert grabs[0].indexer == "manual"
        assert grabs[0].status == GrabStatus.IMPORTED
        assert book.status == BookStatus.DOWNLOADED


def test_run_404_for_missing_book(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    source = tmp_path / "x.epub"
    source.write_bytes(b"x")

    with TestClient(app) as c:
        r = c.post(
            "/api/import/run",
            json={"path": str(source), "book_id": 9999, "format": "ebook"},
        )
        assert r.status_code == 404


def test_run_400_for_unknown_format(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    source = tmp_path / "x.epub"
    source.write_bytes(b"x")

    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        book = Book(title="T", author_id=author.id)
        session.add(book)
        session.commit()
        book_id = book.id

    with TestClient(app) as c:
        r = c.post(
            "/api/import/run",
            json={"path": str(source), "book_id": book_id, "format": "podcast"},
        )
        assert r.status_code == 400


# ---- /queue/{id}/retry validation ----------------------------------------

def test_retry_rejects_non_failed_grab(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        book = Book(title="T", author_id=author.id)
        session.add(book)
        session.flush()
        grab = Grab(
            book_id=book.id,
            release_title="x",
            info_hash="abc" * 13 + "a",
            indexer="prowlarr",
            format=MediaFormat.EBOOK,
            status=GrabStatus.GRABBED,  # not failed
        )
        session.add(grab)
        session.commit()
        grab_id = grab.id

    with TestClient(app) as c:
        r = c.post(f"/api/queue/{grab_id}/retry")
        assert r.status_code == 400
        assert "failed" in r.json()["detail"].lower()


def test_retry_rejects_grab_without_info_hash(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        book = Book(title="T", author_id=author.id)
        session.add(book)
        session.flush()
        grab = Grab(
            book_id=book.id,
            release_title="x",
            info_hash=None,  # non-magnet
            indexer="manual",
            format=MediaFormat.EBOOK,
            status=GrabStatus.FAILED,
            error="boom",
        )
        session.add(grab)
        session.commit()
        grab_id = grab.id

    with TestClient(app) as c:
        r = c.post(f"/api/queue/{grab_id}/retry")
        assert r.status_code == 400
        assert "manual import" in r.json()["detail"].lower()
