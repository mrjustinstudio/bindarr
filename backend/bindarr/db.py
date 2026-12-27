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
    return create_engine(f"sqlite:///{settings.db_path}", echo=False, future=True)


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


def init_db() -> None:
    from . import models  # noqa: F401  — register mappers

    Base.metadata.create_all(engine)
    _add_missing_columns()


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
                conn.execute(
                    text(f"ALTER TABLE {table.name} ADD COLUMN {column.name} {type_str}")
                )
                log.info("schema: added %s.%s (%s)", table.name, column.name, type_str)


def get_session() -> Iterator[Session]:
    with SessionLocal() as session:
        yield session
