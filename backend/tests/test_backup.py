"""Auto-rotated DB backups: service + API."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from bindarr import runtime_config
from bindarr.config import settings
from bindarr.db import Base, engine
from bindarr.main import app
from bindarr.services import backup as backup_svc


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    # Seed a plausible SQLite file at the path the backup service reads.
    # The module-level engine still points at the original DB; the backup
    # service reads `settings.db_path` which is now `tmp_path/bindarr.db`,
    # so we need to write something there for tests to copy from.
    (tmp_path / "bindarr.db").write_bytes(b"SQLite format 3\x00" + b"x" * 32)
    # The TestClient kicks the rescan loop on app startup; its first
    # tick would fire maybe_run_auto_backup and pollute test state.
    # Disable by default; tests that exercise the auto path re-enable
    # explicitly.
    runtime_config.set_("auto_backup_enabled", "false")
    yield
    Base.metadata.drop_all(engine)


# ---- run_backup ----------------------------------------------------------


def test_run_backup_creates_timestamped_file(tmp_path):
    runtime_config.set_("auto_backup_enabled", "true")
    out = backup_svc.run_backup()
    assert out["filename"].startswith("bindarr-backup-")
    assert out["filename"].endswith(".db")
    assert (tmp_path / "backups" / out["filename"]).exists()


def test_run_backup_prunes_to_keep_count(tmp_path):
    runtime_config.set_("auto_backup_keep_count", "3")
    runtime_config.set_("auto_backup_enabled", "true")
    # Pre-seed five plausible-but-old snapshots.
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    for i in range(5):
        (backup_dir / f"bindarr-backup-2026010{i}-000000.db").write_bytes(b"x")

    out = backup_svc.run_backup()
    # 5 pre-existing + 1 fresh = 6, keep 3 → pruned 3.
    assert out["pruned"] == 3
    remaining = sorted(p.name for p in backup_dir.iterdir() if p.suffix == ".db")
    # The fresh one + the two newest pre-seeded survive.
    assert len(remaining) == 3
    assert any(p.startswith("bindarr-backup-") for p in remaining)


def test_list_backups_returns_newest_first(tmp_path):
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    (backup_dir / "bindarr-backup-20260101-000000.db").write_bytes(b"x")
    (backup_dir / "bindarr-backup-20260103-000000.db").write_bytes(b"x")
    (backup_dir / "bindarr-backup-20260102-000000.db").write_bytes(b"x")
    rows = backup_svc.list_backups()
    assert [r["filename"] for r in rows] == [
        "bindarr-backup-20260103-000000.db",
        "bindarr-backup-20260102-000000.db",
        "bindarr-backup-20260101-000000.db",
    ]


def test_list_backups_ignores_off_pattern_files(tmp_path):
    """Operators may drop unrelated files into the backups dir; the
    listing only surfaces ones matching the bindarr-backup-* pattern.
    Same filter gates download/delete/restore so off-pattern files
    can't be touched via the API."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    (backup_dir / "bindarr-backup-20260101-000000.db").write_bytes(b"x")
    (backup_dir / "manual-snapshot.db").write_bytes(b"x")
    (backup_dir / "README.txt").write_bytes(b"hi")
    rows = backup_svc.list_backups()
    assert [r["filename"] for r in rows] == ["bindarr-backup-20260101-000000.db"]


# ---- maybe_run_auto_backup ----------------------------------------------


def test_maybe_run_skipped_when_disabled():
    runtime_config.set_("auto_backup_enabled", "false")
    assert backup_svc.maybe_run_auto_backup() is None


def test_maybe_run_respects_24h_cooldown():
    """First call backs up; second call within 24h returns None."""
    runtime_config.set_("auto_backup_enabled", "true")
    out = backup_svc.maybe_run_auto_backup()
    assert out is not None
    second = backup_svc.maybe_run_auto_backup()
    assert second is None


def test_maybe_run_fires_when_last_run_is_old():
    runtime_config.set_("auto_backup_enabled", "true")
    long_ago = (datetime.now() - timedelta(hours=48)).replace(microsecond=0).isoformat()
    runtime_config.set_("auto_backup_last_run_at", long_ago)
    out = backup_svc.maybe_run_auto_backup()
    assert out is not None


# ---- API endpoints -------------------------------------------------------


def test_api_list_backups_empty():
    with TestClient(app) as c:
        r = c.get("/api/system/db/backups")
        assert r.status_code == 200
        body = r.json()
        assert body["backups"] == []
        assert "last_auto_run_at" in body


def test_api_run_then_list(tmp_path):
    with TestClient(app) as c:
        run = c.post("/api/system/db/backups/run").json()
        assert "filename" in run
        rows = c.get("/api/system/db/backups").json()["backups"]
        assert len(rows) == 1
        assert rows[0]["filename"] == run["filename"]


