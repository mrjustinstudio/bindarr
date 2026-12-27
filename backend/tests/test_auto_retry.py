"""Auto-retry: _retire_old_failed_grabs drops FAILED rows past the cutoff."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from bindarr import runtime_config
from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.models import Author, Book, BookStatus, Grab, GrabStatus, MediaFormat
from bindarr.services.grab_sweep import _retire_old_failed_grabs


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def _seed_failed(ages_in_hours):
    """Insert one Author/Book + N FAILED grabs at the given ages."""
    now = datetime.now()
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        book = Book(title="X", author_id=author.id, status=BookStatus.DOWNLOADING)
        session.add(book)
        session.flush()
        for i, h in enumerate(ages_in_hours):
            session.add(Grab(
                book_id=book.id,
                release_title=f"r{i}",
                info_hash=f"{i:02d}" * 20,
                indexer="test",
                format=MediaFormat.EBOOK,
                status=GrabStatus.FAILED,
                error="boom",
                created_at=now - timedelta(hours=h),
            ))
        session.commit()
        return book.id


def test_auto_retry_disabled_by_default():
    """When the operator hasn't set auto_retry_after_hours, no FAILED
    grab is retired even if it's ancient — back-compat with the
    pre-feature behavior."""
    _seed_failed([24 * 30])  # 30 days old
    retired = _retire_old_failed_grabs()
    assert retired == 0
    with SessionLocal() as session:
        assert session.query(Grab).filter(Grab.status == GrabStatus.FAILED).count() == 1


def test_auto_retry_drops_grabs_past_cutoff():
    runtime_config.set_("auto_retry_after_hours", "6")
    _seed_failed([1, 7, 30])  # hours
    retired = _retire_old_failed_grabs()
    # 7h and 30h exceed the 6h cutoff; 1h doesn't.
    assert retired == 2
    with SessionLocal() as session:
        remaining = session.query(Grab).filter(Grab.status == GrabStatus.FAILED).all()
        assert len(remaining) == 1
        assert remaining[0].release_title == "r0"  # 1h old, kept


def test_auto_retry_recomputes_book_status():
    """When the last FAILED grab for a book gets retired and the book
    has no other in-flight grab, the status flips back to WANTED so
    the same sweep tick can re-pick it as a target."""
    runtime_config.set_("auto_retry_after_hours", "6")
    book_id = _seed_failed([24])
    _retire_old_failed_grabs()
    with SessionLocal() as session:
        book = session.get(Book, book_id)
        assert book.status == BookStatus.WANTED


def test_auto_retry_zero_disables():
    """Explicit 0 is the same as unset — disabled."""
    runtime_config.set_("auto_retry_after_hours", "0")
    _seed_failed([24 * 30])
    assert _retire_old_failed_grabs() == 0


def test_auto_retry_corrupt_config_falls_back_to_default():
    """A malformed value (non-numeric) defaults to 0 so a typo doesn't
    accidentally start retiring everything."""
    runtime_config.set_("auto_retry_after_hours", "not a number")
    _seed_failed([24 * 30])
    assert _retire_old_failed_grabs() == 0
