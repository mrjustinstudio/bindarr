import logging
from collections.abc import Iterator

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import settings

log = logging.getLogger(__name__)


class Base(DeclarativeBase):
    pass


def _engine():
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    # hide_parameters: a database error never prints the values it was
    # saving ("[parameters: ...]"), which can be a key or a password.
    return create_engine(f"sqlite:///{settings.db_path}", echo=False, future=True, hide_parameters=True)


engine = _engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def has_tables() -> bool:
    """True when the database already holds Bindarr's tables (an existing
    install), checked before init_db creates them."""
    from sqlalchemy import inspect

    try:
        return inspect(engine).has_table("settings")
    except Exception:
        return False


# True when the database was used by a newer Bindarr than this one. This
# build doesn't know that version's rules (for example books waiting after a
# move-over), so it starts no searches or downloads by itself
# (grab_sweep.searching_paused) until Bindarr is updated.
SCHEMA_AHEAD = False


def init_db() -> None:
    """Make or upgrade the schema: back up an existing database that has
    numbered migrations to run, create missing tables and nullable columns,
    then run the migrations (bindarr/migrations.py)."""
    from pathlib import Path

    from . import migrations
    from . import models  # noqa: F401  — register mappers

    existing = has_tables()
    if existing and migrations.pending(engine) and migrations.current_version(engine) <= migrations.LATEST:
        # Only when the engine's file is the one in the data folder (tests
        # point the data folder elsewhere).
        try:
            if engine.url.database and Path(engine.url.database).resolve() == settings.db_path.resolve():
                from .services import backup

                out = backup.run_backup("before-upgrade")
                log.info("schema: backed up to %s before upgrading", out["filename"])
        except Exception:
            log.exception("schema: backup before upgrade failed; upgrading anyway")
    Base.metadata.create_all(engine)
    _add_missing_columns()
    if not existing:
        migrations.mark_all_done(engine)
        return
    have = migrations.current_version(engine)
    global SCHEMA_AHEAD
    SCHEMA_AHEAD = have > migrations.LATEST
    if have > migrations.LATEST:
        log.error(
            "schema: this database is at version %d, newer than this build knows (%d). "
            "It was used by a newer Bindarr; nothing was changed.",
            have, migrations.LATEST,
        )
        return
    migrations.run_pending(engine)


def _add_missing_columns() -> None:
    """Lightweight forward-only migration for column additions.

    SQLAlchemy's create_all only creates new tables; it never alters
    existing ones. To avoid making every column add a "wipe the dev DB"
    event, we introspect each mapped table and add any missing columns
    via plain ALTER TABLE. Restricted to nullable columns (anything else
    needs a default the user can't supply post-hoc).
    """
    inspector = inspect(engine)
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if not inspector.has_table(table.name):
                continue
            existing = {col["name"] for col in inspector.get_columns(table.name)}
            for column in table.columns:
                if column.name in existing:
                    continue
                if not column.nullable:
                    log.warning(
                        "schema: cannot auto-add NOT NULL column %s.%s",
                        table.name,
                        column.name,
                    )
                    continue
                type_str = column.type.compile(dialect=engine.dialect)
                # Reviewed: the table, column and type come from Bindarr's own models, never
                # from a request.
                conn.execute(
                    # nosemgrep: python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text
                    text(f"ALTER TABLE {table.name} ADD COLUMN {column.name} {type_str}")
                )
                log.info("schema: added %s.%s (%s)", table.name, column.name, type_str)


def get_session() -> Iterator[Session]:
    with SessionLocal() as session:
        yield session