def test_api_download_a_backup(tmp_path):
    with TestClient(app) as c:
        run = c.post("/api/system/db/backups/run").json()
        r = c.get(f"/api/system/db/backups/{run['filename']}/download")
        assert r.status_code == 200
        assert r.content[:16] == b"SQLite format 3\x00"


def test_api_download_404_on_missing():
    with TestClient(app) as c:
        r = c.get("/api/system/db/backups/bindarr-backup-99990101-000000.db/download")
        assert r.status_code == 404


def test_api_download_rejects_path_traversal():
    """Off-pattern names (with /, .., or non-bindarr- prefix) get 404
    rather than reaching into data_dir for arbitrary files."""
    with TestClient(app) as c:
        r = c.get("/api/system/db/backups/..%2Fbindarr.db/download")
        # FastAPI normalizes the URL but the validator rejects on the
        # filename pattern regardless. Either 404 from the validator or
        # the framework's own URL handling — both are safe.
        assert r.status_code in (404, 422)


def test_api_delete_idempotent_on_missing():
    with TestClient(app) as c:
        r = c.delete("/api/system/db/backups/bindarr-backup-99990101-000000.db")
        assert r.status_code == 200
        assert r.json()["deleted"] is False


def test_api_delete_real_backup(tmp_path):
    with TestClient(app) as c:
        run = c.post("/api/system/db/backups/run").json()
        r = c.delete(f"/api/system/db/backups/{run['filename']}")
        assert r.status_code == 200
        assert r.json()["deleted"] is True
        rows = c.get("/api/system/db/backups").json()["backups"]
        assert rows == []


def test_api_restore_stages_pending(tmp_path):
    """Restore-from-snapshot copies the chosen file to
    bindarr.db.restore-pending — same staging filename the upload
    path uses, so lifespan startup doesn't need a special case."""
    with TestClient(app) as c:
        run = c.post("/api/system/db/backups/run").json()
        r = c.post(f"/api/system/db/backups/{run['filename']}/restore")
        assert r.status_code == 200
        body = r.json()
        assert body["staged"] is True
        assert body["from_filename"] == run["filename"]
        pending = tmp_path / "bindarr.db.restore-pending"
        assert pending.exists()
        assert pending.read_bytes()[:16] == b"SQLite format 3\x00"


# ---- version, reasons, restore safety --------------------------------------


def test_backup_records_version_and_reason(tmp_path):
    from bindarr import __version__

    out = backup_svc.run_backup()
    assert out["version"] == __version__ and out["reason"] == "manual"
    row = backup_svc.list_backups()[0]
    assert row["version"] == __version__ and row["reason"] == "manual"


def test_two_backups_in_one_second_both_kept_and_ordered(tmp_path):
    a = backup_svc.run_backup()
    b = backup_svc.run_backup()
    assert a["filename"] != b["filename"]
    names = [r["filename"] for r in backup_svc.list_backups()]
    assert names[0] == b["filename"]  # newest first


def test_a_real_database_is_copied_consistently(tmp_path):
    import sqlite3

    live = tmp_path / "bindarr.db"
    live.unlink()
    con = sqlite3.connect(live)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE t (x)")
    con.execute("INSERT INTO t VALUES (42)")
    con.commit()  # still in the WAL, not the main file
    out = backup_svc.run_backup()
    con.close()
    copy = sqlite3.connect(tmp_path / "backups" / out["filename"])
    assert copy.execute("SELECT x FROM t").fetchone() == (42,)
    copy.close()


def test_delete_removes_the_sidecar(tmp_path):
    out = backup_svc.run_backup()
    with TestClient(app) as c:
        c.delete(f"/api/system/db/backups/{out['filename']}")
    assert list((tmp_path / "backups").iterdir()) == []


def test_restoring_takes_a_fresh_backup_first(tmp_path):
    with TestClient(app) as c:
        run = c.post("/api/system/db/backups/run").json()
        body = c.post(f"/api/system/db/backups/{run['filename']}/restore").json()
        assert body["backup_before"] and body["backup_before"] != run["filename"]
        rows = c.get("/api/system/db/backups").json()
        reasons = {r["filename"]: r["reason"] for r in rows["backups"]}
        assert reasons[body["backup_before"]] == "before-restore"
        assert rows["restore_pending"] is True

        up = c.post(
            "/api/system/db/restore",
            files={"file": ("b.db", b"SQLite format 3\x00" + b"y" * 32)},
        ).json()
        assert up["staged"] is True and up["backup_before"]


def test_scheduled_backup_is_labelled(tmp_path):
    runtime_config.set_("auto_backup_enabled", "true")
    out = backup_svc.maybe_run_auto_backup()
    assert out["reason"] == "scheduled"
    assert runtime_config.get("auto_backup_last_run_at")
