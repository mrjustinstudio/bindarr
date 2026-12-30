"""Indexer layer.

Prowlarr is the only first-class indexer integration and is *optional* — Bindarr
must function with no Prowlarr configured. `ProwlarrIndexer.from_config()` raises
`ProwlarrUnavailable` when the URL/key are missing; API endpoints catch that
and return a clear configuration error rather than crashing.
"""

from .prowlarr import ProwlarrIndexer, ProwlarrUnavailable, Release

# Newznab category ids:
#   7000 = Books (general), 7010 = Books/Mags, 7020 = Books/Ebook, 7030 = Books/Comics
#   3000 = Audio (general), 3030 = Audio/Audiobook
EBOOK_CATEGORIES = [7000, 7020]
AUDIOBOOK_CATEGORIES = [3030, 3000]
COMIC_CATEGORIES = [7030]
MAGAZINE_CATEGORIES = [7010]
# Manga: Prowlarr files Nyaa's "Literature" and most manga trackers under
# Books/Comics or Books; releases are then matched by the manga's name.
MANGA_CATEGORIES = [7030, 7000]


def categories_for(format_kind: str) -> list[int]:
    if format_kind == "audiobook":
        return AUDIOBOOK_CATEGORIES
    if format_kind == "comic":
        return COMIC_CATEGORIES
    if format_kind == "magazine":
        return MAGAZINE_CATEGORIES
    if format_kind == "manga":
        return MANGA_CATEGORIES
    return EBOOK_CATEGORIES


__all__ = [
    "AUDIOBOOK_CATEGORIES",
    "COMIC_CATEGORIES",
    "EBOOK_CATEGORIES",
    "MAGAZINE_CATEGORIES",
    "MANGA_CATEGORIES",
    "ProwlarrIndexer",
    "ProwlarrUnavailable",
    "Release",
    "categories_for",
]
