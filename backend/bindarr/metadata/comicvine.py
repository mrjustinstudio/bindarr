"""ComicVine metadata provider.

Search returns issue-level results mapped to `BookCandidate`, with `series`
and `series_position` populated from the volume name + issue number. This
plays well with `_library.add_book`'s find-or-create-series logic — adding
a comic via search auto-creates the Series row for its volume.

The detail lookups (a volume and its issues, an issue with its creators and
story arcs, a story arc, a person and the runs they worked on) feed the
comic pages of request apps (Requestarr). ComicVine allows about 200 calls
an hour per resource, so their answers are kept for a day.

ComicVine requires a User-Agent header (per their docs) and an API key
(free tier with rate limits). Configure via Settings → Metadata.
"""

from __future__ import annotations

import asyncio
import html
import logging
import re
import time
from collections import Counter
from typing import Any
from urllib.parse import urlencode

import httpx

from .. import __version__
from .base import BookCandidate
from ..words import tr

log = logging.getLogger(__name__)

API = "https://comicvine.gamespot.com/api"
USER_AGENT = f"Bindarr/{__version__}"

# ComicVine's type prefixes, as in its own ids ("4050-18166").
VOLUME = "4050"
ISSUE = "4000"
STORY_ARC = "4045"
PERSON = "4040"

CACHE_TTL = 24 * 3600
CACHE_MAX = 1000
# Calls in flight at once when many ids are looked up together. ComicVine
# blocks for a while when too many arrive in the same second.
PARALLEL = 4
PAGE = 100
MAX_ISSUES = 1000
ARC_MAX_ISSUES = 300
PERSON_MAX_RUNS = 300
PERSON_MAX_ISSUES = 500
# How many of a person's runs get one issue looked up for their role.
ROLE_SAMPLE = 12
# The people shown on a run's page, busiest first.
RUN_PEOPLE = 24

ISSUE_LIST_FIELDS = "id,name,issue_number,image,cover_date,store_date,volume"
VOLUME_LIST_FIELDS = "id,name,start_year,publisher,image,count_of_issues,deck"

_cache: dict[str, tuple[float, Any]] = {}


def clear_cache() -> None:
    _cache.clear()


class ComicVineUnavailable(RuntimeError):
    pass


class ComicVineNotFound(ComicVineUnavailable):
    pass


class ComicVineLimited(ComicVineUnavailable):
    pass


def _key_refused(r: httpx.Response) -> bool:
    """401, or ComicVine's own "Invalid API Key" (status_code 100)."""
    if r.status_code == 401:
        return True
    try:
        body = r.json()
    except ValueError:
        return False
    return isinstance(body, dict) and body.get("status_code") == 100


