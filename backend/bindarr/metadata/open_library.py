import httpx

from ..config import settings
from .base import BookCandidate

# OpenLibrary ships ISO 639-2 ("eng"); google_books ships ISO 639-1 ("en").
# A small map covers the long tail of human-shelf languages — anything
# unmapped passes through unchanged so the breakdown stays accurate
# rather than silently re-bucketing exotic languages as "unknown".
_ISO6392_TO_6391 = {
    "eng": "en", "fre": "fr", "fra": "fr", "ger": "de", "deu": "de",
    "spa": "es", "ita": "it", "por": "pt", "rus": "ru", "jpn": "ja",
    "chi": "zh", "zho": "zh", "kor": "ko", "ara": "ar", "hin": "hi",
    "dut": "nl", "nld": "nl", "swe": "sv", "nor": "no", "dan": "da",
    "fin": "fi", "pol": "pl", "tur": "tr", "heb": "he", "tha": "th",
    "vie": "vi", "ind": "id", "cze": "cs", "ces": "cs", "gre": "el",
    "ell": "el", "lat": "la",
}


class OpenLibraryProvider:
    name = "open_library"

    async def search(self, query: str) -> list[BookCandidate]:
        async with httpx.AsyncClient(timeout=10.0, base_url=settings.open_library_base_url) as client:
            r = await client.get("/search.json", params={"q": query, "limit": 20})
            r.raise_for_status()
            payload = r.json()
        return [self._to_candidate(d) for d in payload.get("docs", [])]

    async def get(self, foreign_id: str) -> BookCandidate | None:
        async with httpx.AsyncClient(timeout=10.0, base_url=settings.open_library_base_url) as client:
            r = await client.get(f"/works/{foreign_id}.json")
            if r.status_code == 404:
                return None
            r.raise_for_status()
            d = r.json()
        return BookCandidate(provider=self.name, foreign_id=foreign_id, title=d.get("title", ""))

    async def author_works(self, author_name: str) -> list[BookCandidate]:
        async with httpx.AsyncClient(timeout=15.0, base_url=settings.open_library_base_url) as client:
            r = await client.get("/search.json", params={"author": author_name, "limit": 40})
            r.raise_for_status()
            payload = r.json()
        return [self._to_candidate(d) for d in payload.get("docs", [])]

    async def volume_works(self, volume_id: str) -> list[BookCandidate]:
        return []

    def _to_candidate(self, d: dict) -> BookCandidate:
        key = (d.get("key") or "").rsplit("/", 1)[-1]
        cover_id = d.get("cover_i")
        published = d.get("first_publish_year")
        # OpenLibrary returns publisher as a list of imprints across editions;
        # take the first non-empty entry. Better than picking arbitrarily later.
        publisher_list = d.get("publisher") or []
        publisher = next((p.strip() for p in publisher_list if p and p.strip()), None)
        # Language is a list of 3-letter codes ("eng"). Normalize the
        # first one to 2-letter via the map; fall back to the raw 3-letter
        # so unmapped languages stay distinct in breakdowns.
        language_list = d.get("language") or []
        raw_lang = next((code.strip().lower() for code in language_list if code and code.strip()), None)
        language = _ISO6392_TO_6391.get(raw_lang, raw_lang) if raw_lang else None
        # number_of_pages_median is the cleanest representative across
        # editions; sometimes returned as a string, defensively coerce.
        raw_pages = d.get("number_of_pages_median")
        try:
            pages = int(raw_pages) if raw_pages else None
            if pages is not None and pages <= 0:
                pages = None
        except (TypeError, ValueError):
            pages = None
        return BookCandidate(
            provider=self.name,
            foreign_id=key,
            title=d.get("title", ""),
            authors=d.get("author_name", []),
            isbn13=next(iter(d.get("isbn", []) or []), None),
            cover_url=f"https://covers.openlibrary.org/b/id/{cover_id}-M.jpg" if cover_id else None,
            published_date=str(published) if published else None,
            publisher=publisher,
            language=language,
            page_count=pages,
        )
