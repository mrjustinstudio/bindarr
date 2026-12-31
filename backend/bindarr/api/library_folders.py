"""Settings > Library folders: the folders that hold books (Radarr's root folders).

GET    /api/library-folders           every folder; a User gets id, name, online
POST   /api/library-folders           add one {name, path, read_only}
PATCH  /api/library-folders/{id}      rename, change the path or read-only
DELETE /api/library-folders/{id}      remove one no book uses
PUT    /api/library-folders/defaults  {"ebook": 2, ...}: where each kind goes
/api/library-folders/{id}/scan...     scan a folder in place (admin only;
                                      services/folder_scan.py)

Folder 1 is the install's own folder (BINDARR_LIBRARY_DIR): it can be renamed
but not moved, made read-only or removed. Nothing here moves, renames or
deletes a file. See services/library_folders.py.
"""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import update
from sqlalchemy.orm import Session

from .. import runtime_config, users
from ..db import get_session
from ..models import Author, Book, LibraryFolder, ScanItem, Series
from ..security import who
from ..services import folder_scan
from ..services import library_folders as lf
from ..services.library_folders import FolderError
from ..words import tr

router = APIRouter()


class FolderIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    path: str = Field(min_length=1, max_length=1024)
    read_only: bool = False


class FolderUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    path: str | None = Field(default=None, min_length=1, max_length=1024)
    read_only: bool | None = None


def _folder(session: Session, folder_id: int) -> LibraryFolder:
    f = session.get(LibraryFolder, folder_id)
    if f is None:
        raise FolderError(tr("There's no library folder {folder_id}.", folder_id=folder_id))
    return f


def _check_path(session: Session, raw: str, skip_id: int | None = None) -> str:
    """An absolute folder that exists and doesn't overlap another folder."""
    path = Path(raw.strip())
    if not path.is_absolute():
        raise FolderError("Give the whole path, starting from the top (like /books or D:\\Books).")
    # Admin only (Settings > Library folders): choosing any folder on the server is the feature, as in Radarr.
    # codeql[py/path-injection]
    if not path.is_dir():
        raise FolderError(tr("Bindarr can't see a folder at {path}. Check the path and that it's mounted.", path=path))
    mine = os.path.normcase(os.path.abspath(str(path)))
    for other in lf.all_folders(session):
        if other.id == skip_id:
            continue
        theirs = os.path.normcase(os.path.abspath(str(lf.path_of(other))))
        if mine == theirs:
            raise FolderError(tr("That's already the folder “{name}”.", name=other.name))
        if mine.startswith(theirs.rstrip(os.sep) + os.sep) or theirs.startswith(mine.rstrip(os.sep) + os.sep):
            raise FolderError(tr("That folder is inside “{name}”, or holds it. Pick folders that don't overlap.", name=other.name))
    return str(path)


@router.get("/library-folders")
def list_folders(request: Request, session: Session = Depends(get_session)) -> dict:
    admin = who(request).is_admin
    rows = lf.all_folders(session)
    lf.warm(rows)  # every folder at once: a hung share can't slow the list
    folders = [lf.as_dict(f, admin=admin, session=session) for f in rows]
    session.commit()  # folder 1 may have just been made
    out: dict = {"folders": folders}
    if admin:
        out["defaults"] = {k: lf.effective_default(session, k) for k in lf.KINDS}
    return out


@router.post("/library-folders", status_code=201)
def add_folder(payload: FolderIn, request: Request, session: Session = Depends(get_session)) -> dict:
    path = _check_path(session, payload.path)
    f = LibraryFolder(name=payload.name.strip(), path=path, read_only=payload.read_only)
    session.add(f)
    session.flush()
    users.record(session, who(request), "added the library folder", f.name,
                 "read-only" if f.read_only else None)
    session.commit()
    return lf.as_dict(f, admin=True, session=session)


