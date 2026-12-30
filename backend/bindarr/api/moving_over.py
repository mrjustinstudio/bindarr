"""Settings → Moving over: bring a Readarr's authors, books, files, quality
choice and root folders into Bindarr (services/readarr_import.py). Admin
only. Readarr is only read; its API key is used for the reading and never
saved."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import users
from ..db import get_session
from ..security import who
from ..services import readarr_import as ri

router = APIRouter()

SQLITE_MAGIC = b"SQLite format 3\x00"


class ConnectIn(BaseModel):
    url: str = Field(min_length=3, max_length=512)
    api_key: str = Field(min_length=1, max_length=128)


class OptionsIn(BaseModel):
    kind: str = Field("ebook", pattern="^(ebook|audiobook)$")
    path_from: str = Field("", max_length=1024)
    path_to: str = Field("", max_length=1024)
    profile_id: int | None = None
    hold_searches: bool = True
    folders: bool = True


def _busy(e: ri.ReadarrError) -> HTTPException:
    return HTTPException(status_code=409, detail=str(e))


@router.get("/moving-over/readarr")
def readarr_state(session: Session = Depends(get_session)) -> dict:
    return {**ri.current(), "held": ri.held_count(session)}


@router.post("/moving-over/readarr/connect", status_code=202)
def readarr_connect(payload: ConnectIn) -> dict:
    url, key = payload.url, payload.api_key
    try:
        ri.start_read(lambda progress: ri.from_api(url, key, progress))
    except ri.ReadarrError as e:
        raise _busy(e) from e
    return ri.current()


@router.post("/moving-over/readarr/file", status_code=202, max_body_size=ri.MAX_UPLOAD + 1024 * 1024)
async def readarr_file(file: UploadFile) -> dict:
    head = await file.read(len(SQLITE_MAGIC))
    if head != SQLITE_MAGIC:
        raise HTTPException(status_code=400, detail="That file isn't a Readarr database (readarr.db).")
    path = ri.upload_dir() / f"readarr-{uuid.uuid4().hex}.db"
    size = len(head)
    try:
        with path.open("wb") as out:
            out.write(head)
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > ri.MAX_UPLOAD:
                    raise HTTPException(status_code=413, detail="That file is bigger than a Readarr database gets (2 GB).")
                out.write(chunk)
    except BaseException:
        path.unlink(missing_ok=True)
        raise

    def reader(progress):
        try:
            return ri.from_db(path)
        finally:
            path.unlink(missing_ok=True)

    try:
        ri.start_read(reader)
    except ri.ReadarrError as e:
        path.unlink(missing_ok=True)
        raise _busy(e) from e
    return ri.current()


@router.post("/moving-over/readarr/preview")
def readarr_preview(payload: OptionsIn) -> dict:
    try:
        ri.preview(ri.Options(**payload.model_dump()))
    except ri.ReadarrError as e:
        raise _busy(e) from e
    return ri.current()


@router.post("/moving-over/readarr/confirm", status_code=202)
def readarr_confirm(payload: OptionsIn, request: Request, session: Session = Depends(get_session)) -> dict:
    try:
        ri.start_apply(ri.Options(**payload.model_dump()))
    except ri.ReadarrError as e:
        raise _busy(e) from e
    users.record(session, who(request), "moved books over from", "Readarr",
                 "searches on hold" if payload.hold_searches else "searches allowed")
    session.commit()
    return ri.current()


@router.get("/moving-over/readarr/left-out.csv")
def readarr_left_out() -> PlainTextResponse:
    text = ri.last_left_out_csv()
    if text is None:
        raise HTTPException(status_code=404, detail="There's no import to list yet.")
    return PlainTextResponse(text, media_type="text/csv", headers={
        "Content-Disposition": 'attachment; filename="readarr-not-brought.csv"'})


@router.post("/moving-over/readarr/release-hold")
def readarr_release_hold(request: Request, session: Session = Depends(get_session)) -> dict:
    n = ri.release_hold(session)
    users.record(session, who(request), "let Bindarr search for the books from", "Readarr", f"{n} books")
    session.commit()
    return {"released": n}


@router.post("/moving-over/readarr/reset")
def readarr_reset() -> dict:
    try:
        ri.reset()
    except ri.ReadarrError as e:
        raise _busy(e) from e
    return ri.current()
