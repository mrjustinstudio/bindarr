"""The Magazines tab: issues (each one book) and magazine titles, whose dated
issues are found in the indexers (services/magazines.py). Request apps
(Requestarr) use POST /titles and POST /titles/{id}/issues."""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_session
from ..indexers import Release
from ..models import Book, MediaFormat, Series
from ..services import book_status, import_lists, magazines, serial_names
from . import _library
from ._library import BookOut, BookUpdate, CandidateIn, GrabIn
from ..services import library_folders


router = APIRouter()


class TitleOut(BaseModel):
    id: int
    library_folder_id: int | None = None
    name: str
    publisher: str | None
    cover_url: str | None
    description: str | None
    monitored: bool
    # "all": every new issue is wanted; "none": found issues are listed only.
    monitor_new: str
    monitor_since: str | None
    issues: int
    wanted: int
    have: int
    latest_issue: str | None
    last_refreshed_at: datetime | None
    items: list[BookOut] | None = None


class TitleIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    publisher: str | None = Field(default=None, max_length=255)
    monitor_new: str = Field(default="all", pattern="^(all|none)$")
    cover_url: str | None = Field(default=None, max_length=1024)
    description: str | None = None
    # Look for issues right away (needs Prowlarr).
    search_now: bool = True
    # Several library folders: where this one's new files go (None or 0
    # clears the choice; services/library_folders.target_for).
    library_folder_id: int | None = None



class TitleUpdate(BaseModel):
    # Several library folders: where this one's new files go (None or 0
    # clears the choice; services/library_folders.target_for).
    library_folder_id: int | None = None

    name: str | None = Field(default=None, min_length=1, max_length=255)
    monitored: bool = Field(default=None)  # not sent = unchanged; null is refused (422)
    monitor_new: str | None = Field(default=None, pattern="^(all|none)$")
    cover_url: str | None = Field(default=None, max_length=1024)


class IssueIn(BaseModel):
    """One issue to want: "2027-01" (a monthly) or "2027-01-03" (a weekly)."""

    date: str = Field(pattern=r"^\d{4}-\d{2}(-\d{2})?$")
    monitored: bool = True


def _has(book: Book) -> bool:
    return any(e.format == MediaFormat.MAGAZINE and e.file_path for e in book.editions)


def _title_or_404(session: Session, title_id: int) -> Series:
    series = session.get(Series, title_id)
    if series is None or not magazines.is_magazine(series):
        raise HTTPException(status_code=404, detail="magazine not found")
    return series


def title_out(session: Session, series: Series, with_items: bool = False) -> TitleOut:
    books = session.query(Book).filter(Book.series_id == series.id).all()
    dated = [(magazines.issue_of(b), b) for b in books]
    dated.sort(key=lambda x: (x[0].day if x[0] else datetime.min.date()), reverse=True)
    publisher = series.author.name if series.author and series.author.name != series.name else None
    out = TitleOut(
        id=series.id,
        library_folder_id=series.library_folder_id,
        name=series.name,
        publisher=publisher,
        cover_url=series.cover_url,
        description=series.description,
        monitored=series.monitored,
        monitor_new=series.monitor_new or "all",
        monitor_since=series.monitor_since.isoformat() if series.monitor_since else None,
        issues=len(books),
        wanted=sum(1 for b in books if b.monitored and not _has(b)),
        have=sum(1 for b in books if _has(b)),
        latest_issue=next((i.key for i, _ in dated if i), None),
        last_refreshed_at=series.last_refreshed_at,
    )
    if with_items:
        out.items = [_library.to_out(b) for _, b in dated]
    return out


# ---- Titles (declared before /{book_id}) ------------------------------------


@router.get("/titles", response_model=list[TitleOut])
def list_titles(session: Session = Depends(get_session)) -> list[TitleOut]:
    rows = session.query(Series).filter(Series.kind == magazines.KIND).order_by(Series.name).all()
    return [title_out(session, s) for s in rows]


