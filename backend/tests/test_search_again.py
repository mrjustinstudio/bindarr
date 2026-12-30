"""A bad copy reported in a request app (Requestarr): list a book's files,
then Search again blocks the release, deletes the file and searches."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from bindarr.api import books as books_api
from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.main import app
from bindarr.models import (
    Author,
    BlocklistEntry,
    Book,
    Edition,
    Grab,
    GrabStatus,
    MediaFormat,
    SearchState,
)
from bindarr.services import blocklist


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


@pytest.fixture
def searched(monkeypatch):
    calls: list[list[int]] = []

    async def fake(book_ids, respect_hold=True):
        calls.append(list(book_ids))
        return {"checked": len(book_ids), "grabbed": 0}

    monkeypatch.setattr(books_api.grab_sweep, "grab_for_books", fake)
    return calls


def _book(tmp_path, *, with_grab=True):
    # In the library folder (data_dir/library): Bindarr never removes a file outside it.
    epub = tmp_path / "library" / "Hyperion.epub"
    epub.parent.mkdir(parents=True, exist_ok=True)
    epub.write_bytes(b"x" * 10)
    folder = tmp_path / "library" / "Hyperion (audio)"
    folder.mkdir()
    (folder / "01.mp3").write_bytes(b"a")
    with SessionLocal() as s:
        author = Author(name="Dan Simmons")
        s.add(author)
        s.flush()
        book = Book(title="Hyperion", author_id=author.id, want_ebook=True, want_audiobook=False)
        s.add(book)
        s.flush()
        s.add(Edition(book_id=book.id, format=MediaFormat.EBOOK, file_path=str(epub), quality="epub"))
        s.add(Edition(book_id=book.id, format=MediaFormat.AUDIOBOOK, file_path=str(folder), quality="mp3"))
        if with_grab:
            s.add(
                Grab(
                    book_id=book.id,
                    release_title="Dan Simmons - Hyperion (retail epub)",
                    indexer="SomeIndexer",
                    format=MediaFormat.EBOOK,
                    status=GrabStatus.IMPORTED,
                )
            )
        s.add(SearchState(book_id=book.id, format=MediaFormat.EBOOK, misses=4))
        s.commit()
        return book.id, epub, folder


def test_listing_the_copies_of_a_book(tmp_path):
    book_id, _, _ = _book(tmp_path)
    with TestClient(app) as c:
        body = c.get(f"/api/books/{book_id}/files").json()
        assert c.get("/api/books/999/files").status_code == 404
    assert body["book_id"] == book_id and body["title"] == "Hyperion"
    files = {f["format"]: f for f in body["files"]}
    assert files["ebook"]["name"] == "Hyperion.epub"
    assert files["ebook"]["release"] == "Dan Simmons - Hyperion (retail epub)"
    assert files["audiobook"]["name"] == "Hyperion (audio)"
    assert files["audiobook"]["release"] is None


def test_search_again_blocks_deletes_and_searches(tmp_path, searched):
    book_id, epub, folder = _book(tmp_path)
    with SessionLocal() as s:
        s.get(Book, book_id).monitored = False
        s.commit()
    with TestClient(app) as c:
        r = c.post(
            f"/api/books/{book_id}/search-again", json={"format": "ebook", "reason": "Pages missing"}
        )
        assert r.status_code == 200, r.text
        assert r.json() == {
            "blocked": "Dan Simmons - Hyperion (retail epub)",
            "deleted": "Hyperion.epub",
            "searching": True,
        }
        files = c.get(f"/api/books/{book_id}/files").json()["files"]
    assert [f["format"] for f in files] == ["audiobook"]
    assert not epub.exists() and folder.exists()
    assert searched == [[book_id]]
    with SessionLocal() as s:
        book = s.get(Book, book_id)
        assert book.monitored and book.want_ebook
        assert s.query(SearchState).filter(SearchState.book_id == book_id).count() == 0
        entry = s.query(BlocklistEntry).one()
        assert entry.reason == "Reported as bad in Requestarr: Pages missing"
        skip = blocklist.skip_titles(s, book_id, MediaFormat.EBOOK)
        assert "Dan Simmons - Hyperion (retail epub)" in skip


def test_search_again_with_a_copy_imported_by_hand(tmp_path, searched):
    book_id, epub, _ = _book(tmp_path, with_grab=False)
    with TestClient(app) as c:
        r = c.post(f"/api/books/{book_id}/search-again", json={"format": "ebook"})
    assert r.json() == {"blocked": None, "deleted": "Hyperion.epub", "searching": True}
    assert not epub.exists()
    with SessionLocal() as s:
        assert s.query(BlocklistEntry).count() == 0


def test_search_again_needs_a_copy(tmp_path, searched):
    book_id, _, _ = _book(tmp_path)
    with TestClient(app) as c:
        r = c.post(f"/api/books/{book_id}/search-again", json={"format": "comic"})
        assert r.status_code == 404
        assert r.json()["detail"] == "Bindarr has no comic of that book."
        assert c.post("/api/books/999/search-again", json={"format": "ebook"}).status_code == 404
    assert searched == []


def test_nothing_changes_when_the_file_cant_be_deleted(tmp_path, searched, monkeypatch):
    book_id, epub, _ = _book(tmp_path)

    def broken(path, reason):
        raise PermissionError("read-only")

    monkeypatch.setattr(books_api.recycle, "remove", broken)
    with TestClient(app) as c:
        r = c.post(f"/api/books/{book_id}/search-again", json={"format": "ebook"})
        assert r.status_code == 500
        assert r.json()["detail"] == "Bindarr couldn't delete Hyperion.epub."
        assert len(c.get(f"/api/books/{book_id}/files").json()["files"]) == 2
    assert epub.exists() and searched == []
    with SessionLocal() as s:
        assert s.query(BlocklistEntry).count() == 0