@router.patch("/library-folders/{folder_id}")
def update_folder(folder_id: int, payload: FolderUpdate, request: Request,
                  session: Session = Depends(get_session)) -> dict:
    f = _folder(session, folder_id)
    data = payload.model_dump(exclude_unset=True)
    changes = []
    if data.get("name"):
        f.name = data["name"].strip()
        changes.append("renamed")
    if data.get("path"):
        if f.id == lf.MAIN_ID:
            raise FolderError("This folder's place is set by BINDARR_LIBRARY_DIR. Change it there.")
        if lf.has_files(session, f):
            # Its books' files are recorded at the old path; a new path would
            # leave them in no folder (not covered when it's offline).
            raise FolderError(tr("Books are recorded in “{name}” at its present path, so the path stays. Add the new place as another folder instead.", name=f.name))
        f.path = _check_path(session, data["path"], skip_id=f.id)
        changes.append("moved to a new path")
    if "read_only" in data and data["read_only"] is not None and bool(data["read_only"]) != bool(f.read_only):
        if f.id == lf.MAIN_ID and data["read_only"]:
            raise FolderError("The main library folder can't be read-only: new books need somewhere to go.")
        f.read_only = bool(data["read_only"])
        changes.append("made read-only" if f.read_only else "made writable")
    if changes:
        users.record(session, who(request), "changed the library folder", f.name, ", ".join(changes))
    session.commit()
    return lf.as_dict(f, admin=True, session=session)


@router.delete("/library-folders/{folder_id}", status_code=204)
def delete_folder(folder_id: int, request: Request, session: Session = Depends(get_session)) -> None:
    f = _folder(session, folder_id)
    if f.id == lf.MAIN_ID:
        raise FolderError("The main library folder can't be removed.")
    if lf.has_files(session, f):
        raise FolderError(tr("Books are recorded in “{name}”, so it stays. Its files are never deleted.", name=f.name))
    # Kind defaults first: runtime_config writes on its own connection, so
    # it must run before this session starts writing (SQLite allows one
    # writer at a time).
    for kind in lf.KINDS:
        if lf.default_id(kind) == f.id:
            runtime_config.set_(lf.DEFAULT_KEY.format(kind=kind), "")
    # Choices that pointed here fall back to the next level up.
    for model in (Book, Series, Author):
        session.execute(update(model).where(model.library_folder_id == f.id).values(library_folder_id=None))
    users.record(session, who(request), "removed the library folder", f.name)
    session.delete(f)
    session.commit()


@router.put("/library-folders/defaults")
def set_defaults(payload: dict[str, int | None], request: Request,
                 session: Session = Depends(get_session)) -> dict:
    """Where new files of each kind go when nothing more specific is chosen."""
    # Every kind is checked first, then all are saved in one transaction:
    # one wrong kind or folder saves none of them.
    to_save: dict[str, str] = {}
    for kind, folder_id in payload.items():
        if kind not in lf.KINDS:
            raise FolderError(tr("“{kind}” isn't a kind of book Bindarr knows.", kind=kind))
        f = lf.check_writable(session, folder_id)
        to_save[lf.DEFAULT_KEY.format(kind=kind)] = str(f.id) if f is not None else ""
    runtime_config.set_many(to_save)
    users.record(session, who(request), "changed where new books go")
    session.commit()
    return {"defaults": {k: lf.effective_default(session, k) for k in lf.KINDS}}


# ---- scan a folder in place (services/folder_scan.py) ----------------------------


class ScanPick(BaseModel):
    """Which items: a list of ids, or a whole group by status."""

    ids: list[int] | None = Field(default=None, max_length=5000)
    status: str | None = None


class ConfirmIn(ScanPick):
    # Books the confirm adds start monitored only when asked: by default a
    # big archive starts no searches. Books already in Bindarr keep theirs.
    monitored: bool = False


class AssignIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=5000)
    book_id: int | None = None


def _scan_state(session: Session, folder: LibraryFolder) -> dict:
    j = folder_scan.job(folder.id)
    return {
        "folder": {"id": folder.id, "name": folder.name, "path": str(lf.path_of(folder)),
                   "read_only": bool(folder.read_only)},
        "job": j.public() if j else None,
        "counts": folder_scan.counts(session, folder.id),
    }


