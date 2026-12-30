from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response
from pydantic import BaseModel
from sqlalchemy import or_
from sqlalchemy.orm import Session, selectinload

from ..db import get_session
from ..models import Book, BookStatus
from ..services import book_status, import_lists
from ..services.grab_sweep import grab_for_books
from . import _library
from ._library import BookOut
from ..words import tr

router = APIRouter()


class BulkBooks(BaseModel):
    book_ids: list[int]

_FORMAT_FLAGS = {
    "ebook": Book.want_ebook,
    "audiobook": Book.want_audiobook,
    "comic": Book.want_comic,
    "magazine": Book.want_magazine,
    "manga": Book.want_manga,
}


def _wanted_query(session: Session, formats: list[str] | None, status: BookStatus | None):
    q = session.query(Book).filter(Book.monitored.is_(True))
    if status is not None:
        q = q.filter(Book.status == status)
    else:
        q = q.filter(Book.status.in_([BookStatus.WANTED, BookStatus.DOWNLOADING]))
    if formats:
        clauses = [_FORMAT_FLAGS[f].is_(True) for f in formats if f in _FORMAT_FLAGS]
        if clauses:
            q = q.filter(or_(*clauses))
    return q


@router.get("", response_model=list[BookOut])
def list_wanted(
    response: Response,
    formats: list[str] | None = Query(default=None),
    status: BookStatus | None = None,
    sort: str = "added_desc",
    q: str = "",
    limit: int | None = Query(default=None, ge=1, le=_library.PAGE_MAX),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_session),
) -> list[BookOut]:
    """All monitored books that aren't fully acquired.

    Default `status` filter is WANTED|DOWNLOADING — books actively in the
    pipeline. Pass an explicit status (including DOWNLOADED) to widen.

    `formats` filters to books that want at least one of the given formats;
    `q` keeps titles or authors containing it. With `limit` (and `offset`),
    one page: X-Total-Count counts every match before `q`, X-Filtered-Count
    after it. With no limit, the whole list, as before.
    """
    from sqlalchemy import func

    from ..models import Author

    base = _wanted_query(session, formats, status)
    total = base.with_entities(Book.id).count()
    text = q.strip().lower()
    if text:
        like = "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        base = base.outerjoin(Author, Book.author_id == Author.id).filter(or_(
            func.lower(Book.title).like(like, escape="\\"),
            func.lower(Author.name).like(like, escape="\\"),
        ))
    filtered = base.with_entities(Book.id).count() if text else total
    response.headers["X-Total-Count"] = str(total)
    response.headers["X-Filtered-Count"] = str(filtered)

    if sort == "title":
        base = base.order_by(func.lower(Book.title).asc(), Book.id.asc())
    elif sort == "added_asc":
        base = base.order_by(Book.created_at.asc(), Book.id.asc())
    else:  # added_desc
        base = base.order_by(Book.created_at.desc(), Book.id.desc())

    if offset:
        base = base.offset(offset)
    if limit is not None:
        base = base.limit(limit)
    # Author, series and editions in three batch queries, not three per book.
    base = base.options(selectinload(Book.author), selectinload(Book.series), selectinload(Book.editions))
    return [_library.to_out(b) for b in base.all()]


@router.get("/counts")
def wanted_counts(
    formats: list[str] | None = Query(default=None),
    status: BookStatus | None = None,
    session: Session = Depends(get_session),
) -> dict[str, int]:
    """How many wanted books still lack each format (the format pills), for
    the same filter as the list, without loading the books."""
    from sqlalchemy import exists

    from ..models import Edition, MediaFormat

    base = _wanted_query(session, formats, status)
    out = {}
    for name, flag in _FORMAT_FLAGS.items():
        has = exists().where(
            Edition.book_id == Book.id, Edition.format == MediaFormat(name), Edition.file_path.is_not(None)
        )
        out[name] = base.filter(flag.is_(True), ~has).with_entities(Book.id).count()
    return out


class CutoffRow(BaseModel):
    book: BookOut
    format: str
    quality: str | None
    cutoff: str


