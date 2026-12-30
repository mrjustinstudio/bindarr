import httpx

from ..services import key_health
from .base import BookCandidate

API = "https://www.googleapis.com/books/v1/volumes"

# What Google says in an answer when the key itself is the problem (400 or
# 403). A 403 for quota or speed (rateLimitExceeded, dailyLimitExceeded) is
# not: that is "ask again later", like 429.
_KEY_REASONS = (
    "API_KEY_INVALID", "keyInvalid", "API_KEY_EXPIRED", "keyExpired",
    "accessNotConfigured", "SERVICE_DISABLED", "API_KEY_SERVICE_BLOCKED",
)


def key_refused(r: httpx.Response) -> bool:
    if r.status_code == 401:
        return True
    if r.status_code not in (400, 403):
        return False
    return any(reason in r.text for reason in _KEY_REASONS)


def _failed(r: httpx.Response) -> httpx.HTTPStatusError:
    # Not raise_for_status(): its text has the address, and the key is in it.
    return httpx.HTTPStatusError(f"Google Books answered {r.status_code}", request=r.request, response=r)


class GoogleBooksProvider:
    name = "google_books"

    async def search(self, query: str) -> list[BookCandidate]:
        r = await self._ask(API, {"q": query, "maxResults": "20"})
        if r.status_code >= 400:
            raise _failed(r)
        payload = r.json()
        return [self._to_candidate(item) for item in payload.get("items", [])]

    @staticmethod
    def _key() -> str:
        """The key to send: none when it isn't set, or while Google refuses it
        (then Google is asked without one). Without a key Google soon answers
        429 (too many requests)."""
        api_key = key_health.saved_key("google_books")
        return api_key if api_key and key_health.may_ask("google_books", api_key) else ""

    async def _ask(self, url: str, params: dict) -> httpx.Response:
        key = self._key()
        async with httpx.AsyncClient(timeout=10.0) as client:
            r = await client.get(url, params={**params, **({"key": key} if key else {})})
            if not key:
                return r
            if key_refused(r):
                key_health.mark_refused("google_books", key)
                # Still worth an answer: Google without a key.
                return await client.get(url, params=params)
            if r.status_code < 400:
                key_health.mark_ok("google_books")
            return r

    async def get(self, foreign_id: str) -> BookCandidate | None:
        r = await self._ask(f"{API}/{foreign_id}", {})
        if r.status_code == 404:
            return None
        if r.status_code >= 400:
            raise _failed(r)
        return self._to_candidate(r.json())

    async def author_works(self, author_name: str) -> list[BookCandidate]:
        # GoogleBooks supports inauthor: query qualifier with 40-result max.
        return await self.search(f'inauthor:"{author_name}"')

    async def volume_works(self, volume_id: str) -> list[BookCandidate]:
        # GoogleBooks doesn't expose a stable series/volume → issues mapping.
        return []

    def _to_candidate(self, item: dict) -> BookCandidate:
        info = item.get("volumeInfo", {})
        isbn13 = next(
            (i["identifier"] for i in info.get("industryIdentifiers", []) if i.get("type") == "ISBN_13"),
            None,
        )
        return BookCandidate(
            provider=self.name,
            foreign_id=item["id"],
            title=info.get("title", ""),
            authors=info.get("authors", []),
            isbn13=isbn13,
            cover_url=(info.get("imageLinks") or {}).get("thumbnail"),
            description=info.get("description"),
            published_date=info.get("publishedDate"),
            publisher=(info.get("publisher") or "").strip() or None,
            # Already a 2-letter ISO 639-1 code from Google Books.
            language=(info.get("language") or "").strip().lower() or None,
            page_count=info.get("pageCount") if isinstance(info.get("pageCount"), int) and info.get("pageCount") > 0 else None,
        )
