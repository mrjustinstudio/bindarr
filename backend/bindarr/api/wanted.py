from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..db import get_session
from ..models import Book, BookStatus
from ..services import book_status, import_lists
from ..services.grab_sweep import grab_for_books
from . import _library
from ._library import BookOut

router = APIRouter()


class BulkBooks(BaseModel):
    book_ids: list[int]

_FORMAT_FLAGS = {
    "ebook": Book.want_ebook,
    "audiobook": Book.want_audiobook,
    "comic": Book.want_comic,
    "magazine": Book.want_magazine,
}


@router.get("", response_model=list[BookOut])
def list_wanted(
    formats: list[str] | None = Query(default=None),
    status: BookStatus | None = None,
    sort: str = "added_desc",
    limit: int | None = None,
    session: Session = Depends(get_session),
) -> list[BookOut]:
    """All monitored books that aren't fully acquired.

    Default `status` filter is WANTED|DOWNLOADING — books actively in the
    pipeline. Pass an explicit status (including DOWNLOADED) to widen.

    `formats` filters to books that want at least one of the given formats.
    """
    q = session.query(Book).filter(Book.monitored.is_(True))

    if status is not None:
        q = q.filter(Book.status == status)
    else:
        q = q.filter(Book.status.in_([BookStatus.WANTED, BookStatus.DOWNLOADING]))

    if formats:
        clauses = [_FORMAT_FLAGS[f].is_(True) for f in formats if f in _FORMAT_FLAGS]
        if clauses:
            q = q.filter(or_(*clauses))

    if sort == "title":
        q = q.order_by(Book.title.asc())
    elif sort == "added_asc":
        q = q.order_by(Book.created_at.asc())
    else:  # added_desc
        q = q.order_by(Book.created_at.desc())

    if limit is not None:
        q = q.limit(limit)
    return [_library.to_out(b) for b in q.all()]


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
        raise HTTPException(status_code=400, detail=f"unknown format: {payload.format}")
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
    if background:
        background_tasks.add_task(grab_for_books, list(payload.book_ids))
        return {"queued": len(payload.book_ids)}
    return await grab_for_books(payload.book_ids)
