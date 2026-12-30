"""Metadata keys a site refused: Hardcover, Google Books, ComicVine.

A refused key (401, or 403 where the site means "this key") is told apart
from no answer (a timeout, 5xx, 429): the site is saying the key no longer
works, and only a person can fix that. So Bindarr says so where an admin
looks (System > Status, and under the key on Settings > Metadata), stops
asking with that key, and tries again when the key changes, on Test, and
once a day.

The state is kept in runtime_config as ``key_refused_<site>``: when, and a
fingerprint of the key it was about (a hash, never the key), so a new key
clears it by itself. Nothing here ever logs or returns a key.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from datetime import UTC, datetime

import httpx

from .. import runtime_config
from ..words import keep, tr

log = logging.getLogger(__name__)

# site -> (its key's setting, its name as people know it)
SITES: dict[str, tuple[str, str]] = {
    "hardcover": ("hardcover_api_key", "Hardcover"),
    "google_books": ("google_books_api_key", "Google Books"),
    "comicvine": ("comicvine_api_key", "ComicVine"),
}
RETRY_SECONDS = 24 * 3600
KEY_SETTINGS = {setting: site for site, (setting, _name) in SITES.items()}

_BEARER = re.compile(r"(?i)^bearer(?:\s+|$)")
_QUOTES = ("\"\"", "''", "\u201c\u201d", "\u2018\u2019", "``")


def clean(site: str, raw: str | None) -> str:
    """A key as the site wants it, from what was pasted: no spaces or line
    breaks around it, no quotes wrapped round it, and for Hardcover no
    "Bearer " in front (its page shows the key that way, and Bindarr adds
    the word itself). Empty when nothing is left."""
    text = (raw or "").strip()
    while len(text) >= 2 and any(text[0] == a and text[-1] == b for a, b in _QUOTES):
        text = text[1:-1].strip()
    if site == "hardcover":
        while _BEARER.match(text):
            text = _BEARER.sub("", text, count=1).strip()
    return text


def saved_key(site: str) -> str:
    """The saved key (or the BINDARR_ one), cleaned: one saved with "Bearer "
    or quotes before this cleaning existed works without pasting it again."""
    try:
        return clean(site, runtime_config.get_with_fallback(SITES[site][0]))
    except Exception:  # noqa: BLE001 - no database
        return ""

_MESSAGE = keep("{site} refused the API key. Paste a new one in Settings > Metadata.")


class KeyRefused(httpx.HTTPError):
    """The site refused the key (``fresh``), or Bindarr didn't ask because it
    did before. An httpx.HTTPError, so every "the site failed" path already
    catches it; its text is the message for people and holds no key."""

    def __init__(self, site: str, *, fresh: bool) -> None:
        super().__init__(message(site))
        self.site = site
        self.fresh = fresh


def message(site: str) -> str:
    return tr(_MESSAGE, site=SITES[site][1])


def _rc_key(site: str) -> str:
    return f"key_refused_{site}"


def _fingerprint(key: str) -> str:
    # Callers pass the cleaned key (saved_key), so "Bearer abc" and "abc" are one.
    # Not a password store: a fingerprint of a saved API key, so Bindarr knows the site refused this
    # same key before. The key itself is saved in the same database, so a slow hash would protect nothing.
    # codeql[py/weak-sensitive-data-hashing]
    return hashlib.sha256(("bindarr-key-health:" + key).encode()).hexdigest()[:16]


def _read(site: str) -> dict | None:
    try:
        raw = runtime_config.get(_rc_key(site))
    except Exception:  # noqa: BLE001 - no database: nothing known
        return None
    if not raw:
        return None
    try:
        state = json.loads(raw)
    except ValueError:
        return None
    return state if isinstance(state, dict) else None


def _write(site: str, state: dict | None) -> None:
    try:
        runtime_config.set_(_rc_key(site), json.dumps(state) if state else "")
    except Exception as e:  # noqa: BLE001 - keep working without the note
        log.debug("key_health: couldn't save %s: %s", site, type(e).__name__)


def _current_key(site: str) -> str:
    return saved_key(site)


def refused(site: str) -> dict | None:
    """``{"since": iso}`` while the site refuses the key saved now; None
    otherwise (a key changed since counts as not refused)."""
    state = _read(site)
    if not state:
        return None
    if state.get("fp") != _fingerprint(_current_key(site)):
        return None
    return {"since": state.get("since")}


def may_ask(site: str, key: str) -> bool:
    """False while this key was refused less than a day ago. Once a day it
    lets one call through, to see whether the site takes the key again."""
    state = _read(site)
    if not state or state.get("fp") != _fingerprint(key):
        return True
    if time.time() - float(state.get("tried") or 0) < RETRY_SECONDS:
        return False
    state["tried"] = time.time()
    _write(site, state)
    return True


def mark_refused(site: str, key: str) -> None:
    state = _read(site)
    fp = _fingerprint(key)
    if not state or state.get("fp") != fp:
        log.warning("%s", message(site))
        state = {"fp": fp, "since": datetime.now(UTC).replace(microsecond=0).isoformat()}
    state["tried"] = time.time()
    _write(site, state)


def mark_ok(site: str) -> None:
    """The site took the key: forget any refusal."""
    if _read(site):
        log.info("key_health: %s takes the API key again", SITES[site][1])
        _write(site, None)


def clear(site: str) -> None:
    """The key was changed or removed."""
    _write(site, None)


def check(site: str, key: str, response: httpx.Response, *, refused_codes=(401,)) -> None:
    """After a call with `key`: raise KeyRefused for a refused key, note a
    good answer. Anything else (403, 429, 5xx) is left to the caller.

    Only a 401 is a refused key. Hardcover's keys carry permissions, so a
    working key can be turned away from one kind of request (its docs don't
    say how: a 403, or a GraphQL error) while searches work; that is "this
    key can't read ..." (missing_permission), never "refused"."""
    if response.status_code in refused_codes:
        mark_refused(site, key)
        raise KeyRefused(site, fresh=True)
    if response.status_code < 400:
        mark_ok(site)


