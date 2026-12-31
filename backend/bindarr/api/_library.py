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
from fastapi import HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..download import DownloadClientUnavailable, get_active_client
from ..indexers import ProwlarrIndexer, ProwlarrUnavailable, Release, categories_for
from ..models import Author, Book, BookStatus, Edition, Grab, GrabStatus, MediaFormat, Series
from ..services import book_status, import_lists, library_folders, release_cache
from ..services import author_monitor, indexer_status, notifications, search_backoff, seeding, still_looking
from ..services.dates import parse_partial_date
from ..services.logbuffer import error_text, redact
from ..services.import_pipeline import extract_info_hash
from ..words import tr

FormatKind = Literal["ebook", "audiobook", "comic", "magazine", "manga"]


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
    want_manga: bool = False
    has_ebook: bool
    has_audiobook: bool
    has_comic: bool
    has_magazine: bool
    has_manga: bool = False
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
    # Several library folders: this book's own choice (None: its series',
    # author's or the kind's default), and, when one book is asked for,
    # the folder each format it wants goes to ({"ebook": 1, "audiobook": 2}).
    library_folder_id: int | None = None
    library_folder: dict[str, int] | None = None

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
    # Manga (AniList results): passed back so adding one lists its volumes.
    volumes: int | None = None
    chapters: int | None = None
    status: str | None = None
    alt_titles: list[str] = []
    # Optional: when adding from the Add modal, the user can opt into a second
    # format on the same Book (the marquee "ebook + audiobook simultaneously").
    # Comics and magazines tabs don't use these — combinatorics get noisy
    # across 4 formats.
    also_audiobook: bool = False
    also_ebook: bool = False
    # Monitor option for the author when this add creates it:
    # all | future | missing | none (services/author_monitor.py). Empty
    # keeps the old default: the author isn't followed.
    author_monitor: str | None = None
    # Several library folders: where this one's new files go (None or 0
    # clears the choice; services/library_folders.target_for).
    library_folder_id: int | None = None


class BookUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=500)
    monitored: bool = Field(default=None)  # not sent = unchanged; null is refused (422)
    want_ebook: bool = Field(default=None)  # not sent = unchanged; null is refused (422)
    want_audiobook: bool = Field(default=None)  # not sent = unchanged; null is refused (422)
    want_comic: bool = Field(default=None)  # not sent = unchanged; null is refused (422)
    want_magazine: bool = Field(default=None)  # not sent = unchanged; null is refused (422)
    want_manga: bool = Field(default=None)  # not sent = unchanged; null is refused (422)
    status: BookStatus = Field(default=None)  # not sent = unchanged; null is refused (422)
    # Manually-overridden cover URL. Pass empty string to clear (the
    # rescan loop will then refill from the provider on the next pass).
    cover_url: str | None = Field(default=None, max_length=2048)
    # Manually-overridden description blurb. Same clear-via-empty-string
    # semantic as cover_url.
    description: str | None = Field(default=None, max_length=50_000)
    # Series association: pass series_name to find-or-create a Series for the
    # book's author and link it. Pass clear_series=True to remove the link.
    # series_position can be set independently of the linkage.
    series_name: str | None = Field(default=None, max_length=255)
    series_position: float | None = None
    clear_series: bool = False
    # Field-lock control. Pass a list of field names to set the
    # full lock state — empty list clears all locks. The rescan
    # loop refuses to overwrite locked fields.
    field_locks: list[str] | None = None
    # Several library folders: where this one's new files go (None or 0
    # clears the choice; services/library_folders.target_for).
    library_folder_id: int | None = None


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
    "manga": Book.want_manga,
}


FORMAT_BY_KIND: dict[str, MediaFormat] = {
    "ebook": MediaFormat.EBOOK,
    "audiobook": MediaFormat.AUDIOBOOK,
    "comic": MediaFormat.COMIC,
    "magazine": MediaFormat.MAGAZINE,
    "manga": MediaFormat.MANGA,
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
        want_manga=book.want_manga,
        has_ebook=MediaFormat.EBOOK in acquired,
        has_audiobook=MediaFormat.AUDIOBOOK in acquired,
        has_comic=MediaFormat.COMIC in acquired,
        has_magazine=MediaFormat.MAGAZINE in acquired,
        has_manga=MediaFormat.MANGA in acquired,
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
        library_folder_id=book.library_folder_id,
    )


def one_out(session: Session, book_id: int) -> BookOut:
    """One book, with where its automatic searches stand."""
    book = get_book(session, book_id)
    out = to_out(book)
    out.searches = [SearchOut(**s) for s in still_looking.searches(session, book)]
    out.library_folder = {
        f.value: library_folders.target_for(session, book, f).id
        for f in sorted(book_status.desired_formats(book))
    }
    return out


