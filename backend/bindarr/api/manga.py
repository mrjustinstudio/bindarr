"""The Manga tab and its series: AniList search, a manga's volumes (and
loose chapters) as wanted items. Request apps (Requestarr) use /lookup and
POST /series."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_session
from ..indexers import Release
from ..metadata import search_metadata
from ..models import Book, Series
from ..services import book_status, import_lists, manga
from . import _library
from ._library import BookOut, BookUpdate, CandidateIn, GrabIn
from ..services import library_folders


router = APIRouter()


class MangaSeriesOut(BaseModel):
    id: int
    library_folder_id: int | None = None
    name: str
    author_id: int
    author: str
    anilist_id: str | None
    mangadex_id: str | None
    cover_url: str | None
    description: str | None
    alt_names: list[str]
    monitored: bool
    # "all": new volumes are wanted; "none": listed unwanted.
    monitor_new: str
    include_chapters: bool
    volumes: int
    chapters: int
    wanted: int
    have: int
    last_refreshed_at: datetime | None
    items: list[BookOut] | None = None


class MangaAdd(CandidateIn):
    """An AniList result (from /lookup or /api/search?format=manga), with
    which of its volumes to want: all, only ones that come out from now on
    ("future"), or none."""

    monitor: str = "all"
    include_chapters: bool = False


class MangaUpdate(BaseModel):
    # Several library folders: where this one's new files go (None or 0
    # clears the choice; services/library_folders.target_for).
    library_folder_id: int | None = None
    monitored: bool = Field(default=None)  # not sent = unchanged; null is refused (422)
    monitor_new: str | None = Field(default=None, pattern="^(all|none)$")
    include_chapters: bool = Field(default=None)  # not sent = unchanged; null is refused (422)


class VolumesIn(BaseModel):
    """List volumes 1..up_to by hand (a manga neither AniList nor MangaDex
    counts yet)."""

    up_to: int = Field(ge=1, le=manga.MAX_ITEMS)
    monitored: bool = True


def _series_or_404(session: Session, series_id: int) -> Series:
    series = session.get(Series, series_id)
    if series is None or not manga.is_manga(series):
        raise HTTPException(status_code=404, detail="manga not found")
    return series


def series_out(session: Session, series: Series, with_items: bool = False) -> MangaSeriesOut:
    books = session.query(Book).filter(Book.series_id == series.id).all()
    vols = chs = wanted = have = 0
    for b in books:
        it = manga.item_of(b)
        if it and it[0] == "v":
            vols += 1
        elif it:
            chs += 1
        if manga.has_file(b):
            have += 1
        elif b.monitored and b.want_manga:
            wanted += 1
    out = MangaSeriesOut(
        id=series.id,
        library_folder_id=series.library_folder_id,
        name=series.name,
        author_id=series.author_id,
        author=series.author.name if series.author else "Unknown Author",
        anilist_id=series.foreign_id,
        mangadex_id=series.mangadex_id,
        cover_url=series.cover_url,
        description=series.description,
        alt_names=manga.names(series)[1:],
        monitored=series.monitored,
        monitor_new=series.monitor_new or "all",
        include_chapters=bool(series.include_chapters),
        volumes=vols,
        chapters=chs,
        wanted=wanted,
        have=have,
        last_refreshed_at=series.last_refreshed_at,
    )
    if with_items:
        def key(b: Book):
            it = manga.item_of(b) or ("z", 0.0)
            return (it[0] != "v", it[1], b.title)

        out.items = [_library.to_out(b) for b in sorted(books, key=key)]
    return out


async def _add(session: Session, payload: MangaAdd) -> Series:
    if payload.provider != manga.PROVIDER:
        raise HTTPException(status_code=422, detail="manga are added from AniList results (provider anilist)")
    try:
        series, _ = await manga.add_series(session, payload, payload.monitor, payload.include_chapters)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return series


# ---- Series (declared before /{book_id}) --------------------------------


@router.get("/lookup")
async def lookup(q: str = Query(..., min_length=2, max_length=200), session: Session = Depends(get_session)) -> dict:
    """AniList search for request apps: each result with `library`, the
    Bindarr manga it already is (id, wanted, have), or null."""
    results = await search_metadata(q, format_kind="manga")
    out = []
    for r in results:
        item = r.model_dump()
        series = manga.find_series(session, r.foreign_id)
        if series is not None:
            s = series_out(session, series)
            item["library"] = {"series_id": s.id, "monitor_new": s.monitor_new, "wanted": s.wanted, "have": s.have, "volumes": s.volumes}
        else:
            item["library"] = None
        out.append(item)
    return {"query": q, "results": out}


@router.get("/series", response_model=list[MangaSeriesOut])
def list_series(session: Session = Depends(get_session)) -> list[MangaSeriesOut]:
    rows = session.query(Series).filter(Series.kind == manga.KIND).order_by(Series.name).all()
    return [series_out(session, s) for s in rows]


@router.post("/series", response_model=MangaSeriesOut)
async def add_series(payload: MangaAdd, session: Session = Depends(get_session)) -> MangaSeriesOut:
    choice = payload.model_dump(exclude_unset=True)
    library_folders.check_writable(session, choice.get("library_folder_id"))  # 400 before adding
    series = await _add(session, payload)
    if "library_folder_id" in choice:
        library_folders.set_choice(session, series, choice)
        session.commit()
    return series_out(session, series)


@router.get("/series/{series_id}", response_model=MangaSeriesOut)
def get_series(series_id: int, session: Session = Depends(get_session)) -> MangaSeriesOut:
    return series_out(session, _series_or_404(session, series_id), with_items=True)


@router.patch("/series/{series_id}", response_model=MangaSeriesOut)
def update_series(series_id: int, payload: MangaUpdate, session: Session = Depends(get_session)) -> MangaSeriesOut:
    series = _series_or_404(session, series_id)
    data = payload.model_dump(exclude_unset=True)
    library_folders.set_choice(session, series, data)
    if "monitored" in data:
        series.monitored = bool(data["monitored"])
    if data.get("monitor_new"):
        series.monitor_new = data["monitor_new"]
    if "include_chapters" in data:
        series.include_chapters = bool(data["include_chapters"])
    session.commit()
    return series_out(session, series)


@router.post("/series/{series_id}/refresh", response_model=MangaSeriesOut)
async def refresh_series(series_id: int, session: Session = Depends(get_session)) -> MangaSeriesOut:
    series = _series_or_404(session, series_id)
    await manga.refresh(session, series)
    return series_out(session, series, with_items=True)


@router.post("/series/{series_id}/volumes", response_model=MangaSeriesOut)
def add_volumes(series_id: int, payload: VolumesIn, session: Session = Depends(get_session)) -> MangaSeriesOut:
    series = _series_or_404(session, series_id)
    manga.add_items(session, series, [float(n) for n in range(1, payload.up_to + 1)], [], payload.monitored)
    session.commit()
    return series_out(session, series, with_items=True)


@router.post("/series/{series_id}/search")
async def search_series(series_id: int, session: Session = Depends(get_session)) -> dict:
    """Search now for every wanted volume the series doesn't have."""
    from ..services.grab_sweep import grab_for_books

    series = _series_or_404(session, series_id)
    ids = [
        b.id for b in session.query(Book).filter(Book.series_id == series.id).all()
        if b.monitored and b.want_manga and not manga.has_file(b)
    ]
    return await grab_for_books(ids)


