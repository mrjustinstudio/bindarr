"""Numbered schema migrations.

`db.init_db` first lets SQLAlchemy create any missing table and adds missing
nullable columns (`_add_missing_columns`); that covers most changes. A change
it can't make (a rename, a NOT NULL column, a type change, a data fix) gets a
numbered step here. The `schema_migrations` table records which steps a
database has had; `schema_version` is the highest. A new install has every
step marked done at once, since its tables are made at the current shape.

An existing database with steps still to run is backed up first
("before-upgrade" in System > Backup). A database newer than this build
(someone went back to an older version) is left alone and shown as a failing
check on the Status page.

To add a step: append `Migration(N, "what it does", fn)` with the next
number. `fn(conn)` runs in the same transaction as its record; raise to
abort the upgrade (the database is left as it was).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Connection, Engine, inspect, text

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    run: Callable[[Connection], None]


def _baseline(conn: Connection) -> None:
    """0.7.0, the first public release: nothing to change."""


def _indexer_status(conn: Connection) -> None:
    """The indexer back-off table. create_all makes it; this step only makes
    sure an older database has it even if create_all was skipped."""
    if not inspect(conn).has_table("indexer_status"):
        conn.execute(text(
            "CREATE TABLE indexer_status ("
            "name VARCHAR(128) NOT NULL PRIMARY KEY, failures INTEGER NOT NULL DEFAULT 0, "
            "paused_until DATETIME, last_error TEXT, last_failure_at DATETIME, "
            "last_success_at DATETIME)"
        ))


def _want_manga(conn: Connection) -> None:
    """Manga: the books.want_manga flag (NOT NULL, so _add_missing_columns
    can't add it)."""
    cols = {c["name"] for c in inspect(conn).get_columns("books")}
    if "want_manga" not in cols:
        conn.execute(text("ALTER TABLE books ADD COLUMN want_manga BOOLEAN NOT NULL DEFAULT 0"))


def _users(conn: Connection) -> None:
    """Roles: the users and audit_events tables, and today's one account
    (settings auth_username / auth_password_hash) becomes user 1, an admin.
    The old keys stay, so going back a version still signs in."""
    insp = inspect(conn)
    if not insp.has_table("users"):
        conn.execute(text(
            "CREATE TABLE users (id INTEGER NOT NULL PRIMARY KEY, username VARCHAR(64) NOT NULL, "
            "username_key VARCHAR(64) NOT NULL UNIQUE, password_hash VARCHAR(256) NOT NULL, "
            "role VARCHAR(16) NOT NULL DEFAULT 'user', session_version INTEGER NOT NULL DEFAULT 1, "
            "created_at DATETIME DEFAULT CURRENT_TIMESTAMP, last_login_at DATETIME)"
        ))
    if not insp.has_table("audit_events"):
        conn.execute(text(
            "CREATE TABLE audit_events (id INTEGER NOT NULL PRIMARY KEY, "
            "at DATETIME DEFAULT CURRENT_TIMESTAMP, actor VARCHAR(64) NOT NULL, "
            "action VARCHAR(64) NOT NULL, target VARCHAR(128), detail TEXT)"
        ))
    if conn.execute(text("SELECT COUNT(*) FROM users")).scalar():
        return
    rows = dict(conn.execute(text(
        "SELECT key, value FROM settings WHERE key IN ('auth_username', 'auth_password_hash')"
    )).all()) if insp.has_table("settings") else {}
    name = (rows.get("auth_username") or "").strip()
    pw = rows.get("auth_password_hash") or ""
    if name and pw:
        conn.execute(text(
            "INSERT INTO users (username, username_key, password_hash, role, session_version) "
            "VALUES (:n, :k, :p, 'admin', 1)"
        ), {"n": name, "k": name.lower(), "p": pw})


def _library_folders(conn: Connection) -> None:
    """Several library folders: the library_folders table with folder 1 (the
    install's own folder, path NULL so it keeps following BINDARR_LIBRARY_DIR),
    and a nullable library_folder_id on authors, series and books. No file
    moves and nothing else changes."""
    insp = inspect(conn)
    if not insp.has_table("library_folders"):
        conn.execute(text(
            "CREATE TABLE library_folders (id INTEGER NOT NULL PRIMARY KEY, name VARCHAR(128) NOT NULL, "
            "path VARCHAR(1024), read_only BOOLEAN NOT NULL DEFAULT 0, "
            "created_at DATETIME DEFAULT CURRENT_TIMESTAMP, last_scan_items INTEGER)"
        ))
    for table in ("authors", "series", "books"):
        if insp.has_table(table) and "library_folder_id" not in {c["name"] for c in inspect(conn).get_columns(table)}:
            # Reviewed: the table name is one of the three fixed names above.
            # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN library_folder_id INTEGER"))
    if not conn.execute(text("SELECT COUNT(*) FROM library_folders WHERE id = 1")).scalar():
        conn.execute(text("INSERT INTO library_folders (id, name, path, read_only) VALUES (1, 'Library', NULL, 0)"))


def _search_hold(conn: Connection) -> None:
    """Moving over: books.search_hold and authors.search_hold. A numbered
    step (not a quiet column add) so the upgrade is backed up first, and an
    older build meeting this database knows it's newer and starts no
    searches (db.SCHEMA_AHEAD), instead of searching every waiting book."""
    insp = inspect(conn)
    for table in ("books", "authors"):
        cols = {c["name"] for c in insp.get_columns(table)}
        if "search_hold" not in cols:
            # Reviewed: the table name is one of the two fixed names above.
            # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN search_hold VARCHAR(32)"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_books_search_hold ON books (search_hold)"))


def _scan_items(conn: Connection) -> None:
    """The scan_items table for scanning a library folder in place (one row
    per book file or audiobook folder found). Only adds a table."""
    from .db import Base
    from . import models  # noqa: F401  (registers the table)

    Base.metadata.tables["scan_items"].create(conn, checkfirst=True)


def _sign_ins(conn: Connection) -> None:
    """The sign_ins table: one row per signed-in browser, so signing out ends
    that sign-in on the server. Only adds a table."""
    from .db import Base
    from . import models  # noqa: F401  (registers the table)

    Base.metadata.tables["sign_ins"].create(conn, checkfirst=True)


MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, "baseline (0.7.0)", _baseline),
    Migration(2, "indexer back-off table", _indexer_status),
    Migration(3, "manga: books.want_manga", _want_manga),
    Migration(4, "roles: users and audit_events", _users),
    Migration(5, "several library folders", _library_folders),
    Migration(6, "library folder scan items", _scan_items),
    Migration(7, "search hold for moved-over books", _search_hold),
    Migration(8, "one row per sign-in", _sign_ins),
)

