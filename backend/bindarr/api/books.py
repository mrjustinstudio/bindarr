"""Format-agnostic book detail endpoint.

The per-format endpoints (`/api/ebooks/{id}`, `/api/audiobooks/{id}`, etc)
return the same BookOut shape — the format prefix is just routing for
the four format-tab UIs. The /books/{id} surface here gives the detail
page a clean URL that doesn't lie about format identity, plus a single
PATCH that doesn't require choosing one.
"""

import logging
import shutil
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_session
from ..models import BlocklistEntry, Book, Edition, Grab, GrabStatus, MediaFormat, SearchState
from ..organize import recycle
from ..organize.importer import render_path
from ..services import library_folders
from ..security import who
from ..services import blocklist, book_status, grab_sweep, import_lists
from ..services.import_pipeline import measure_path
from . import _library
from ._library import BookOut, BookUpdate
from ..words import tr

log = logging.getLogger(__name__)

router = APIRouter()


class EditionOut(BaseModel):
    id: int
    format: MediaFormat
    # Full path on disk: admins only. A User gets None here and only the
    # file's own name below (DESIGN-RULES A8: no paths for read-only people).
    file_path: str | None
    has_file: bool = False
    file_name: str | None = None
    quality: str | None
    size_bytes: int | None
    source: str | None
    download_client: str | None
    downloaded_at: datetime | None
    # Mirrors the Library audit signal at the per-row level: True when
    # the recorded file_path still exists, False when it doesn't, None
    # for pre-import slots (file_path null — nothing to assert about).
    # Stamped per request so the UI sees fresh state without us
    # tracking it on the row.
    file_present: bool | None


def _covers_dir() -> Path:
    """Cover-upload destination — sits under data_dir alongside the
    DB and backups so it follows the operator's volume layout."""
    out = settings.data_dir / "covers"
    out.mkdir(parents=True, exist_ok=True)
    return out


# Image content types we accept for manual cover upload. The set is
# narrow because Bindarr serves these back from /api/books/{id}/cover
# and we want predictable browser handling.
_COVER_MIMES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/avif": ".avif",
}


# The biggest cover taken, as a cover fetched from an address (import_pipeline).
MAX_COVER_UPLOAD = 20 * 1024 * 1024


@router.post("/{book_id}/cover", response_model=BookOut, max_body_size=MAX_COVER_UPLOAD + 1024 * 1024)
async def upload_cover(
    book_id: int,
    file: UploadFile,
    session: Session = Depends(get_session),
) -> BookOut:
    """Replace the book's cover with an uploaded image.

    Stores under data_dir/covers/<book_id>.<ext> and points
    Book.cover_url at the served path. Subsequent rescans treat the
    URL as operator-supplied and don't overwrite it.
    """
    book = _library.get_book(session, book_id)
    ext = _COVER_MIMES.get(file.content_type or "")
    if not ext:
        raise HTTPException(
            status_code=400,
            detail=tr("unsupported image type: {type}", type=file.content_type),
        )
    dest = _covers_dir() / f"{book_id}{ext}"
    # Drop any prior file with a different extension so the operator
    # can switch formats without leaving leftovers behind.
    for prior in _covers_dir().iterdir():
        if prior.is_file() and prior.stem == str(book_id) and prior != dest:
            try:
                prior.unlink()
            except OSError:
                pass
    contents = await file.read(MAX_COVER_UPLOAD + 1)
    if not contents:
        raise HTTPException(status_code=400, detail="empty upload")
    if len(contents) > MAX_COVER_UPLOAD:
        raise HTTPException(status_code=413, detail=tr("The image is larger than 20 MB."))
    dest.write_bytes(contents)
    book.cover_url = f"/api/books/{book_id}/cover"
    session.commit()
    return _library.to_out(_library.get_book(session, book_id))


class AudnexusLink(BaseModel):
    asin: str


