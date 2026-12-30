"""Reading lists API (/api/import-lists)."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..db import get_session
from ..models import ImportList, ImportListItem
from ..services import import_lists as svc
from ..words import tr

router = APIRouter()

MAX_CSV_BYTES = 20 * 1024 * 1024


class ImportListIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    kind: str
    source: str = Field(default="", max_length=512)
    shelf: str | None = Field(default=None, max_length=128)
    want_ebook: bool = True
    want_audiobook: bool = False
    enabled: bool = True
    # Another Bindarr's API key (kind "bindarr"); write-only.
    api_key: str | None = Field(default=None, max_length=256)


class ImportListPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    source: str | None = Field(default=None, max_length=512)
    shelf: str | None = Field(default=None, max_length=128)
    want_ebook: bool | None = None
    want_audiobook: bool | None = None
    enabled: bool | None = None
    api_key: str | None = Field(default=None, max_length=256)


class ImportListOut(BaseModel):
    id: int
    name: str
    kind: str
    source: str
    shelf: str | None
    want_ebook: bool
    want_audiobook: bool
    enabled: bool
    created_at: datetime | None
    last_synced_at: datetime | None
    last_error: str | None
    last_added: int
    counts: dict[str, int]
    # The list's source closed for good: it can't be checked or resumed.
    retired: bool = False
    # Only whether an API key is saved (kind "bindarr"), never the key.
    api_key_set: bool = False


class ImportListItemOut(BaseModel):
    id: int
    title: str
    author: str | None
    isbn13: str | None
    status: str
    book_id: int | None
    note: str | None
    attempts: int
    first_seen_at: datetime | None
    updated_at: datetime | None


def _counts(session: Session, list_ids: list[int]) -> dict[int, dict[str, int]]:
    out: dict[int, dict[str, int]] = {i: {} for i in list_ids}
    if not list_ids:
        return out
    rows = (
        session.query(ImportListItem.list_id, ImportListItem.status, func.count())
        .filter(ImportListItem.list_id.in_(list_ids))
        .group_by(ImportListItem.list_id, ImportListItem.status)
    )
    for list_id, status, n in rows:
        out[list_id][status] = n
    return out


def _out(lst: ImportList, counts: dict[str, int]) -> ImportListOut:
    return ImportListOut(
        id=lst.id,
        name=lst.name,
        kind=lst.kind,
        source=lst.source or "",
        shelf=lst.shelf,
        want_ebook=lst.want_ebook,
        want_audiobook=lst.want_audiobook,
        enabled=lst.enabled,
        created_at=lst.created_at,
        last_synced_at=lst.last_synced_at,
        last_error=lst.last_error,
        last_added=lst.last_added or 0,
        counts=counts,
        retired=lst.kind in svc.RETIRED,
        api_key_set=bool(lst.api_key),
    )


def _get(session: Session, list_id: int) -> ImportList:
    lst = session.get(ImportList, list_id)
    if lst is None:
        raise HTTPException(status_code=404, detail="reading list not found")
    return lst


def _check_source(kind: str, source: str) -> None:
    """400 when a list's link, username or address can't be right."""
    source = (source or "").strip()
    if kind in svc.NEEDS_SOURCE and not source:
        raise HTTPException(status_code=400, detail="source is required for this list type")
    check = {
        "goodreads": svc.goodreads_user_id,
        "hardcover_list": svc.hardcover_list_ref,
        "openlibrary_list": svc.openlibrary_list_path,
        "rss": svc._source_url,
        "json": svc._source_url,
        "bindarr": svc._source_url,
    }.get(kind)
    if check:
        try:
            check(source)
        except svc.ListSourceError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e


def _check_formats(want_ebook: bool, want_audiobook: bool) -> None:
    if not (want_ebook or want_audiobook):
        raise HTTPException(status_code=400, detail="choose ebook, audiobook or both")


@router.get("", response_model=list[ImportListOut])
def list_lists(session: Session = Depends(get_session)) -> list[ImportListOut]:
    lists = session.query(ImportList).order_by(ImportList.name).all()
    counts = _counts(session, [x.id for x in lists])
    return [_out(x, counts[x.id]) for x in lists]


@router.post("", response_model=ImportListOut, status_code=201)
def create_list(payload: ImportListIn, session: Session = Depends(get_session)) -> ImportListOut:
    if payload.kind not in svc.KINDS or payload.kind == "csv":
        raise HTTPException(
            status_code=400,
            detail=tr(
                "kind must be one of {kinds} (CSV files go to /import-lists/csv)",
                kinds=", ".join(k for k in svc.KINDS if k != "csv"),
            ),
        )
    _check_formats(payload.want_ebook, payload.want_audiobook)
    _check_source(payload.kind, payload.source)
    periods = svc.PERIODS.get(payload.kind)
    if periods and (payload.shelf or "").strip() and payload.shelf.strip() not in periods:
        raise HTTPException(
            status_code=400,
            detail=tr("period must be one of {periods}", periods=", ".join(periods)),
        )
    lst = ImportList(
        name=payload.name.strip(),
        kind=payload.kind,
        source=payload.source.strip(),
        shelf=(payload.shelf or "").strip() or svc.DEFAULT_SHELF.get(payload.kind),
        want_ebook=payload.want_ebook,
        want_audiobook=payload.want_audiobook,
        enabled=payload.enabled,
        api_key=((payload.api_key or "").strip() or None) if payload.kind == "bindarr" else None,
    )
    session.add(lst)
    session.commit()
    session.refresh(lst)
    return _out(lst, {})


@router.post("/csv", response_model=ImportListOut, status_code=201, max_body_size=MAX_CSV_BYTES + 1024 * 1024)
async def upload_csv(
    file: UploadFile = File(...),
    name: str = Form(..., min_length=1, max_length=128),
    shelf: str = Form("to-read", max_length=128),
    want_ebook: bool = Form(True),
    want_audiobook: bool = Form(False),
    session: Session = Depends(get_session),
) -> ImportListOut:
    """A Goodreads or StoryGraph export. Read once: the books on `shelf` (blank
    for every row) are added on the next sync, which starts right away."""
    _check_formats(want_ebook, want_audiobook)
    raw = await file.read(MAX_CSV_BYTES + 1)
    if len(raw) > MAX_CSV_BYTES:
        raise HTTPException(status_code=413, detail="file is larger than 20 MB")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    try:
        entries = svc.parse_csv_export(text, shelf)
    except svc.ListSourceError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:  # malformed CSV
        raise HTTPException(
            status_code=400, detail=tr("could not read the file: {reason}", reason=str(e))
        ) from e
    if not entries:
        raise HTTPException(status_code=400, detail=tr("no books on the '{shelf}' shelf in that file", shelf=shelf))
    lst = ImportList(
        name=name.strip(),
        kind="csv",
        source=(file.filename or "")[:512],
        shelf=shelf.strip() or None,
        want_ebook=want_ebook,
        want_audiobook=want_audiobook,
    )
    session.add(lst)
    session.flush()
    svc.save_entries(session, lst, entries)
    session.commit()
    session.refresh(lst)
    return _out(lst, _counts(session, [lst.id])[lst.id])


@router.patch("/{list_id}", response_model=ImportListOut)
def update_list(
    list_id: int, payload: ImportListPatch, session: Session = Depends(get_session)
) -> ImportListOut:
    lst = _get(session, list_id)
    data = payload.model_dump(exclude_unset=True)
    if lst.kind in svc.RETIRED and data.get("enabled"):
        raise HTTPException(status_code=409, detail=tr(svc.RETIRED[lst.kind]))
    periods = svc.PERIODS.get(lst.kind)
    if periods and data.get("shelf") is not None and data["shelf"].strip() not in periods:
        raise HTTPException(
            status_code=400,
            detail=tr("period must be one of {periods}", periods=", ".join(periods)),
        )
    _check_formats(
        data.get("want_ebook", lst.want_ebook), data.get("want_audiobook", lst.want_audiobook)
    )
    if "source" in data and lst.kind != "csv":
        _check_source(lst.kind, data["source"] or "")
    if lst.kind == "bindarr" and lst.api_key and "source" in data:
        from ..services.secret_address import same_address

        new_key = (data.get("api_key") or "").strip()
        if not same_address(lst.source, data["source"]) and not new_key and data.get("api_key") != "":
            raise HTTPException(status_code=422, detail=tr(
                "You changed the address for {name}, so type its key or password again. "
                "Bindarr never sends a saved one to a new address.", name=lst.name or "Bindarr"))
    for k, v in data.items():
        if k == "source" and lst.kind == "csv":
            continue
        if k == "api_key":
            # Empty clears it; only "bindarr" lists keep one.
            v = ((v or "").strip() or None) if lst.kind == "bindarr" else None
        if isinstance(v, str):
            v = v.strip()
        setattr(lst, k, v)
    session.commit()
    session.refresh(lst)
    return _out(lst, _counts(session, [lst.id])[lst.id])


@router.delete("/{list_id}")
def delete_list(list_id: int, session: Session = Depends(get_session)) -> dict:
    """Stop following a list. Books it added stay in the library."""
    lst = _get(session, list_id)
    session.delete(lst)
    session.commit()
    return {"deleted": True}


@router.post("/{list_id}/sync")
async def sync_now(list_id: int, session: Session = Depends(get_session)) -> dict:
    _get(session, list_id)
    session.close()
    return await svc.sync_list(list_id)


@router.post("/sync")
async def sync_everything() -> dict:
    return await svc.sync_all()


@router.post("/{list_id}/retry")
async def retry_not_found(list_id: int, session: Session = Depends(get_session)) -> dict:
    """Look up the entries nobody could match again."""
    _get(session, list_id)
    n = (
        session.query(ImportListItem)
        .filter(ImportListItem.list_id == list_id, ImportListItem.status == "not_found")
        .update({ImportListItem.attempts: 0, ImportListItem.status: "pending"})
    )
    session.commit()
    session.close()
    result = await svc.process_pending(list_id)
    result["retried"] = n
    return result


@router.get("/{list_id}/items", response_model=list[ImportListItemOut])
def list_items(
    list_id: int,
    status: str | None = Query(None),
    session: Session = Depends(get_session),
) -> list[ImportListItemOut]:
    _get(session, list_id)
    q = session.query(ImportListItem).filter(ImportListItem.list_id == list_id)
    if status:
        q = q.filter(ImportListItem.status == status)
    return [
        ImportListItemOut(
            id=i.id,
            title=i.title,
            author=i.author,
            isbn13=i.isbn13,
            status=i.status,
            book_id=i.book_id,
            note=i.note,
            attempts=i.attempts,
            first_seen_at=i.first_seen_at,
            updated_at=i.updated_at,
        )
        for i in q.order_by(ImportListItem.id.desc()).limit(2000)
    ]
