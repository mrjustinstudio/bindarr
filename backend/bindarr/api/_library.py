"""Shared logic for the format-specific library tabs.

`/api/ebooks` and `/api/audiobooks` are both views over the same Book table,
filtered by the matching `want_<format>` flag. Per-book operations
(GET/PATCH/DELETE/releases/grab) are nearly identical between formats — only
the category list and the Grab.format value differ. We centralize here so the
two routers stay thin.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

import httpx
from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..download import DownloadClientUnavailable, get_active_client
from ..indexers import ProwlarrIndexer, ProwlarrUnavailable, Release, categories_for
from ..models import Author, Book, BookStatus, Edition, Grab, GrabStatus, MediaFormat, Series
from ..services import book_status, import_lists, release_cache
from ..services import search_backoff, seeding, still_looking
from ..services.dates import parse_partial_date
from ..services.import_pipeline import extract_info_hash

FormatKind = Literal["ebook", "audiobook", "comic", "magazine"]


class SearchOut(BaseModel):
    """A wanted format that isn't here yet (services.still_looking)."""

    format: str
    looking: bool
    last_searched_at: datetime | None
    misses: int


class BookOut(BaseModel):
    id: int
    title: str
    author_id: int
    author: str
    author_monitored: bool
    cover_url: str | None
    isbn13: str | None
    description: str | None
    monitored: bool
    want_ebook: bool
    want_audiobook: bool
    want_comic: bool
    want_magazine: bool
    has_ebook: bool
    has_audiobook: bool
    has_comic: bool
    has_magazine: bool
    status: BookStatus
    series_id: int | None
    series_name: str | None
    series_position: float | None
    published_date: date | None
    publisher: str | None
    language: str | None
    page_count: int | None
    created_at: datetime
    # Names of fields the operator has pinned against rescan-loop
    # overwrites. Empty list when unset.
    field_locks: list[str] = []
    # Where the automatic search for each missing format stands. Only when
    # one book is asked for; lists leave it out (null).
    searches: list[SearchOut] | None = None

    model_config = {"from_attributes": True}


class CandidateIn(BaseModel):
    """Shape returned by /api/search — passed back to add a book."""

    provider: str
    foreign_id: str
    title: str
    authors: list[str] = []
    series: str | None = None
    series_position: float | None = None
    series_foreign_id: str | None = None
    isbn13: str | None = None
    cover_url: str | None = None
    description: str | None = None
    published_date: str | None = None
    publisher: str | None = None
    language: str | None = None
    page_count: int | None = None
    # Optional: when adding from the Add modal, the user can opt into a second
    # format on the same Book (the marquee "ebook + audiobook simultaneously").
    # Comics and magazines tabs don't use these — combinatorics get noisy
    # across 4 formats.
    also_audiobook: bool = False
    also_ebook: bool = False


class BookUpdate(BaseModel):
    title: str | None = None
    monitored: bool | None = None
    want_ebook: bool | None = None
    want_audiobook: bool | None = None
    want_comic: bool | None = None
    want_magazine: bool | None = None
    status: BookStatus | None = None
    # Manually-overridden cover URL. Pass empty string to clear (the
    # rescan loop will then refill from the provider on the next pass).
    cover_url: str | None = None
    # Manually-overridden description blurb. Same clear-via-empty-string
    # semantic as cover_url.
    description: str | None = None
    # Series association: pass series_name to find-or-create a Series for the
    # book's author and link it. Pass clear_series=True to remove the link.
    # series_position can be set independently of the linkage.
    series_name: str | None = None
    series_position: float | None = None
    clear_series: bool = False
    # Field-lock control. Pass a list of field names to set the
    # full lock state — empty list clears all locks. The rescan
    # loop refuses to overwrite locked fields.
    field_locks: list[str] | None = None


class GrabIn(BaseModel):
    title: str | None = None
    magnet_url: str | None = None
    download_url: str | None = None
    indexer: str | None = None
    # "torrent" | "usenet" (Prowlarr's protocol for the release). Optional:
    # when missing, a magnet link means torrent.
    protocol: str | None = None


_FLAG_BY_KIND: dict[FormatKind, object] = {
    "ebook": Book.want_ebook,
    "audiobook": Book.want_audiobook,
    "comic": Book.want_comic,
    "magazine": Book.want_magazine,
}