@router.post("/{book_id}/audnexus", response_model=BookOut)
async def link_audnexus(
    book_id: int,
    payload: AudnexusLink,
    session: Session = Depends(get_session),
) -> BookOut:
    """Re-link a book to Audnexus by ASIN and rescan immediately.

    Audnexus is keyed by Audible ASINs (B-prefixed) and isn't easy to
    discover via free-text search, so the operator typically pastes
    one in from an Audible URL. This endpoint sets metadata_provider
    + foreign_id to point at Audnexus and triggers an immediate
    rescan so chapter / narrator / runtime data flows in without
    waiting for the daily loop.
    """
    from ..services.rescan import rescan_book

    asin = (payload.asin or "").strip().upper()
    if not asin or not asin.startswith("B"):
        raise HTTPException(
            status_code=400,
            detail="ASIN must start with B (Audible's prefix).",
        )
    book = _library.get_book(session, book_id)
    book.metadata_provider = "audnexus"
    book.foreign_id = asin
    session.commit()
    # Force=True so the new provider's data overwrites whatever
    # google_books / open_library had previously populated.
    await rescan_book(session, book, force=True)
    return _library.to_out(_library.get_book(session, book_id))


@router.get("/{book_id}/cover")
def get_cover(book_id: int, session: Session = Depends(get_session)) -> FileResponse:
    """Serve the operator-uploaded cover. Falls through 404 when the
    book has no manual cover — the frontend should be using
    book.cover_url's value directly when it points elsewhere
    (provider URL, etc.)."""
    book = session.get(Book, book_id)
    if book is None:
        raise HTTPException(status_code=404, detail="book not found")
    for ext in _COVER_MIMES.values():
        candidate = _covers_dir() / f"{book_id}{ext}"
        if candidate.exists():
            return FileResponse(
                str(candidate),
                media_type={
                    ".jpg": "image/jpeg",
                    ".png": "image/png",
                    ".webp": "image/webp",
                    ".avif": "image/avif",
                }[ext],
            )
    raise HTTPException(status_code=404, detail="no manual cover")


class _BulkBooks(BaseModel):
    book_ids: list[int]


@router.post("/bulk/rescan")
async def bulk_rescan(payload: _BulkBooks) -> dict:
    """Refresh metadata for a specific subset of books.

    Mirrors `/api/wanted/bulk/search` shape — caller sends a list of
    book IDs and we run the rescan service against exactly those rows.
    Used by the library toolbar's "Update Filtered" action where the
    operator narrowed the view via filter chips and wants to re-pull
    metadata for the visible set without waiting for the daily loop.
    """
    from ..services.rescan import rescan_all

    return await rescan_all(book_ids=payload.book_ids)


@router.get("/{book_id}", response_model=BookOut)
def get_book(book_id: int, session: Session = Depends(get_session)) -> BookOut:
    return _library.to_out(_library.get_book(session, book_id))


@router.patch("/{book_id}", response_model=BookOut)
def update_book(
    book_id: int,
    payload: BookUpdate,
    session: Session = Depends(get_session),
) -> BookOut:
    return _library.to_out(_library.update_book(session, book_id, payload))