class ComicVineProvider:
    name = "comicvine"

    def _may_ask(self) -> bool:
        from ..services import key_health

        return key_health.may_ask("comicvine", self.api_key)

    def _answered(self, r: httpx.Response) -> bool:
        """Note what the answer says about the key; False when it was refused."""
        from ..services import key_health

        if _key_refused(r):
            key_health.mark_refused("comicvine", self.api_key)
            return False
        if r.status_code < 400:
            key_health.mark_ok("comicvine")
        return True

    @classmethod
    def from_config(cls) -> "ComicVineProvider":
        from ..services import key_health

        api_key = key_health.saved_key("comicvine")
        if not api_key:
            raise ComicVineUnavailable("ComicVine API key not configured")
        return cls(api_key)

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key

    async def search(self, query: str) -> list[BookCandidate]:
        try:
            api_key = self.api_key
        except AttributeError:
            return []

        params = {
            "api_key": api_key,
            "format": "json",
            "resources": "issue",
            "query": query,
            "limit": "30",
        }
        if not self._may_ask():
            return []
        try:
            async with httpx.AsyncClient(
                timeout=15.0, headers={"User-Agent": USER_AGENT}
            ) as client:
                r = await client.get(f"{API}/search/", params=params)
                if not self._answered(r):
                    return []
                r.raise_for_status()
                payload = r.json()
        except (httpx.HTTPError, ValueError) as e:
            # Not the error itself: its text holds the URL, key and all.
            log.warning("comicvine search failed: %s", type(e).__name__)
            return []

        if payload.get("status_code") != 1:
            log.warning("comicvine error: %s", payload.get("error"))
            return []

        return [_to_candidate(item) for item in payload.get("results", [])]

    async def get(self, foreign_id: str) -> BookCandidate | None:
        params = {"api_key": self.api_key, "format": "json"}
        if not self._may_ask():
            return None
        try:
            async with httpx.AsyncClient(
                timeout=15.0, headers={"User-Agent": USER_AGENT}
            ) as client:
                r = await client.get(f"{API}/issue/{foreign_id}/", params=params)
                if not self._answered(r):
                    return None
                if r.status_code == 404:
                    return None
                r.raise_for_status()
                payload = r.json()
        except (httpx.HTTPError, ValueError):
            return None

        if payload.get("status_code") != 1:
            return None
        return _to_candidate(payload.get("results") or {})

    async def author_works(self, author_name: str) -> list[BookCandidate]:
        # ComicVine doesn't have an "author" concept that maps cleanly here —
        # comics have writers/artists/etc. Volume-based discovery is the right
        # path for series sweeps; for now this provider opts out of the
        # author-discovery flow.
        return []

    async def volume_works(self, volume_id: str) -> list[BookCandidate]:
        """Enumerate every issue in a volume.

        ComicVine's `/issues/` filter endpoint accepts `volume:<id>` and
        returns paginated results (max 100 per page). We pull pages until
        empty so a long-running series ("Saga", 60+ issues) gets every
        entry rather than just the most recent 100. Never from the cache:
        the discovery sweep uses this to find new issues.
        """
        try:
            async with self._client() as client:
                items = await self._volume_issues(client, volume_id, cache=False)
        except ComicVineUnavailable as e:
            log.warning("comicvine volume_works failed: %s", e)
            return []
        return [_to_candidate(item) for item in items]

    # --- lookups for comic pages ---------------------------------------------------

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=20.0, headers={"User-Agent": USER_AGENT})

    async def _call(
        self,
        client: httpx.AsyncClient,
        path: str,
        params: dict | None = None,
        *,
        cache: bool = True,
    ) -> Any:
        """ComicVine's ``results`` for one call, kept for a day."""
        query = {"format": "json", **(params or {})}
        key = path + "?" + urlencode(sorted(query.items()))
        now = time.monotonic()
        hit = _cache.get(key) if cache else None
        if hit and hit[0] > now:
            return hit[1]
        from ..services import key_health

        if not self._may_ask():
            raise ComicVineUnavailable(key_health.message("comicvine"))
        try:
            r = await client.get(f"{API}{path}", params={"api_key": self.api_key, **query})
        except httpx.HTTPError as e:
            raise ComicVineUnavailable("ComicVine didn't answer. Try again in a minute.") from e
        if not self._answered(r):
            raise ComicVineUnavailable(key_health.message("comicvine"))
        if r.status_code in (420, 429):
            raise ComicVineLimited("ComicVine's hourly limit is used up. Try again later.")
        if r.status_code == 401:
            raise ComicVineUnavailable("ComicVine says the API key is wrong.")
        if r.status_code == 404:
            raise ComicVineNotFound("ComicVine doesn't know that one.")
        if r.status_code >= 400:
            raise ComicVineUnavailable(
                tr("ComicVine answered {status}. Try again in a minute.", status=r.status_code)
            )
        try:
            payload = r.json()
        except ValueError as e:
            raise ComicVineUnavailable("ComicVine gave an unexpected answer.") from e
        code = payload.get("status_code") if isinstance(payload, dict) else None
        if code == 101:
            raise ComicVineNotFound("ComicVine doesn't know that one.")
        if code == 107:
            raise ComicVineLimited("ComicVine's hourly limit is used up. Try again later.")
        if code == 100:
            raise ComicVineUnavailable("ComicVine says the API key is wrong.")
        if code != 1:
            raise ComicVineUnavailable("ComicVine gave an error. Try again in a minute.")
        results = payload.get("results")
        if cache:
            if len(_cache) >= CACHE_MAX:
                for old in sorted(_cache, key=lambda k: _cache[k][0])[: CACHE_MAX // 4]:
                    _cache.pop(old, None)
            _cache[key] = (now + CACHE_TTL, results)
        return results

    async def _volume_issues(
        self, client: httpx.AsyncClient, volume_id: str | int, *, cache: bool = True
    ) -> list[dict]:
        out: list[dict] = []
        offset = 0
        while offset < MAX_ISSUES:
            page = await self._call(
                client,
                "/issues/",
                {
                    "filter": f"volume:{volume_id}",
                    "field_list": ISSUE_LIST_FIELDS,
                    "sort": "cover_date:asc",
                    "limit": str(PAGE),
                    "offset": str(offset),
                },
                cache=cache,
            )
            page = [i for i in page or [] if isinstance(i, dict)]
            out.extend(page)
            if len(page) < PAGE:
                break
            offset += PAGE
        return out

    async def _by_ids(
        self, client: httpx.AsyncClient, resource: str, ids: list[int], fields: str
    ) -> list[dict]:
        """Many volumes or issues at once, 100 a call, a few calls at a
        time. Pages that fail are left out, unless they all do."""
        if not ids:
            return []
        gate = asyncio.Semaphore(PARALLEL)

        async def one(chunk: list[int]) -> Any:
            async with gate:
                return await self._call(
                    client,
                    f"/{resource}/",
                    {
                        "filter": "id:" + "|".join(str(i) for i in chunk),
                        "field_list": fields,
                        "limit": str(PAGE),
                    },
                )

        chunks = [ids[i : i + PAGE] for i in range(0, len(ids), PAGE)]
        pages = await asyncio.gather(*(one(c) for c in chunks), return_exceptions=True)
        out: list[dict] = []
        errors = []
        for page in pages:
            if isinstance(page, BaseException):
                errors.append(page)
            elif isinstance(page, list):
                out.extend(i for i in page if isinstance(i, dict))
        if errors and len(errors) == len(pages):
            raise errors[0]
        return out

    async def _photos(self, client: httpx.AsyncClient, ids: list[int]) -> dict[int, str | None]:
        """People's pictures, up to 100 in one call. Pages show names
        without them if ComicVine can't say."""
        try:
            found = await self._by_ids(
                client, "people", list(dict.fromkeys(ids))[:PAGE], "id,image"
            )
        except ComicVineUnavailable:
            return {}
        return {p["id"]: image_url(p.get("image")) for p in found if p.get("id")}

    async def search_volumes(self, query: str) -> list[dict]:
        """Series runs (ComicVine volumes) matching a search."""
        async with self._client() as client:
            found = await self._call(
                client,
                "/search/",
                {
                    "query": query,
                    "resources": "volume",
                    "field_list": VOLUME_LIST_FIELDS,
                    "limit": "30",
                },
            )
        return [volume_brief(v) for v in found or [] if isinstance(v, dict) and v.get("id")]

    async def volume(self, volume_id: int) -> dict:
        """A run: its details, the people who worked on it most, and every
        issue in it, oldest first."""
        async with self._client() as client:
            raw = await self._call(client, f"/volume/{VOLUME}-{volume_id}/")
            if not isinstance(raw, dict) or not raw.get("id"):
                raise ComicVineNotFound("ComicVine doesn't know that one.")
            issues = await self._volume_issues(client, volume_id)
            people = [
                {"id": p["id"], "name": p.get("name") or "", "count": _int(p.get("count"))}
                for p in raw.get("people") or raw.get("person_credits") or []
                if isinstance(p, dict) and p.get("id")
            ]
            people.sort(key=lambda p: -(p["count"] or 0))
            people = people[:RUN_PEOPLE]
            photos = await self._photos(client, [p["id"] for p in people])
        out = volume_brief(raw)
        out.update(_texts(raw))
        out["people"] = [p | {"image": photos.get(p["id"])} for p in people]
        briefs = [issue_brief(i) for i in issues if i.get("id")]
        briefs.sort(key=_issue_order)
        out["issues"] = briefs
        return out

    async def issue(self, issue_id: int) -> dict:
        """An issue with who worked on it (and in what role) and its story arcs."""
        async with self._client() as client:
            raw = await self._call(client, f"/issue/{ISSUE}-{issue_id}/")
            if not isinstance(raw, dict) or not raw.get("id"):
                raise ComicVineNotFound("ComicVine doesn't know that one.")
            credits = [
                {"id": c["id"], "name": c.get("name") or "", "roles": roles(c.get("role"))}
                for c in raw.get("person_credits") or []
                if isinstance(c, dict) and c.get("id")
            ][:PAGE]
            photos = await self._photos(client, [c["id"] for c in credits])
        out = issue_brief(raw)
        out.update(_texts(raw))
        out["credits"] = [c | {"image": photos.get(c["id"])} for c in credits]
        out["arcs"] = [
            {"id": a["id"], "name": a.get("name") or ""}
            for a in raw.get("story_arc_credits") or []
            if isinstance(a, dict) and a.get("id")
        ]
        return out

    async def story_arc(self, arc_id: int) -> dict:
        """A story arc and its issues, in the arc's order."""
        async with self._client() as client:
            raw = await self._call(client, f"/story_arc/{STORY_ARC}-{arc_id}/")
            if not isinstance(raw, dict) or not raw.get("id"):
                raise ComicVineNotFound("ComicVine doesn't know that one.")
            order = [
                i["id"] for i in raw.get("issues") or [] if isinstance(i, dict) and i.get("id")
            ]
            order = list(dict.fromkeys(order))[:ARC_MAX_ISSUES]
            found = await self._by_ids(client, "issues", order, ISSUE_LIST_FIELDS)
        by_id = {i["id"]: i for i in found if i.get("id")}
        publisher = raw.get("publisher") or {}
        out = {
            "id": raw["id"],
            "name": raw.get("name") or "",
            "image": image_url(raw.get("image")),
            "publisher": publisher.get("name") if isinstance(publisher, dict) else None,
            "count": _int(
                raw.get("count_of_isssue_appearances") or raw.get("count_of_issue_appearances")
            ),
        }
        out.update(_texts(raw))
        out["issues"] = [issue_brief(by_id[i]) for i in order if i in by_id]
        return out

    async def person(self, person_id: int) -> dict:
        """A person, and the runs they worked on: busiest first, each with
        how many of its issues they're credited on and, for the busiest,
        their role (from one of those issues)."""
        async with self._client() as client:
            raw = await self._call(client, f"/person/{PERSON}-{person_id}/")
            if not isinstance(raw, dict) or not raw.get("id"):
                raise ComicVineNotFound("ComicVine doesn't know that one.")
            run_ids = [
                v["id"]
                for v in raw.get("volume_credits") or []
                if isinstance(v, dict) and v.get("id")
            ]
            run_ids = list(dict.fromkeys(run_ids))[:PERSON_MAX_RUNS]
            issue_ids = [
                i["id"]
                for i in raw.get("issue_credits") or raw.get("issues") or []
                if isinstance(i, dict) and i.get("id")
            ]
            # Newest last on ComicVine; keep the newest.
            issue_ids = list(dict.fromkeys(issue_ids))[-PERSON_MAX_ISSUES:]
            runs, issues = await asyncio.gather(
                self._by_ids(client, "volumes", run_ids, VOLUME_LIST_FIELDS),
                self._by_ids(client, "issues", issue_ids, "id,volume"),
                return_exceptions=True,
            )
            if isinstance(runs, BaseException):
                if isinstance(runs, ComicVineLimited):
                    raise runs
                runs = []
            if isinstance(issues, BaseException):
                issues = []
            counts: Counter = Counter()
            one_issue: dict[int, int] = {}
            for i in issues:
                vol = i.get("volume") or {}
                vid = vol.get("id") if isinstance(vol, dict) else None
                if vid:
                    counts[vid] += 1
                    one_issue.setdefault(vid, i["id"])
            briefs = [volume_brief(v) for v in runs if v.get("id")]
            briefs.sort(
                key=lambda v: (
                    -counts.get(v["id"], 0),
                    -(v["issue_count"] or 0),
                    v["name"].casefold(),
                )
            )
            sample = [(v["id"], one_issue[v["id"]]) for v in briefs if v["id"] in one_issue][
                :ROLE_SAMPLE
            ]
            gate = asyncio.Semaphore(PARALLEL)

            async def detail(iid: int) -> Any:
                async with gate:
                    return await self._call(client, f"/issue/{ISSUE}-{iid}/")

            details = await asyncio.gather(
                *(detail(iid) for _, iid in sample), return_exceptions=True
            )
        role_of: dict[int, list[str]] = {}
        for (vid, _), d in zip(sample, details, strict=False):
            if not isinstance(d, dict):
                continue
            for credit in d.get("person_credits") or []:
                if isinstance(credit, dict) and credit.get("id") == raw["id"]:
                    role_of[vid] = roles(credit.get("role"))
        for v in briefs:
            v["by_person"] = counts.get(v["id"]) or None
            v["roles"] = role_of.get(v["id"], [])
        death = raw.get("death")
        if isinstance(death, dict):
            death = death.get("date")
        out = {
            "id": raw["id"],
            "name": raw.get("name") or "",
            "image": image_url(raw.get("image")),
            "born_year": _year(raw.get("birth")),
            "death_year": _year(death),
            "country": raw.get("country") or None,
            "hometown": raw.get("hometown") or None,
            "issue_count": _int(
                raw.get("count_of_isssue_appearances") or raw.get("count_of_issue_appearances")
            ),
            "runs": briefs,
        }
        out.update(_texts(raw))
        return out


# --- shaping ComicVine's answers ------------------------------------------------------


def image_url(image: Any) -> str | None:
    if not isinstance(image, dict):
        return None
    for size in ("medium_url", "screen_url", "small_url", "original_url"):
        url = image.get(size)
        if isinstance(url, str) and url.startswith("http"):
            # ComicVine's stand-in picture for "no cover".
            return None if url.endswith("blank.png") else url
    return None


_TAG = re.compile(r"<[^>]+>")


def plain_text(text: Any, limit: int = 4000) -> str | None:
    """ComicVine's HTML descriptions as plain text."""
    if not isinstance(text, str) or not text.strip():
        return None
    text = re.sub(r"(?i)<br\s*/?>|</p>|</h\d>|</li>", "\n", text)
    text = html.unescape(_TAG.sub("", text))
    lines = [" ".join(line.split()) for line in text.splitlines()]
    text = "\n".join(line for line in lines if line).strip()
    return text[:limit] or None


def _texts(raw: dict) -> dict:
    deck = raw.get("deck")
    return {
        "deck": deck.strip()[:500] if isinstance(deck, str) and deck.strip() else None,
        "description": plain_text(raw.get("description")),
        "site_url": raw.get("site_detail_url")
        if isinstance(raw.get("site_detail_url"), str)
        else None,
    }


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _year(value: Any) -> int | None:
    if isinstance(value, str) and re.match(r"\d{4}", value):
        return int(value[:4])
    return None


def roles(text: Any) -> list[str]:
    """ "writer, penciler, cover" -> ["Writer", "Penciler", "Cover"]."""
    if not isinstance(text, str):
        return []
    return list(dict.fromkeys(r.strip().capitalize() for r in text.split(",") if r.strip()))


def volume_brief(raw: dict) -> dict:
    publisher = raw.get("publisher")
    return {
        "id": raw["id"],
        "name": raw.get("name") or "",
        "start_year": _int(raw.get("start_year")),
        "publisher": publisher.get("name") if isinstance(publisher, dict) else None,
        "image": image_url(raw.get("image")),
        "issue_count": _int(raw.get("count_of_issues")),
        "deck": raw.get("deck").strip()[:500]
        if isinstance(raw.get("deck"), str) and raw.get("deck").strip()
        else None,
    }


def issue_brief(raw: dict) -> dict:
    volume = raw.get("volume") if isinstance(raw.get("volume"), dict) else {}
    number = raw.get("issue_number")
    return {
        "id": raw["id"],
        "number": str(number).strip() if number not in (None, "") else None,
        "name": (raw.get("name") or "").strip() or None,
        "image": image_url(raw.get("image")),
        "cover_date": raw.get("cover_date") or raw.get("store_date") or None,
        "volume": {"id": volume.get("id"), "name": volume.get("name") or ""}
        if volume.get("id")
        else None,
    }


def _issue_order(issue: dict):
    try:
        number = float(issue["number"]) if issue["number"] else None
    except ValueError:
        number = None
    return (number is None, number or 0, issue["cover_date"] or "", issue["id"])


def candidate_from_brief(issue: dict) -> BookCandidate:
    """The library entry for an issue from a page's issue list."""
    return _to_candidate(
        {
            "id": issue["id"],
            "name": issue.get("name"),
            "issue_number": issue.get("number"),
            "image": {"medium_url": issue.get("image")} if issue.get("image") else {},
            "cover_date": issue.get("cover_date"),
            "volume": issue.get("volume") or {},
        }
    )


def _to_candidate(item: dict) -> BookCandidate:
    """Map a ComicVine issue to a BookCandidate.

    Issue payload shape (truncated):
      { "id": ..., "name": "...", "issue_number": "1",
        "image": { "medium_url": "..." }, "deck": "...",
        "volume": { "id": ..., "name": "Saga" } }

    Comics don't have an "author" in the Book sense. We use the volume name
    so the comic clusters under its series in the library tabs. (Adding a
    proper Publisher entity would be a future schema change.)
    """
    volume = item.get("volume") or {}
    volume_name = volume.get("name") or "Unknown Series"
    issue_number_str = (item.get("issue_number") or "").strip()
    issue_name = (item.get("name") or "").strip()

    if issue_number_str:
        title = f"{volume_name} #{issue_number_str}"
        if issue_name:
            title = f"{title} — {issue_name}"
    else:
        title = issue_name or volume_name

    try:
        position = float(issue_number_str) if issue_number_str else None
    except ValueError:
        position = None

    image = item.get("image") or {}
    volume_id = volume.get("id")
    return BookCandidate(
        provider="comicvine",
        foreign_id=str(item.get("id", "")),
        title=title,
        authors=[volume_name],
        series=volume_name,
        series_position=position,
        series_foreign_id=str(volume_id) if volume_id is not None else None,
        cover_url=image.get("medium_url") or image.get("original_url"),
        description=item.get("deck") or item.get("description"),
        published_date=item.get("cover_date") or item.get("store_date"),
    )
