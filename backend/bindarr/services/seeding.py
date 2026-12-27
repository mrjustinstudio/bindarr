"""Seeding rules per site, like Sonarr/Radarr's per-indexer
seed ratio and seed time.

* Private trackers: no limit at all. They seed until removed by hand, and
  Bindarr never removes them. Private trackers usually require a minimum
  seeding time per download and count an early removal as a hit and run.
* Public sites: stop right after finishing (default ratio 0.01 or 1 minute,
  to save upload).

Whether a site is private comes from Prowlarr's own indexer list ("privacy":
public / semiPrivate / private), cached for an hour. When it can't be told,
the torrent is treated as private: seeding forever is the safe side for a
private tracker, and Bindarr then never deletes it either. There is no
built-in list of tracker names; Prowlarr's flag is the only source.
"""

from __future__ import annotations

import logging
import time

from . import knobs

log = logging.getLogger(__name__)

PUBLIC_RATIO_DEFAULT = 0.01
PUBLIC_MINUTES_DEFAULT = 1
NO_LIMIT = -1
USE_GLOBAL = -2

_CACHE: dict = {"at": 0.0, "map": None, "ok": False}
_TTL_OK = 3600.0
_TTL_FAIL = 300.0


def rules_enabled() -> bool:
    return knobs.get_bool("seed_rules_enabled", True)


def public_ratio() -> float:
    return knobs.get_float("public_seed_ratio", PUBLIC_RATIO_DEFAULT, lo=0.0, hi=100.0)


def public_minutes() -> int:
    return knobs.get_int("public_seed_minutes", PUBLIC_MINUTES_DEFAULT, lo=0, hi=525600)


def prefer_private() -> bool:
    return knobs.get_bool("prefer_private_indexers", True)


def _norm(name: str | None) -> str:
    return (name or "").strip().lower()


async def privacy_map(force: bool = False) -> dict[str, str]:
    """{lower-case indexer name: privacy} from Prowlarr, cached."""
    now = time.monotonic()
    ttl = _TTL_OK if _CACHE["ok"] else _TTL_FAIL
    if not force and _CACHE["map"] is not None and now - _CACHE["at"] < ttl:
        return _CACHE["map"]
    result: dict[str, str] = {}
    ok = False
    try:
        from ..indexers import ProwlarrIndexer

        idx = ProwlarrIndexer.from_config()
        async with idx._client() as c:
            r = await c.get("/api/v1/indexer")
            r.raise_for_status()
            for item in r.json():
                name = _norm(item.get("name"))
                if name:
                    result[name] = str(item.get("privacy") or "").lower()
        ok = True
    except Exception as e:  # Prowlarr down or not configured
        log.info("seeding: could not read Prowlarr's indexer list: %s", e)
        result = _CACHE["map"] or {}
    _CACHE.update(at=now, map=result, ok=ok)
    return result


def is_private(indexer: str | None, pmap: dict[str, str] | None) -> bool | None:
    """True / False when known, None when it can't be told."""
    name = _norm(indexer)
    if not name:
        return None
    if pmap:
        privacy = pmap.get(name)
        if privacy is None:
            # Prowlarr search results sometimes carry a suffix; try a prefix match.
            for k, v in pmap.items():
                if name.startswith(k) or k.startswith(name):
                    privacy = v
                    break
        if privacy is not None:
            return privacy != "public"
    return None


def treat_as_private(private: bool | None) -> bool:
    return private is not False


def wanted_limits(private: bool | None) -> tuple[float, int, int]:
    """(ratio, seed minutes, inactive minutes) for qBittorrent."""
    if treat_as_private(private):
        return (float(NO_LIMIT), NO_LIMIT, NO_LIMIT)
    return (public_ratio(), public_minutes(), USE_GLOBAL)


def limits_match(job, private: bool | None) -> bool:
    ratio, minutes, _ = wanted_limits(private)
    have_ratio = job.ratio_limit
    have_minutes = job.seeding_time_limit
    if have_ratio is None or have_minutes is None:
        return True  # client didn't report limits; don't keep re-sending
    return abs(float(have_ratio) - ratio) < 1e-6 and int(have_minutes) == int(minutes)


async def apply(client, info_hash: str | None, private: bool | None) -> bool:
    """Set the torrent's share limits. Returns True when sent. Never raises."""
    if not info_hash or not rules_enabled():
        return False
    if not hasattr(client, "set_share_limits"):
        return False  # only qBittorrent takes per-torrent share limits
    ratio, minutes, inactive = wanted_limits(private)
    try:
        await client.set_share_limits(info_hash, ratio, minutes, inactive)
        return True
    except Exception as e:
        log.warning("seeding: could not set share limits on %s: %s", info_hash[:8], e)
        return False
