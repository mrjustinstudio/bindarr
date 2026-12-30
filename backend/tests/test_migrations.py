"""Numbered migrations: a 0.7.0 database upgrades to the current schema with
its rows kept and a backup taken first; a new install starts at the latest
version; a database from a newer build is left alone."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, text

from bindarr import db, migrations
from bindarr.config import settings
from bindarr.services import backup

FIXTURE = Path(__file__).parent / "fixtures" / "schema-0.7.0.sql"


@pytest.fixture
def own_db(tmp_path, monkeypatch):
    """Point Bindarr's engine at a database file in tmp_path (the data folder)."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)

    def use(sql: str | None = None):
        path = tmp_path / "bindarr.db"
        if sql:
            con = sqlite3.connect(path)
            con.executescript(sql)
            con.close()
        engine = create_engine(f"sqlite:///{path}", future=True)
        monkeypatch.setattr(db, "engine", engine)
        return engine

    yield use


def test_a_070_database_upgrades_to_current(own_db, tmp_path):
    engine = own_db(FIXTURE.read_text(encoding="utf-8"))
    assert migrations.current_version(engine) == 0
    assert not inspect(engine).has_table("indexer_status")

    db.init_db()

    assert migrations.current_version(engine) == migrations.LATEST
    insp = inspect(engine)
    # Every table and column the current models have is there.
    for table in db.Base.metadata.sorted_tables:
        assert insp.has_table(table.name), table.name
        have = {c["name"] for c in insp.get_columns(table.name)}
        assert {c.name for c in table.columns} <= have, table.name
    # The rows survived.
    with engine.connect() as conn:
        assert conn.execute(text("SELECT title FROM books")).scalar() == "Test Book"
        assert conn.execute(text("SELECT indexer FROM grabs")).scalar() == "TestIndexer"
        assert conn.execute(
            text("SELECT value FROM settings WHERE key = 'download_client'")
        ).scalar() == "qbittorrent"
    # And a backup of the old database was taken first.
    rows = backup.list_backups()
    assert [r["reason"] for r in rows] == ["before-upgrade"]
    old = sqlite3.connect(tmp_path / "backups" / rows[0]["filename"])
    tables = {r[0] for r in old.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    old.close()
    assert "indexer_status" not in tables and "books" in tables

    # Running again changes nothing and takes no second backup.
    db.init_db()
    assert len(backup.list_backups()) == 1
    assert migrations.status(engine)["pending"] == []


def test_a_new_install_starts_at_latest(own_db):
    engine = own_db()
    db.init_db()
    assert migrations.current_version(engine) == migrations.LATEST
    assert backup.list_backups() == []


def test_a_newer_database_is_left_alone(own_db):
    engine = own_db()
    db.init_db()
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO schema_migrations (version, name, applied_at) VALUES (999, 'future', 'x')"
        ))
    db.init_db()
    st = migrations.status(engine)
    assert st["schema_version"] == 999 and st["newer_than_build"] is True
    assert backup.list_backups() == []



def test_with_a_newer_database_the_timers_pause_but_searches_by_hand_run(own_db, monkeypatch):
    """An older build can't know a newer build's rules (books waiting after
    a move-over): its timed grab and discovery sweeps don't run, Status and
    /system/status say so, and a search a person starts still runs."""
    import asyncio

    from bindarr.api import system
    from bindarr.services import grab_sweep, loop_status, sweep

    engine = own_db()
    db.init_db()
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO schema_migrations (version, name, applied_at) VALUES (999, 'future', 'x')"))
    monkeypatch.setattr(db, "SCHEMA_AHEAD", False)
    db.init_db()
    assert db.SCHEMA_AHEAD is True
    assert system.status()["schema_ahead"] is True

    ran, recorded = [], {}

    async def once(*a, **k):
        ran.append(1)
        return {}

    async def stop(_):
        raise asyncio.CancelledError

    monkeypatch.setattr(grab_sweep, "grab_sweep_once", once)
    monkeypatch.setattr(sweep, "sweep_once", once)
    monkeypatch.setattr(loop_status, "record_run", lambda name, r: recorded.__setitem__(name, r))
    monkeypatch.setattr(loop_status, "is_paused", lambda name: False)
    from bindarr.services import intervals

    monkeypatch.setattr(intervals, "get_interval", lambda name: 60)
    monkeypatch.setattr(grab_sweep.asyncio, "sleep", stop)
    monkeypatch.setattr(sweep.asyncio, "sleep", stop)
    for loop in (grab_sweep.grab_sweep_loop, sweep.discovery_loop):
        try:
            asyncio.run(loop())
        except asyncio.CancelledError:
            pass
    assert ran == []
    assert "newer Bindarr" in recorded["grab"]["skipped"] and "before-upgrade" in recorded["discovery"]["skipped"]

    # By hand: grab_for_books isn't stopped.
    targets = []

    async def run_targets(t):
        targets.append(t)
        return {"grabbed": 0}

    monkeypatch.setattr(grab_sweep, "_run_targets", run_targets)
    assert "skipped" not in asyncio.run(grab_sweep.grab_for_books([]))
    assert targets == [[]]
    monkeypatch.setattr(db, "SCHEMA_AHEAD", False)