# ---- one page of a library list ------------------------------------------

ListSort = Literal["title", "author", "status", "added"]
PAGE_MAX = 500


class ListQuery(BaseModel):
    """What the library pages ask for: the toolbar's filter and sort, and
    one page. With no limit the whole list comes back, as it always did,
    so other apps that read it keep working."""

    q: str = ""
    monitored: bool = False
    has_files: bool = False
    missing_files: bool = False
    sort: ListSort = "title"
    dir: Literal["asc", "desc"] = "asc"
    limit: int | None = None
    offset: int = 0


def list_query(
    q: str = "", monitored: bool = False, has_files: bool = False, missing_files: bool = False,
    sort: ListSort = "title", dir: Literal["asc", "desc"] = "asc",
    limit: int | None = Query(default=None, ge=1, le=PAGE_MAX), offset: int = Query(default=0, ge=0),
) -> ListQuery:
    """FastAPI dependency for ListQuery from the address."""
    return ListQuery(q=q, monitored=monitored, has_files=has_files, missing_files=missing_files,
                     sort=sort, dir=dir, limit=limit, offset=offset)


def _filtered(session: Session, format_kind: FormatKind, lq: ListQuery):
    from sqlalchemy import exists, func, or_

    flag = _FLAG_BY_KIND[format_kind]
    query = session.query(Book).filter(flag.is_(True)).outerjoin(Author, Book.author_id == Author.id)
    text = lq.q.strip().lower()
    if text:
        like = "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        query = query.filter(or_(
            func.lower(Book.title).like(like, escape="\\"),
            func.lower(Author.name).like(like, escape="\\"),
        ))
    if lq.monitored:
        query = query.filter(Book.monitored.is_(True))
    if lq.has_files or lq.missing_files:
        has = exists().where(
            Edition.book_id == Book.id, Edition.format == MediaFormat(format_kind), Edition.file_path.is_not(None)
        )
        if lq.has_files:
            query = query.filter(has)
        if lq.missing_files:
            query = query.filter(~has)
    return query


def _ordered(query, lq: ListQuery):
    from sqlalchemy import func

    col = {
        "title": func.lower(Book.title),
        "author": func.lower(func.coalesce(Author.name, "")),
        "status": Book.status,
        "added": Book.created_at,
    }[lq.sort]
    if lq.dir == "desc":
        return query.order_by(col.desc(), Book.id.desc())
    return query.order_by(col.asc(), Book.id.asc())


def page_books(session: Session, format_kind: FormatKind, lq: ListQuery) -> tuple[list[Book], int, int]:
    """One page of books wanting this format: (books, total, filtered).
    total counts every book wanting the format; filtered, those the toolbar
    keeps. Author, series and editions load in batches."""
    from sqlalchemy.orm import selectinload

    flag = _FLAG_BY_KIND[format_kind]
    total = session.query(Book.id).filter(flag.is_(True)).count()
    base = _filtered(session, format_kind, lq)
    filtered = base.with_entities(Book.id).order_by(None).count()
    query = _ordered(base, lq).options(
        selectinload(Book.author), selectinload(Book.series), selectinload(Book.editions)
    )
    if lq.limit is not None:
        query = query.offset(lq.offset).limit(lq.limit)
    return list(query.all()), total, filtered


def filtered_ids(session: Session, format_kind: FormatKind, lq: ListQuery) -> list[int]:
    """Every id the toolbar keeps, in its order: for Update / Search filtered."""
    return [i for (i,) in _ordered(_filtered(session, format_kind, lq), lq).with_entities(Book.id).all()]


def list_response(session: Session, format_kind: FormatKind, lq: ListQuery, response) -> list[BookOut]:
    books, total, filtered = page_books(session, format_kind, lq)
    response.headers["X-Total-Count"] = str(total)
    response.headers["X-Filtered-Count"] = str(filtered)
    return [to_out(b) for b in books]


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
        if book.want_comic or book.want_magazine or book.want_manga:
            continue
        if author_key(book.author.name) == family and same_title(book.title, title):
            return book
    return None


def add_book(session: Session, format_kind: FormatKind, payload: CandidateIn) -> Book:
    """Add or update a Book to be wanted in the given format.

    Idempotent on (provider, foreign_id) — if it exists, we just enable the
    requested want flag (and any opt-in second format). Useful for "Add to
    Audiobooks" on a book already in eBooks. Two adds of the same new book at
    once (a double click, or a reading list and a person) both end with the
    one book: the second finds the first's row and only sets its want flag.
    """
    try:
        return _add_book(session, format_kind, payload)
    except IntegrityError:
        session.rollback()
        return _add_book(session, format_kind, payload)


