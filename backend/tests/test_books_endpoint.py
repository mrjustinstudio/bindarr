"""Format-agnostic /api/books surface for the detail page."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.main import app
from bindarr.models import Author, Book, Edition, MediaFormat


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def _seed():
    with SessionLocal() as session:
        author = Author(name="Dan Simmons")
        session.add(author)
        session.flush()
        book = Book(
            title="Hyperion",
            author_id=author.id,
            want_ebook=True,
            want_audiobook=False,
            isbn13="9780553283686",
            publisher="Doubleday",
        )
        session.add(book)
        session.commit()
        return book.id


def test_books_get_returns_format_agnostic_view():
    book_id = _seed()
    with TestClient(app) as c:
        r = c.get(f"/api/books/{book_id}")
        assert r.status_code == 200
        body = r.json()
        # Same BookOut shape the format-prefixed endpoints emit.
        assert body["title"] == "Hyperion"
        assert body["author"] == "Dan Simmons"
        assert body["want_ebook"] is True
        assert body["want_audiobook"] is False
        assert body["isbn13"] == "9780553283686"
        assert body["publisher"] == "Doubleday"


def test_books_get_404_on_missing():
    with TestClient(app) as c:
        r = c.get("/api/books/99999")
        assert r.status_code == 404


def test_books_patch_updates_without_format_in_url():
    book_id = _seed()
    with TestClient(app) as c:
        r = c.patch(f"/api/books/{book_id}", json={"want_audiobook": True})
        assert r.status_code == 200
        assert r.json()["want_audiobook"] is True
        # Re-read via the per-format endpoint to confirm the change persisted.
        r2 = c.get(f"/api/ebooks/{book_id}")
        assert r2.json()["want_audiobook"] is True


def test_books_patch_description_overrides_and_preserves_newlines():
    """description accepts a manual override, trims outer whitespace
    but preserves internal newlines so multi-paragraph blurbs render
    correctly. Empty string clears."""
    book_id = _seed()
    text = "  First paragraph.\n\nSecond paragraph.  "
    with TestClient(app) as c:
        r = c.patch(f"/api/books/{book_id}", json={"description": text})
        assert r.status_code == 200
        assert r.json()["description"] == "First paragraph.\n\nSecond paragraph."
        # Empty string clears.
        r = c.patch(f"/api/books/{book_id}", json={"description": ""})
        assert r.json()["description"] is None


def test_books_patch_cover_url_overrides_and_clears():
    """cover_url accepts a manual override (operator-provided URL) and
    treats empty string as 'clear' so the rescan loop refills it from
    the provider on the next pass. Whitespace is trimmed."""
    book_id = _seed()
    with TestClient(app) as c:
        # Set a manual cover URL.
        r = c.patch(
            f"/api/books/{book_id}",
            json={"cover_url": "  https://example.com/x.jpg  "},
        )
        assert r.status_code == 200
        assert r.json()["cover_url"] == "https://example.com/x.jpg"
        # Empty string clears.
        r = c.patch(f"/api/books/{book_id}", json={"cover_url": ""})
        assert r.json()["cover_url"] is None


def test_books_editions_returns_owned_rows():
    """/books/{id}/editions returns the Edition rows for this book —
    includes pre-import rows (file_path null) so callers can distinguish
    in-flight slots from acquired files."""
    book_id = _seed()
    with SessionLocal() as session:
        # Imported edition.
        session.add(Edition(
            book_id=book_id,
            format=MediaFormat.EBOOK,
            file_path="/lib/h.epub",
            quality="epub",
            size_bytes=4096,
            source="prowlarr",
            download_client="qbittorrent",
        ))
        # Pre-import slot — file_path null.
        session.add(Edition(
            book_id=book_id,
            format=MediaFormat.AUDIOBOOK,
            file_path=None,
            quality=None,
            size_bytes=None,
        ))
        session.commit()

    with TestClient(app) as c:
        r = c.get(f"/api/books/{book_id}/editions")
        assert r.status_code == 200
        rows = r.json()
        assert len(rows) == 2
        # Sorted by format asc then id; ebook (e) before audiobook (a)?
        # Actually MediaFormat is an enum — sort order is by value string.
        # "audiobook" < "ebook" alphabetically, so audiobook lands first.
        formats = [r["format"] for r in rows]
        assert formats == sorted(formats)
        epub = next(r for r in rows if r["format"] == "ebook")
        assert epub["file_path"] == "/lib/h.epub"
        assert epub["size_bytes"] == 4096
        assert epub["source"] == "prowlarr"
        assert epub["download_client"] == "qbittorrent"
        # Pre-import slot retains its nulls — caller decides how to
        # render "owned vs in-flight."
        slot = next(r for r in rows if r["format"] == "audiobook")
        assert slot["file_path"] is None
        assert slot["size_bytes"] is None


def test_books_editions_404_on_missing_book():
    with TestClient(app) as c:
        assert c.get("/api/books/9999/editions").status_code == 404


def test_patch_edition_path_validates_existence(tmp_path):
    """PATCH refuses a path that isn't on disk — the operator gets
    immediate feedback rather than silently corrupting the row."""
    book_id = _seed()
    real = tmp_path / "real.epub"
    real.write_bytes(b"x")
    with SessionLocal() as session:
        ed = Edition(book_id=book_id, format=MediaFormat.EBOOK, file_path=str(real))
        session.add(ed)
        session.commit()
        edition_id = ed.id

    with TestClient(app) as c:
        # Bad path → 400.
        bad = str(tmp_path / "nope.epub")
        r = c.patch(
            f"/api/books/{book_id}/editions/{edition_id}",
            json={"file_path": bad},
        )
        assert r.status_code == 400
        assert "not found" in r.json()["detail"].lower()


def test_patch_edition_path_updates_size_and_status(tmp_path):
    """Successful PATCH re-measures the new file and recomputes the
    book's status. Lets the operator repair a row after moving a file
    outside Bindarr."""
    book_id = _seed()
    old = tmp_path / "old.epub"
    old.write_bytes(b"x")
    new = tmp_path / "new.epub"
    new.write_bytes(b"y" * 4096)
    with SessionLocal() as session:
        ed = Edition(
            book_id=book_id, format=MediaFormat.EBOOK,
            file_path=str(old), size_bytes=1,
        )
        session.add(ed)
        session.commit()
        edition_id = ed.id

    with TestClient(app) as c:
        r = c.patch(
            f"/api/books/{book_id}/editions/{edition_id}",
            json={"file_path": str(new)},
        )
        assert r.status_code == 200
        body = r.json()
        assert body["file_path"].endswith("new.epub")
        assert body["size_bytes"] == 4096
        assert body["file_present"] is True


def test_patch_edition_404_on_wrong_book(tmp_path):
    book_id = _seed()
    real = tmp_path / "real.epub"
    real.write_bytes(b"x")
    with SessionLocal() as session:
        ed = Edition(book_id=book_id, format=MediaFormat.EBOOK, file_path=str(real))
        session.add(ed)
        session.commit()
        edition_id = ed.id

    with TestClient(app) as c:
        # Path exists, but the edition doesn't belong to the requested book.
        r = c.patch(
            f"/api/books/9999/editions/{edition_id}",
            json={"file_path": str(real)},
        )
        assert r.status_code == 404


def test_create_edition_manual_link(tmp_path):
    """Manual edition creation: registers a file as an Edition without
    grab/import. Source = 'manual' so stats can bucket it correctly."""
    book_id = _seed()
    f = tmp_path / "manual.epub"
    f.write_bytes(b"x" * 2048)
    with TestClient(app) as c:
        r = c.post(
            f"/api/books/{book_id}/editions",
            json={"format": "ebook", "file_path": str(f), "quality": "epub"},
        )
        assert r.status_code == 201
        body = r.json()
        assert body["format"] == "ebook"
        assert body["source"] == "manual"
        assert body["size_bytes"] == 2048
        assert body["quality"] == "epub"
        assert body["file_present"] is True


def test_create_edition_refuses_duplicate(tmp_path):
    """Can't manually create a second Edition for the same (book,
    format) when one already has a file_path. Operator should edit
    the existing row instead."""
    book_id = _seed()
    f = tmp_path / "manual.epub"
    f.write_bytes(b"x")
    with SessionLocal() as session:
        session.add(Edition(book_id=book_id, format=MediaFormat.EBOOK, file_path=str(f)))
        session.commit()

    g = tmp_path / "second.epub"
    g.write_bytes(b"y")
    with TestClient(app) as c:
        r = c.post(
            f"/api/books/{book_id}/editions",
            json={"format": "ebook", "file_path": str(g)},
        )
        assert r.status_code == 409


def test_create_edition_validates_path_exists(tmp_path):
    book_id = _seed()
    with TestClient(app) as c:
        r = c.post(
            f"/api/books/{book_id}/editions",
            json={"format": "ebook", "file_path": str(tmp_path / "nope.epub")},
        )
        assert r.status_code == 400


def test_rename_edition_moves_to_canonical_path(tmp_path, monkeypatch):
    """rename re-runs render_path and moves the file in place when the
    current path differs from canonical. Doesn't re-measure size since
    a rename leaves bytes unchanged."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    library = tmp_path / "library"
    library.mkdir()
    monkeypatch.setattr(settings.__class__, "library_dir", property(lambda self: library))

    book_id = _seed()
    src = tmp_path / "loose" / "out-of-place.epub"
    src.parent.mkdir(parents=True)
    src.write_bytes(b"x" * 256)

    with SessionLocal() as session:
        ed = Edition(book_id=book_id, format=MediaFormat.EBOOK, file_path=str(src))
        session.add(ed)
        session.commit()
        edition_id = ed.id

    with TestClient(app) as c:
        r = c.post(f"/api/books/{book_id}/editions/{edition_id}/rename")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["renamed"] is True
        assert "out-of-place.epub" not in body["to"]
        # Source file is gone; canonical destination exists.
        assert not src.exists()
        assert Path(body["to"]).exists()


