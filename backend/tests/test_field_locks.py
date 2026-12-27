"""Per-book field locks: rescan honors operator-pinned fields."""

from __future__ import annotations

import json

import pytest

from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.metadata import BookCandidate
from bindarr.models import Author, Book
from bindarr.services.rescan import _locked_fields, rescan_book


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def _seed_book(*, title="Hyperion", description=None, field_locks=None):
    with SessionLocal() as session:
        author = Author(name="Dan Simmons")
        session.add(author)
        session.flush()
        book = Book(
            title=title,
            author_id=author.id,
            foreign_id="abc123",
            metadata_provider="google_books",
            description=description,
            field_locks=field_locks,
        )
        session.add(book)
        session.commit()
        return book.id


def test_locked_fields_decodes_json_list():
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        book = Book(
            title="X",
            author_id=author.id,
            field_locks=json.dumps(["title", "description"]),
        )
        session.add(book)
        session.commit()
        b = session.get(Book, book.id)
        assert _locked_fields(b) == {"title", "description"}


def test_locked_fields_handles_null():
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        book = Book(title="X", author_id=author.id, field_locks=None)
        session.add(book)
        session.commit()
        b = session.get(Book, book.id)
        assert _locked_fields(b) == set()


def test_locked_fields_handles_corrupt():
    """A corrupt JSON value treats nothing as locked rather than
    raising — consistent with our other tolerant decoders."""
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        book = Book(title="X", author_id=author.id, field_locks="not json")
        session.add(book)
        session.commit()
        b = session.get(Book, book.id)
        assert _locked_fields(b) == set()


@pytest.mark.asyncio
async def test_rescan_skips_locked_fields(monkeypatch):
    """Locked description survives a force=True rescan that would
    otherwise overwrite it from the provider candidate."""
    book_id = _seed_book(
        description="Operator's pinned description",
        field_locks=json.dumps(["description"]),
    )

    async def fake_get(foreign_id):
        return BookCandidate(
            provider="google_books",
            foreign_id=foreign_id,
            title="Hyperion",
            authors=["Dan Simmons"],
            description="Provider's stale description",
            cover_url="https://provider.example/cover.jpg",
        )

    # Stub the provider chain.
    class FakeProvider:
        async def get(self, fid):
            return await fake_get(fid)

    monkeypatch.setattr(
        "bindarr.services.rescan.metadata._resolve_provider",
        lambda name: FakeProvider(),
    )

    with SessionLocal() as session:
        book = session.get(Book, book_id)
        await rescan_book(session, book, force=True)

    with SessionLocal() as session:
        book = session.get(Book, book_id)
        # Description stayed pinned; cover (unlocked) accepted the
        # provider's value.
        assert book.description == "Operator's pinned description"
        assert book.cover_url == "https://provider.example/cover.jpg"
