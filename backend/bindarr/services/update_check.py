"""Daily update check.

Once a day Bindarr asks GitHub for the releases of the public repo (no
sign-in, nothing about this install is sent) and remembers them with their
change notes. The UI shows an admin banner when a newer full release exists,
and System > Updates lists every version with its notes (DESIGN-RULES A7).
Pre-releases (tags with a hyphen, such as 0.8.0-rc.1) and drafts are never
offered or listed. Offline or rate-limited: it fails quietly and tries again
the next day. Setting `update_check_enabled` (default on) turns it off.
Bindarr never installs an update itself.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta

import httpx

from .. import runtime_config

log = logging.getLogger(__name__)

RELEASES_URL = "https://api.github.com/repos/mrjustinstudio/bindarr/releases?per_page=30"
RELEASES_PAGE = "https://github.com/mrjustinstudio/bindarr/releases"
IMAGE = "ghcr.io/mrjustinstudio/bindarr"
GUIDE_URL = "https://wiki.mrjustin.studio/bindarr/install"
KEEP_RELEASES = 20
NOTES_MAX = 20_000
CHECK_INTERVAL = timedelta(hours=24)
STATE_KEY = "update_check_state"
ENABLED_KEY = "update_check_enabled"

_VERSION = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:[-+].*)?$")


def enabled() -> bool:
    raw = runtime_config.get(ENABLED_KEY)
    if raw is None or raw.strip() == "":
        return True
    return raw.strip().lower() in ("1", "true", "yes", "on")


def parse(version: str | None) -> tuple[int, int, int] | None:
    m = _VERSION.match((version or "").strip())
    return tuple(int(x) for x in m.groups()) if m else None  # type: ignore[return-value]


def is_prerelease(tag: str | None) -> bool:
    return "-" in (tag or "").lstrip("v")


def _order(version: str | None) -> tuple | None:
    """For comparing: the numbers, then a pre-release (0.8.0-beta.1) before
    the full release of the same numbers (0.8.0). A dev build (0.7.0+abc)
    counts as its numbers."""
    v = parse(version)
    if v is None:
        return None
    return (*v, 0 if is_prerelease((version or "").split("+")[0]) else 1)


def newer(latest: str | None, current: str | None) -> bool:
    """True when `latest` is a full release above `current`. A pre-release or
    an unreadable version is never newer. 0.8.0 is newer than 0.8.0-beta.1."""
    if not latest or is_prerelease(latest):
        return False
    a, b = _order(latest), _order(current)
    if a is None or b is None:
        return False
    return a > b


def _state() -> dict:
    try:
        return json.loads(runtime_config.get(STATE_KEY) or "{}")
    except ValueError:
        return {}


def _release(item: dict) -> dict | None:
    """One GitHub release as we keep it, or None for a draft, a pre-release or
    a tag that isn't a version."""
    tag = str(item.get("tag_name") or "").strip()
    if item.get("draft") or item.get("prerelease") or is_prerelease(tag) or not parse(tag):
        return None
    notes = str(item.get("body") or "")
    if len(notes) > NOTES_MAX:
        notes = notes[:NOTES_MAX].rstrip() + "\n\n…"
    return {
        "version": tag.lstrip("v"),
        "name": str(item.get("name") or "").strip() or None,
        "published_at": item.get("published_at"),
        "url": item.get("html_url"),
        "notes": notes,
    }


def releases(current: str | None = None) -> dict:
    """Every remembered release, newest first, for System > Updates. Never
    makes a request."""
    from .. import __version__

    current = current or __version__
    st = status(current)
    cur = _order(current)
    out = []
    for r in _state().get("releases") or []:
        v = _order(r.get("version"))
        out.append({
            **r,
            "is_current": v is not None and cur is not None and v == cur,
            "is_newer": v is not None and cur is not None and v > cur,
        })
    return {
        **st,
        "releases": out,
        "releases_page": RELEASES_PAGE,
        "install": {
            "image": IMAGE,
            "compose": "docker compose pull\ndocker compose up -d",
            "docker": f"docker pull {IMAGE}:latest",
            "guide_url": GUIDE_URL,
        },
    }


def status(current: str | None = None) -> dict:
    """What the UI shows. Never makes a request."""
    from .. import __version__

    current = current or __version__
    st = _state()
    latest = st.get("latest")
    return {
        "enabled": enabled(),
        "current": current,
        "latest": latest,
        "url": st.get("url"),
        "published_at": st.get("published_at"),
        "checked_at": st.get("checked_at"),
        "error": st.get("error"),
        "update_available": enabled() and newer(latest, current),
    }


async def check(force: bool = False, now: datetime | None = None) -> dict | None:
    """Ask GitHub when a day has passed (or force). Returns the new status, or
    None when it was skipped. Never raises."""
    if not enabled() and not force:
        return None
    now = now or datetime.now()
    st = _state()
    last = st.get("checked_at")
    if not force and last:
        try:
            if now - datetime.fromisoformat(last) < CHECK_INTERVAL:
                return None
        except ValueError:
            pass
    from .. import __version__

    new = dict(st)
    new["checked_at"] = now.replace(microsecond=0).isoformat()
    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
            r = await client.get(
                RELEASES_URL,
                headers={
                    "Accept": "application/vnd.github+json",
                    "User-Agent": f"Bindarr/{__version__}",
                },
            )
        if r.status_code == 404:
            # The repo has no releases yet.
            new.update(latest=None, url=None, published_at=None, error=None, releases=[])
        else:
            r.raise_for_status()
            body = r.json()
            if isinstance(body, dict):  # one release (the old /latest shape)
                body = [body]
            if not isinstance(body, list):
                raise ValueError("not a list of releases")
            kept = [x for x in (_release(i) for i in body if isinstance(i, dict)) if x]
            kept.sort(key=lambda x: parse(x["version"]), reverse=True)
            new["error"] = None
            if kept:
                top = kept[0]
                new.update(
                    latest=top["version"],
                    url=top["url"],
                    published_at=top["published_at"],
                    releases=kept[:KEEP_RELEASES],
                )
            # Only pre-releases or drafts: keep the last full release we knew of.
    except (httpx.HTTPError, ValueError) as e:
        log.info("update check: could not ask GitHub (%s)", type(e).__name__)
        new["error"] = f"Couldn't reach GitHub ({type(e).__name__})."
    runtime_config.set_(STATE_KEY, json.dumps(new))
    return status()