def to_out(book: Book) -> BookOut:
    acquired = {e.format for e in book.editions if e.file_path}
    field_locks: list[str] = []
    if book.field_locks:
        try:
            import json as _json
            parsed = _json.loads(book.field_locks)
            if isinstance(parsed, list):
                field_locks = [str(f) for f in parsed if isinstance(f, str)]
        except _json.JSONDecodeError:
            pass
    return BookOut(
        id=book.id,
        title=book.title,
        author_id=book.author_id,
        author=book.author.name if book.author else "Unknown Author",
        author_monitored=book.author.monitored if book.author else False,
        cover_url=book.cover_url,
        isbn13=book.isbn13,
        description=book.description,
        monitored=book.monitored,
        want_ebook=book.want_ebook,
        want_audiobook=book.want_audiobook,
        want_comic=book.want_comic,
        want_magazine=book.want_magazine,
        has_ebook=MediaFormat.EBOOK in acquired,
        has_audiobook=MediaFormat.AUDIOBOOK in acquired,
        has_comic=MediaFormat.COMIC in acquired,
        has_magazine=MediaFormat.MAGAZINE in acquired,
        status=book.status,
        series_id=book.series_id,
        series_name=book.series.name if book.series else None,
        series_position=book.series_position,
        published_date=book.published_date,
        publisher=book.publisher,
        language=book.language,
        page_count=book.page_count,
        created_at=book.created_at,
        field_locks=field_locks,
    )


def one_out(session: Session, book_id: int) -> BookOut:
    """One book, with where its automatic searches stand."""
    book = get_book(session, book_id)
    out = to_out(book)
    out.searches = [SearchOut(**s) for s in still_looking.searches(session, book)]
    return out


def list_books(session: Session, format_kind: FormatKind) -> list[Book]:
    flag = _FLAG_BY_KIND[format_kind]
    return list(session.query(Book).filter(flag.is_(True)).order_by(Book.title).all())


def same_book(session: Session, payload: CandidateIn) -> Book | None:
    """The book already in Bindarr under another provider's record: same
    ISBN, or same title (see services.matching.same_title) by the same author.
    Stops a request from Requestarr or a reading list adding a second row,
    and so a second copy, of a book the library already has."""
    author = payload.authors[0] if payload.authors else None
    return find_same_book(session, payload.title, author, payload.isbn13)


def find_same_book(
    session: Session, title: str | None, author: str | None, isbn13: str | None = None
) -> Book | None:
    """The library's book with this ISBN, or else the same title (see
    services.matching.same_title) by an author with the same family name.
    Comics and magazines are never matched by title."""
    from ..services.matching import author_key, same_title

    if isbn13:
        hit = session.query(Book).filter(Book.isbn13 == isbn13).first()
        if hit is not None:
            return hit
    family = author_key(author)
    if not family or not title:
        return None
    rows = (
        session.query(Book)
        .join(Author, Book.author_id == Author.id)
        .filter(Author.name.ilike(f"%{family}%"))
        .all()
    )
    for book in rows:
        if book.want_comic or book.want_magazine:
            continue
        if author_key(book.author.name) == family and same_title(book.title, title):
            return book
    return None