def test_rename_edition_noop_when_already_canonical(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    library = tmp_path / "library"
    library.mkdir()
    monkeypatch.setattr(settings.__class__, "library_dir", property(lambda self: library))

    book_id = _seed()
    # Compute the canonical path the way render_path would.
    canonical = library / "Dan Simmons" / "Hyperion" / "Hyperion.epub"
    canonical.parent.mkdir(parents=True)
    canonical.write_bytes(b"x")

    with SessionLocal() as session:
        ed = Edition(book_id=book_id, format=MediaFormat.EBOOK, file_path=str(canonical))
        session.add(ed)
        session.commit()
        edition_id = ed.id

    with TestClient(app) as c:
        r = c.post(f"/api/books/{book_id}/editions/{edition_id}/rename")
        assert r.status_code == 200
        body = r.json()
        assert body["renamed"] is False
        assert canonical.exists()


def test_rename_edition_refuses_on_existing_target(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    library = tmp_path / "library"
    library.mkdir()
    monkeypatch.setattr(settings.__class__, "library_dir", property(lambda self: library))

    book_id = _seed()
    src = tmp_path / "loose" / "src.epub"
    src.parent.mkdir(parents=True)
    src.write_bytes(b"x")
    # Pre-create the canonical destination with different content —
    # rename must refuse to clobber.
    canonical = library / "Dan Simmons" / "Hyperion" / "Hyperion.epub"
    canonical.parent.mkdir(parents=True)
    canonical.write_bytes(b"PREEXISTING")

    with SessionLocal() as session:
        ed = Edition(book_id=book_id, format=MediaFormat.EBOOK, file_path=str(src))
        session.add(ed)
        session.commit()
        edition_id = ed.id

    with TestClient(app) as c:
        r = c.post(f"/api/books/{book_id}/editions/{edition_id}/rename")
        assert r.status_code == 409
        # Source still in place; preexisting destination untouched.
        assert src.exists()
        assert canonical.read_bytes() == b"PREEXISTING"


def test_rename_edition_refuses_when_source_missing(tmp_path):
    book_id = _seed()
    with SessionLocal() as session:
        ed = Edition(book_id=book_id, format=MediaFormat.EBOOK,
                     file_path=str(tmp_path / "gone.epub"))
        session.add(ed)
        session.commit()
        edition_id = ed.id

    with TestClient(app) as c:
        r = c.post(f"/api/books/{book_id}/editions/{edition_id}/rename")
        assert r.status_code == 400


def test_books_editions_reports_file_present(tmp_path):
    """Each edition row carries file_present: true when the recorded path
    exists, false when it doesn't, null for pre-import slots. The same
    signal that drives the Library audit, surfaced per-book so the UI
    can flag a missing edition right next to its Remove button."""
    book_id = _seed()
    real = tmp_path / "real.epub"
    real.write_bytes(b"x")
    phantom = tmp_path / "gone.epub"
    with SessionLocal() as session:
        session.add(Edition(book_id=book_id, format=MediaFormat.EBOOK, file_path=str(real)))
        session.add(Edition(book_id=book_id, format=MediaFormat.AUDIOBOOK, file_path=str(phantom)))
        session.add(Edition(book_id=book_id, format=MediaFormat.COMIC, file_path=None))
        session.commit()
    with TestClient(app) as c:
        rows = c.get(f"/api/books/{book_id}/editions").json()
    by_fmt = {r["format"]: r for r in rows}
    assert by_fmt["ebook"]["file_present"] is True
    assert by_fmt["audiobook"]["file_present"] is False
    assert by_fmt["comic"]["file_present"] is None


def test_books_editions_empty_for_book_with_no_rows():
    book_id = _seed()
    with TestClient(app) as c:
        assert c.get(f"/api/books/{book_id}/editions").json() == []


def test_delete_edition_keeps_file_by_default(tmp_path):
    """Default delete_file=false drops the row but leaves the file alone —
    so qBittorrent can keep seeding."""
    book_id = _seed()
    real_file = tmp_path / "h.epub"
    real_file.write_bytes(b"x" * 100)
    with SessionLocal() as session:
        session.add(Edition(
            book_id=book_id,
            format=MediaFormat.EBOOK,
            file_path=str(real_file),
            quality="epub",
            size_bytes=100,
        ))
        session.commit()
        edition_id = session.query(Edition).filter(Edition.book_id == book_id).one().id

    with TestClient(app) as c:
        r = c.delete(f"/api/books/{book_id}/editions/{edition_id}")
        assert r.status_code == 200
        body = r.json()
        assert body == {"deleted": True, "file_deleted": False}

    # Row gone, file still on disk.
    with SessionLocal() as session:
        assert session.query(Edition).filter(Edition.id == edition_id).first() is None
    assert real_file.exists()


def test_delete_edition_with_file_removes_file(tmp_path):
    book_id = _seed()
    real_file = tmp_path / "library" / "h.epub"
    real_file.parent.mkdir(parents=True, exist_ok=True)
    real_file.write_bytes(b"y" * 100)
    with SessionLocal() as session:
        session.add(Edition(
            book_id=book_id,
            format=MediaFormat.EBOOK,
            file_path=str(real_file),
            size_bytes=100,
        ))
        session.commit()
        edition_id = session.query(Edition).filter(Edition.book_id == book_id).one().id

    with TestClient(app) as c:
        r = c.delete(f"/api/books/{book_id}/editions/{edition_id}?delete_file=true")
        assert r.json() == {"deleted": True, "file_deleted": True}
    assert not real_file.exists()


def test_delete_edition_with_audiobook_folder_rmtrees(tmp_path):
    book_id = _seed()
    folder = tmp_path / "library" / "audiobook"
    folder.mkdir(parents=True)
    (folder / "ch01.mp3").write_bytes(b"a" * 50)
    (folder / "ch02.mp3").write_bytes(b"b" * 50)
    with SessionLocal() as session:
        session.add(Edition(
            book_id=book_id,
            format=MediaFormat.AUDIOBOOK,
            file_path=str(folder),
        ))
        session.commit()
        edition_id = session.query(Edition).filter(Edition.book_id == book_id).one().id

    with TestClient(app) as c:
        r = c.delete(f"/api/books/{book_id}/editions/{edition_id}?delete_file=true")
        assert r.json() == {"deleted": True, "file_deleted": True}
    assert not folder.exists()


def test_delete_edition_with_missing_file_still_drops_row(tmp_path):
    """If the file went away outside Bindarr, removal still succeeds —
    the row gets deleted, file_deleted is False since we didn't actually
    remove anything (it was already gone)."""
    book_id = _seed()
    with SessionLocal() as session:
        session.add(Edition(
            book_id=book_id,
            format=MediaFormat.EBOOK,
            file_path=str(tmp_path / "ghost.epub"),  # never created
        ))
        session.commit()
        edition_id = session.query(Edition).filter(Edition.book_id == book_id).one().id

    with TestClient(app) as c:
        r = c.delete(f"/api/books/{book_id}/editions/{edition_id}?delete_file=true")
        assert r.json() == {"deleted": True, "file_deleted": False}


def test_delete_book_drops_book_editions_and_grabs():
    """DELETE /api/books/{id} cleans up the book + cascades to editions
    + explicitly drops grabs (which lack a schema-level cascade)."""
    book_id = _seed()
    with SessionLocal() as session:
        from bindarr.models import Grab, GrabStatus
        session.add(Edition(
            book_id=book_id, format=MediaFormat.EBOOK,
            file_path="/x.epub", size_bytes=100,
        ))
        session.add(Grab(
            book_id=book_id,
            release_title="x",
            info_hash="aa" * 20,
            indexer="t",
            format=MediaFormat.EBOOK,
            status=GrabStatus.IMPORTED,
        ))
        session.commit()

    with TestClient(app) as c:
        r = c.delete(f"/api/books/{book_id}")
        assert r.status_code == 200
        body = r.json()
        assert body["deleted"] is True
        assert body["editions_dropped"] == 1
        assert body["grabs_dropped"] == 1
        assert body["files_deleted"] == 0  # delete_files default is false

    with SessionLocal() as session:
        from bindarr.models import Grab
        assert session.get(Book, book_id) is None
        assert session.query(Edition).filter(Edition.book_id == book_id).count() == 0
        assert session.query(Grab).filter(Grab.book_id == book_id).count() == 0


def test_delete_book_with_files_removes_them(tmp_path):
    book_id = _seed()
    real_file = tmp_path / "library" / "x.epub"
    real_file.parent.mkdir(parents=True, exist_ok=True)
    real_file.write_bytes(b"x" * 100)
    audiobook_dir = tmp_path / "library" / "audiobook"
    audiobook_dir.mkdir()
    (audiobook_dir / "ch01.mp3").write_bytes(b"a" * 50)

    with SessionLocal() as session:
        session.add(Edition(
            book_id=book_id, format=MediaFormat.EBOOK,
            file_path=str(real_file), size_bytes=100,
        ))
        session.add(Edition(
            book_id=book_id, format=MediaFormat.AUDIOBOOK,
            file_path=str(audiobook_dir),
        ))
        session.commit()

    with TestClient(app) as c:
        r = c.delete(f"/api/books/{book_id}?delete_files=true")
        body = r.json()
        assert body["files_deleted"] == 2
    assert not real_file.exists()
    assert not audiobook_dir.exists()


def test_delete_book_404_on_missing():
    with TestClient(app) as c:
        assert c.delete("/api/books/9999").status_code == 404


def test_delete_edition_404_on_bad_ids():
    book_id = _seed()
    with TestClient(app) as c:
        # Edition doesn't exist for this book.
        assert c.delete(f"/api/books/{book_id}/editions/9999").status_code == 404
        # Edition exists but on a different book — cross-book deletion not allowed.
        with SessionLocal() as session:
            session.add(Edition(
                book_id=book_id, format=MediaFormat.EBOOK,
                file_path="/x.epub", size_bytes=10,
            ))
            session.commit()
            edition_id = session.query(Edition).filter(Edition.book_id == book_id).one().id
        assert c.delete(f"/api/books/9999/editions/{edition_id}").status_code == 404
