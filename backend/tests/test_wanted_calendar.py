"""Wanted + Calendar API + date parsing + light migration."""

from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from bindarr.config import settings
from bindarr.db import Base, SessionLocal, _add_missing_columns, engine
from bindarr.main import app
from bindarr.models import Author, Book, BookStatus
from bindarr.services.dates import parse_partial_date


# ---- date parsing ---------------------------------------------------------

def test_parse_partial_date_full():
    assert parse_partial_date("1989-04-12") == date(1989, 4, 12)


def test_parse_partial_date_year_month():
    assert parse_partial_date("1989-04") == date(1989, 4, 1)


def test_parse_partial_date_year_only():
    assert parse_partial_date("1989") == date(1989, 1, 1)


def test_parse_partial_date_int_year():
    # OpenLibrary returns first_publish_year as an int
    assert parse_partial_date(1989) == date(1989, 1, 1)


def test_parse_partial_date_none_and_empty():
    assert parse_partial_date(None) is None
    assert parse_partial_date("") is None
    assert parse_partial_date("   ") is None


def test_parse_partial_date_garbage():
    assert parse_partial_date("not a date") is None
    assert parse_partial_date("April 1989") is None


# ---- _add_missing_columns auto-migration ---------------------------------

def test_add_missing_columns_no_op_on_fresh_schema(tmp_path, monkeypatch):
    """_add_missing_columns shouldn't choke when everything's already there."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    _add_missing_columns()  # second call must be idempotent
    inspector = inspect(engine)
    cols = {c["name"] for c in inspector.get_columns("books")}
    assert "published_date" in cols
    Base.metadata.drop_all(engine)


def test_add_missing_columns_adds_published_date_to_legacy_db(tmp_path, monkeypatch):
    """Simulate a pre-published_date DB and verify the column gets added.

    SQLite can't DROP COLUMN when there's an index on it, so we drop the
    index first to mimic a "this column was never here" legacy schema.
    """
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(text("DROP INDEX IF EXISTS ix_books_published_date"))
        conn.execute(text("ALTER TABLE books DROP COLUMN published_date"))

    inspector = inspect(engine)
    assert "published_date" not in {c["name"] for c in inspector.get_columns("books")}

    _add_missing_columns()

    inspector = inspect(engine)
    assert "published_date" in {c["name"] for c in inspector.get_columns("books")}
    Base.metadata.drop_all(engine)


# ---- /api/wanted + /api/calendar -----------------------------------------

@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def _seed():
    """Three books spanning monitored states + publish dates."""
    with SessionLocal() as session:
        author = Author(name="Dan Simmons")
        session.add(author)
        session.flush()
        b1 = Book(
            title="Hyperion",
            author_id=author.id,
            monitored=True,
            status=BookStatus.WANTED,
            want_ebook=True,
            published_date=date(1989, 5, 26),
        )
        b2 = Book(
            title="The Fall of Hyperion",
            author_id=author.id,
            monitored=True,
            status=BookStatus.DOWNLOADING,
            want_ebook=True,
            want_audiobook=True,
            published_date=date(1990, 3, 1),
        )
        b3 = Book(
            title="Endymion",
            author_id=author.id,
            monitored=False,
            status=BookStatus.WANTED,
            want_ebook=True,
            published_date=date(1996, 1, 1),
        )
        b4 = Book(
            title="Drood",
            author_id=author.id,
            monitored=True,
            status=BookStatus.DOWNLOADED,
            want_ebook=True,
            published_date=None,
        )
        session.add_all([b1, b2, b3, b4])
        session.commit()


def test_wanted_default_returns_only_open_monitored():
    _seed()
    with TestClient(app) as c:
        r = c.get("/api/wanted")
        assert r.status_code == 200
        titles = [b["title"] for b in r.json()]
        # b3 unmonitored, b4 downloaded — both excluded by default
        assert sorted(titles) == ["Hyperion", "The Fall of Hyperion"]


def test_wanted_filter_status_downloading():
    _seed()
    with TestClient(app) as c:
        r = c.get("/api/wanted?status=downloading")
        titles = [b["title"] for b in r.json()]
        assert titles == ["The Fall of Hyperion"]


def test_wanted_filter_format_audiobook():
    _seed()
    with TestClient(app) as c:
        r = c.get("/api/wanted?formats=audiobook")
        titles = [b["title"] for b in r.json()]
        # Only the second book wants audiobook
        assert titles == ["The Fall of Hyperion"]


def test_wanted_sort_title():
    _seed()
    with TestClient(app) as c:
        r = c.get("/api/wanted?sort=title")
        titles = [b["title"] for b in r.json()]
        assert titles == ["Hyperion", "The Fall of Hyperion"]


def test_wanted_limit_param_caps_results():
    _seed()
    with TestClient(app) as c:
        # Fixture has 2 open monitored books; limit=1 returns just one.
        r = c.get("/api/wanted?sort=title&limit=1")
        assert len(r.json()) == 1
        # No limit returns both.
        r = c.get("/api/wanted?sort=title")
        assert len(r.json()) == 2


def test_calendar_returns_books_with_published_date():
    _seed()
    with TestClient(app) as c:
        r = c.get("/api/calendar")
        titles = [b["title"] for b in r.json()]
        # b4 (no date) excluded; results ordered by published_date asc
        assert titles == ["Hyperion", "The Fall of Hyperion", "Endymion"]


def test_calendar_range_filter():
    _seed()
    with TestClient(app) as c:
        r = c.get("/api/calendar?from=1990-01-01&to=1992-01-01")
        titles = [b["title"] for b in r.json()]
        assert titles == ["The Fall of Hyperion"]


def test_calendar_monitored_only():
    _seed()
    with TestClient(app) as c:
        r = c.get("/api/calendar?monitored_only=true")
        titles = [b["title"] for b in r.json()]
        assert "Endymion" not in titles  # unmonitored
