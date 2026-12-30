"""History view.

Reverse-chronological feed of Grab events across the whole library —
the "what happened and when" surface. Builds on the existing Grab table;
no new schema. The UI uses this for the History page; existing /api/queue
stays for in-flight queue management.
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel
from sqlalchemy import case, func
from sqlalchemy.orm import Session, joinedload

from .. import users
from ..db import get_session
from ..security import who
from ..models import Book, Grab, GrabStatus, MediaFormat

router = APIRouter()


class HistoryRow(BaseModel):
    id: int
    book_id: int
    book_title: str | None
    book_author: str | None
    book_cover_url: str | None
    release_title: str
    format: MediaFormat
    indexer: str | None
    status: GrabStatus
    error: str | None
    created_at: datetime
    imported_at: datetime | None
    # Surface the most relevant timestamp for sorting/labeling — when the
    # grab transitioned to its current state. For IMPORTED rows that's
    # imported_at; for everything else it's created_at.
    event_at: datetime


def _event_at_column():
    """Pick imported_at when present, else created_at — at SQL level so
    the order_by is stable across all statuses."""
    return case(
        (Grab.imported_at.isnot(None), Grab.imported_at),
        else_=Grab.created_at,
    )


@router.get("", response_model=list[HistoryRow])
def list_history(
    book_id: int | None = None,
    author_id: int | None = None,
    series_id: int | None = None,
    status: GrabStatus | None = None,
    since: datetime | None = None,
    limit: int = Query(default=200, ge=1, le=2000),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_session),
    request: Request = None,
) -> list[HistoryRow]:
    """Paged grab history.

    Defaults preserve the pre-pagination behavior (200 newest first).
    Operators with very large libraries can page through older events
    by passing offset; the frontend exposes Prev/Next at the bottom of
    the page when the response is full (operator-visible signal that
    there's more)."""
    admin = request is None or who(request).is_admin
    event_at = _event_at_column()
    q = (
        session.query(Grab, event_at.label("event_at"))
        .options(joinedload(Grab.book).joinedload(Book.author))
        .order_by(event_at.desc(), Grab.id.desc())
    )
    if book_id is not None:
        q = q.filter(Grab.book_id == book_id)
    # Author and series filters both join through Book — Grab has no
    # direct FKs to either. Combine into one join when both are passed.
    if author_id is not None or series_id is not None:
        q = q.join(Book, Book.id == Grab.book_id)
        if author_id is not None:
            q = q.filter(Book.author_id == author_id)
        if series_id is not None:
            q = q.filter(Book.series_id == series_id)
    if status is not None:
        q = q.filter(Grab.status == status)
    if since is not None:
        q = q.filter(event_at >= since)
    if offset:
        q = q.offset(offset)
    q = q.limit(limit)

    out: list[HistoryRow] = []
    for grab, ev in q.all():
        book = grab.book
        out.append(
            HistoryRow(
                id=grab.id,
                book_id=grab.book_id,
                book_title=book.title if book else None,
                book_author=(book.author.name if book and book.author else None),
                book_cover_url=book.cover_url if book else None,
                release_title=grab.release_title,
                format=grab.format,
                indexer=grab.indexer,
                status=grab.status,
                # A User never sees folders (errors often name them).
                error=grab.error if admin else users.scrub_paths(grab.error),
                created_at=grab.created_at,
                imported_at=grab.imported_at,
                event_at=ev,
            )
        )
    return out


@router.get("/stats")
def history_stats(
    since: datetime | None = None, session: Session = Depends(get_session)
) -> dict:
    """Aggregated counts for the History page header."""
    event_at = _event_at_column()
    q = session.query(Grab.status, func.count(Grab.id)).group_by(Grab.status)
    if since is not None:
        q = q.filter(event_at >= since)
    counts = {s.value: 0 for s in GrabStatus}
    for status, count in q.all():
        counts[status.value] = count
    return {"counts": counts, "total": sum(counts.values())}
