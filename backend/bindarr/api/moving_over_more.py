"""Settings → Moving over, the other four: LazyLibrarian, Mylar3, Kapowarr
(their API, or an uploaded copy of their database) and Calibre (a library
folder Bindarr can see). Admin only. Each app is only read; an API key is
used for the reading and never saved. services/moving_over/ does the work."""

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
from ..services.moving_over import calibre, jobs, safety
from ..services.moving_over.core import Options
from ..words import tr

router = APIRouter()

SQLITE_MAGIC = b"SQLite format 3\x00"
APPS = "lazylibrarian|mylar|kapowarr|calibre"
WEB_APPS = ("lazylibrarian", "mylar", "kapowarr")
DB_NAMES = {"lazylibrarian": "lazylibrarian.db", "mylar": "mylar.db", "kapowarr": "Kapowarr.db"}


class ConnectIn(BaseModel):
    url: str = Field(min_length=3, max_length=512)
    api_key: str = Field(min_length=1, max_length=128)


class FolderIn(BaseModel):
    path: str = Field(min_length=1, max_length=1024)


class OptionsIn(BaseModel):
    path_from: str = Field("", max_length=1024)
    path_to: str = Field("", max_length=1024)
    hold_searches: bool = True
    folders: bool = True
    follow_authors: bool = True


def _app(app: str) -> str:
    if app not in jobs.READERS:
        raise HTTPException(status_code=404, detail=tr("Bindarr can't move over from that app."))
    return app


def _no(e: safety.SourceError) -> HTTPException:
    return HTTPException(status_code=409, detail=str(e))


def _options(app: str, payload: OptionsIn) -> Options:
    o = Options(**payload.model_dump())
    if app == "calibre":
        o.read_only_folders = True
    return o


@router.get("/moving-over/{app}")
def state(app: str, session: Session = Depends(get_session)) -> dict:
    app = _app(app)
    return {**jobs.current(app), "held": jobs.held_count(session, app)}


@router.post("/moving-over/{app}/connect", status_code=202)
def connect(app: str, payload: ConnectIn) -> dict:
    app = _app(app)
    if app not in WEB_APPS:
        raise HTTPException(status_code=404, detail=tr("Calibre is read from its library folder."))
    url, key, reader = payload.url, payload.api_key, jobs.READERS[app]
    try:
        jobs.start_read(app, lambda progress: reader.from_api(url, key, progress))
    except safety.SourceError as e:
        raise _no(e) from e
    return jobs.current(app)


@router.post("/moving-over/{app}/file", status_code=202, max_body_size=ri.MAX_UPLOAD + 1024 * 1024)
async def upload(app: str, file: UploadFile) -> dict:
    app = _app(app)
    if app not in WEB_APPS:
        raise HTTPException(status_code=404, detail=tr("Calibre is read from its library folder."))
    name = DB_NAMES[app]
    head = await file.read(len(SQLITE_MAGIC))
    if head != SQLITE_MAGIC:
        raise HTTPException(status_code=400, detail=tr("That file isn't a {app} database ({name}).",
                                                       app=jobs.READERS[app].APP, name=name))
    path = jobs.upload_path(app, uuid.uuid4().hex)
    size = len(head)
    try:
        with path.open("wb") as out:
            out.write(head)
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > ri.MAX_UPLOAD:
                    raise HTTPException(status_code=413, detail=tr("That file is bigger than Bindarr takes (2 GB)."))
                out.write(chunk)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    reader = jobs.READERS[app]

    def read(progress):
        try:
            safety.check(path, reader.APP)  # a half-uploaded copy never reaches the preview
            return reader.from_db(path)
        finally:
            path.unlink(missing_ok=True)

    try:
        jobs.start_read(app, read)
    except safety.SourceError as e:
        path.unlink(missing_ok=True)
        raise _no(e) from e
    return jobs.current(app)


@router.post("/moving-over/calibre/folder", status_code=202)
def calibre_folder(payload: FolderIn) -> dict:
    folder = payload.path.strip()
    work = ri.upload_dir()
    try:
        jobs.start_read("calibre", lambda progress: calibre.from_library(folder, work))
    except safety.SourceError as e:
        raise _no(e) from e
    return jobs.current("calibre")


@router.post("/moving-over/{app}/preview")
def preview(app: str, payload: OptionsIn) -> dict:
    app = _app(app)
    try:
        jobs.preview(app, _options(app, payload))
    except safety.SourceError as e:
        raise _no(e) from e
    return jobs.current(app)


@router.post("/moving-over/{app}/confirm", status_code=202)
def confirm(app: str, payload: OptionsIn, request: Request, session: Session = Depends(get_session)) -> dict:
    app = _app(app)
    try:
        jobs.start_apply(app, _options(app, payload))
    except safety.SourceError as e:
        raise _no(e) from e
    users.record(session, who(request), "moved books over from", jobs.READERS[app].APP,
                 "searches on hold" if payload.hold_searches else "searches allowed")
    session.commit()
    return jobs.current(app)


@router.get("/moving-over/{app}/left-out.csv")
def left_out(app: str) -> PlainTextResponse:
    app = _app(app)
    text = jobs.left_out_csv(app)
    if text is None:
        raise HTTPException(status_code=404, detail=tr("There's no import to list yet."))
    return PlainTextResponse(text, media_type="text/csv", headers={
        "Content-Disposition": f'attachment; filename="{app}-not-brought.csv"'})


@router.post("/moving-over/{app}/release-hold")
def release_hold(app: str, request: Request, session: Session = Depends(get_session)) -> dict:
    app = _app(app)
    n = jobs.release_hold(session, app)
    users.record(session, who(request), "let Bindarr search for the books from", jobs.READERS[app].APP, f"{n} books")
    session.commit()
    return {"released": n}


@router.post("/moving-over/{app}/reset")
def reset(app: str) -> dict:
    app = _app(app)
    try:
        jobs.reset(app)
    except safety.SourceError as e:
        raise _no(e) from e
    return jobs.current(app)