@router.delete("/{book_id}")
def delete_book(
    book_id: int,
    delete_files: bool = False,
    session: Session = Depends(get_session),
) -> dict:
    """Hard-delete a Book and clean up everything that references it.

    delete_files=false (default) leaves files on disk so qBittorrent can
    keep seeding source torrents. delete_files=true does the same per-
    edition cleanup as the single-edition delete: unlink for files,
    rmtree for audiobook folders, swallow missing-path errors.

    Cascade chain: editions go via the Book.editions cascade=all,
    delete-orphan relationship. Grabs don't have a back-populates
    cascade in the schema (the comment in wanted.bulk_delete is
    aspirational) so we delete them explicitly here — leaving them
    behind would orphan history rows.
    """
    book = _library.get_book(session, book_id)

    files_deleted = 0
    if delete_files:
        for edition in book.editions:
            if not edition.file_path:
                continue
            path = Path(edition.file_path)
            try:
                # To the recycle bin when one is set.
                if recycle.remove(path, "Book deleted in Bindarr") in ("recycled", "deleted"):
                    files_deleted += 1
            except Exception as e:
                log.warning("could not delete %s: %s", path, e)

    grab_count = (
        session.query(Grab).filter(Grab.book_id == book_id).delete(synchronize_session=False)
    )
    # The book's search timing and blocklist rows go with it.
    session.query(SearchState).filter(SearchState.book_id == book_id).delete(synchronize_session=False)
    session.query(BlocklistEntry).filter(BlocklistEntry.book_id == book_id).delete(synchronize_session=False)
    import_lists.exclude_books(session, [book_id])
    edition_count = len(book.editions)
    session.delete(book)
    session.commit()
    return {
        "deleted": True,
        "editions_dropped": edition_count,
        "grabs_dropped": grab_count,
        "files_deleted": files_deleted,
    }


@router.delete("/{book_id}/editions/{edition_id}")
def delete_edition(
    book_id: int,
    edition_id: int,
    delete_file: bool = False,
    session: Session = Depends(get_session),
) -> dict:
    """Drop an Edition row, optionally removing its file from disk.

    delete_file=False (default) is the safe choice — leaves the file
    in place so qBittorrent can keep seeding the source torrent (the
    library copy and the qBittorrent copy are typically the same
    inode via hardlink, but for audiobook folders they're independent
    copies). Pass delete_file=true to also remove the on-disk
    artifact: unlink for files, rmtree for audiobook folders. Missing
    paths fail open — the row gets deleted regardless.

    Recomputes Book.status after removal so a still-wanted format
    flips back to "wanted" and auto-grab can try again.
    """
    edition = (
        session.query(Edition)
        .filter(Edition.id == edition_id, Edition.book_id == book_id)
        .first()
    )
    if edition is None:
        raise HTTPException(status_code=404, detail="edition not found")

    file_deleted = False
    if delete_file and edition.file_path:
        path = Path(edition.file_path)
        try:
            # To the recycle bin when one is set.
            file_deleted = recycle.remove(path, "Edition deleted in Bindarr") in ("recycled", "deleted")
        except Exception as e:
            log.warning("could not delete %s: %s", path, e)

    session.delete(edition)
    book = _library.get_book(session, book_id)
    book_status.recompute(session, book)
    session.commit()
    return {"deleted": True, "file_deleted": file_deleted}


class EditionPathUpdate(BaseModel):
    """Operator-supplied edits to an existing Edition row.

    Only file_path is editable today. Other Edition fields (format, quality,
    source, etc.) are stamped by the import pipeline and not meant to be
    hand-editable; if the operator wants to change those they should
    delete + re-add or re-import.
    """

    file_path: str


