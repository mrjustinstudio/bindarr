"""History endpoint: ordering, filters, stats."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.main import app
from bindarr.models import Author, Book, Grab, GrabStatus, MediaFormat


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def _seed():
    """Three grabs spanning statuses + timestamps."""
    now = datetime.now()
    with SessionLocal() as session:
        author = Author(name="Dan Simmons")
        session.add(author)
        session.flush()
        book = Book(title="Hyperion", author_id=author.id)
        session.add(book)
        session.flush()

        # Imported 2 days ago — recent because imported_at trumps created_at
        old_imported = Grab(
            book_id=book.id,
            release_title="Hyperion (1989)",
            info_hash="a" * 40,
            indexer="prowlarr-old",
            format=MediaFormat.EBOOK,
            status=GrabStatus.IMPORTED,
            created_at=now - timedelta(days=10),
            imported_at=now - timedelta(days=2),
        )
        # Newest — created today, no imported_at
        recent_grabbed = Grab(
            book_id=book.id,
            release_title="Hyperion v2",
            info_hash="b" * 40,
            indexer="prowlarr-fresh",
            format=MediaFormat.EBOOK,
            status=GrabStatus.GRABBED,
            created_at=now - timedelta(hours=1),
        )
        # Failed yesterday
        failed = Grab(
            book_id=book.id,
            release_title="Hyperion bad release",
            info_hash="c" * 40,
            indexer="prowlarr-bust",
            format=MediaFormat.EBOOK,
            status=GrabStatus.FAILED,
            error="No ebook file found",
            created_at=now - timedelta(days=1),
        )
        session.add_all([old_imported, recent_grabbed, failed])
        session.commit()
        return book.id


def test_history_returns_newest_first():
    _seed()
    with TestClient(app) as c:
        r = c.get("/api/history")
        assert r.status_code == 200
        rows = r.json()
        # Order: recent_grabbed (1h), failed (1d), old_imported (2d)
        titles = [row["release_title"] for row in rows]
        assert titles == ["Hyperion v2", "Hyperion bad release", "Hyperion (1989)"]


def test_history_filter_by_status():
    _seed()
    with TestClient(app) as c:
        rows = c.get("/api/history?status=imported").json()
        assert [row["release_title"] for row in rows] == ["Hyperion (1989)"]
        rows = c.get("/api/history?status=failed").json()
        assert [row["release_title"] for row in rows] == ["Hyperion bad release"]


def test_history_filter_by_book_id():
    book_id = _seed()
    with TestClient(app) as c:
        rows = c.get(f"/api/history?book_id={book_id}").json()
        assert len(rows) == 3
        rows = c.get("/api/history?book_id=9999").json()
        assert rows == []


def test_history_filter_by_series_id():
    """Series filter joins through Book — pulls all grabs for any book in
    the series. Standalone books (null series_id) are not picked up."""
    _seed()  # Seeds 3 grabs on a single non-series book ("Hyperion").
    from bindarr.models import Series
    with SessionLocal() as session:
        author = session.query(Author).filter(Author.name == "Dan Simmons").one()
        series = Series(name="Cantos", author_id=author.id)
        session.add(series)
        session.flush()
        b_in_series = Book(title="Endymion", author_id=author.id, series_id=series.id)
        session.add(b_in_series)
        session.flush()
        session.add(Grab(
            book_id=b_in_series.id,
            release_title="Endymion rel",
            info_hash="e" * 40,
            indexer="t",
            format=MediaFormat.EBOOK,
            status=GrabStatus.IMPORTED,
        ))
        session.commit()
        series_id = series.id

    with TestClient(app) as c:
        rows = c.get(f"/api/history?series_id={series_id}").json()
        assert len(rows) == 1
        assert rows[0]["release_title"] == "Endymion rel"
        # Standalone-book grabs (Hyperion's three) must NOT appear.
        assert all(r["release_title"] != "Hyperion v2" for r in rows)
        # Missing series id → empty.
        assert c.get("/api/history?series_id=9999").json() == []


def test_history_filter_by_author_id():
    """Author filter joins through Book — pulls all grabs for any of the
    author's books, doesn't matter which book."""
    _seed()
    # Add a second author with one grab so we can verify isolation.
    with SessionLocal() as session:
        a2 = Author(name="Other")
        session.add(a2)
        session.flush()
        b2 = Book(title="Different", author_id=a2.id)
        session.add(b2)
        session.flush()
        session.add(Grab(
            book_id=b2.id,
            release_title="Different rel",
            info_hash="z" * 40,
            indexer="t",
            format=MediaFormat.EBOOK,
            status=GrabStatus.GRABBED,
        ))
        session.commit()
        a1_id = session.query(Author).filter(Author.name == "Dan Simmons").one().id
        a2_id = a2.id

    with TestClient(app) as c:
        # Author 1 has the three seeded grabs.
        rows_a1 = c.get(f"/api/history?author_id={a1_id}").json()
        assert len(rows_a1) == 3
        assert all(r["book_author"] == "Dan Simmons" for r in rows_a1)
        # Author 2 has the one we added.
        rows_a2 = c.get(f"/api/history?author_id={a2_id}").json()
        assert len(rows_a2) == 1
        assert rows_a2[0]["release_title"] == "Different rel"
        # Missing author id → empty result, not error.
        assert c.get("/api/history?author_id=9999").json() == []


def test_history_since_filter():
    _seed()
    # Window only catches the most recent two (1h and 1d).
    cutoff = (datetime.now() - timedelta(days=2)).isoformat()
    # The 2-day-old import sits exactly on the boundary; nudge cutoff inward.
    cutoff = (datetime.now() - timedelta(hours=36)).isoformat()
    with TestClient(app) as c:
        rows = c.get(f"/api/history?since={cutoff}").json()
        titles = [row["release_title"] for row in rows]
        assert "Hyperion v2" in titles
        assert "Hyperion bad release" in titles
        assert "Hyperion (1989)" not in titles


def test_history_event_at_uses_imported_at_when_present():
    _seed()
    with TestClient(app) as c:
        rows = c.get("/api/history?status=imported").json()
        # event_at == imported_at, not created_at, for IMPORTED rows.
        assert rows[0]["event_at"] == rows[0]["imported_at"]


def test_history_stats_counts():
    _seed()
    with TestClient(app) as c:
        body = c.get("/api/history/stats").json()
        assert body["total"] == 3
        assert body["counts"]["imported"] == 1
        assert body["counts"]["grabbed"] == 1
        assert body["counts"]["failed"] == 1
        assert body["counts"]["importing"] == 0


def test_history_row_carries_book_metadata():
    _seed()
    with TestClient(app) as c:
        row = c.get("/api/history").json()[0]
        assert row["book_title"] == "Hyperion"
        assert row["book_author"] == "Dan Simmons"
        assert row["format"] == "ebook"