def _add_book(session: Session, format_kind: FormatKind, payload: CandidateIn) -> Book:
    existing = (
        session.query(Book)
        .filter(Book.metadata_provider == payload.provider, Book.foreign_id == payload.foreign_id)
        .first()
    )
    if existing is None and format_kind in ("ebook", "audiobook"):
        existing = same_book(session, payload)
    folder_choice = payload.model_dump(exclude_unset=True)
    if existing is not None:
        library_folders.set_choice(session, existing, folder_choice)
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
    new_author = author is None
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
        want_manga=(format_kind == "manga"),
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
    library_folders.set_choice(session, book, folder_choice)
    session.flush()
    if new_author and payload.author_monitor:
        try:
            author_monitor.apply(session, author, payload.author_monitor)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        # The book just asked for is wanted whatever the rule says.
        book.monitored = True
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
    library_folders.set_choice(session, book, data)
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
    if "want_manga" in data:
        book.want_manga = data["want_manga"]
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

    if not (book.want_ebook or book.want_audiobook or book.want_comic or book.want_magazine or book.want_manga):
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

    from ..services.grab_sweep import search_query

    query = search_query(book, FORMAT_BY_KIND[format_kind])
    try:
        releases = await indexer.search(query, categories=categories_for(format_kind))
    except httpx.HTTPStatusError as e:
        raise HTTPException(
            status_code=502, detail=tr("Prowlarr returned {status}", status=e.response.status_code)
        ) from e
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=tr("Prowlarr connection failed: {reason}", reason=error_text(e))) from e
    release_cache.put(book_id, format_kind, releases)
    return releases


def _pause_if_refused(session: Session, book: Book, payload: GrabIn, e: Exception) -> None:
    """A refusal by the indexer (429 or 5xx) pauses it for the sweep too, and
    the answer says until when."""
    raw = str(e)
    if not indexer_status.is_refusal(raw):
        return
    # Kept (System > Status) and sent in the alert: the client's error can
    # hold the tracker's download address with its passkey.
    safe = redact(raw)
    status = indexer_status.record_failure(session, payload.indexer, safe)
    session.commit()
    if status is None:
        return
    until = indexer_status.iso(status.paused_until)
    notifications.emit(
        "indexer_paused",
        indexer=status.name,
        paused_until=until,
        failures=status.failures,
        reason=safe[:300],
        book_title=book.title,
        release_title=payload.title or None,
    )
    raise HTTPException(
        status_code=502,
        detail=tr(
            "{error} {indexer} is paused until {until} (refusal {failures} in a row).",
            error=safe,
            indexer=status.name,
            until=until,
            failures=status.failures,
        ),
    ) from e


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
        if protocol == "usenet" and client.protocol != "usenet":
            detail = tr(
                "This is a Usenet (NZB) release, but your download client ({client}) only takes torrents.",
                client=client.label,
            )
        elif client.protocol == "usenet":
            detail = tr(
                "This is a torrent release, but your download client ({client}) only takes Usenet (NZB) downloads.",
                client=client.label,
            )
        else:
            # Neither Usenet nor torrent: a kind Bindarr doesn't know.
            detail = tr(
                "This release is a {protocol} download, which your download client ({client}) doesn't take.",
                protocol=protocol, client=client.label,
            )
        raise HTTPException(status_code=400, detail=detail)

    try:
        resolved_hash = await client.add(url, category="bindarr")
    except Exception as e:
        _pause_if_refused(session, book, payload, e)
        if isinstance(e, DownloadClientUnavailable):
            raise HTTPException(status_code=502, detail=error_text(e)) from e
        if isinstance(e, httpx.HTTPStatusError):
            raise HTTPException(
                status_code=502, detail=tr("{client} returned {status}", client=client.label, status=e.response.status_code)
            ) from e
        if isinstance(e, httpx.HTTPError):
            raise HTTPException(status_code=502, detail=tr("{client} connection failed: {reason}", client=client.label, reason=error_text(e))) from e
        raise
    indexer_status.record_success(session, payload.indexer)

    # Prefer the id the download client told us about (covers .torrent / .nzb
    # URLs that don't carry the hash inline). Fall back to magnet-URL
    # parsing for the case where snapshot/diff couldn't resolve cleanly
    # (rare race) but the URL is a magnet we can read locally.
    info_hash = resolved_hash or (
        extract_info_hash(payload.magnet_url, payload.download_url)
        if client.protocol == "torrent" else None
    )
    fmt = FORMAT_BY_KIND[format_kind]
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
