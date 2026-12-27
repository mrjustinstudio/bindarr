"""Audnexus — audiobook-specific metadata.

Hits api.audnex.us for ASIN-keyed lookups. Audnexus mirrors Audible's
catalog with rich audiobook fields (chapters, narrators, runtime)
that the general-purpose Google Books / OpenLibrary providers don't
carry.

What we use it for: enrichment of audiobook books that already carry
a metadata_provider="audnexus" + foreign_id (the Audible ASIN). The
public API doesn't expose a great free-text search endpoint, so we
intentionally implement search() as a no-op — operators come in via
the existing add-by-ID path or by manually setting an ASIN on a
book that was discovered through other providers.

When/if Audnexus exposes a good search endpoint, expanding search()
is a one-method change without touching the chain plumbing.
"""

from __future__ import annotations

import logging

import httpx

from ..services.dates import parse_partial_date
from .base import BookCandidate

log = logging.getLogger(__name__)

API_URL = "https://api.audnex.us"


class AudnexusProvider:
    name = "audnexus"

    async def search(self, query: str) -> list[BookCandidate]:
        # No public free-text search endpoint; the chain falls
        # through to google_books / open_library.
        return []

    async def get(self, foreign_id: str) -> BookCandidate | None:
        """Look up an audiobook by ASIN. Returns None on 404 or any
        upstream error so the rescan loop falls back to the next
        provider rather than crashing."""
        if not foreign_id:
            return None
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                r = await client.get(f"{API_URL}/books/{foreign_id}")
                if r.status_code == 404:
                    return None
                r.raise_for_status()
                doc = r.json()
        except httpx.HTTPError:
            log.warning("audnexus: lookup failed for asin=%s", foreign_id, exc_info=True)
            return None
        return _doc_to_candidate(foreign_id, doc)

    async def author_works(self, author_name: str) -> list[BookCandidate]:
        # Audnexus's author endpoint is keyed by author ASIN, not name.
        # The chain has google_books for name-based author lookups;
        # we'd need a separate name → ASIN resolver to make this useful.
        return []

    async def volume_works(self, volume_id: str) -> list[BookCandidate]:
        return []


def _doc_to_candidate(asin: str, doc: dict) -> BookCandidate | None:
    title = doc.get("title")
    if not title:
        return None
    authors = []
    for a in doc.get("authors") or []:
        if isinstance(a, dict) and a.get("name"):
            authors.append(a["name"])
        elif isinstance(a, str):
            authors.append(a)
    image = doc.get("image")
    cover_url = image if isinstance(image, str) else None
    return BookCandidate(
        provider="audnexus",
        foreign_id=str(asin),
        title=title,
        authors=authors,
        description=doc.get("summary") or doc.get("description"),
        cover_url=cover_url,
        published_date=parse_partial_date(doc.get("releaseDate")),
        publisher=doc.get("publisherName"),
        language=doc.get("language") or None,
    )
