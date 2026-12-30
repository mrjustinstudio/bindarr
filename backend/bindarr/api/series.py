import json
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..db import get_session
from ..models import Author, Book, Edition, Series
from ..services.discovery import refresh_series_books
from ..services.quality import QualityProfile, set_override
from . import _library
from ._library import BookOut
from ..services import library_folders


router = APIRouter()


class SeriesOut(BaseModel):
    id: int
    library_folder_id: int | None = None
    name: str
    author_id: int
    author: str
    monitored: bool
    book_count: int
    size_bytes: int = 0
    metadata_provider: str | None
    foreign_id: str | None
    last_refreshed_at: datetime | None = None
    last_refresh_added: int | None = None
    last_refresh_linked: int | None = None

    model_config = {"from_attributes": True}


class SeriesIn(BaseModel):
    name: str
    author_id: int
    monitored: bool = False


class SeriesUpdate(BaseModel):
    # Several library folders: where this one's new files go (None or 0
    # clears the choice; services/library_folders.target_for).
    library_folder_id: int | None = None

    name: str | None = Field(default=None, max_length=255)
    monitored: bool = Field(default=None)  # not sent = unchanged; null is refused (422)


def _to_out(series: Series, book_count: int, size_bytes: int = 0) -> SeriesOut:
    return SeriesOut(
        id=series.id,
        library_folder_id=series.library_folder_id,
        name=series.name,
        author_id=series.author_id,
        author=series.author.name if series.author else "Unknown Author",
        monitored=series.monitored,
        book_count=book_count,
        size_bytes=size_bytes,
        metadata_provider=series.metadata_provider,
        foreign_id=series.foreign_id,
        last_refreshed_at=series.last_refreshed_at,
        last_refresh_added=series.last_refresh_added,
        last_refresh_linked=series.last_refresh_linked,
    )


def _book_count(session: Session, series_id: int) -> int:
    return (
        session.query(func.count(Book.id)).filter(Book.series_id == series_id).scalar()
        or 0
    )


def _series_sizes(session: Session) -> dict[int, int]:
    """Total Edition.size_bytes per series, restricted to imported editions."""
    rows = (
        session.query(Book.series_id, func.coalesce(func.sum(Edition.size_bytes), 0))
        .join(Edition, Edition.book_id == Book.id)
        .filter(Book.series_id.isnot(None), Edition.file_path.isnot(None))
        .group_by(Book.series_id)
        .all()
    )
    return {sid: int(total) for sid, total in rows}


def _size_for_series(session: Session, series_id: int) -> int:
    total = (
        session.query(func.coalesce(func.sum(Edition.size_bytes), 0))
        .join(Book, Book.id == Edition.book_id)
        .filter(Book.series_id == series_id, Edition.file_path.isnot(None))
        .scalar()
        or 0
    )
    return int(total)


class BulkMonitorRequest(BaseModel):
    series_ids: list[int]
    monitored: bool


@router.post("/bulk/monitor")
def bulk_monitor(
    payload: BulkMonitorRequest, session: Session = Depends(get_session)
) -> dict:
    """Flip the monitored flag on a batch of series in one shot.

    Mirrors /api/authors/bulk/monitor: idempotent (already-set rows
    don't count as updates), forgiving (unknown ids skip silently)."""
    if not payload.series_ids:
        return {"updated": 0}
    rows = session.query(Series).filter(Series.id.in_(payload.series_ids)).all()
    updated = 0
    for series in rows:
        if series.monitored != payload.monitored:
            series.monitored = payload.monitored
            updated += 1
    session.commit()
    return {"updated": updated, "requested": len(payload.series_ids)}


@router.get("", response_model=list[SeriesOut])
def list_series(session: Session = Depends(get_session)) -> list[SeriesOut]:
    counts: dict[int, int] = {
        sid: count
        for sid, count in session.query(Book.series_id, func.count(Book.id))
        .filter(Book.series_id.isnot(None))
        .group_by(Book.series_id)
        .all()
    }
    sizes = _series_sizes(session)
    rows = session.query(Series).order_by(Series.name).all()
    return [_to_out(s, counts.get(s.id, 0), sizes.get(s.id, 0)) for s in rows]


@router.post("", response_model=SeriesOut)
def create_series(
    payload: SeriesIn, session: Session = Depends(get_session)
) -> SeriesOut:
    author = session.get(Author, payload.author_id)
    if author is None:
        raise HTTPException(status_code=404, detail="author not found")
    series = Series(name=payload.name, author_id=author.id, monitored=payload.monitored)
    session.add(series)
    session.commit()
    session.refresh(series)
    return _to_out(series, 0, 0)