@router.patch("/{book_id}/editions/{edition_id}", response_model=EditionOut)
def update_edition(
    book_id: int,
    edition_id: int,
    payload: EditionPathUpdate,
    session: Session = Depends(get_session),
) -> EditionOut:
    """Repoint an Edition at a new on-disk path.

    Common after the operator moves library content outside Bindarr —
    rather than removing the row and re-grabbing, they correct the
    path. We validate the new path exists (file or directory; audiobooks
    are folders), re-measure size_bytes, and recompute book status.
    Refuses paths that don't exist so the operator gets immediate
    feedback rather than silently breaking the row.
    """
    edition = (
        session.query(Edition)
        .filter(Edition.id == edition_id, Edition.book_id == book_id)
        .first()
    )
    if edition is None:
        raise HTTPException(status_code=404, detail="edition not found")

    new_path = (payload.file_path or "").strip()
    if not new_path:
        raise HTTPException(status_code=400, detail="file_path is required")
    candidate = Path(new_path)
    # Admin only (PATCH/POST /api/books/.../editions; the one API key is an admin's).
    # Pointing an edition at a file the admin chose is the feature: files from Calibre or a restore live outside the library folders.
    # codeql[py/path-injection]
    if not candidate.exists():
        raise HTTPException(
            status_code=400,
            detail=tr("path not found on disk: {path}", path=new_path),
        )

    edition.file_path = str(candidate)
    edition.size_bytes = measure_path(candidate) or None

    book = _library.get_book(session, book_id)
    book_status.recompute(session, book)
    session.commit()

    return EditionOut(
        id=edition.id,
        format=edition.format,
        file_path=edition.file_path,
        quality=edition.quality,
        size_bytes=edition.size_bytes,
        source=edition.source,
        download_client=edition.download_client,
        downloaded_at=edition.downloaded_at,
        # The path the admin just saved; only whether it exists is sent back.
        # codeql[py/path-injection]
        file_present=Path(edition.file_path).exists() if edition.file_path else None,
    )


class EditionCreate(BaseModel):
    """Manual edition creation — register an existing on-disk file as
    an Edition without going through grab/import. Used when the file
    came from outside Bindarr (Calibre, manual download, restore from
    backup) and should be tracked as an owned format."""

    format: MediaFormat
    file_path: str
    quality: str | None = None


@router.post("/{book_id}/editions", response_model=EditionOut, status_code=201)
def create_edition(
    book_id: int,
    payload: EditionCreate,
    session: Session = Depends(get_session),
) -> EditionOut:
    """Manually link an existing file to this book as an Edition.

    Source field is stamped "manual" so /system/stats and the breakdowns
    can distinguish manually-linked editions from grabbed-and-imported
    ones. Files on disk are not moved or copied — Bindarr just records
    the path. Refuses to create a duplicate edition for (book, format)
    that already has a file_path; the operator should use the path
    repair PATCH instead.
    """
    book = _library.get_book(session, book_id)

    new_path = (payload.file_path or "").strip()
    if not new_path:
        raise HTTPException(status_code=400, detail="file_path is required")
    candidate = Path(new_path)
    # Admin only (PATCH/POST /api/books/.../editions; the one API key is an admin's).
    # Pointing an edition at a file the admin chose is the feature: files from Calibre or a restore live outside the library folders.
    # codeql[py/path-injection]
    if not candidate.exists():
        raise HTTPException(
            status_code=400,
            detail=tr("path not found on disk: {path}", path=new_path),
        )

    existing = (
        session.query(Edition)
        .filter(Edition.book_id == book_id)
        .filter(Edition.format == payload.format)
        .filter(Edition.file_path.isnot(None))
        .first()
    )
    if existing is not None:
        raise HTTPException(
            status_code=409,
            detail=tr(
                "an edition for {format} already exists with a file_path; "
                "edit that row's path or remove it first",
                format=payload.format.value,
            ),
        )

    edition = Edition(
        book_id=book_id,
        format=payload.format,
        file_path=str(candidate),
        quality=payload.quality,
        size_bytes=measure_path(candidate) or None,
        source="manual",
        downloaded_at=datetime.now(),
    )
    session.add(edition)
    session.flush()
    book_status.recompute(session, book)
    session.commit()

    return EditionOut(
        id=edition.id,
        format=edition.format,
        file_path=edition.file_path,
        quality=edition.quality,
        size_bytes=edition.size_bytes,
        source=edition.source,
        download_client=edition.download_client,
        downloaded_at=edition.downloaded_at,
        file_present=True,
    )


