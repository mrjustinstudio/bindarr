"""POST /api/authors/bulk/monitor — bulk flip the monitored flag."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.main import app
from bindarr.models import Author


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def _seed_authors():
    with SessionLocal() as session:
        a = Author(name="A", monitored=False)
        b = Author(name="B", monitored=False)
        c = Author(name="C", monitored=True)
        session.add_all([a, b, c])
        session.commit()
        return a.id, b.id, c.id


def test_bulk_monitor_flips_unmonitored():
    a, b, _ = _seed_authors()
    with TestClient(app) as c:
        r = c.post("/api/authors/bulk/monitor", json={"author_ids": [a, b], "monitored": True})
        assert r.status_code == 200
        body = r.json()
        assert body["updated"] == 2
        assert body["requested"] == 2

        rows = {row["id"]: row for row in c.get("/api/authors").json()}
        assert rows[a]["monitored"] is True
        assert rows[b]["monitored"] is True


def test_bulk_monitor_idempotent_for_already_set():
    """Already-monitored rows aren't counted as updates — keeps the
    UI feedback honest about what actually changed."""
    a, _, c_id = _seed_authors()
    with TestClient(app) as c:
        # c_id is already monitored=true; flipping to true is a no-op.
        r = c.post(
            "/api/authors/bulk/monitor",
            json={"author_ids": [a, c_id], "monitored": True},
        )
        assert r.json()["updated"] == 1


def test_bulk_unmonitor_works_too():
    _, _, c_id = _seed_authors()
    with TestClient(app) as c:
        r = c.post(
            "/api/authors/bulk/monitor",
            json={"author_ids": [c_id], "monitored": False},
        )
        assert r.json()["updated"] == 1
        rows = {row["id"]: row for row in c.get("/api/authors").json()}
        assert rows[c_id]["monitored"] is False


def test_bulk_monitor_skips_unknown_ids():
    """Unknown author ids silently skip — keeps the bulk path forgiving."""
    a, _, _ = _seed_authors()
    with TestClient(app) as c:
        r = c.post(
            "/api/authors/bulk/monitor",
            json={"author_ids": [a, 9999], "monitored": True},
        )
        assert r.status_code == 200
        body = r.json()
        assert body["updated"] == 1
        assert body["requested"] == 2


def test_bulk_monitor_empty_list():
    with TestClient(app) as c:
        r = c.post("/api/authors/bulk/monitor", json={"author_ids": [], "monitored": True})
        assert r.status_code == 200
        assert r.json() == {"updated": 0}
