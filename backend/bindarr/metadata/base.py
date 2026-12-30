from typing import Protocol

from pydantic import BaseModel


class BookCandidate(BaseModel):
    provider: str
    foreign_id: str
    title: str
    authors: list[str] = []
    series: str | None = None
    series_position: float | None = None
    # Provider-side ID for the series, when available. ComicVine populates
    # this with `volume.id`; other providers leave it null. add_book uses
    # it to mark the auto-created Series row with a provider+foreign_id so
    # later series refreshes can route through the right provider.
    series_foreign_id: str | None = None
    isbn13: str | None = None
    cover_url: str | None = None
    description: str | None = None
    # Provider-supplied publish date. Format varies by provider — could be
    # "YYYY", "YYYY-MM", or "YYYY-MM-DD". Parsed by services/dates on the
    # way into the Book row.
    published_date: str | None = None
    # Publisher imprint string. Provider-dependent: google_books uses
    # `volumeInfo.publisher`, open_library uses the first entry of
    # `publisher`. Null for ComicVine (publisher lives on volume, not
    # issue) and for providers that don't expose it.
    publisher: str | None = None
    # Lowercase ISO 639-1 language code. google_books ships it raw;
    # open_library wraps it as ["/languages/eng"] (3-letter), which the
    # provider helper translates to 2-letter for consistency. Null when
    # not exposed by the provider.
    language: str | None = None
    # Page count. google_books `volumeInfo.pageCount` /
    # open_library `number_of_pages_median`. Null for ComicVine and
    # when the provider doesn't expose the field.
    page_count: int | None = None
    # Manga (AniList): volumes and chapters out so far (null while it runs
    # and AniList doesn't count them), RELEASING / FINISHED / ..., and the
    # other names it goes by (romaji, native, synonyms), which releases use.
    volumes: int | None = None
    chapters: int | None = None
    status: str | None = None
    alt_titles: list[str] = []
    # Manga (AniList's isAdult): True for adult titles, False when AniList
    # says not, None when it didn't say (and for every other provider).
    # Never guessed: a request app shows only False.
    adult: bool | None = None


class MetadataProvider(Protocol):
    name: str

    async def search(self, query: str) -> list[BookCandidate]: ...

    async def get(self, foreign_id: str) -> BookCandidate | None: ...

    async def author_works(self, author_name: str) -> list[BookCandidate]: ...

    # Optional: enumerate issues / works under a provider-specific series
    # identifier. Implemented by ComicVine; other providers default to [].
    async def volume_works(self, volume_id: str) -> list[BookCandidate]: ...
