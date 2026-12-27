"""Author/Series last_refreshed_at gets stamped on each refresh call."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.metadata import BookCandidate
from bindarr.models import Author, Series
from bindarr.services.discovery import refresh_author_books, refresh_series_books


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


@pytest.mark.asyncio
async def test_refresh_author_stamps_timestamp(monkeypatch):
    async def fake(name):
        return [BookCandidate(provider="google_books", foreign_id="x", title="X", authors=[name])]

    monkeypatch.setattr("bindarr.services.discovery.find_author_works", fake)

    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.commit()
        author_id = author.id

    before = datetime.now()
    with SessionLocal() as session:
        author = session.get(Author, author_id)
        await refresh_author_books(session, author)

    with SessionLocal() as session:
        author = session.get(Author, author_id)
        assert author.last_refreshed_at is not None
        # Sanity: stamped within a generous window of "now."
        assert before - timedelta(seconds=5) <= author.last_refreshed_at <= datetime.now() + timedelta(seconds=5)


@pytest.mark.asyncio
async def test_refresh_author_stamps_even_when_nothing_added(monkeypatch):
    """A no-op refresh ('we checked, nothing new') should still stamp —
    the column is the operator's signal that *something* probed
    upstream, not that something was added."""
    async def fake(name):
        return []  # no candidates

    monkeypatch.setattr("bindarr.services.discovery.find_author_works", fake)

    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.commit()
        author_id = author.id

    with SessionLocal() as session:
        author = session.get(Author, author_id)
        added = await refresh_author_books(session, author)
        assert added == []

    with SessionLocal() as session:
        author = session.get(Author, author_id)
        assert author.last_refreshed_at is not None


@pytest.mark.asyncio
async def test_refresh_series_stamps_timestamp(monkeypatch):
    async def fake(name):
        return [BookCandidate(provider="google_books", foreign_id="x", title="Series Book 1", authors=[name])]

    monkeypatch.setattr("bindarr.services.discovery.find_author_works", fake)

    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        series = Series(name="Series", author_id=author.id, monitored=True)
        session.add(series)
        session.commit()
        series_id = series.id

    with SessionLocal() as session:
        series = session.get(Series, series_id)
        await refresh_series_books(session, series)

    with SessionLocal() as session:
        series = session.get(Series, series_id)
        assert series.last_refreshed_at is not None
