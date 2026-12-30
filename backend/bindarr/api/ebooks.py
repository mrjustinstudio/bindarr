from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session

from ..db import get_session
from ..indexers import Release
from ..models import Book, MediaFormat
from ..services.rescan import rescan_book
from . import _library
from ._library import BookOut, BookUpdate, CandidateIn, GrabIn

router = APIRouter()


@router.get("", response_model=list[BookOut])
def list_ebooks(
    response: Response,
    lq: _library.ListQuery = Depends(_library.list_query),
    session: Session = Depends(get_session),
) -> list[BookOut]:
    """Books wanting this format. With `limit`, one page in the toolbar's
    filter and sort; X-Total-Count and X-Filtered-Count say how many in all."""
    return _library.list_response(session, "ebook", lq, response)


@router.get("/ids", response_model=list[int])
def list_ebooks_ids(
    lq: _library.ListQuery = Depends(_library.list_query),
    session: Session = Depends(get_session),
) -> list[int]:
    """Every id the filter keeps, for the bulk buttons (no page)."""
    return _library.filtered_ids(session, "ebook", lq)


@router.post("", response_model=BookOut)
def add_ebook(payload: CandidateIn, session: Session = Depends(get_session)) -> BookOut:
    return _library.to_out(_library.add_book(session, "ebook", payload))


# Static path must be declared before /{book_id} so it doesn't get matched
# as a (non-numeric) book_id.
@router.get("/formats")
def supported_formats() -> dict:
    return {
        "active": [
            MediaFormat.EBOOK.value,
            MediaFormat.AUDIOBOOK.value,
            MediaFormat.COMIC.value,
            MediaFormat.MAGAZINE.value,
            MediaFormat.MANGA.value,
        ],
        "planned": [],
    }


@router.get("/{book_id}", response_model=BookOut)
def get_ebook(book_id: int, session: Session = Depends(get_session)) -> BookOut:
    return _library.one_out(session, book_id)


@router.patch("/{book_id}", response_model=BookOut)
def update_ebook(
    book_id: int, payload: BookUpdate, session: Session = Depends(get_session)
) -> BookOut:
    return _library.to_out(_library.update_book(session, book_id, payload))


@router.delete("/{book_id}", status_code=204)
def delete_ebook(book_id: int, session: Session = Depends(get_session)) -> None:
    _library.delete_book(session, book_id, "ebook")


@router.get("/{book_id}/releases", response_model=list[Release])
async def search_ebook_releases(
    book_id: int, session: Session = Depends(get_session)
) -> list[Release]:
    return await _library.search_releases(session, book_id, "ebook")


@router.post("/{book_id}/grab")
async def grab_ebook_release(
    book_id: int, payload: GrabIn, session: Session = Depends(get_session)
) -> dict:
    return await _library.grab_release(session, book_id, "ebook", payload)


@router.post("/{book_id}/rescan", response_model=BookOut)
async def rescan_book_metadata(
    book_id: int,
    force: bool = False,
    session: Session = Depends(get_session),
) -> BookOut:
    """Re-fetch metadata from this book's originating provider.

    Format-agnostic — the route lives under /ebooks for consistency with the
    other per-book operations. Updates fillable fields (cover, description,
    published_date, isbn13). `force=true` overwrites existing values too.
    """
    book = session.get(Book, book_id)
    if book is None:
        raise HTTPException(status_code=404, detail="book not found")
    await rescan_book(session, book, force=force)
    session.refresh(book)
    return _library.to_out(book)
