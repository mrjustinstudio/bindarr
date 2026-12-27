"""sweep_once(stale_only=True) — restrict refresh to >=7 day rows."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.metadata import BookCandidate
from bindarr.models import Author, Series
from bindarr.services.sweep import sweep_once


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


@pytest.mark.asyncio
async def test_sweep_stale_only_skips_recently_refreshed_authors(monkeypatch):
    refresh_calls = []

    async def fake_find(name):
        refresh_calls.append(name)
        return [BookCandidate(provider="google_books", foreign_id=f"id-{name}", title=f"X {name}", authors=[name])]

    monkeypatch.setattr("bindarr.services.discovery.find_author_works", fake_find)

    now = datetime.now()
    with SessionLocal() as session:
        # Fresh: refreshed yesterday — should NOT be touched in stale-only mode.
        fresh = Author(name="Fresh", monitored=True, last_refreshed_at=now - timedelta(days=1))
        # Aged: refreshed 30 days ago — should be picked up.
        aged = Author(name="Aged", monitored=True, last_refreshed_at=now - timedelta(days=30))
        # Never: null — also picked up.
        never = Author(name="Never", monitored=True, last_refreshed_at=None)
        # Unmonitored aged: should never be touched regardless of mode.
        skipped = Author(name="Skipped", monitored=False, last_refreshed_at=now - timedelta(days=30))
        session.add_all([fresh, aged, never, skipped])
        session.commit()

    result = await sweep_once(stale_only=True)

    assert sorted(refresh_calls) == ["Aged", "Never"]
    assert result["authors_swept"] == 2


@pytest.mark.asyncio
async def test_sweep_default_refreshes_all_monitored(monkeypatch):
    """sweep_once() without stale_only still walks every monitored row,
    fresh or stale — back-compat with the existing 6h discovery loop."""
    refresh_calls = []

    async def fake_find(name):
        refresh_calls.append(name)
        return []

    monkeypatch.setattr("bindarr.services.discovery.find_author_works", fake_find)

    now = datetime.now()
    with SessionLocal() as session:
        session.add(Author(name="Fresh", monitored=True, last_refreshed_at=now - timedelta(hours=1)))
        session.add(Author(name="Aged", monitored=True, last_refreshed_at=now - timedelta(days=30)))
        session.commit()

    await sweep_once()

    assert sorted(refresh_calls) == ["Aged", "Fresh"]


@pytest.mark.asyncio
async def test_sweep_stale_only_includes_stale_series(monkeypatch):
    refresh_calls = []

    async def fake_find(name):
        refresh_calls.append(name)
        return []

    monkeypatch.setattr("bindarr.services.discovery.find_author_works", fake_find)

    now = datetime.now()
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        session.add(
            Series(name="Old Series", author_id=author.id, monitored=True,
                   last_refreshed_at=now - timedelta(days=14))
        )
        session.add(
            Series(name="New Series", author_id=author.id, monitored=True,
                   last_refreshed_at=now - timedelta(hours=2))
        )
        session.commit()

    result = await sweep_once(stale_only=True)

    # Only the stale series's author bibliography is hit (series fall
    # back to find_author_works when no provider+foreign_id is set).
    # The fresh series's author got skipped, so refresh_calls reflects
    # only the stale series's author lookup.
    assert refresh_calls.count("A") == 1
    assert result["series_swept"] == 1
