"""Runtime-mutable config backed by the `settings` table.

Use this for values the user sets in the Settings UI (API keys, integration
URLs, etc.). Static env-var defaults still live in `config.settings`; call
`get_with_fallback` to honor both.
"""

import threading
from contextlib import contextmanager

from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from .config import settings as static_settings
from .db import SessionLocal
from .models import Setting

# A sweep over 50,000 books asks for the same few settings once per book.
# Inside `with cached():` this thread reads each key from the database once.
_local = threading.local()


@contextmanager
def cached():
    outer = getattr(_local, "cache", None)
    if outer is None:
        _local.cache = {}
    try:
        yield
    finally:
        if outer is None:
            _local.cache = None


def get(key: str) -> str | None:
    cache = getattr(_local, "cache", None)
    if cache is not None and key in cache:
        return cache[key]
    with SessionLocal() as session:
        row = session.get(Setting, key)
        value = row.value if row else None
    if cache is not None:
        cache[key] = value
    return value


def set_(key: str, value: str | None) -> None:
    set_many({key: value})


def set_many(values: dict[str, str | None]) -> None:
    """Save several keys in one transaction: all of them or, on any error,
    none. Each is one INSERT ... ON CONFLICT DO UPDATE, so two saves of the
    same new key at once (a double click on Save) both succeed instead of
    one failing on the unique key."""
    for key, value in values.items():
        if not isinstance(key, str) or not (value is None or isinstance(value, str)):
            raise TypeError(f"setting {key!r} must be a string or None")
    if not values:
        return
    with SessionLocal() as session:
        for key, value in values.items():
            stmt = sqlite_insert(Setting).values(key=key, value=value)
            session.execute(stmt.on_conflict_do_update(
                index_elements=[Setting.key], set_={"value": stmt.excluded.value}))
        session.commit()
    cache = getattr(_local, "cache", None)
    if cache is not None:
        cache.update(values)


def get_with_fallback(key: str) -> str | None:
    """DB value if set, otherwise the matching `BINDARR_<key>` env var."""
    return get(key) or _coerce_str(getattr(static_settings, key, None))


def _coerce_str(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value or None
    return str(value)
