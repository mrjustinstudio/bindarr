"""Runtime-mutable config backed by the `settings` table.

Use this for values the user sets in the Settings UI (API keys, integration
URLs, etc.). Static env-var defaults still live in `config.settings`; call
`get_with_fallback` to honor both.
"""

from .config import settings as static_settings
from .db import SessionLocal
from .models import Setting


def get(key: str) -> str | None:
    with SessionLocal() as session:
        row = session.get(Setting, key)
        return row.value if row else None


def set_(key: str, value: str | None) -> None:
    with SessionLocal() as session:
        row = session.get(Setting, key)
        if row is None:
            session.add(Setting(key=key, value=value))
        else:
            row.value = value
        session.commit()


def get_with_fallback(key: str) -> str | None:
    """DB value if set, otherwise the matching `BINDARR_<key>` env var."""
    return get(key) or _coerce_str(getattr(static_settings, key, None))


def _coerce_str(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value or None
    return str(value)