@router.delete("/series/{series_id}", status_code=204)
def delete_series(series_id: int, session: Session = Depends(get_session)) -> None:
    """Remove the manga. Volumes with a file stay in the library (no longer
    in a series); the others are removed."""
    series = _series_or_404(session, series_id)
    books = session.query(Book).filter(Book.series_id == series.id).all()
    gone = [b.id for b in books if not any(e.file_path for e in b.editions)]
    if gone:
        import_lists.exclude_books(session, gone)
    for b in books:
        if b.id in gone:
            session.delete(b)
        else:
            b.series_id = None
            book_status.recompute(session, b)
    session.delete(series)
    session.commit()


# ---- Items: the library view ---------------------------------------------


@router.get("", response_model=list[BookOut])
def list_manga(
    response: Response,
    lq: _library.ListQuery = Depends(_library.list_query),
    session: Session = Depends(get_session),
) -> list[BookOut]:
    """Books wanting this format. With `limit`, one page in the toolbar's
    filter and sort; X-Total-Count and X-Filtered-Count say how many in all."""
    return _library.list_response(session, "manga", lq, response)


@router.get("/ids", response_model=list[int])
def list_manga_ids(
    lq: _library.ListQuery = Depends(_library.list_query),
    session: Session = Depends(get_session),
) -> list[int]:
    """Every id the filter keeps, for the bulk buttons (no page)."""
    return _library.filtered_ids(session, "manga", lq)


@router.post("", response_model=MangaSeriesOut)
async def add_manga(payload: MangaAdd, session: Session = Depends(get_session)) -> MangaSeriesOut:
    """Adding a search result adds the whole manga (as POST /series)."""
    series = await _add(session, payload)
    return series_out(session, series)


@router.get("/{book_id}", response_model=BookOut)
def get_item(book_id: int, session: Session = Depends(get_session)) -> BookOut:
    return _library.one_out(session, book_id)


@router.patch("/{book_id}", response_model=BookOut)
def update_item(book_id: int, payload: BookUpdate, session: Session = Depends(get_session)) -> BookOut:
    return _library.to_out(_library.update_book(session, book_id, payload))


@router.delete("/{book_id}", status_code=204)
def delete_item(book_id: int, session: Session = Depends(get_session)) -> None:
    _library.delete_book(session, book_id, "manga")


@router.get("/{book_id}/releases", response_model=list[Release])
async def search_item_releases(book_id: int, session: Session = Depends(get_session)) -> list[Release]:
    return await _library.search_releases(session, book_id, "manga")


@router.post("/{book_id}/grab")
async def grab_item_release(book_id: int, payload: GrabIn, session: Session = Depends(get_session)) -> dict:
    return await _library.grab_release(session, book_id, "manga", payload)