def add_book(session: Session, format_kind: FormatKind, payload: CandidateIn) -> Book:
    """Add or update a Book to be wanted in the given format.

    Idempotent on (provider, foreign_id) — if it exists, we just enable the
    requested want flag (and any opt-in second format). Useful for "Add to
    Audiobooks" on a book already in eBooks.
    """
    existing = (
        session.query(Book)
        .filter(Book.metadata_provider == payload.provider, Book.foreign_id == payload.foreign_id)
        .first()
    )
    if existing is None and format_kind in ("ebook", "audiobook"):
        existing = same_book(session, payload)
    if existing is not None:
        setattr(existing, f"want_{format_kind}", True)
        # Paired-add opt-ins (ebook ↔ audiobook only — comics has no paired add)
        if format_kind == "ebook" and payload.also_audiobook:
            existing.want_audiobook = True
        if format_kind == "audiobook" and payload.also_ebook:
            existing.want_ebook = True
        book_status.recompute(session, existing)
        session.commit()
        session.refresh(existing)
        return existing

    primary_name = (payload.authors[0] if payload.authors else "Unknown Author").strip() or "Unknown Author"
    author = session.query(Author).filter(Author.name == primary_name).first()
    if author is None:
        author = Author(name=primary_name)
        session.add(author)
        session.flush()

    book = Book(
        title=payload.title,
        author_id=author.id,
        foreign_id=payload.foreign_id,
        metadata_provider=payload.provider,
        isbn13=payload.isbn13,
        cover_url=payload.cover_url,
        description=payload.description,
        published_date=parse_partial_date(payload.published_date),
        publisher=payload.publisher,
        language=payload.language,
        page_count=payload.page_count,
        series_position=payload.series_position,
        want_ebook=(format_kind == "ebook")
        or (format_kind == "audiobook" and payload.also_ebook),
        want_audiobook=(format_kind == "audiobook")
        or (format_kind == "ebook" and payload.also_audiobook),
        want_comic=(format_kind == "comic"),
        want_magazine=(format_kind == "magazine"),
    )

    # If the candidate carries series info (ComicVine populates this for
    # comics; other providers usually don't), find-or-create the Series row
    # and link the book. Adding a comic via search auto-creates its volume
    # as a Bindarr Series — Refresh on the series page then pulls more issues.
    if payload.series:
        series_name = payload.series.strip()
        if series_name:
            existing_series = (
                session.query(Series)
                .filter(Series.author_id == author.id, Series.name == series_name)
                .first()
            )
            if existing_series is None:
                existing_series = Series(
                    name=series_name,
                    author_id=author.id,
                    metadata_provider=payload.provider if payload.series_foreign_id else None,
                    foreign_id=payload.series_foreign_id,
                )
                session.add(existing_series)
                session.flush()
            elif (
                existing_series.foreign_id is None
                and payload.series_foreign_id is not None
            ):
                # Backfill provider IDs on an existing Series that was
                # created before we tracked them — first ComicVine candidate
                # wins.
                existing_series.metadata_provider = payload.provider
                existing_series.foreign_id = payload.series_foreign_id
            book.series_id = existing_series.id

    session.add(book)
    session.flush()
    book_status.recompute(session, book)
    session.commit()
    session.refresh(book)
    return book


def get_book(session: Session, book_id: int) -> Book:
    book = session.get(Book, book_id)
    if book is None:
        raise HTTPException(status_code=404, detail="book not found")
    return book


def update_book(session: Session, book_id: int, payload: BookUpdate) -> Book:
    book = get_book(session, book_id)
    data = payload.model_dump(exclude_unset=True)
    if "title" in data:
        # Trim defensively. Empty/whitespace title is rejected — a
        # blank title would break path templates and library
        # rendering everywhere.
        new_title = (data["title"] or "").strip()
        if not new_title:
            raise HTTPException(status_code=400, detail="title cannot be empty")
        book.title = new_title
    if "monitored" in data:
        book.monitored = data["monitored"]
    if "want_ebook" in data:
        book.want_ebook = data["want_ebook"]
    if "want_audiobook" in data:
        book.want_audiobook = data["want_audiobook"]
    if "want_comic" in data:
        book.want_comic = data["want_comic"]
    if "want_magazine" in data:
        book.want_magazine = data["want_magazine"]
    if "cover_url" in data:
        # Empty string clears the override; rescan loop will refill from
        # the provider on its next pass. Trim defensively in case the
        # operator pasted a URL with surrounding whitespace.
        value = (data["cover_url"] or "").strip()
        book.cover_url = value or None
    if "description" in data:
        # Same clear-via-empty-string semantic as cover_url. Trim
        # leading/trailing whitespace but preserve internal newlines so
        # multi-paragraph blurbs render correctly.
        value = (data["description"] or "").strip()
        book.description = value or None

    if data.get("clear_series"):
        book.series_id = None
        book.series_position = None
    elif "series_name" in data and data["series_name"]:
        # Find-or-create a Series for this book's author with the given name.
        name = data["series_name"].strip()
        existing = (
            session.query(Series)
            .filter(Series.author_id == book.author_id, Series.name == name)
            .first()
        )
        if existing is None:
            existing = Series(name=name, author_id=book.author_id)
            session.add(existing)
            session.flush()
        book.series_id = existing.id

    if "series_position" in data:
        book.series_position = data["series_position"]

    if "field_locks" in data:
        # Replace mode — caller sends the full new set. Empty list
        # clears all locks. Validate against a known set so a typo
        # can't silently fail to lock anything.
        import json as _json
        valid = {
            "title", "description", "cover_url", "isbn13",
            "language", "page_count", "publisher", "published_date",
        }
        locks = [f for f in (data["field_locks"] or []) if f in valid]
        book.field_locks = _json.dumps(locks) if locks else None

    if "status" in data:
        book.status = data["status"]
    else:
        book_status.recompute(session, book)
    session.commit()
    session.refresh(book)
    return book


