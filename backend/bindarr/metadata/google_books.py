import httpx

from .. import runtime_config
from .base import BookCandidate

API = "https://www.googleapis.com/books/v1/volumes"


class GoogleBooksProvider:
    name = "google_books"

    async def search(self, query: str) -> list[BookCandidate]:
        params = {"q": query, "maxResults": "20", **self._key()}
        async with httpx.AsyncClient(timeout=10.0) as client:
            r = await client.get(API, params=params)
            r.raise_for_status()
            payload = r.json()
        return [self._to_candidate(item) for item in payload.get("items", [])]

    @staticmethod
    def _key() -> dict[str, str]:
        """Without a key Google soon answers 429 (too many requests)."""
        api_key = runtime_config.get_with_fallback("google_books_api_key")
        return {"key": api_key} if api_key else {}

    async def get(self, foreign_id: str) -> BookCandidate | None:
        async with httpx.AsyncClient(timeout=10.0) as client:
            r = await client.get(f"{API}/{foreign_id}", params=self._key())
            if r.status_code == 404:
                return None
            r.raise_for_status()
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
