"""TTL cache for Prowlarr release lookups.

When the operator browses BookDetail and the page calls /releases for
each format tab, every click hits Prowlarr fresh — even if it's the
same query they ran 30 seconds ago. The cache short-circuits that:
each (book_id, format_kind) result is held for `search_cache_ttl_seconds`
(operator-tunable, 0 disables).

In-memory only — process restart drops the cache. That's deliberate;
fresh-on-restart matches operator expectations and removes the need
for invalidation when book metadata changes.
"""

from __future__ import annotations

import time
from threading import Lock

from .. import runtime_config

DEFAULT_TTL_SECONDS = 300

_lock = Lock()
_cache: dict[tuple[int, str], tuple[float, list]] = {}


def _ttl_seconds() -> int:
    raw = runtime_config.get("search_cache_ttl_seconds")
    if raw is None:
        return DEFAULT_TTL_SECONDS
    try:
        n = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_TTL_SECONDS
    return max(0, min(n, 24 * 3600))  # cap at 24h


def get(book_id: int, format_kind: str) -> list | None:
    """Return cached releases for a key if still within TTL, else None.

    The TTL is read on each call so an operator change to
    `search_cache_ttl_seconds` takes effect without restart. Setting
    it to 0 effectively bypasses the cache (every lookup is a miss).
    """
    ttl = _ttl_seconds()
    if ttl <= 0:
        return None
    key = (book_id, format_kind)
    with _lock:
        entry = _cache.get(key)
    if entry is None:
        return None
    stored_at, releases = entry
    if time.time() - stored_at > ttl:
        return None
    return releases


def put(book_id: int, format_kind: str, releases: list) -> None:
    """Store the result list under (book_id, format_kind). No-op when
    caching is disabled (TTL=0)."""
    ttl = _ttl_seconds()
    if ttl <= 0:
        return
    key = (book_id, format_kind)
    with _lock:
        _cache[key] = (time.time(), releases)


def invalidate(book_id: int) -> None:
    """Drop all cached entries for a book — called when its metadata
    changes (rename, series move) so the next /releases call hits
    Prowlarr fresh."""
    with _lock:
        for key in list(_cache):
            if key[0] == book_id:
                _cache.pop(key, None)


def clear_all() -> None:
    """Wipe the cache. Useful from tests and for an operator escape
    hatch on Settings → Maintenance."""
    with _lock:
        _cache.clear()


def stats() -> dict:
    """Sized inventory for diagnostic surface."""
    with _lock:
        return {"entries": len(_cache), "ttl_seconds": _ttl_seconds()}
