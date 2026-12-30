import json
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..db import get_session
from ..models import Author, Book, Edition
from ..services import author_monitor
from ..services.discovery import refresh_author_books
from ..services.quality import QualityProfile, set_override
from . import _library
from ._library import BookOut
from ..services import library_folders


router = APIRouter()


class AuthorOut(BaseModel):
    id: int
    library_folder_id: int | None = None
    name: str
    monitored: bool
    book_count: int
    size_bytes: int = 0
    last_refreshed_at: datetime | None = None
    last_refresh_added: int | None = None
    # "all" | "future" | "missing" | "none" (services/author_monitor.py)
    monitor_option: str | None = None

    model_config = {"from_attributes": True}


class AuthorIn(BaseModel):
    name: str
    monitored: bool = False
    # all | future | missing | none; wins over `monitored` when given.
    monitor: str | None = None


class MonitorIn(BaseModel):
    option: str


class AuthorUpdate(BaseModel):
    # Several library folders: where this author's new files go (None or 0
    # clears the choice; services/library_folders.target_for).
    library_folder_id: int | None = None

    name: str | None = Field(default=None, max_length=255)
    monitored: bool = Field(default=None)  # not sent = unchanged; null is refused (422)


def _to_out(author: Author, book_count: int, size_bytes: int = 0) -> AuthorOut:
    return AuthorOut(
        id=author.id,
        library_folder_id=author.library_folder_id,
        name=author.name,
        monitored=author.monitored,
        book_count=book_count,
        size_bytes=size_bytes,
        last_refreshed_at=author.last_refreshed_at,
        last_refresh_added=author.last_refresh_added,
        monitor_option=author_monitor.option_of(author),
    )


def _book_counts(session: Session) -> dict[int, int]:
    rows = (
        session.query(Book.author_id, func.count(Book.id))
        .group_by(Book.author_id)
        .all()
    )
    return {author_id: count for author_id, count in rows}


def _author_sizes(session: Session) -> dict[int, int]:
    """Total Edition.size_bytes per author, restricted to imported editions."""
    rows = (
        session.query(Book.author_id, func.coalesce(func.sum(Edition.size_bytes), 0))
        .join(Edition, Edition.book_id == Book.id)
        .filter(Edition.file_path.isnot(None))
        .group_by(Book.author_id)
        .all()
    )
    return {author_id: int(total) for author_id, total in rows}


def _size_for_author(session: Session, author_id: int) -> int:
    total = (
        session.query(func.coalesce(func.sum(Edition.size_bytes), 0))
        .join(Book, Book.id == Edition.book_id)
        .filter(Book.author_id == author_id, Edition.file_path.isnot(None))
        .scalar()
        or 0
    )
    return int(total)


class BulkMonitorRequest(BaseModel):
    author_ids: list[int]
    monitored: bool


@router.post("/bulk/monitor")
def bulk_monitor(
    payload: BulkMonitorRequest, session: Session = Depends(get_session)
) -> dict:
    """Flip the monitored flag on a batch of authors in one shot.

    Idempotent: setting an already-monitored author to monitored=true
    is a no-op and counts as 0 updates. Skips unknown ids silently —
    safer than 4xx mid-loop, and the count of actually-updated rows
    is enough feedback for the UI."""
    if not payload.author_ids:
        return {"updated": 0}
    rows = (
        session.query(Author).filter(Author.id.in_(payload.author_ids)).all()
    )
    updated = 0
    for author in rows:
        if author.monitored != payload.monitored:
            author.monitored = payload.monitored
            updated += 1
    session.commit()
    return {"updated": updated, "requested": len(payload.author_ids)}


@router.get("", response_model=list[AuthorOut])
def list_authors(session: Session = Depends(get_session)) -> list[AuthorOut]:
    counts = _book_counts(session)
    sizes = _author_sizes(session)
    authors = session.query(Author).order_by(Author.name).all()
    return [_to_out(a, counts.get(a.id, 0), sizes.get(a.id, 0)) for a in authors]


@router.post("", response_model=AuthorOut)
def create_author(payload: AuthorIn, session: Session = Depends(get_session)) -> AuthorOut:
    author = Author(name=payload.name, monitored=payload.monitored)
    session.add(author)
    if payload.monitor:
        session.flush()
        try:
            author_monitor.apply(session, author, payload.monitor)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
    session.commit()
    session.refresh(author)
    return _to_out(author, 0, 0)


