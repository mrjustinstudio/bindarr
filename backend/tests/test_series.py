"""Series logic tests.

matches_series + extract_series_position are pure and tested directly.
The API round-trip tests cover create/list/patch/delete and the PATCH-book
find-or-create flow.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.main import app
from bindarr.models import Author, Book
from bindarr.services.discovery import extract_series_position, matches_series


# ---- pure helpers ---------------------------------------------------------

def test_matches_series_substring_case_insensitive():
    assert matches_series("Hyperion", "Hyperion") is True
    assert matches_series("HYPERION CANTOS Vol. 1: Hyperion", "Hyperion") is True
    assert matches_series("The Fall of Hyperion", "Hyperion") is True  # known false-positive
    assert matches_series("Endymion", "Hyperion") is False


def test_matches_series_normalizes_whitespace():
    assert matches_series("Saga,   Volume 3", "Saga") is True


def test_extract_series_position_simple_number():
    assert extract_series_position("Saga, Volume 3", "Saga") == 3.0
    assert extract_series_position("Saga #12", "Saga") == 12.0
    assert extract_series_position("Hyperion Cantos Book 2: Hyperion", "Hyperion Cantos") == 2.0


def test_extract_series_position_decimal():
    assert extract_series_position("Saga 3.5", "Saga") == 3.5


def test_extract_series_position_returns_none_when_absent():
    assert extract_series_position("Hyperion", "Hyperion") is None
    # Strips series before scanning, so a number in the series name doesn't leak through.
    assert extract_series_position("1984", "1984") is None


# ---- API round-trip --------------------------------------------------------

@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def _make_author_and_book():
    with SessionLocal() as session:
        author = Author(name="Brian K. Vaughan")
        session.add(author)
        session.flush()
        book = Book(title="Saga, Volume 1", author_id=author.id)
        session.add(book)
        session.commit()
        return author.id, book.id


def test_create_list_get_series():
    author_id, _ = _make_author_and_book()
    with TestClient(app) as c:
        r = c.post("/api/series", json={"name": "Saga", "author_id": author_id})
        assert r.status_code == 200
        sid = r.json()["id"]

        r = c.get("/api/series")
        assert r.status_code == 200
        rows = r.json()
        assert len(rows) == 1
        assert rows[0]["name"] == "Saga"
        assert rows[0]["author"] == "Brian K. Vaughan"
        assert rows[0]["book_count"] == 0  # no books linked yet

        r = c.get(f"/api/series/{sid}")
        assert r.json()["monitored"] is False


def test_patch_series_toggle_monitored():
    author_id, _ = _make_author_and_book()
    with TestClient(app) as c:
        sid = c.post("/api/series", json={"name": "Saga", "author_id": author_id}).json()["id"]
        r = c.patch(f"/api/series/{sid}", json={"monitored": True})
        assert r.json()["monitored"] is True


def test_delete_series_clears_book_links():
    author_id, book_id = _make_author_and_book()
    with TestClient(app) as c:
        sid = c.post("/api/series", json={"name": "Saga", "author_id": author_id}).json()["id"]
        # Link the book via PATCH
        r = c.patch(f"/api/ebooks/{book_id}", json={"series_name": "Saga", "series_position": 1})
        assert r.status_code == 200
        assert r.json()["series_id"] == sid
        assert r.json()["series_position"] == 1.0

        c.delete(f"/api/series/{sid}")

        # Book persists but series link is cleared.
        r = c.get(f"/api/ebooks/{book_id}")
        assert r.status_code == 200
        assert r.json()["series_id"] is None
        assert r.json()["series_position"] is None


def test_patch_book_with_series_name_finds_or_creates():
    author_id, book_id = _make_author_and_book()
    with TestClient(app) as c:
        # No series exists yet — PATCH should create one.
        r = c.patch(f"/api/ebooks/{book_id}", json={"series_name": "Saga", "series_position": 1})
        assert r.status_code == 200
        body = r.json()
        assert body["series_name"] == "Saga"
        sid = body["series_id"]

        # Second book under same author with same series name reuses the row.
        with SessionLocal() as session:
            book2 = Book(title="Saga, Volume 2", author_id=author_id)
            session.add(book2)
            session.commit()
            book2_id = book2.id

        r = c.patch(f"/api/ebooks/{book2_id}", json={"series_name": "Saga", "series_position": 2})
        assert r.json()["series_id"] == sid

        # /api/series/{sid}/books returns both ordered by position.
        r = c.get(f"/api/series/{sid}/books")
        titles = [b["title"] for b in r.json()]
        assert titles == ["Saga, Volume 1", "Saga, Volume 2"]


def test_clear_series_removes_link():
    author_id, book_id = _make_author_and_book()
    with TestClient(app) as c:
        c.patch(f"/api/ebooks/{book_id}", json={"series_name": "Saga", "series_position": 1})
        r = c.patch(f"/api/ebooks/{book_id}", json={"clear_series": True})
        assert r.json()["series_id"] is None
        assert r.json()["series_position"] is None