@router.post("/titles", response_model=TitleOut)
async def add_title(payload: TitleIn, session: Session = Depends(get_session)) -> TitleOut:
    """Add a magazine by name. With `search_now`, the indexers are searched
    for its issues straight away; the discovery sweep keeps looking."""
    choice = payload.model_dump(exclude_unset=True)
    library_folders.check_writable(session, choice.get("library_folder_id"))  # 400 before adding
    existing = magazines.find_title(session, payload.name)
    if existing is not None:
        if "library_folder_id" in choice:
            library_folders.set_choice(session, existing, choice)
            session.commit()
        return title_out(session, existing)
    try:
        series = magazines.add_title(
            session, payload.name, payload.publisher, payload.monitor_new,
            payload.cover_url, payload.description,
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    library_folders.set_choice(session, series, choice)
    session.commit()
    if payload.search_now:
        await magazines.refresh(session, series)
    return title_out(session, series)


@router.get("/titles/{title_id}", response_model=TitleOut)
def get_title(title_id: int, session: Session = Depends(get_session)) -> TitleOut:
    return title_out(session, _title_or_404(session, title_id), with_items=True)


@router.patch("/titles/{title_id}", response_model=TitleOut)
def update_title(title_id: int, payload: TitleUpdate, session: Session = Depends(get_session)) -> TitleOut:
    series = _title_or_404(session, title_id)
    data = payload.model_dump(exclude_unset=True)
    library_folders.set_choice(session, series, data)
    if data.get("name"):
        series.name = data["name"].strip()
    if "monitored" in data:
        series.monitored = bool(data["monitored"])
    if data.get("monitor_new"):
        series.monitor_new = data["monitor_new"]
    if "cover_url" in data:
        series.cover_url = (data["cover_url"] or "").strip() or None
    session.commit()
    return title_out(session, series)


@router.post("/titles/{title_id}/refresh")
async def refresh_title(title_id: int, session: Session = Depends(get_session)) -> dict:
    """Search the indexers for the title's issues now."""
    series = _title_or_404(session, title_id)
    result = await magazines.refresh(session, series)
    if result.get("skipped"):
        raise HTTPException(status_code=400, detail=result["skipped"])
    return {"added": len(result["added"]), "title": title_out(session, series, with_items=True).model_dump()}


@router.post("/titles/{title_id}/issues", response_model=BookOut)
def want_issue(title_id: int, payload: IssueIn, session: Session = Depends(get_session)) -> BookOut:
    """Want one issue by its date (made if it isn't listed yet)."""
    series = _title_or_404(session, title_id)
    issue = serial_names.parse_issue_key(payload.date)
    if issue is None:
        raise HTTPException(status_code=422, detail="not a date")
    book, _ = magazines.add_issue(session, series, issue, payload.monitored)
    book.monitored = payload.monitored
    book_status.recompute(session, book)
    session.commit()
    session.refresh(book)
    return _library.to_out(book)


@router.post("/titles/{title_id}/search")
async def search_title(title_id: int, session: Session = Depends(get_session)) -> dict:
    """Search now for every wanted issue the title doesn't have."""
    from ..services.grab_sweep import grab_for_books

    series = _title_or_404(session, title_id)
    ids = [b.id for b in session.query(Book).filter(Book.series_id == series.id).all() if b.monitored and not _has(b)]
    return await grab_for_books(ids)


@router.delete("/titles/{title_id}", status_code=204)
def delete_title(title_id: int, session: Session = Depends(get_session)) -> None:
    """Remove the title. Issues with a file stay in the library; the others
    are removed."""
    series = _title_or_404(session, title_id)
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


# ---- Issues --------------------------------------------------------------


@router.get("", response_model=list[BookOut])
def list_magazines(
    response: Response,
    lq: _library.ListQuery = Depends(_library.list_query),
    session: Session = Depends(get_session),
) -> list[BookOut]:
    """Books wanting this format. With `limit`, one page in the toolbar's
    filter and sort; X-Total-Count and X-Filtered-Count say how many in all."""
    return _library.list_response(session, "magazine", lq, response)


@router.get("/ids", response_model=list[int])
def list_magazines_ids(
    lq: _library.ListQuery = Depends(_library.list_query),
    session: Session = Depends(get_session),
) -> list[int]:
    """Every id the filter keeps, for the bulk buttons (no page)."""
    return _library.filtered_ids(session, "magazine", lq)


@router.post("", response_model=BookOut)
def add_magazine(payload: CandidateIn, session: Session = Depends(get_session)) -> BookOut:
    return _library.to_out(_library.add_book(session, "magazine", payload))


@router.get("/{book_id}", response_model=BookOut)
def get_magazine(book_id: int, session: Session = Depends(get_session)) -> BookOut:
    return _library.to_out(_library.get_book(session, book_id))


@router.patch("/{book_id}", response_model=BookOut)
def update_magazine(
    book_id: int, payload: BookUpdate, session: Session = Depends(get_session)
) -> BookOut:
    return _library.to_out(_library.update_book(session, book_id, payload))


@router.delete("/{book_id}", status_code=204)
def delete_magazine(book_id: int, session: Session = Depends(get_session)) -> None:
    _library.delete_book(session, book_id, "magazine")


@router.get("/{book_id}/releases", response_model=list[Release])
async def search_magazine_releases(
    book_id: int, session: Session = Depends(get_session)
) -> list[Release]:
    return await _library.search_releases(session, book_id, "magazine")


@router.post("/{book_id}/grab")
async def grab_magazine_release(
    book_id: int, payload: GrabIn, session: Session = Depends(get_session)
) -> dict:
    return await _library.grab_release(session, book_id, "magazine", payload)