@router.get("/cutoff", response_model=list[CutoffRow])
def list_cutoff_unmet(
    formats: list[str] | None = Query(default=None),
    session: Session = Depends(get_session),
) -> list[CutoffRow]:
    """Cutoff Unmet: monitored books whose file is below its quality profile's
    cutoff, so the grab sweep looks for an upgrade. One row per book and
    format. Profiles without a cutoff never upgrade, so never appear."""
    from ..models import Edition
    from ..services.grab_sweep import _format_kind_for
    from ..services.quality import get_profile_for

    q = (
        session.query(Edition, Book)
        .join(Book, Edition.book_id == Book.id)
        .filter(Book.monitored.is_(True), Edition.file_path.isnot(None))
        .order_by(Book.title.asc())
    )
    rows: list[CutoffRow] = []
    seen: set[tuple[int, str]] = set()
    for edition, book in q.all():
        kind = _format_kind_for(edition.format)
        if formats and kind not in formats:
            continue
        if not getattr(book, f"want_{kind}", False) or (book.id, kind) in seen:
            continue
        profile = get_profile_for(book, kind)
        if profile.cutoff and profile.is_below_cutoff(edition.quality):
            seen.add((book.id, kind))
            rows.append(CutoffRow(book=_library.to_out(book), format=kind, quality=edition.quality, cutoff=profile.cutoff))
    return rows


@router.post("/bulk/unmonitor")
def bulk_unmonitor(
    payload: BulkBooks, session: Session = Depends(get_session)
) -> dict:
    if not payload.book_ids:
        return {"updated": 0}
    affected = (
        session.query(Book)
        .filter(Book.id.in_(payload.book_ids))
        .update({Book.monitored: False}, synchronize_session=False)
    )
    session.commit()
    return {"updated": affected}


@router.post("/bulk/monitor")
def bulk_monitor(
    payload: BulkBooks, session: Session = Depends(get_session)
) -> dict:
    if not payload.book_ids:
        return {"updated": 0}
    affected = (
        session.query(Book)
        .filter(Book.id.in_(payload.book_ids))
        .update({Book.monitored: True}, synchronize_session=False)
    )
    session.commit()
    return {"updated": affected}


@router.post("/bulk/delete")
def bulk_delete(
    payload: BulkBooks, session: Session = Depends(get_session)
) -> dict:
    """Hard-delete the selected Book rows (cascades to Editions and Grabs).

    Strongest action on a Wanted item — drops the book from the library
    entirely regardless of which format flags were set. Books not found are
    silently ignored so a stale UI selection doesn't 404 the request.
    """
    if not payload.book_ids:
        return {"deleted": 0}
    books = session.query(Book).filter(Book.id.in_(payload.book_ids)).all()
    import_lists.exclude_books(session, [b.id for b in books])
    for book in books:
        session.delete(book)
    session.commit()
    return {"deleted": len(books)}


class BulkSetFormat(BaseModel):
    book_ids: list[int]
    format: str  # one of _FORMAT_FLAGS keys
    want: bool


@router.post("/bulk/set-format")
def bulk_set_format(
    payload: BulkSetFormat, session: Session = Depends(get_session)
) -> dict:
    """Bulk-set the want_<format> flag across a selection.

    `format` ∈ {ebook, audiobook, comic, magazine}; `want` ∈ {true, false}.
    Recomputes Book.status per row after the flip so newly-wanted formats
    immediately surface as "wanted" (and on the next grab sweep), and
    books whose last want_* is being dropped fall through book_status'
    own logic (DOWNLOADED stays DOWNLOADED if any edition is on disk;
    otherwise WANTED is the natural terminal state). Books not found
    are silently ignored so stale UI selections don't 404."""
    if payload.format not in _FORMAT_FLAGS:
        raise HTTPException(status_code=400, detail=tr("unknown format: {format}", format=payload.format))
    if not payload.book_ids:
        return {"updated": 0}
    flag_attr = f"want_{payload.format}"
    books = session.query(Book).filter(Book.id.in_(payload.book_ids)).all()
    updated = 0
    for book in books:
        if getattr(book, flag_attr) == payload.want:
            continue  # no-op rows don't count toward updated
        setattr(book, flag_attr, payload.want)
        book_status.recompute(session, book)
        updated += 1
    session.commit()
    return {"updated": updated, "skipped": len(books) - updated}


@router.post("/bulk/search")
async def bulk_search(
    payload: BulkBooks, background_tasks: BackgroundTasks, background: bool = False
) -> dict:
    """Run an immediate auto-grab pick over the selected books.

    Same eligibility + picker as the periodic grab sweep, restricted to
    the requested book ids. Skipped reasons (e.g., Prowlarr not configured)
    surface as `skipped` in the response, mirroring grab_sweep_once.

    `background=true` answers at once and runs the pick after the
    response, for callers that shouldn't wait on indexer searches (a
    request app adding a book).
    """
    # One book is a search the person starts by hand: it runs even while the
    # book waits after a move-over. Many (Search all, a selection) skip those.
    one = len(payload.book_ids) == 1
    if background:
        background_tasks.add_task(grab_for_books, list(payload.book_ids), respect_hold=not one)
        return {"queued": len(payload.book_ids)}
    return await grab_for_books(payload.book_ids, respect_hold=not one)