def guard(site: str, key: str) -> None:
    """Before a call: raise KeyRefused (not fresh) instead of asking with a
    key the site refused less than a day ago."""
    if not may_ask(site, key):
        raise KeyRefused(site, fresh=False)


def warnings() -> list[str]:
    """One sentence per site refusing its key now, for System > Status."""
    return [message(site) for site in SITES if refused(site)]


# --- Test, from Settings > Metadata ------------------------------------------
# One small call with the saved key, asked even while it is refused: the
# answer sets or clears the refusal. The reply never holds the key or an
# error's text (httpx puts the address, with Google's and ComicVine's key,
# in it).

_NO_ANSWER = keep("{site} didn't answer. Try again in a minute.")
_BUSY = keep("{site} is busy (too many requests). The key itself may be fine; try again later.")
_ODD = keep("{site} answered {status}. Try again in a minute.")
_NO_KEY = keep("No {site} API key is saved.")


async def _ask(site: str, key: str) -> httpx.Response:
    async with httpx.AsyncClient(timeout=15.0) as client:
        if site == "google_books":
            from ..metadata.google_books import API

            return await client.get(API, params={"q": "isbn:9780141439518", "maxResults": "1", "key": key})
        from ..metadata.comicvine import API, USER_AGENT

        return await client.get(
            f"{API}/types/", params={"api_key": key, "format": "json"}, headers={"User-Agent": USER_AGENT}
        )


def _refused_answer(site: str, r: httpx.Response) -> bool:
    if site == "google_books":
        from ..metadata.google_books import key_refused

        return key_refused(r)
    if site == "comicvine":
        from ..metadata.comicvine import _key_refused

        return _key_refused(r)
    return r.status_code == 401


