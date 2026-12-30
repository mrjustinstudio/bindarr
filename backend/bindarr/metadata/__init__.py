"""Metadata provider layer.

Providers implement `MetadataProvider`. Aggregation, conflict resolution, and
fallback policy live here — providers stay dumb and only know how to talk to
their upstream API.

Two flows:

1. **Search**: per-format chain. The Comics tab tries ComicVine first; the
   ebook/audiobook/magazine tabs fall through to Google Books → OpenLibrary.
   Each chain is tried in order; the first non-empty result wins. Errors
   (rate limits, bad keys, transient failures) fall through to the next
   provider rather than failing the request.

2. **Author works**: cross-format. Used by the discovery sweep. Always
   queries Google Books → OpenLibrary because they index the broadest set
   of bibliographies.

Adding a provider: implement the protocol, register it in PROVIDERS, append
its name to the appropriate chain.
"""

import logging

from .anilist import AniListProvider
from .audnexus import AudnexusProvider
from .base import BookCandidate, MetadataProvider
from .comicvine import ComicVineProvider, ComicVineUnavailable
from .google_books import GoogleBooksProvider
from .hardcover import HardcoverProvider
from .open_library import OpenLibraryProvider

log = logging.getLogger(__name__)

PROVIDERS: dict[str, MetadataProvider] = {
    "google_books": GoogleBooksProvider(),
    "open_library": OpenLibraryProvider(),
    "audnexus": AudnexusProvider(),
    "anilist": AniListProvider(),
}

# Hardcover sits ahead of google_books / open_library when configured —
# its catalog is smaller but the community curation is generally richer.
# When no API key is set the provider returns None from from_config and
# the chain skips on to the unconditioned providers.
DEFAULT_SEARCH_CHAIN = ["hardcover", "google_books", "open_library"]

# Per-format search chains. Comics try ComicVine first when an API key is
# configured (the provider raises ComicVineUnavailable otherwise and we fall
# through to the next entry).
SEARCH_CHAIN_BY_FORMAT: dict[str, list[str]] = {
    "ebook": DEFAULT_SEARCH_CHAIN,
    "audiobook": DEFAULT_SEARCH_CHAIN,
    "comic": ["comicvine", *DEFAULT_SEARCH_CHAIN],
    "magazine": DEFAULT_SEARCH_CHAIN,
    # Manga: AniList (no key). Light novels are ebooks, not manga.
    "manga": ["anilist"],
}


def _resolve_provider(name: str) -> MetadataProvider | None:
    """Return a provider instance, lazily constructing key-gated ones."""
    if name == "comicvine":
        try:
            return ComicVineProvider.from_config()
        except ComicVineUnavailable:
            return None
    if name == "hardcover":
        return HardcoverProvider.from_config()
    return PROVIDERS.get(name)


async def search_metadata(
    query: str,
    format_kind: str | None = None,
    provider: str | None = None,
) -> list[BookCandidate]:
    if provider is not None:
        instance = _resolve_provider(provider)
        if instance is None:
            return []
        try:
            return await instance.search(query)
        except Exception:
            log.exception("provider %s failed", provider)
            return []

    chain = SEARCH_CHAIN_BY_FORMAT.get(format_kind or "", DEFAULT_SEARCH_CHAIN)
    for name in chain:
        instance = _resolve_provider(name)
        if instance is None:
            continue
        try:
            results = await instance.search(query)
        except Exception:
            log.exception("provider %s failed, falling through", name)
            continue
        if results:
            return results
    return []


async def find_author_works(author_name: str) -> list[BookCandidate]:
    """Pull every work by an author across the default chain.

    ComicVine doesn't have a usable author concept, so it's intentionally
    excluded from this path.
    """
    for name in DEFAULT_SEARCH_CHAIN:
        instance = _resolve_provider(name)
        if instance is None:
            continue
        try:
            results = await instance.author_works(author_name)
        except Exception:
            log.exception("provider %s author_works failed, falling through", name)
            continue
        if results:
            return results
    return []



async def author_bibliography(author_name: str) -> tuple[str | None, dict | None, list[BookCandidate]]:
    """Every book by an author, for a request app's author page: (the
    source's name, the author's details or None, the books). Hardcover is
    asked first when its key is set, because it knows each book's series;
    otherwise the discovery chain answers, without series or details."""
    hardcover = _resolve_provider("hardcover")
    if hardcover is not None:
        try:
            info, books = await hardcover.author_bibliography(author_name)
        except Exception:
            log.exception("hardcover author_bibliography failed, falling through")
            info, books = None, []
        if books:
            return "hardcover", info, books
    books = await find_author_works(author_name)
    return (books[0].provider if books else None), None, books

__all__ = [
    "BookCandidate",
    "author_bibliography",
    "DEFAULT_SEARCH_CHAIN",
    "MetadataProvider",
    "PROVIDERS",
    "SEARCH_CHAIN_BY_FORMAT",
    "find_author_works",
    "search_metadata",
]
