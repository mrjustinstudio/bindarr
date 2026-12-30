"""Status page checks and the open health endpoint."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from bindarr import runtime_config, security
from bindarr.config import settings
from bindarr.db import Base, engine
from bindarr.main import app


@pytest.fixture(autouse=True)
def _reset(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    runtime_config.set_("auto_backup_enabled", "false")
    from bindarr.api import system

    system._HEALTH_CACHE.clear()
    yield
    system._HEALTH_CACHE.clear()
    Base.metadata.drop_all(engine)


def _settings_rows() -> set[str]:
    """Settings keys, less the loops' own last-run rows (they start with the app)."""
    from bindarr.db import SessionLocal
    from bindarr.models import Setting

    with SessionLocal() as s:
        return {k for (k,) in s.query(Setting.key) if not k.startswith("loop_")}


def test_checks_payload():
    with TestClient(app) as c:
        body = c.get("/api/system/checks").json()
    assert body["version"]
    assert "schema_version" in body["db"] and "latest" in body["db"]
    ids = {ch["id"] for ch in body["checks"]}
    assert {"db_write", "disk_space", "schema", "indexers"} <= ids
    assert "update" in body and "loops" in body


def test_health_is_open_and_says_only_ok_or_fail(monkeypatch):
    runtime_config.set_("api_key", "k" * 32)
    monkeypatch.setattr(security, "DEFAULT_AUTH_METHOD", "forms")
    runtime_config.set_("auth_method", "forms")
    with TestClient(app) as c:
        assert c.get("/api/system/checks").status_code == 401
        r = c.get("/api/health")
        assert r.status_code == 200
        assert set(r.json()) == {"status", "version"}
        assert r.json()["status"] == "ok"
        # Nothing under it is open.
        assert c.get("/api/health/x").status_code in (401, 404)
        assert c.get("/api/system/checks", headers={"X-Api-Key": "k" * 32}).status_code == 200


def test_health_fails_on_a_failing_check(monkeypatch):
    from bindarr.api import system

    monkeypatch.setattr(system, "_probe_db_write", lambda: {"ok": False, "error": "read-only"})
    with TestClient(app) as c:
        r = c.get("/api/health")
    assert r.status_code == 503 and r.json()["status"] == "fail"


def test_update_endpoints_use_the_stored_state():
    import json

    from bindarr.services import update_check

    runtime_config.set_(update_check.STATE_KEY, json.dumps({"latest": "99.0.0", "url": "https://example.invalid/r"}))
    with TestClient(app) as c:
        body = c.get("/api/system/update").json()
    assert body["latest"] == "99.0.0" and body["update_available"] is True


def test_health_leaves_nothing_in_the_database(monkeypatch):
    """/api/health is open: calling it must not add rows (an older build kept
    a _health_probe_<hex> row per call)."""
    from bindarr.api import system

    monkeypatch.setattr(system, "HEALTH_CACHE_SECONDS", 0)  # every call really checks
    runtime_config.set_("api_key", "k" * 32)
    monkeypatch.setattr(security, "DEFAULT_AUTH_METHOD", "forms")
    runtime_config.set_("auth_method", "forms")
    with TestClient(app) as c:
        before = _settings_rows()
        for _ in range(5):
            assert c.get("/api/health").json()["status"] == "ok"
        for _ in range(3):
            c.get("/api/system/checks", headers={"X-Api-Key": "k" * 32})
            c.get("/api/system/health", headers={"X-Api-Key": "k" * 32})
        assert _settings_rows() == before


def test_signed_out_calls_share_one_answer(monkeypatch):
    from bindarr.api import system

    calls = []
    real = system._probe_db_write
    monkeypatch.setattr(system, "_probe_db_write", lambda: calls.append(1) or real())
    with TestClient(app) as c:
        for _ in range(20):
            c.get("/api/health")
    assert len(calls) == 1


def test_the_write_check_still_fails_on_a_database_it_cant_write(monkeypatch):
    from bindarr import db
    from bindarr.api import system

    class Broken:
        def __enter__(self):
            raise OSError("attempt to write a readonly database")

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(db, "SessionLocal", lambda: Broken())
    assert system._probe_db_write()["ok"] is False


def test_rows_older_builds_left_are_removed_at_startup():
    from bindarr.api import system

    for key in ("_health_probe_0a1b2c3d", "_health_probe_ffffffff", "_health_probe"):
        runtime_config.set_(key, "")
    runtime_config.set_("health_probe_kept", "x")  # not one of them
    assert system.remove_probe_rows() == 3
    assert runtime_config.get("health_probe_kept") == "x"
    with TestClient(app):
        pass
    assert system.remove_probe_rows() == 0
