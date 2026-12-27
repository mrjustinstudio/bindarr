"""POST /api/series/bulk/monitor — bulk flip the monitored flag."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.main import app
from bindarr.models import Author, Series


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def _seed():
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        s1 = Series(name="S1", author_id=author.id, monitored=False)
        s2 = Series(name="S2", author_id=author.id, monitored=False)
        s3 = Series(name="S3", author_id=author.id, monitored=True)
        session.add_all([s1, s2, s3])
        session.commit()
        return s1.id, s2.id, s3.id


def test_series_bulk_monitor_flips_unmonitored():
    s1, s2, _ = _seed()
    with TestClient(app) as c:
        r = c.post("/api/series/bulk/monitor", json={"series_ids": [s1, s2], "monitored": True})
        assert r.status_code == 200
        body = r.json()
        assert body["updated"] == 2
        assert body["requested"] == 2


def test_series_bulk_monitor_idempotent():
    s1, _, s3 = _seed()
    with TestClient(app) as c:
        r = c.post("/api/series/bulk/monitor", json={"series_ids": [s1, s3], "monitored": True})
        # s3 was already monitored, so only s1 counts as updated.
        assert r.json()["updated"] == 1


def test_series_bulk_unmonitor():
    _, _, s3 = _seed()
    with TestClient(app) as c:
        r = c.post("/api/series/bulk/monitor", json={"series_ids": [s3], "monitored": False})
        assert r.json()["updated"] == 1


def test_series_bulk_skips_unknown_ids():
    s1, _, _ = _seed()
    with TestClient(app) as c:
        r = c.post(
            "/api/series/bulk/monitor",
            json={"series_ids": [s1, 9999], "monitored": True},
        )
        body = r.json()
        assert body["updated"] == 1
        assert body["requested"] == 2


def test_series_bulk_empty_list():
    with TestClient(app) as c:
        r = c.post("/api/series/bulk/monitor", json={"series_ids": [], "monitored": True})
        assert r.json() == {"updated": 0}
