"""MangaDex: a manga's volume and chapter list (services/manga.py).

AniList says how many volumes a finished manga has; MangaDex also knows the
volumes of one still running and the chapters not in a volume yet. Its API
needs no key. A title is found by the AniList id MangaDex lists in its links.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import httpx

from .. import __version__

log = logging.getLogger(__name__)

API = "https://api.mangadex.org"
USER_AGENT = f"Bindarr/{__version__}"
TIMEOUT = 15.0


@dataclass
class Contents:
    volumes: list[float] = field(default_factory=list)
    # Chapters MangaDex lists outside any volume (the newest ones).
    loose_chapters: list[float] = field(default_factory=list)


def _num(value) -> float | None:
    try:
        n = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    return n if n >= 0 else None


def parse_aggregate(data: dict) -> Contents:
    out = Contents()
    vols = (data or {}).get("volumes") or {}
    if isinstance(vols, list):  # MangaDex sends [] when there are none
        vols = {}
    for key, vol in vols.items():
        if key == "none":
            chs = (vol or {}).get("chapters") or {}
            if isinstance(chs, list):
                chs = {}
            for ck in chs:
                n = _num(ck)
                if n is not None:
                    out.loose_chapters.append(n)
            continue
        n = _num(key)
        if n is not None and n > 0:
            out.volumes.append(n)
    out.volumes.sort()
    out.loose_chapters.sort()
    return out


async def _get(path: str, params) -> dict:
    async with httpx.AsyncClient(base_url=API, timeout=TIMEOUT) as client:
        r = await client.get(path, params=params, headers={"User-Agent": USER_AGENT})
    if r.status_code == 404:
        return {}
    r.raise_for_status()
    return r.json() or {}


async def find_id(anilist_id: str, titles: list[str]) -> str | None:
    """MangaDex's id for the manga AniList calls `anilist_id`."""
    for title in titles[:3]:
        if not title:
            continue
        data = await _get("/manga", [("title", title), ("limit", "20")])
        for item in data.get("data") or []:
            links = ((item.get("attributes") or {}).get("links")) or {}
            if str(links.get("al") or "") == str(anilist_id):
                return item.get("id")
    return None


async def contents(mangadex_id: str, language: str = "en") -> Contents:
    data = await _get(f"/manga/{mangadex_id}/aggregate", [("translatedLanguage[]", language)])
    return parse_aggregate(data)