@router.get("/{series_id}", response_model=SeriesOut)
def get_series(series_id: int, session: Session = Depends(get_session)) -> SeriesOut:
    series = session.get(Series, series_id)
    if series is None:
        raise HTTPException(status_code=404, detail="series not found")
    return _to_out(
        series, _book_count(session, series_id), _size_for_series(session, series_id)
    )


@router.patch("/{series_id}", response_model=SeriesOut)
def update_series(
    series_id: int,
    payload: SeriesUpdate,
    session: Session = Depends(get_session),
) -> SeriesOut:
    series = session.get(Series, series_id)
    if series is None:
        raise HTTPException(status_code=404, detail="series not found")
    data = payload.model_dump(exclude_unset=True)
    library_folders.set_choice(session, series, data)
    if "name" in data and data["name"]:
        series.name = data["name"]
    if "monitored" in data:
        series.monitored = data["monitored"]
    session.commit()
    session.refresh(series)
    return _to_out(
        series, _book_count(session, series_id), _size_for_series(session, series_id)
    )


@router.delete("/{series_id}", status_code=204)
def delete_series(series_id: int, session: Session = Depends(get_session)) -> None:
    """Remove the series row. Books that referenced it have series_id cleared.

    Books themselves are preserved — deletion only severs the series link,
    not the user's library. To remove the books, use the per-format DELETE.
    """
    series = session.get(Series, series_id)
    if series is None:
        raise HTTPException(status_code=404, detail="series not found")
    # Detach books before delete (no cascade in the schema for this direction).
    for book in session.query(Book).filter(Book.series_id == series_id).all():
        book.series_id = None
        book.series_position = None
    session.delete(series)
    session.commit()


@router.get("/{series_id}/books", response_model=list[BookOut])
def list_series_books(
    series_id: int, session: Session = Depends(get_session)
) -> list[BookOut]:
    series = session.get(Series, series_id)
    if series is None:
        raise HTTPException(status_code=404, detail="series not found")
    # NULL positions sort last so explicitly-positioned issues come first.
    books = (
        session.query(Book)
        .filter(Book.series_id == series_id)
        .order_by(
            Book.series_position.is_(None),
            Book.series_position.asc(),
            Book.title.asc(),
        )
        .all()
    )
    return [_library.to_out(b) for b in books]


@router.post("/{series_id}/refresh")
async def refresh_series(
    series_id: int, session: Session = Depends(get_session)
) -> dict:
    series = session.get(Series, series_id)
    if series is None:
        raise HTTPException(status_code=404, detail="series not found")
    result = await refresh_series_books(session, series)
    return {
        "added": len(result["added"]),
        "linked": len(result["linked"]),
        "added_titles": [b.title for b in result["added"]],
        "linked_titles": [b.title for b in result["linked"]],
    }


@router.get("/{series_id}/quality-overrides")
def get_series_quality_overrides(
    series_id: int, session: Session = Depends(get_session)
) -> dict:
    series = session.get(Series, series_id)
    if series is None:
        raise HTTPException(status_code=404, detail="series not found")
    if not series.quality_overrides:
        return {}
    try:
        return json.loads(series.quality_overrides)
    except json.JSONDecodeError:
        return {}


@router.put("/{series_id}/quality-overrides/{format_kind}")
def set_series_quality_override(
    series_id: int,
    format_kind: str,
    profile: QualityProfile,
    session: Session = Depends(get_session),
) -> dict:
    """Per-series profile takes precedence over per-author and global.
    Useful when one comic series has different quality preferences
    than the author's other work."""
    if format_kind not in {"ebook", "audiobook", "comic", "magazine", "manga"}:
        raise HTTPException(status_code=400, detail="unknown format_kind")
    series = session.get(Series, series_id)
    if series is None:
        raise HTTPException(status_code=404, detail="series not found")
    series.quality_overrides = set_override(
        series.quality_overrides, format_kind, profile
    )
    session.commit()
    return {"saved": True, "format_kind": format_kind}


@router.delete("/{series_id}/quality-overrides/{format_kind}")
def delete_series_quality_override(
    series_id: int,
    format_kind: str,
    session: Session = Depends(get_session),
) -> dict:
    series = session.get(Series, series_id)
    if series is None:
        raise HTTPException(status_code=404, detail="series not found")
    series.quality_overrides = set_override(
        series.quality_overrides, format_kind, None
    )
    session.commit()
    return {"deleted": True, "format_kind": format_kind}
