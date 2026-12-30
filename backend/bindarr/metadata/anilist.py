"""AniList: manga search (the Manga tab and request apps).

AniList's GraphQL API needs no key and allows about 90 calls a minute.
Light novels are left out (they're ebooks). Answers are kept for an hour.
"""

from __future__ import annotations

import html
import logging
import re
import time
from typing import Any

import httpx

from .. import __version__
from .base import BookCandidate

log = logging.getLogger(__name__)

API = "https://graphql.anilist.co"
USER_AGENT = f"Bindarr/{__version__}"
TIMEOUT = 15.0
CACHE_TTL = 3600
CACHE_MAX = 500

_FIELDS = """
  id
  title { romaji english native }
  synonyms
  format
  status
  volumes
  chapters
  countryOfOrigin
  isAdult
  startDate { year month day }
  coverImage { extraLarge large }
  description(asHtml: false)
  staff(perPage: 8) { edges { role node { name { full } } } }
"""

SEARCH_QUERY = (
    "query ($search: String) { Page(page: 1, perPage: 20) { "
    "media(search: $search, type: MANGA, sort: SEARCH_MATCH) {" + _FIELDS + "} } }"
)
GET_QUERY = "query ($id: Int) { Media(id: $id, type: MANGA) {" + _FIELDS + "} }"

_cache: dict[str, tuple[float, Any]] = {}


def clear_cache() -> None:
    _cache.clear()


class AniListUnavailable(RuntimeError):
    pass


def _clean(text: str | None) -> str | None:
    if not text:
        return None
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text).strip()
    return text or None


def _date(d: dict | None) -> str | None:
    if not d or not d.get("year"):
        return None
    out = f"{d['year']:04d}"
    if d.get("month"):
        out += f"-{d['month']:02d}"
        if d.get("day"):
            out += f"-{d['day']:02d}"
    return out


def _authors(media: dict) -> list[str]:
    """The story writer first, then the artist."""
    edges = ((media.get("staff") or {}).get("edges")) or []
    story, art, other = [], [], []
    for e in edges:
        role = (e.get("role") or "").casefold()
        name = (((e.get("node") or {}).get("name")) or {}).get("full")
        if not name:
            continue
        if "story" in role:
            story.append(name)
        elif "art" in role:
            art.append(name)
        else:
            other.append(name)
    out: list[str] = []
    for n in story + art + other:
        if n not in out:
            out.append(n)
    return out[:3]


_LANG = {"JP": "ja", "KR": "ko", "CN": "zh", "TW": "zh"}


def to_candidate(media: dict) -> BookCandidate:
    t = media.get("title") or {}
    title = t.get("english") or t.get("romaji") or t.get("native") or "Untitled"
    alts = [x for x in (t.get("romaji"), t.get("english"), *(media.get("synonyms") or [])) if x]
    alts = [a for i, a in enumerate(alts) if a != title and a not in alts[:i]]
    cover = (media.get("coverImage") or {})
    return BookCandidate(
        provider="anilist",
        foreign_id=str(media["id"]),
        title=title,
        authors=_authors(media),
        cover_url=cover.get("extraLarge") or cover.get("large"),
        description=_clean(media.get("description")),
        published_date=_date(media.get("startDate")),
        language=_LANG.get(media.get("countryOfOrigin") or ""),
        volumes=media.get("volumes"),
        chapters=media.get("chapters"),
        status=media.get("status"),
        alt_titles=alts[:10],
        adult=media["isAdult"] if isinstance(media.get("isAdult"), bool) else None,
    )


class AniListProvider:
    name = "anilist"

    async def _post(self, query: str, variables: dict) -> dict:
        # The whole query: a changed field list is a new key.
        key = f"{query}|{sorted(variables.items())}"
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < CACHE_TTL:
            return hit[1]
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            r = await client.post(
                API,
                json={"query": query, "variables": variables},
                headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            )
        if r.status_code == 429:
            raise AniListUnavailable("AniList is busy (too many requests); try again in a minute")
        if r.status_code == 404:
            return {}
        r.raise_for_status()
        data = (r.json() or {}).get("data") or {}
        if len(_cache) >= CACHE_MAX:
            _cache.clear()
        _cache[key] = (time.monotonic(), data)
        return data

    async def search(self, query: str) -> list[BookCandidate]:
        data = await self._post(SEARCH_QUERY, {"search": query})
        media = ((data.get("Page") or {}).get("media")) or []
        return [to_candidate(m) for m in media if m.get("format") != "NOVEL"]

    async def get(self, foreign_id: str) -> BookCandidate | None:
        try:
            mid = int(foreign_id)
        except (TypeError, ValueError):
            return None
        data = await self._post(GET_QUERY, {"id": mid})
        media = data.get("Media")
        return to_candidate(media) if media else None

    async def author_works(self, author_name: str) -> list[BookCandidate]:
        return []

    async def volume_works(self, volume_id: str) -> list[BookCandidate]:
        return []
