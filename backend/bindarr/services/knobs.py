"""Tolerant readers for operator settings stored in runtime_config.

Every reader falls back to its default when the value is missing, unparsable, or the
settings table can't be read (pure-function tests run without a database).
"""

from __future__ import annotations

from .. import runtime_config


def _raw(key: str) -> str | None:
    try:
        return runtime_config.get(key)
    except Exception:
        return None


def get_int(key: str, default: int, lo: int | None = None, hi: int | None = None) -> int:
    raw = _raw(key)
    if raw is None or raw == "":
        return default
    try:
        value = int(float(raw))
    except (TypeError, ValueError):
        return default
    if lo is not None:
        value = max(lo, value)
    if hi is not None:
        value = min(hi, value)
    return value


def get_float(key: str, default: float, lo: float | None = None, hi: float | None = None) -> float:
    raw = _raw(key)
    if raw is None or raw == "":
        return default
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return default
    if lo is not None:
        value = max(lo, value)
    if hi is not None:
        value = min(hi, value)
    return value


def get_bool(key: str, default: bool) -> bool:
    raw = _raw(key)
    if raw is None or raw == "":
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def get_str(key: str, default: str = "") -> str:
    raw = _raw(key)
    return default if raw is None else str(raw)


def library_languages() -> set[str]:
    """The languages books are wanted in ("library_languages", comma separated
    codes, default "en"). "*" or "all" means every language."""
    from .matching import language_code

    raw = _raw("library_languages")
    if raw is None or not raw.strip():
        return {"en"}
    if raw.strip().lower() in ("*", "all", "any"):
        return set()
    return {language_code(x) for x in raw.split(",") if language_code(x)}
