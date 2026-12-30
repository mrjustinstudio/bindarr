"""Runtime-mutable config backed by the `settings` table.

Use this for values the user sets in the Settings UI (API keys, integration
URLs, etc.). Static env-var defaults still live in `config.settings`; call
`get_with_fallback` to honor both.
"""

import threading
from contextlib import contextmanager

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
    with SessionLocal() as session:
        row = session.get(Setting, key)
        if row is None:
            session.add(Setting(key=key, value=value))
        else:
            row.value = value
        session.commit()
    cache = getattr(_local, "cache", None)
    if cache is not None:
        cache[key] = value


def get_with_fallback(key: str) -> str | None:
    """DB value if set, otherwise the matching `BINDARR_<key>` env var."""
    return get(key) or _coerce_str(getattr(static_settings, key, None))


def _coerce_str(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value or None
    return str(value)