def test_step_7_is_safe_when_the_columns_are_already_there(own_db, monkeypatch):
    """_add_missing_columns runs first and may have made the columns (as
    df96e11 did); step 7 then only records itself and adds the index."""
    engine = own_db()
    db.init_db()
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM schema_migrations WHERE version >= 7"))
        conn.execute(text("DROP INDEX IF EXISTS ix_books_search_hold"))
    assert migrations.current_version(engine) == 6
    db.init_db()
    assert migrations.current_version(engine) == migrations.LATEST
    names = {ix["name"] for ix in inspect(engine).get_indexes("books")}
    assert "ix_books_search_hold" in names


def test_step_7_adds_the_search_hold_after_a_backup(own_db, monkeypatch):
    """A schema 6 database (columns made as before step 7) gets the hold
    columns from the numbered step, with the before-upgrade backup."""
    engine = own_db(FIXTURE.read_text(encoding="utf-8"))
    monkeypatch.setattr(migrations, "MIGRATIONS", migrations.MIGRATIONS[:6])
    monkeypatch.setattr(migrations, "LATEST", 6)
    monkeypatch.setattr(db, "_add_missing_columns", lambda: None)
    db.Base.metadata.create_all(engine)
    migrations.run_pending(engine)
    # As a schema 6 database is: no hold columns yet.
    assert "search_hold" not in {c["name"] for c in inspect(engine).get_columns("books")}
    assert migrations.current_version(engine) == 6
    monkeypatch.undo()
    monkeypatch.setattr(settings, "data_dir", engine.url.database and Path(engine.url.database).parent)
    monkeypatch.setattr(db, "engine", engine)
    db.init_db()
    assert migrations.current_version(engine) == migrations.LATEST
    for table in ("books", "authors"):
        assert "search_hold" in {c["name"] for c in inspect(engine).get_columns(table)}
    assert "ix_books_search_hold" in {ix["name"] for ix in inspect(engine).get_indexes("books")}
    assert [r["reason"] for r in backup.list_backups()] == ["before-upgrade"]


def test_step_8_adds_the_sign_ins_table(own_db, monkeypatch):
    """A schema 7 database gets sign_ins from the numbered step; nothing else changes."""
    engine = own_db()
    db.init_db()
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM schema_migrations WHERE version = 8"))
        conn.execute(text("DROP TABLE sign_ins"))
    assert migrations.current_version(engine) == 7
    monkeypatch.setattr(db.Base.metadata, "create_all", lambda *a, **k: None)
    migrations.run_pending(engine)
    assert migrations.current_version(engine) == 8
    assert inspect(engine).has_table("sign_ins")


def test_a_failing_step_leaves_the_database_as_it_was(own_db, monkeypatch):
    engine = own_db()
    db.init_db()

    def boom(conn):
        conn.execute(text("CREATE TABLE half_done (x INTEGER)"))
        raise RuntimeError("step failed")

    monkeypatch.setattr(
        migrations, "MIGRATIONS", migrations.MIGRATIONS + (migrations.Migration(migrations.LATEST + 1, "boom", boom),)
    )
    with pytest.raises(RuntimeError):
        migrations.run_pending(engine)
    assert migrations.current_version(engine) == migrations.LATEST
    assert not inspect(engine).has_table("half_done")