@router.get("/{book_id}/editions/{edition_id}/rename-preview")
def rename_edition_preview(
    book_id: int,
    edition_id: int,
    session: Session = Depends(get_session),
) -> dict:
    """Return where the per-edition rename action would move the file
    without doing the move. Used by the BookDetail UI to show a
    confirm dialog before the operator commits."""
    edition = (
        session.query(Edition)
        .filter(Edition.id == edition_id, Edition.book_id == book_id)
        .first()
    )
    if edition is None:
        raise HTTPException(status_code=404, detail="edition not found")
    if not edition.file_path:
        raise HTTPException(status_code=400, detail="edition has no file_path")
    src = Path(edition.file_path)
    book = _library.get_book(session, book_id)
    try:
        base = library_folders.rename_base(session, src)
    except library_folders.FolderError as e:
        return {"would_rename": False, "from": str(src), "to": str(src), "reason": tr(str(e))}
    target = render_path(book, edition, source_suffix=src.suffix if src.is_file() else None, base=base)
    if target == src:
        return {"would_rename": False, "from": str(src), "to": str(target)}
    return {
        "would_rename": True,
        "from": str(src),
        "to": str(target),
        "target_exists": target.exists(),
    }


@router.post("/{book_id}/editions/{edition_id}/rename")
def rename_edition(
    book_id: int,
    edition_id: int,
    session: Session = Depends(get_session),
) -> dict:
    """Re-render the canonical path for an Edition and move the file
    in place if it doesn't already match.

    Useful after the operator changes an upstream consideration that
    affects path layout (e.g., series gets a name fix, book title gets
    corrected via PATCH). No-ops when the file already lives at the
    canonical path. Refuses to overwrite an existing different file at
    the destination — operator must resolve the conflict by hand.
    """
    edition = (
        session.query(Edition)
        .filter(Edition.id == edition_id, Edition.book_id == book_id)
        .first()
    )
    if edition is None:
        raise HTTPException(status_code=404, detail="edition not found")
    if not edition.file_path:
        raise HTTPException(
            status_code=400,
            detail="edition has no file_path to rename",
        )

    src = Path(edition.file_path)
    if not src.exists():
        raise HTTPException(
            status_code=400,
            detail=tr("current path not found on disk: {path}", path=str(src)),
        )

    book = _library.get_book(session, book_id)
    try:
        base = library_folders.rename_base(session, src)
    except library_folders.FolderError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    target = render_path(book, edition, source_suffix=src.suffix if src.is_file() else None, base=base)

    if target == src:
        return {"renamed": False, "reason": tr("already at canonical path"), "path": str(src)}

    if target.exists():
        raise HTTPException(
            status_code=409,
            detail=tr(
                "target path already exists: {path}. Resolve the conflict "
                "manually before retrying.",
                path=str(target),
            ),
        )

    target.parent.mkdir(parents=True, exist_ok=True)
    # shutil.move handles file + directory + cross-volume cases. The
    # rename only affects on-disk path; size doesn't change so we
    # don't re-measure.
    shutil.move(str(src), str(target))
    edition.file_path = str(target)
    session.commit()
    return {
        "renamed": True,
        "from": str(src),
        "to": str(target),
    }


@router.get("/{book_id}/editions", response_model=list[EditionOut])
def list_editions(
    book_id: int, request: Request, session: Session = Depends(get_session)
) -> list[EditionOut]:
    """Editions on disk for this book — what we already have, distinct
    from /releases which surfaces what's available to grab. Includes
    pre-import rows (file_path null) so the UI can show in-flight slots
    too, though the BookDetail rendering filters those out for clarity."""
    # Validate the book exists; raises 404 via the shared helper.
    _library.get_book(session, book_id)
    rows = (
        session.query(Edition)
        .filter(Edition.book_id == book_id)
        .order_by(Edition.format.asc(), Edition.id.asc())
        .all()
    )
    admin = who(request).is_admin
    return [
        EditionOut(
            id=e.id,
            format=e.format,
            file_path=e.file_path if admin else None,
            has_file=bool(e.file_path),
            file_name=Path(e.file_path).name if e.file_path else None,
            quality=e.quality,
            size_bytes=e.size_bytes,
            source=e.source,
            download_client=e.download_client,
            downloaded_at=e.downloaded_at,
            file_present=Path(e.file_path).exists() if e.file_path else None,
        )
        for e in rows
    ]


