"""Bulk operations on /api/wanted."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.main import app
from bindarr.models import Author, Book, BookStatus


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def _seed_three():
    with SessionLocal() as session:
        author = Author(name="Dan Simmons")
        session.add(author)
        session.flush()
        ids = []
        for title in ("Hyperion", "The Fall of Hyperion", "Endymion"):
            b = Book(
                title=title,
                author_id=author.id,
                monitored=True,
                status=BookStatus.WANTED,
                want_ebook=True,
            )
            session.add(b)
            session.flush()
            ids.append(b.id)
        session.commit()
        return ids


def test_bulk_unmonitor_flips_flag():
    ids = _seed_three()
    with TestClient(app) as c:
        r = c.post("/api/wanted/bulk/unmonitor", json={"book_ids": ids[:2]})
        assert r.status_code == 200
        assert r.json()["updated"] == 2

    with SessionLocal() as session:
        books = session.query(Book).order_by(Book.id).all()
        assert [b.monitored for b in books] == [False, False, True]


def test_bulk_monitor_flips_flag():
    ids = _seed_three()
    # Unmonitor everything first via SQL so we can re-monitor.
    with SessionLocal() as session:
        for b in session.query(Book).all():
            b.monitored = False
        session.commit()

    with TestClient(app) as c:
        r = c.post("/api/wanted/bulk/monitor", json={"book_ids": ids})
        assert r.json()["updated"] == 3

    with SessionLocal() as session:
        assert all(b.monitored for b in session.query(Book).all())


def test_bulk_delete_drops_books():
    ids = _seed_three()
    with TestClient(app) as c:
        r = c.post("/api/wanted/bulk/delete", json={"book_ids": ids[:2]})
        assert r.json()["deleted"] == 2

    with SessionLocal() as session:
        remaining = [b.title for b in session.query(Book).all()]
        assert remaining == ["Endymion"]


def test_bulk_delete_silently_ignores_missing_ids():
    ids = _seed_three()
    with TestClient(app) as c:
        r = c.post("/api/wanted/bulk/delete", json={"book_ids": [ids[0], 9999]})
        assert r.status_code == 200
        assert r.json()["deleted"] == 1


def test_bulk_endpoints_handle_empty_list():
    with TestClient(app) as c:
        for path, key in [
            ("/api/wanted/bulk/unmonitor", "updated"),
            ("/api/wanted/bulk/monitor", "updated"),
            ("/api/wanted/bulk/delete", "deleted"),
        ]:
            r = c.post(path, json={"book_ids": []})
            assert r.status_code == 200
            assert r.json()[key] == 0


def test_bulk_set_format_adds_audiobook_intent_to_selection():
    """All seeded books want ebook only. Setting want_audiobook=true on
    two of them flips the flag and recomputes status. The third stays
    untouched."""
    ids = _seed_three()
    with TestClient(app) as c:
        r = c.post(
            "/api/wanted/bulk/set-format",
            json={"book_ids": ids[:2], "format": "audiobook", "want": True},
        )
        assert r.status_code == 200
        assert r.json() == {"updated": 2, "skipped": 0}

    with SessionLocal() as session:
        books = session.query(Book).order_by(Book.id).all()
        assert [b.want_audiobook for b in books] == [True, True, False]
        # Untouched book still wants ebook only.
        assert books[2].want_ebook is True


def test_bulk_set_format_skips_no_op_rows():
    """Books that already have the desired flag value count as skipped."""
    ids = _seed_three()
    # All seeded books already have want_ebook=True.
    with TestClient(app) as c:
        r = c.post(
            "/api/wanted/bulk/set-format",
            json={"book_ids": ids, "format": "ebook", "want": True},
        )
        assert r.json() == {"updated": 0, "skipped": 3}


def test_bulk_set_format_drop_flag():
    """Setting want=false removes the flag — the book may end up wanting
    no formats, which downstream auto-grab will simply not target."""
    ids = _seed_three()
    with TestClient(app) as c:
        r = c.post(
            "/api/wanted/bulk/set-format",
            json={"book_ids": ids, "format": "ebook", "want": False},
        )
        assert r.json() == {"updated": 3, "skipped": 0}

    with SessionLocal() as session:
        for b in session.query(Book).all():
            assert b.want_ebook is False


def test_bulk_set_format_rejects_unknown_format():
    ids = _seed_three()
    with TestClient(app) as c:
        r = c.post(
            "/api/wanted/bulk/set-format",
            json={"book_ids": ids, "format": "vinyl", "want": True},
        )
        assert r.status_code == 400


def test_bulk_set_format_empty_ids():
    with TestClient(app) as c:
        r = c.post(
            "/api/wanted/bulk/set-format",
            json={"book_ids": [], "format": "ebook", "want": True},
        )
        assert r.json() == {"updated": 0}


def test_bulk_search_short_circuits_without_clients(monkeypatch):
    """No Prowlarr/qBittorrent configured → search returns the eligible-target
    count and a `skipped` reason, mirroring grab_sweep_once."""
    ids = _seed_three()
    with TestClient(app) as c:
        r = c.post("/api/wanted/bulk/search", json={"book_ids": ids})
        assert r.status_code == 200
        body = r.json()
        # Three books × want_ebook=True → 3 targets eligible
        assert body["checked"] == 3
        assert body["grabbed"] == 0
        assert "prowlarr" in body.get("skipped", "")
