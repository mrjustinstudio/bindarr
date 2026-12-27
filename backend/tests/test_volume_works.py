"""Volume-based series discovery via ComicVine."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from bindarr import metadata
from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.main import app
from bindarr.metadata import BookCandidate
from bindarr.metadata.comicvine import _to_candidate
from bindarr.models import Author, Series
from bindarr.services.discovery import refresh_series_books


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


# ---- candidate carries volume id ------------------------------------------

def test_comicvine_to_candidate_populates_series_foreign_id():
    item = {
        "id": 1234,
        "issue_number": "1",
        "volume": {"id": 99, "name": "Saga"},
    }
    cand = _to_candidate(item)
    assert cand.series == "Saga"
    assert cand.series_foreign_id == "99"


def test_comicvine_to_candidate_none_when_no_volume_id():
    item = {"id": 1, "issue_number": "1", "volume": {"name": "Anonymous"}}
    cand = _to_candidate(item)
    assert cand.series_foreign_id is None


# ---- add_book stamps Series with provider + foreign_id --------------------

def test_add_comic_with_volume_id_stamps_series_provider_ids():
    payload = {
        "provider": "comicvine",
        "foreign_id": "1234",
        "title": "Saga #1",
        "authors": ["Saga"],
        "series": "Saga",
        "series_position": 1,
        "series_foreign_id": "99",
    }
    with TestClient(app) as c:
        r = c.post("/api/comics", json=payload)
        assert r.status_code == 200, r.text
        sid = r.json()["series_id"]
        s = c.get(f"/api/series/{sid}").json()
        assert s["metadata_provider"] == "comicvine"
        assert s["foreign_id"] == "99"


def test_existing_series_without_provider_gets_backfilled():
    """A Series that pre-dates the volume-id work picks up the IDs from the
    first ComicVine candidate added under it."""
    with SessionLocal() as session:
        author = Author(name="Saga")
        session.add(author)
        session.flush()
        # Pre-existing series with no provider info
        s = Series(name="Saga", author_id=author.id, monitored=True)
        session.add(s)
        session.commit()

    payload = {
        "provider": "comicvine",
        "foreign_id": "1234",
        "title": "Saga #1",
        "authors": ["Saga"],
        "series": "Saga",
        "series_position": 1,
        "series_foreign_id": "99",
    }
    with TestClient(app) as c:
        c.post("/api/comics", json=payload)

    with SessionLocal() as session:
        s = session.query(Series).first()
        assert s.metadata_provider == "comicvine"
        assert s.foreign_id == "99"


# ---- refresh_series_books routes through volume_works ---------------------

class _StubProvider:
    name = "comicvine"

    def __init__(self, volume_results):
        self.calls = []
        self._volume_results = volume_results

    async def search(self, query):
        return []

    async def get(self, foreign_id):
        return None

    async def author_works(self, author_name):
        # If this ever gets called, the test will catch it — comic series with
        # a foreign_id should never fall through to the bibliography path.
        self.calls.append(("author", author_name))
        return []

    async def volume_works(self, volume_id):
        self.calls.append(("volume", volume_id))
        return list(self._volume_results)


@pytest.mark.asyncio
async def test_refresh_series_uses_volume_works_when_provider_id_set(monkeypatch):
    stub = _StubProvider([
        BookCandidate(
            provider="comicvine",
            foreign_id=str(i),
            title=f"Saga #{i}",
            authors=["Saga"],
            series="Saga",
            series_position=float(i),
            series_foreign_id="99",
        )
        for i in (1, 2, 3)
    ])
    monkeypatch.setattr(metadata, "_resolve_provider", lambda name: stub if name == "comicvine" else None)

    with SessionLocal() as session:
        author = Author(name="Saga")
        session.add(author)
        session.flush()
        series = Series(
            name="Saga",
            author_id=author.id,
            monitored=True,
            metadata_provider="comicvine",
            foreign_id="99",
        )
        session.add(series)
        session.commit()
        series_id = series.id

    with SessionLocal() as session:
        series = session.get(Series, series_id)
        result = await refresh_series_books(session, series)

    assert stub.calls == [("volume", "99")]  # volume path, no fallback
    assert len(result["added"]) == 3
    assert len(result["linked"]) == 0


@pytest.mark.asyncio
async def test_refresh_series_falls_back_when_no_provider_id(monkeypatch):
    """Series without provider IDs use the existing author-bibliography path."""
    bibliography_calls = []

    async def fake_find(name):
        bibliography_calls.append(name)
        return [
            BookCandidate(
                provider="google_books",
                foreign_id="abc",
                title="Hyperion Cantos: Hyperion",
                authors=["Dan Simmons"],
            )
        ]

    monkeypatch.setattr(
        "bindarr.services.discovery.find_author_works",
        fake_find,
    )

    with SessionLocal() as session:
        author = Author(name="Dan Simmons")
        session.add(author)
        session.flush()
        # No metadata_provider/foreign_id → fallback path
        series = Series(name="Hyperion Cantos", author_id=author.id, monitored=True)
        session.add(series)
        session.commit()
        series_id = series.id

    with SessionLocal() as session:
        series = session.get(Series, series_id)
        result = await refresh_series_books(session, series)

    assert bibliography_calls == ["Dan Simmons"]
    assert len(result["added"]) == 1
