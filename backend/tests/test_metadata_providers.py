"""Metadata provider chain + ComicVine mapping tests.

ComicVine result mapping is exercised against a fixture payload (no network).
The format-aware chain selection is verified by stubbing PROVIDERS and the
resolver to record which providers got called for each format.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from bindarr import metadata
from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.main import app
from bindarr.metadata.comicvine import _to_candidate
from bindarr.models import Book, Series


# ---- ComicVine result mapping ---------------------------------------------

def test_comicvine_to_candidate_full_payload():
    item = {
        "id": 12345,
        "name": "The One About Sleep",
        "issue_number": "5",
        "image": {
            "medium_url": "https://comicvine.com/img/medium.jpg",
            "original_url": "https://comicvine.com/img/orig.jpg",
        },
        "deck": "Hazel discovers something.",
        "volume": {"id": 99, "name": "Saga"},
    }
    cand = _to_candidate(item)
    assert cand.provider == "comicvine"
    assert cand.foreign_id == "12345"
    assert cand.title == "Saga #5 — The One About Sleep"
    assert cand.series == "Saga"
    assert cand.series_position == 5.0
    assert cand.cover_url == "https://comicvine.com/img/medium.jpg"
    assert cand.description == "Hazel discovers something."
    assert cand.authors == ["Saga"]


def test_comicvine_to_candidate_no_issue_name():
    item = {"id": 1, "issue_number": "1", "volume": {"name": "Saga"}}
    cand = _to_candidate(item)
    assert cand.title == "Saga #1"


def test_comicvine_to_candidate_no_issue_number():
    item = {"id": 1, "name": "Pilot", "volume": {"name": "Sandman"}}
    cand = _to_candidate(item)
    assert cand.title == "Pilot"
    assert cand.series_position is None


def test_comicvine_to_candidate_decimal_issue_number():
    item = {"id": 1, "issue_number": "0.5", "volume": {"name": "Saga"}}
    cand = _to_candidate(item)
    assert cand.series_position == 0.5


def test_comicvine_to_candidate_falls_back_to_original_url():
    item = {
        "id": 1, "issue_number": "1", "volume": {"name": "Saga"},
        "image": {"original_url": "https://comicvine.com/img/orig.jpg"},
    }
    cand = _to_candidate(item)
    assert cand.cover_url == "https://comicvine.com/img/orig.jpg"


# ---- Format-aware chain ---------------------------------------------------

class _Recorder:
    name: str

    def __init__(self, name, results=None):
        self.name = name
        self.calls = []
        self._results = results or []

    async def search(self, query):
        self.calls.append(query)
        return list(self._results)

    async def get(self, foreign_id):
        return None

    async def author_works(self, name):
        return []


@pytest.fixture
def stub_providers(monkeypatch):
    cv = _Recorder("comicvine")
    gb = _Recorder("google_books")
    ol = _Recorder("open_library")

    def _resolve(n):
        return {"comicvine": cv, "google_books": gb, "open_library": ol}.get(n)

    monkeypatch.setattr(metadata, "_resolve_provider", _resolve)
    return cv, gb, ol


@pytest.mark.asyncio
async def test_search_default_chain_uses_google_then_openlibrary(stub_providers):
    cv, gb, ol = stub_providers
    await metadata.search_metadata("hyperion", format_kind="ebook")
    # ComicVine never called for ebook chain
    assert cv.calls == []
    # Google Books tried first, returned empty → fallthrough to OpenLibrary
    assert gb.calls == ["hyperion"]
    assert ol.calls == ["hyperion"]


@pytest.mark.asyncio
async def test_search_comic_chain_starts_with_comicvine(stub_providers):
    cv, gb, ol = stub_providers
    # ComicVine returns a hit so we don't fall through
    cv._results = [
        metadata.BookCandidate(provider="comicvine", foreign_id="1", title="Saga #1")
    ]
    await metadata.search_metadata("saga", format_kind="comic")
    assert cv.calls == ["saga"]
    assert gb.calls == []
    assert ol.calls == []


@pytest.mark.asyncio
async def test_search_comic_falls_through_when_comicvine_empty(stub_providers):
    cv, gb, ol = stub_providers
    await metadata.search_metadata("saga", format_kind="comic")
    assert cv.calls == ["saga"]
    assert gb.calls == ["saga"]
    assert ol.calls == ["saga"]


# ---- add_book series propagation ------------------------------------------

@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def test_add_comic_with_series_creates_series_row():
    """Adding a comic candidate that carries series info auto-creates the
    Series row and links the Book — the marquee benefit of the ComicVine
    mapping landing in add_book."""
    payload = {
        "provider": "comicvine",
        "foreign_id": "12345",
        "title": "Saga #1",
        "authors": ["Saga"],   # ComicVine uses volume name as the author placeholder
        "series": "Saga",
        "series_position": 1,
    }
    with TestClient(app) as c:
        r = c.post("/api/comics", json=payload)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["series_name"] == "Saga"
        assert body["series_position"] == 1.0

    with SessionLocal() as session:
        # One Series row created for the volume.
        series = session.query(Series).all()
        assert len(series) == 1
        assert series[0].name == "Saga"

        # Adding a second issue under the same volume reuses the row.
        with TestClient(app) as c:
            r = c.post("/api/comics", json={**payload, "foreign_id": "12346", "title": "Saga #2", "series_position": 2})
            assert r.status_code == 200

        # Still only one Series row.
        assert len(session.query(Series).all()) == 1

        # Both books linked to it.
        books = session.query(Book).all()
        assert len(books) == 2
        assert all(b.series_id == series[0].id for b in books)


def test_add_book_without_series_doesnt_create_one():
    payload = {
        "provider": "google_books",
        "foreign_id": "abc",
        "title": "Hyperion",
        "authors": ["Dan Simmons"],
        # no series
    }
    with TestClient(app) as c:
        c.post("/api/ebooks", json=payload)
    with SessionLocal() as session:
        assert session.query(Series).count() == 0


# ---- /api/search format param --------------------------------------------

def test_api_search_accepts_format(stub_providers):
    cv, gb, ol = stub_providers
    cv._results = [
        metadata.BookCandidate(provider="comicvine", foreign_id="1", title="Saga #1")
    ]
    with TestClient(app) as c:
        r = c.get("/api/search?q=saga&format=comic")
        assert r.status_code == 200
        body = r.json()
        assert body["format"] == "comic"
        assert len(body["results"]) == 1
        assert body["results"][0]["provider"] == "comicvine"