def delete_book(session: Session, book_id: int, format_kind: FormatKind) -> None:
    """Remove this format's interest. Deletes the Book if no format remains
    wanted (and there's no acquired content)."""
    book = get_book(session, book_id)
    setattr(book, f"want_{format_kind}", False)

    if not (book.want_ebook or book.want_audiobook or book.want_comic or book.want_magazine):
        any_files = session.query(Edition.id).filter(
            Edition.book_id == book.id, Edition.file_path.isnot(None)
        ).first()
        if not any_files:
            import_lists.exclude_books(session, [book.id])
            session.delete(book)
            session.commit()
            return

    book_status.recompute(session, book)
    session.commit()


async def search_releases(
    session: Session, book_id: int, format_kind: FormatKind
) -> list[Release]:
    """Releases lookup with a TTL cache.

    A BookDetail page that shows multiple format tabs can re-trigger
    /releases as the operator switches tabs; the cache holds results
    per (book, format) so the second click within TTL skips the
    Prowlarr round-trip entirely. Cache is in-memory; process restart
    drops it. Operator-controlled TTL via runtime_config.
    """
    cached = release_cache.get(book_id, format_kind)
    if cached is not None:
        return cached

    book = get_book(session, book_id)
    try:
        indexer = ProwlarrIndexer.from_config()
    except ProwlarrUnavailable as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    author_name = book.author.name if book.author else ""
    query = f"{author_name} {book.title}".strip()
    try:
        releases = await indexer.search(query, categories=categories_for(format_kind))
    except httpx.HTTPStatusError as e:
        raise HTTPException(
            status_code=502, detail=f"Prowlarr returned {e.response.status_code}"
        ) from e
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"Prowlarr connection failed: {e}") from e
    release_cache.put(book_id, format_kind, releases)
    return releases


async def grab_release(
    session: Session, book_id: int, format_kind: FormatKind, payload: GrabIn
) -> dict:
    book = get_book(session, book_id)
    url = payload.magnet_url or payload.download_url
    if not url:
        raise HTTPException(status_code=400, detail="release has no magnet or download URL")

    try:
        client = get_active_client()
    except DownloadClientUnavailable as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    protocol = (payload.protocol or ("torrent" if payload.magnet_url else "")).lower()
    if protocol and protocol != client.protocol:
        kind = "Usenet (NZB)" if protocol == "usenet" else "torrent"
        takes = "Usenet (NZB) downloads" if client.protocol == "usenet" else "torrents"
        raise HTTPException(
            status_code=400,
            detail=f"This is a {kind} release, but your download client ({client.label}) only takes {takes}.",
        )

    try:
        resolved_hash = await client.add(url, category="bindarr")
    except DownloadClientUnavailable as e:
        raise HTTPException(status_code=502, detail=str(e)) from e
    except httpx.HTTPStatusError as e:
        raise HTTPException(
            status_code=502, detail=f"{client.label} returned {e.response.status_code}"
        ) from e
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"{client.label} connection failed: {e}") from e

    # Prefer the id the download client told us about (covers .torrent / .nzb
    # URLs that don't carry the hash inline). Fall back to magnet-URL
    # parsing for the case where snapshot/diff couldn't resolve cleanly
    # (rare race) but the URL is a magnet we can read locally.
    info_hash = resolved_hash or (
        extract_info_hash(payload.magnet_url, payload.download_url)
        if client.protocol == "torrent" else None
    )
    fmt = {
        "audiobook": MediaFormat.AUDIOBOOK,
        "comic": MediaFormat.COMIC,
        "magazine": MediaFormat.MAGAZINE,
        "ebook": MediaFormat.EBOOK,
    }[format_kind]
    # Seeding rule for this site (private tracker: no limit, never
    # removed; public: stop right after finishing), remembered on the grab.
    private = seeding.is_private(payload.indexer, await seeding.privacy_map())
    await seeding.apply(client, info_hash, private)
    grab = Grab(
        book_id=book.id,
        release_title=payload.title or "",
        info_hash=info_hash,
        indexer=payload.indexer,
        download_client=client.name,
        format=fmt,
        status=GrabStatus.GRABBED,
        private=private,
    )
    session.add(grab)
    search_backoff.record(session, book.id, fmt, True)
    book_status.recompute(session, book)
    session.commit()
    session.refresh(grab)
    return {"ok": True, "grab_id": grab.id, "info_hash": info_hash, "format": format_kind}
