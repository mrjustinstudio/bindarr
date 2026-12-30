"""Author + series bibliography discovery.

Two flows:

1. Author discovery (`refresh_author_books`): periodic pull of every monitored
   author's bibliography. Adds books that aren't already in the library.

2. Series discovery (`refresh_series_books`): periodic pull for each monitored
   Series. Filters the author's bibliography to titles matching the series
   name, extracts series_position from the title, and either:
     - links existing standalone books to the series (retroactive linkage)
     - adds new books with `series_id` and `series_position` populated.

The dedup / matching helpers are pure functions for unit testability;
`refresh_*` wrappers do the writes.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from datetime import datetime

from sqlalchemy.orm import Session

from .. import metadata
from ..metadata import BookCandidate, find_author_works
from ..models import Author, Book, BookStatus, MediaFormat, Series
from . import author_monitor, book_status, knobs
from .dates import parse_partial_date
from .matching import same_title, wanted_language

log = logging.getLogger(__name__)


def _normalize(name: str) -> str:
    return " ".join(name.lower().strip().split())


def matches_series(title: str, series_name: str) -> bool:
    """v1 heuristic: case-insensitive substring match.

    False-positive risk (e.g., "The Fall of Hyperion" matches series "Hyperion")
    is accepted in v1; the user can manually unlink incorrectly grouped books.
    Smarter matching is a future iteration with proper provider series IDs.
    """
    return _normalize(series_name) in _normalize(title)


_POSITION_PATTERN = re.compile(
    r"(?:^|[^a-z0-9])(\d+(?:\.\d+)?)(?:[^a-z0-9]|$)",
    re.IGNORECASE,
)


def extract_series_position(title: str, series_name: str) -> float | None:
    """Best-effort extraction of issue/volume number from a title.

    Strips the series name first so a number appearing in the series itself
    (e.g., "1984") doesn't get treated as the position.
    """
    cleaned = re.sub(re.escape(series_name), "", title, flags=re.IGNORECASE)
    m = _POSITION_PATTERN.search(cleaned)
    if not m:
        return None
    try:
        return float(m.group(1))
    except ValueError:
        return None


def diff_candidates(
    candidates: Iterable[BookCandidate],
    existing: Iterable[Book],
    author_name: str,
    languages: set[str] | None = None,
) -> list[BookCandidate]:
    """Filter candidates down to ones we should add.

    A candidate is *new* if:
      - (provider, foreign_id) is not already in the library, AND
      - it is not the same book by title as one already in the library for this
        author ("The Collapsing Empire (The Interdependency)" is "The
        Collapsing Empire"; "Artemis: A Novel" is "Artemis"), AND
      - it is in one of the library's `languages` (a Hebrew or Korean edition
        record of a book is not a new book; None or empty: any language), AND
      - the candidate's listed authors include this author (when authors are
        provided — some search responses omit them, in which case we trust the
        upstream query filter)
    """
    existing_keys: set[tuple[str | None, str | None]] = set()
    existing_titles: list[str] = []
    for b in existing:
        existing_keys.add((b.metadata_provider, b.foreign_id))
        existing_titles.append(b.title)

    target = _normalize(author_name)
    out: list[BookCandidate] = []
    for cand in candidates:
        if (cand.provider, cand.foreign_id) in existing_keys:
            continue
        if any(same_title(cand.title, t) for t in existing_titles):
            continue
        if languages and not wanted_language(cand.title, cand.language, languages):
            continue
        if cand.authors and not any(_normalize(a) == target for a in cand.authors):
            continue
        out.append(cand)
        existing_keys.add((cand.provider, cand.foreign_id))
        existing_titles.append(cand.title)
    return out


async def refresh_author_books(session: Session, author: Author) -> list[Book]:
    """Pull this author's bibliography and insert any books not already known.

    Returns the freshly added Book rows (already committed).
    """
    candidates = await find_author_works(author.name)
    existing = list(session.query(Book).filter(Book.author_id == author.id).all())
    new_candidates = diff_candidates(candidates, existing, author.name, knobs.library_languages())

    added: list[Book] = []
    for cand in new_candidates:
        published = parse_partial_date(cand.published_date)
        book = Book(
            title=cand.title,
            author_id=author.id,
            foreign_id=cand.foreign_id,
            metadata_provider=cand.provider,
            isbn13=cand.isbn13,
            cover_url=cand.cover_url,
            description=cand.description,
            publisher=cand.publisher,
            language=cand.language,
            page_count=cand.page_count,
            series_position=cand.series_position,
            published_date=published,
            monitored=author_monitor.monitor_new_book(author, published),
            status=BookStatus.WANTED,
            search_hold=author.search_hold,
        )
        session.add(book)
        added.append(book)
    # Stamp regardless of whether anything was added — "we checked and
    # nothing was new" is also a useful signal for the staleness column.
    author.last_refreshed_at = datetime.now()
    author.last_refresh_added = len(added)
    session.commit()
    if added:
        log.info("discovered %d new books for author %s", len(added), author.name)
    return added


async def refresh_series_books(session: Session, series: Series) -> dict:
    """Find and link/add books for a series.

    Routes through `provider.volume_works(series.foreign_id)` when the
    series carries a provider+foreign_id (ComicVine populates this on
    add); otherwise falls back to the author-bibliography path with a
    title-substring filter. Returns {"added": [...], "linked": [...]}.
    """
    if series.author is None:
        return {"added": [], "linked": []}
    # Manga list volumes from AniList / MangaDex; magazines find their
    # issues in the indexers.
    if series.kind == "manga":
        from . import manga

        return await manga.refresh(session, series)
    if series.kind == "magazine":
        from . import magazines

        return await magazines.refresh(session, series)

    series_candidates = await _series_candidates(series)

    existing_by_author = list(session.query(Book).filter(Book.author_id == series.author_id).all())

    # A ComicVine run's issues are comics. Older versions added them as
    # ebooks; switch those over (unless an ebook file is already there).
    comic = series.metadata_provider == "comicvine"
    if comic:
        _ebooks_to_comics(session, series)

    added: list[Book] = []
    linked: list[Book] = []
    languages = set() if comic else knobs.library_languages()
    for cand in series_candidates:
        existing = _find_existing(existing_by_author, cand)
        if existing is None and languages and not wanted_language(cand.title, cand.language, languages):
            continue
        if existing is not None:
            if existing.series_id != series.id:
                existing.series_id = series.id
                if existing.series_position is None:
                    existing.series_position = extract_series_position(cand.title, series.name)
                linked.append(existing)
            continue

        book = Book(
            title=cand.title,
            author_id=series.author_id,
            series_id=series.id,
            series_position=(
                cand.series_position
                if cand.series_position is not None
                else extract_series_position(cand.title, series.name)
            ),
            foreign_id=cand.foreign_id,
            metadata_provider=cand.provider,
            isbn13=cand.isbn13,
            cover_url=cand.cover_url,
            description=cand.description,
            published_date=parse_partial_date(cand.published_date),
            publisher=cand.publisher,
            language=cand.language,
            page_count=cand.page_count,
            monitored=True,
            status=BookStatus.WANTED,
            search_hold=series.author.search_hold if series.author is not None else None,
            want_ebook=not comic,
            want_comic=comic,
        )
        session.add(book)
        added.append(book)
        existing_by_author.append(book)

    series.last_refreshed_at = datetime.now()
    series.last_refresh_added = len(added)
    series.last_refresh_linked = len(linked)
    session.commit()
    if added or linked:
        log.info(
            "series %r: added %d, linked %d",
            series.name,
            len(added),
            len(linked),
        )
    return {"added": added, "linked": linked}


async def _series_candidates(series: Series) -> list[BookCandidate]:
    """Pick the right discovery path per series.

    Provider-ID path (preferred when available): hits volume_works on the
    same provider that produced the series. ComicVine returns every issue
    in the volume, so this is the high-fidelity path for comics.

    Author-bibliography fallback: pulls the author's full output from the
    default chain and filters by series name substring. This is what
    Google-Books / OpenLibrary-sourced series have to live with.
    """
    if series.metadata_provider and series.foreign_id:
        provider = metadata._resolve_provider(series.metadata_provider)
        if provider is not None:
            try:
                results = await provider.volume_works(series.foreign_id)
            except Exception:
                log.exception(
                    "volume_works failed for %s/%s — falling back to author bibliography",
                    series.metadata_provider,
                    series.foreign_id,
                )
                results = []
            if results:
                return results
        if series.metadata_provider == "comicvine":
            # A run's name isn't an author: searching books by it only
            # finds strangers' books with the same words in their titles.
            return []

    candidates = await find_author_works(series.author.name)
    return [c for c in candidates if matches_series(c.title, series.name)]


def _ebooks_to_comics(session: Session, series: Series) -> int:
    """ComicVine issues in this run that want an ebook and have no ebook
    file: want the comic instead."""
    changed = 0
    for book in series.books:
        if book.metadata_provider != "comicvine" or not book.want_ebook:
            continue
        if any(e.format == MediaFormat.EBOOK and e.file_path for e in book.editions):
            continue
        book.want_ebook = False
        book.want_comic = True
        book_status.recompute(session, book)
        changed += 1
    if changed:
        log.info(
            "series %r: %d ComicVine issues switched from ebook to comic", series.name, changed
        )
    return changed


def _find_existing(books: list[Book], cand: BookCandidate) -> Book | None:
    for b in books:
        if b.metadata_provider == cand.provider and b.foreign_id == cand.foreign_id:
            return b
    for b in books:
        if _normalize(b.title) == _normalize(cand.title) or same_title(b.title, cand.title):
            return b
    return None
