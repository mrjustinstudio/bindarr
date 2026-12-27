"""/api/system/db/info + /api/system/db/vacuum endpoints."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from bindarr.config import settings
from bindarr.db import Base, engine
from bindarr.main import app


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def test_db_info_reports_path_and_size():
    with TestClient(app) as c:
        r = c.get("/api/system/db/info")
        assert r.status_code == 200
        body = r.json()
        # Path is a string; size is a non-negative int. We don't assert
        # an exact size — SQLite page allocation depends on schema width
        # and varies between dev runs; the contract is just "shape."
        assert isinstance(body["path"], str)
        assert body["path"].endswith("bindarr.db")
        assert isinstance(body["size_bytes"], int)
        assert body["size_bytes"] >= 0


def test_db_backup_streams_sqlite_file(tmp_path):
    """Backup endpoint returns the live DB file with a timestamped
    filename. Header bytes match the SQLite magic so the file is
    actually a valid backup rather than an HTML error page."""
    # The test fixture monkeypatches data_dir to tmp_path but the
    # module-level engine still points at the original DB. Seed a
    # plausible SQLite file at the path the endpoint will read.
    (tmp_path / "bindarr.db").write_bytes(b"SQLite format 3\x00" + b"x" * 32)
    with TestClient(app) as c:
        r = c.get("/api/system/db/backup")
        assert r.status_code == 200
        assert r.content[:16] == b"SQLite format 3\x00"
        cd = r.headers.get("content-disposition", "")
        assert "bindarr-backup-" in cd
        assert ".db" in cd


def test_db_restore_rejects_non_sqlite():
    """Magic-bytes guard: an obviously-wrong upload (JSON, an HTML page,
    a random text file) gets a 400 before we stage anything."""
    with TestClient(app) as c:
        r = c.post(
            "/api/system/db/restore",
            files={"file": ("oops.json", b'{"not":"sqlite"}', "application/json")},
        )
        assert r.status_code == 400
        assert "sqlite" in r.json()["detail"].lower()


def test_db_restore_stages_pending_file(tmp_path):
    """A valid upload writes bindarr.db.restore-pending. Doesn't touch
    the live DB; the swap waits for restart."""
    fake = b"SQLite format 3\x00" + b"x" * 256
    with TestClient(app) as c:
        r = c.post(
            "/api/system/db/restore",
            files={"file": ("good.db", fake, "application/octet-stream")},
        )
        assert r.status_code == 200
        body = r.json()
        assert body["staged"] is True
        assert body["pending_path"].endswith("bindarr.db.restore-pending")
        # File on disk matches what we uploaded.
        from bindarr.config import settings as s
        pending = s.data_dir / "bindarr.db.restore-pending"
        assert pending.exists()
        assert pending.read_bytes() == fake


def test_db_vacuum_returns_size_breakdown():
    with TestClient(app) as c:
        r = c.post("/api/system/db/vacuum")
        assert r.status_code == 200
        body = r.json()
        assert {"size_before_bytes", "size_after_bytes", "reclaimed_bytes", "duration_seconds"} <= body.keys()
        # On a freshly-created empty schema, VACUUM either reclaims
        # nothing or shrinks slightly. Either way reclaimed is >= 0
        # and after is <= before.
        assert body["reclaimed_bytes"] >= 0
        assert body["size_after_bytes"] <= body["size_before_bytes"]
        assert body["duration_seconds"] >= 0