LATEST = MIGRATIONS[-1].version


def _ensure_table(conn: Connection) -> None:
    conn.execute(text(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "version INTEGER NOT NULL PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL)"
    ))


def current_version(engine: Engine) -> int:
    """The highest step this database has had; 0 for one that predates them."""
    with engine.connect() as conn:
        if not inspect(conn).has_table("schema_migrations"):
            return 0
        return int(conn.execute(text("SELECT COALESCE(MAX(version), 0) FROM schema_migrations")).scalar() or 0)


def pending(engine: Engine) -> list[Migration]:
    have = current_version(engine)
    return [m for m in MIGRATIONS if m.version > have]


def mark_all_done(engine: Engine) -> None:
    """A new install: its tables are already at the current shape."""
    now = datetime.now().replace(microsecond=0).isoformat()
    with engine.begin() as conn:
        _ensure_table(conn)
        for m in MIGRATIONS:
            conn.execute(
                text("INSERT OR IGNORE INTO schema_migrations (version, name, applied_at) VALUES (:v, :n, :t)"),
                {"v": m.version, "n": m.name, "t": now},
            )


def run_pending(engine: Engine) -> list[int]:
    """Run each step still to do, each in its own transaction with its record.
    Returns the versions applied."""
    done: list[int] = []
    with engine.begin() as conn:
        _ensure_table(conn)
    for m in pending(engine):
        # Python's sqlite3 commits DDL on its own; drive the transaction by
        # hand so a failing step leaves nothing half-made.
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.exec_driver_sql("BEGIN")
            try:
                m.run(conn)
                conn.execute(
                    text("INSERT INTO schema_migrations (version, name, applied_at) VALUES (:v, :n, :t)"),
                    {"v": m.version, "n": m.name, "t": datetime.now().replace(microsecond=0).isoformat()},
                )
            except Exception:
                conn.exec_driver_sql("ROLLBACK")
                log.exception("schema: migration %d (%s) failed; nothing changed", m.version, m.name)
                raise
            conn.exec_driver_sql("COMMIT")
        log.info("schema: applied migration %d (%s)", m.version, m.name)
        done.append(m.version)
    return done


def status(engine: Engine) -> dict:
    have = current_version(engine)
    return {
        "schema_version": have,
        "latest": LATEST,
        "pending": [m.version for m in MIGRATIONS if m.version > have],
        "newer_than_build": have > LATEST,
    }
