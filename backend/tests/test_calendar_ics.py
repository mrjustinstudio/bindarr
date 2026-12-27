"""/api/calendar/feed.ics — iCalendar subscription feed."""

from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient

from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.main import app
from bindarr.models import Author, Book


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def _seed():
    with SessionLocal() as session:
        author = Author(name="Dan Simmons")
        session.add(author)
        session.flush()
        # Monitored + dated → in feed by default.
        session.add(Book(title="Hyperion", author_id=author.id, monitored=True,
                         published_date=date(2026, 6, 1)))
        # Unmonitored + dated → in feed only when monitored_only=false.
        session.add(Book(title="Endymion", author_id=author.id, monitored=False,
                         published_date=date(2026, 7, 1)))
        # No publish date → never in feed.
        session.add(Book(title="Olympos", author_id=author.id, monitored=True,
                         published_date=None))
        session.commit()


def test_ics_feed_renders_basic_envelope():
    _seed()
    with TestClient(app) as c:
        r = c.get("/api/calendar/feed.ics")
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/calendar")
        body = r.text
        assert body.startswith("BEGIN:VCALENDAR")
        assert "VERSION:2.0" in body
        assert "PRODID:-//Bindarr//Calendar//EN" in body
        assert body.rstrip().endswith("END:VCALENDAR")


def test_ics_feed_default_monitored_only():
    _seed()
    with TestClient(app) as c:
        body = c.get("/api/calendar/feed.ics").text
        assert "Hyperion" in body
        # Unmonitored title doesn't appear.
        assert "Endymion" not in body
        # Untyped publish_date → not in feed.
        assert "Olympos" not in body


def test_ics_feed_includes_all_when_monitored_only_false():
    _seed()
    with TestClient(app) as c:
        body = c.get("/api/calendar/feed.ics?monitored_only=false").text
        assert "Hyperion" in body
        assert "Endymion" in body


def test_ics_feed_uses_all_day_dtstart():
    """Books map to all-day events; DTSTART has VALUE=DATE param so
    calendar apps render them as full-day pins, not midnight."""
    _seed()
    with TestClient(app) as c:
        body = c.get("/api/calendar/feed.ics").text
        # June 1, 2026 → 20260601 in iCalendar date form.
        assert "DTSTART;VALUE=DATE:20260601" in body


def test_ics_feed_uses_crlf_line_endings():
    """RFC 5545 mandates CRLF. Some calendar parsers are strict."""
    _seed()
    with TestClient(app) as c:
        body = c.text if False else c.get("/api/calendar/feed.ics").text
        # Body should contain CRLF between lines, not bare LF.
        assert "\r\n" in body
        # No bare LF that isn't part of a CRLF pair.
        # (Walk byte-by-byte; cheap on a feed of this size.)
        prev = None
        for ch in body:
            if ch == "\n":
                assert prev == "\r"
            prev = ch


def test_ics_feed_escapes_special_characters():
    """Title-with-comma round-trips through the iCalendar escaping
    rules — comma becomes \\, in TEXT fields per RFC 5545 §3.3.11."""
    with SessionLocal() as session:
        author = Author(name="Author")
        session.add(author)
        session.flush()
        session.add(Book(
            title="Book; with, special chars",
            author_id=author.id, monitored=True,
            published_date=date(2026, 1, 1),
        ))
        session.commit()
    with TestClient(app) as c:
        body = c.get("/api/calendar/feed.ics").text
        # Comma and semicolon both escaped.
        assert "Book\\; with\\, special chars" in body