@router.get("/library-folders/{folder_id}/scan")
def scan_status(folder_id: int, session: Session = Depends(get_session)) -> dict:
    return _scan_state(session, _folder(session, folder_id))


@router.post("/library-folders/{folder_id}/scan", status_code=202)
def scan_start(folder_id: int, request: Request, session: Session = Depends(get_session)) -> dict:
    f = _folder(session, folder_id)
    try:
        folder_scan.start_scan(f.id)
    except FolderError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    users.record(session, who(request), "scanned the library folder", f.name)
    session.commit()
    return _scan_state(session, f)


@router.post("/library-folders/{folder_id}/scan/stop")
def scan_stop(folder_id: int, session: Session = Depends(get_session)) -> dict:
    f = _folder(session, folder_id)
    folder_scan.stop(f.id)
    return _scan_state(session, f)


@router.post("/library-folders/{folder_id}/scan/lookup", status_code=202)
def scan_lookup(folder_id: int, session: Session = Depends(get_session)) -> dict:
    f = _folder(session, folder_id)
    try:
        folder_scan.start_lookup(f.id)
    except FolderError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    return _scan_state(session, f)


@router.get("/library-folders/{folder_id}/scan/items")
def scan_items(
    folder_id: int,
    status: str = Query("matched", max_length=16),
    q: str | None = Query(None, max_length=200),
    page: int = Query(1, ge=1),
    size: int = Query(100, ge=1, le=200),
    session: Session = Depends(get_session),
) -> dict:
    f = _folder(session, folder_id)
    query = session.query(ScanItem).filter(ScanItem.folder_id == f.id, ScanItem.status == status)
    if q:
        text = q.strip()
        query = query.filter(ScanItem.rel_path.icontains(text, autoescape=True)
                             | ScanItem.guess_title.icontains(text, autoescape=True))
    total = query.count()
    rows = query.order_by(ScanItem.rel_path).offset((page - 1) * size).limit(size).all()
    book_ids = {r.book_id for r in rows if r.book_id}
    books = {b.id: b for b in session.query(Book).filter(Book.id.in_(book_ids))} if book_ids else {}
    return {"total": total, "page": page, "size": size,
            "items": [folder_scan.item_dict(r, books) for r in rows]}


@router.post("/library-folders/{folder_id}/scan/confirm", status_code=202)
def scan_confirm(folder_id: int, payload: ConfirmIn, request: Request,
                 session: Session = Depends(get_session)) -> dict:
    f = _folder(session, folder_id)
    try:
        folder_scan.start_confirm(f.id, payload.ids, payload.status, payload.monitored)
    except FolderError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    users.record(session, who(request), "confirmed scanned books in", f.name,
                 "monitored" if payload.monitored else "not monitored")
    session.commit()
    return _scan_state(session, f)


@router.post("/library-folders/{folder_id}/scan/ignore")
def scan_ignore(folder_id: int, payload: ScanPick, session: Session = Depends(get_session)) -> dict:
    f = _folder(session, folder_id)
    n = folder_scan.ignore(session, f.id, payload.ids, payload.status)
    return {"changed": n, **_scan_state(session, f)}


@router.post("/library-folders/{folder_id}/scan/assign")
def scan_assign(folder_id: int, payload: AssignIn, session: Session = Depends(get_session)) -> dict:
    f = _folder(session, folder_id)
    n = folder_scan.assign(session, f.id, payload.ids, payload.book_id)
    return {"changed": n, **_scan_state(session, f)}


@router.get("/library-folders/{folder_id}/scan/books")
def scan_find_book(folder_id: int, q: str = Query(..., min_length=1, max_length=200),
                   session: Session = Depends(get_session)) -> list[dict]:
    """Books already in Bindarr, for "This is…" on the review page."""
    _folder(session, folder_id)
    like = f"%{q.strip()}%"
    rows = (
        session.query(Book).outerjoin(Author, Book.author_id == Author.id)
        .filter(Book.title.ilike(like) | Author.name.ilike(like))
        .order_by(Book.title).limit(20).all()
    )
    return [{"id": b.id, "title": b.title, "author": b.author.name if b.author else None} for b in rows]