# --- Hardcover's key permissions ------------------------------------------------
# What Bindarr's requests need (Hardcover's capability-scopes.json). None of
# the write permissions are needed. Each is tried on its own in Test, since
# a key may have some and not others.
HARDCOVER_PERMISSIONS: tuple[tuple[str, str, str], ...] = (
    ("read:catalog", "query { books(limit: 1) { id } }", keep("search for books, authors and series")),
    ("read:me:content", "query { me { id } }", keep("read your account (the key test and your shelves)")),
    ("read:library", "query { me { user_books(limit: 1) { id } } }", keep("read your shelves")),
    ("read:lists", "query { lists(limit: 1) { id } }", keep("read lists")),
)
_CANT = keep("This Hardcover key can't {what}. Give it {permission} on Hardcover's API page.")
# Words in a GraphQL error that mean "not allowed", as Hasura (which Hardcover
# runs) and similar servers put it. Anything else is an ordinary error.
_NOT_ALLOWED = ("permission", "not allowed", "access", "denied", "forbidden", "unauthorized",
                "not found in type", "validation-failed", "scope")


def missing_permission(r: httpx.Response) -> bool:
    """Hardcover took the key but not this request: a 403, or a GraphQL error
    that says it isn't allowed."""
    if r.status_code == 403:
        return True
    if r.status_code >= 400:
        return False
    try:
        body = r.json()
    except ValueError:
        return False
    errors = body.get("errors") if isinstance(body, dict) else None
    if not errors:
        return False
    text = json.dumps(errors).lower()
    return any(word in text for word in _NOT_ALLOWED)


def cant(permission: str | tuple[str, ...]) -> str:
    """'This Hardcover key can't read lists. Give it read:lists ...'. A tuple
    names every permission the request needs; the last one says what for."""
    names = (permission,) if isinstance(permission, str) else tuple(permission)
    what = next(w for p, _q, w in HARDCOVER_PERMISSIONS if p == names[-1])
    return tr(_CANT, what=tr(what), permission=" + ".join(names))


async def _hardcover_test(key: str) -> dict:
    """Ask once per permission. A 401 is a refused key; a key that can't do
    one thing still works for the others, and the answer says which."""
    from ..metadata.hardcover import API_URL

    name = SITES["hardcover"][1]
    missing: list[str] = []
    answered = False
    async with httpx.AsyncClient(timeout=15.0) as client:
        for permission, query, _what in HARDCOVER_PERMISSIONS:
            try:
                r = await client.post(API_URL, headers={"Authorization": f"Bearer {key}"}, json={"query": query})
            except httpx.HTTPError as e:
                log.info("key_health: Hardcover test got no answer (%s)", type(e).__name__)
                return {"ok": False, "error": tr(_NO_ANSWER, site=name)}
            if r.status_code == 401:
                mark_refused("hardcover", key)
                return {"ok": False, "error": message("hardcover"), "refused": True}
            if r.status_code == 429:
                return {"ok": False, "error": tr(_BUSY, site=name)}
            if missing_permission(r):
                missing.append(permission)
                continue
            if r.status_code >= 400:
                return {"ok": False, "error": tr(_ODD, site=name, status=r.status_code)}
            answered = True
    if answered:
        mark_ok("hardcover")
    if not missing:
        return {"ok": True}
    notes = [cant(p) for p in missing]
    if "read:catalog" in missing:
        # Without it searches find nothing: that is a failed test.
        return {"ok": False, "error": notes[0], "missing": missing, "notes": notes}
    return {"ok": True, "missing": missing, "notes": notes}


async def test(site: str) -> dict:
    """{"ok": bool, "error": str?} for Settings > Metadata's Test button."""
    name = SITES[site][1]
    key = _current_key(site)
    if not key:
        return {"ok": False, "error": tr(_NO_KEY, site=name)}
    if site == "hardcover":
        return await _hardcover_test(key)
    try:
        r = await _ask(site, key)
    except httpx.HTTPError as e:
        log.info("key_health: %s test got no answer (%s)", name, type(e).__name__)
        return {"ok": False, "error": tr(_NO_ANSWER, site=name)}
    if _refused_answer(site, r):
        mark_refused(site, key)
        return {"ok": False, "error": message(site), "refused": True}
    if r.status_code == 429 or (site == "google_books" and r.status_code == 403):
        return {"ok": False, "error": tr(_BUSY, site=name)}
    if r.status_code >= 400:
        return {"ok": False, "error": tr(_ODD, site=name, status=r.status_code)}
    mark_ok(site)
    return {"ok": True}