# --- A bad copy, reported in a request app (Requestarr) ------------------------


def _copy_of(session: Session, book_id: int, fmt: MediaFormat) -> Edition | None:
    return (
        session.query(Edition)
        .filter(Edition.book_id == book_id, Edition.format == fmt, Edition.file_path.isnot(None))
        .order_by(Edition.id.desc())
        .first()
    )


def _source_grab(session: Session, book_id: int, fmt: MediaFormat) -> Grab | None:
    """The download a copy came from: the newest imported one of that format."""
    return (
        session.query(Grab)
        .filter(Grab.book_id == book_id, Grab.format == fmt, Grab.status == GrabStatus.IMPORTED)
        .order_by(Grab.id.desc())
        .first()
    )


@router.get("/{book_id}/files")
def book_files(book_id: int, session: Session = Depends(get_session)) -> dict:
    """The copies Bindarr has of a book, one per format, for a request app's
    problem reports: the file Search again would delete, and the release it
    came from (null for a copy imported by hand)."""
    book = _library.get_book(session, book_id)
    files = []
    for fmt in MediaFormat:
        edition = _copy_of(session, book.id, fmt)
        if edition is None:
            continue
        grab = _source_grab(session, book.id, fmt)
        files.append(
            {
                "format": fmt.value,
                "name": Path(edition.file_path).name,
                "quality": edition.quality,
                "size_bytes": edition.size_bytes,
                "release": grab.release_title if grab else None,
                "downloaded_at": edition.downloaded_at,
            }
        )
    return {"book_id": book.id, "title": book.title, "files": files}


class BadCopy(BaseModel):
    format: MediaFormat
    reason: str | None = Field(default=None, max_length=500)


@router.post("/{book_id}/search-again")
def search_again(
    book_id: int,
    payload: BadCopy,
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_session),
) -> dict:
    """Someone reported this copy as bad (Requestarr's Search again), so do
    what Sonarr and Radarr do: block the release it came from so it isn't
    picked again, delete the file (to the recycle bin when one is set), keep
    the format wanted and the book monitored, and search for another copy
    right after answering. Nothing changes if the file can't be deleted."""
    book = _library.get_book(session, book_id)
    fmt = payload.format
    edition = _copy_of(session, book.id, fmt)
    if edition is None:
        raise HTTPException(
            status_code=404, detail=tr("Bindarr has no {format} of that book.", format=fmt.value)
        )
    why = "Reported as bad in Requestarr"
    if payload.reason:
        why = f"{why}: {payload.reason.strip()}"
    path = Path(edition.file_path)
    grab = _source_grab(session, book.id, fmt)
    blocked = None
    if grab is not None and grab.release_title:
        blocklist.add(session, book.id, fmt, grab.release_title, grab.indexer, why)
        blocked = grab.release_title
    try:
        gone = recycle.remove(path, why)
    except Exception as e:
        session.rollback()
        log.warning("could not delete %s: %s", path, e)
        raise HTTPException(
            status_code=500, detail=tr("Bindarr couldn't delete {name}.", name=path.name)
        ) from e
    # The editions relationship deletes the row once it leaves the book.
    book.editions.remove(edition)
    book.monitored = True
    setattr(book, f"want_{fmt.value}", True)
    # A fresh start for the sweep's wait between searches of this format.
    session.query(SearchState).filter(SearchState.book_id == book.id, SearchState.format == fmt).delete(
        synchronize_session=False
    )
    session.flush()
    book_status.recompute(session, book)
    session.commit()
    background_tasks.add_task(grab_sweep.grab_for_books, [book.id], respect_hold=False)
    return {
        "blocked": blocked,
        "deleted": path.name if gone in ("recycled", "deleted") else None,
        "searching": True,
    }
