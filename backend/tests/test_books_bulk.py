"""Bulk operations on /api/books — currently just rescan."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from bindarr import metadata
from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.main import app
from bindarr.metadata import BookCandidate
from bindarr.models import Author, Book


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


class _StubProvider:
    name = "stub"

    def __init__(self, candidate):
        self._candidate = candidate

    async def search(self, query):
        return []

    async def get(self, foreign_id):
        return self._candidate

    async def author_works(self, name):
        return []


def _stub(monkeypatch, candidate):
    monkeypatch.setattr(metadata, "_resolve_provider", lambda name: _StubProvider(candidate))


_seed_counter = {"n": 0}


def _seed(*, with_metadata: bool):
    """Seed a unique book each call. Uniqueness on (foreign_id,
    metadata_provider) means we have to vary the foreign_id between
    seeds in the same test."""
    _seed_counter["n"] += 1
    n = _seed_counter["n"]
    with SessionLocal() as session:
        author = Author(name=f"A{n}")
        session.add(author)
        session.flush()
        b = Book(
            title=f"T{n}",
            author_id=author.id,
            metadata_provider="stub" if with_metadata else None,
            foreign_id=f"abc{n}" if with_metadata else None,
        )
        session.add(b)
        session.commit()
        return b.id


def test_bulk_rescan_runs_against_only_provided_ids(monkeypatch):
    """The endpoint runs `rescan_all(book_ids=...)`. Books not in the
    list are untouched; the response reflects the scoped run."""
    _stub(monkeypatch, BookCandidate(provider="stub", foreign_id="abc", title="x", description="filled"))

    a = _seed(with_metadata=True)
    _ = _seed(with_metadata=True)  # B is not in the call

    with TestClient(app) as c:
        r = c.post("/api/books/bulk/rescan", json={"book_ids": [a]})
        assert r.status_code == 200
        body = r.json()
        # Endpoint surface mirrors rescan_all's return: scanned/updated/eligible.
        assert body["eligible"] == 1
        assert body["scanned"] == 1


def test_bulk_rescan_empty_list_is_a_noop(monkeypatch):
    """Sending no ids should run cleanly — useful when the operator
    clicks Update Filtered with zero matches."""
    _stub(monkeypatch, BookCandidate(provider="stub", foreign_id="abc", title="x"))
    _seed(with_metadata=True)

    with TestClient(app) as c:
        r = c.post("/api/books/bulk/rescan", json={"book_ids": []})
        assert r.status_code == 200
        body = r.json()
        assert body["eligible"] == 0
        assert body["scanned"] == 0


def test_bulk_rescan_skips_unknown_ids(monkeypatch):
    """Stale ids the UI may have cached get silently skipped — same
    contract as the underlying service."""
    _stub(monkeypatch, BookCandidate(provider="stub", foreign_id="abc", title="x", description="d"))
    real = _seed(with_metadata=True)

    with TestClient(app) as c:
        r = c.post("/api/books/bulk/rescan", json={"book_ids": [real, 99999]})
        assert r.status_code == 200
        body = r.json()
        assert body["eligible"] == 2
        assert body["scanned"] == 1
