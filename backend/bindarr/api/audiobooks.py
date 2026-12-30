from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from ..db import get_session
from ..indexers import Release
from . import _library
from ._library import BookOut, BookUpdate, CandidateIn, GrabIn

router = APIRouter()


@router.get("", response_model=list[BookOut])
def list_audiobooks(
    response: Response,
    lq: _library.ListQuery = Depends(_library.list_query),
    session: Session = Depends(get_session),
) -> list[BookOut]:
    """Books wanting this format. With `limit`, one page in the toolbar's
    filter and sort; X-Total-Count and X-Filtered-Count say how many in all."""
    return _library.list_response(session, "audiobook", lq, response)


@router.get("/ids", response_model=list[int])
def list_audiobooks_ids(
    lq: _library.ListQuery = Depends(_library.list_query),
    session: Session = Depends(get_session),
) -> list[int]:
    """Every id the filter keeps, for the bulk buttons (no page)."""
    return _library.filtered_ids(session, "audiobook", lq)


@router.post("", response_model=BookOut)
def add_audiobook(payload: CandidateIn, session: Session = Depends(get_session)) -> BookOut:
    return _library.to_out(_library.add_book(session, "audiobook", payload))


@router.get("/{book_id}", response_model=BookOut)
def get_audiobook(book_id: int, session: Session = Depends(get_session)) -> BookOut:
    return _library.one_out(session, book_id)


@router.patch("/{book_id}", response_model=BookOut)
def update_audiobook(
    book_id: int, payload: BookUpdate, session: Session = Depends(get_session)
) -> BookOut:
    return _library.to_out(_library.update_book(session, book_id, payload))


@router.delete("/{book_id}", status_code=204)
def delete_audiobook(book_id: int, session: Session = Depends(get_session)) -> None:
    _library.delete_book(session, book_id, "audiobook")


@router.get("/{book_id}/releases", response_model=list[Release])
async def search_audiobook_releases(
    book_id: int, session: Session = Depends(get_session)
) -> list[Release]:
    return await _library.search_releases(session, book_id, "audiobook")


@router.post("/{book_id}/grab")
async def grab_audiobook_release(
    book_id: int, payload: GrabIn, session: Session = Depends(get_session)
) -> dict:
    return await _library.grab_release(session, book_id, "audiobook", payload)