@router.get("/{author_id}", response_model=AuthorOut)
def get_author(author_id: int, session: Session = Depends(get_session)) -> AuthorOut:
    author = session.get(Author, author_id)
    if author is None:
        raise HTTPException(status_code=404, detail="author not found")
    count = (
        session.query(func.count(Book.id)).filter(Book.author_id == author_id).scalar()
        or 0
    )
    return _to_out(author, count, _size_for_author(session, author_id))


@router.patch("/{author_id}", response_model=AuthorOut)
def update_author(
    author_id: int, payload: AuthorUpdate, session: Session = Depends(get_session)
) -> AuthorOut:
    author = session.get(Author, author_id)
    if author is None:
        raise HTTPException(status_code=404, detail="author not found")
    data = payload.model_dump(exclude_unset=True)
    library_folders.set_choice(session, author, data)
    if "name" in data and data["name"]:
        author.name = data["name"]
    if "monitored" in data:
        author.monitored = data["monitored"]
    session.commit()
    session.refresh(author)
    count = (
        session.query(func.count(Book.id)).filter(Book.author_id == author_id).scalar()
        or 0
    )
    return _to_out(author, count, _size_for_author(session, author_id))


@router.post("/{author_id}/monitor", response_model=AuthorOut)
def set_monitor_option(
    author_id: int, payload: MonitorIn, session: Session = Depends(get_session)
) -> AuthorOut:
    """Monitor all / future / missing / no books of this author (and set the
    rule for books discovery finds later)."""
    author = session.get(Author, author_id)
    if author is None:
        raise HTTPException(status_code=404, detail="author not found")
    try:
        author_monitor.apply(session, author, payload.option)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    session.commit()
    session.refresh(author)
    count = session.query(func.count(Book.id)).filter(Book.author_id == author_id).scalar() or 0
    return _to_out(author, count, _size_for_author(session, author_id))


@router.get("/{author_id}/books", response_model=list[BookOut])
def get_author_books(
    author_id: int, session: Session = Depends(get_session)
) -> list[BookOut]:
    author = session.get(Author, author_id)
    if author is None:
        raise HTTPException(status_code=404, detail="author not found")
    books = (
        session.query(Book)
        .filter(Book.author_id == author_id)
        .order_by(Book.title)
        .all()
    )
    return [_library.to_out(b) for b in books]


@router.post("/{author_id}/refresh")
async def refresh_author(author_id: int, session: Session = Depends(get_session)) -> dict:
    """Pull this author's bibliography from metadata providers and add new books."""
    author = session.get(Author, author_id)
    if author is None:
        raise HTTPException(status_code=404, detail="author not found")
    added = await refresh_author_books(session, author)
    return {"added": len(added), "titles": [b.title for b in added]}


@router.get("/{author_id}/quality-overrides")
def get_author_quality_overrides(
    author_id: int, session: Session = Depends(get_session)
) -> dict:
    author = session.get(Author, author_id)
    if author is None:
        raise HTTPException(status_code=404, detail="author not found")
    if not author.quality_overrides:
        return {}
    try:
        return json.loads(author.quality_overrides)
    except json.JSONDecodeError:
        return {}


@router.put("/{author_id}/quality-overrides/{format_kind}")
def set_author_quality_override(
    author_id: int,
    format_kind: str,
    profile: QualityProfile,
    session: Session = Depends(get_session),
) -> dict:
    """Set or replace the per-author quality profile for one format.

    The override applies to every book authored by this author unless
    a series override exists (series wins). DELETE to remove.
    """
    if format_kind not in {"ebook", "audiobook", "comic", "magazine", "manga"}:
        raise HTTPException(status_code=400, detail="unknown format_kind")
    author = session.get(Author, author_id)
    if author is None:
        raise HTTPException(status_code=404, detail="author not found")
    author.quality_overrides = set_override(
        author.quality_overrides, format_kind, profile
    )
    session.commit()
    return {"saved": True, "format_kind": format_kind}


@router.delete("/{author_id}/quality-overrides/{format_kind}")
def delete_author_quality_override(
    author_id: int,
    format_kind: str,
    session: Session = Depends(get_session),
) -> dict:
    """Remove the per-author override for one format. Falls back to
    series-level (when set) or the global profile."""
    author = session.get(Author, author_id)
    if author is None:
        raise HTTPException(status_code=404, detail="author not found")
    author.quality_overrides = set_override(
        author.quality_overrides, format_kind, None
    )
    session.commit()
    return {"deleted": True, "format_kind": format_kind}
