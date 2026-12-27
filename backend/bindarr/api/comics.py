from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..db import get_session
from ..indexers import Release
from . import _library
from ._library import BookOut, BookUpdate, CandidateIn, GrabIn

router = APIRouter()


@router.get("", response_model=list[BookOut])
def list_comics(session: Session = Depends(get_session)) -> list[BookOut]:
    return [_library.to_out(b) for b in _library.list_books(session, "comic")]


@router.post("", response_model=BookOut)
def add_comic(payload: CandidateIn, session: Session = Depends(get_session)) -> BookOut:
    return _library.to_out(_library.add_book(session, "comic", payload))


@router.get("/{book_id}", response_model=BookOut)
def get_comic(book_id: int, session: Session = Depends(get_session)) -> BookOut:
    return _library.to_out(_library.get_book(session, book_id))


@router.patch("/{book_id}", response_model=BookOut)
def update_comic(
    book_id: int, payload: BookUpdate, session: Session = Depends(get_session)
) -> BookOut:
    return _library.to_out(_library.update_book(session, book_id, payload))


@router.delete("/{book_id}", status_code=204)
def delete_comic(book_id: int, session: Session = Depends(get_session)) -> None:
    _library.delete_book(session, book_id, "comic")


@router.get("/{book_id}/releases", response_model=list[Release])
async def search_comic_releases(
    book_id: int, session: Session = Depends(get_session)
) -> list[Release]:
    return await _library.search_releases(session, book_id, "comic")


@router.post("/{book_id}/grab")
async def grab_comic_release(
    book_id: int, payload: GrabIn, session: Session = Depends(get_session)
) -> dict:
    return await _library.grab_release(session, book_id, "comic", payload)
