"""Manual import endpoints.

Two flows live here:

  POST /api/import/scan  — recursively walk a path, return media candidates
  POST /api/import/run   — import a specific (path, book, format) tuple

Both reuse `services.import_pipeline.import_grab` by creating a synthetic
Grab row with `indexer="manual"` and `info_hash=None`. That gives manual
imports the same upgrade-aware replace-in-place semantics, status
recompute, and history that auto-grabs get.

Retries for Grabs whose info_hash is known but didn't auto-import live in
api/queue.py — they reuse the existing Grab row instead of creating one.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..db import get_session
from ..models import Book, Edition, Grab, GrabStatus, MediaFormat
from ..services import library_folders, library_refresh
from ..services.import_pipeline import (
    AUDIOBOOK_EXTS,
    COMIC_EXTS,
    EBOOK_EXTS,
    MAGAZINE_EXTS,
    MANGA_EXTS,
    import_grab,
)
from ..words import tr

router = APIRouter()

MAX_CANDIDATES = 500

# Default format per extension. Extensions that overlap multiple media types
# (.pdf, .cbz, .cbr) get a sensible default — the user can override per-row.
EXT_TO_FORMAT: dict[str, MediaFormat] = {
    **{e: MediaFormat.EBOOK for e in EBOOK_EXTS - {".pdf"}},
    **{e: MediaFormat.AUDIOBOOK for e in AUDIOBOOK_EXTS},
    **{e: MediaFormat.COMIC for e in COMIC_EXTS - {".pdf"}},
    ".pdf": MediaFormat.EBOOK,  # ambiguous; default ebook, override at the row level
}

# v1: any extension we recognize as media. The scan pass uses this for
# initial filtering; per-format candidacy is decided at row-level by the user.
_KNOWN_EXTS = (
    EBOOK_EXTS | AUDIOBOOK_EXTS | COMIC_EXTS | MAGAZINE_EXTS | MANGA_EXTS
)


class ScanIn(BaseModel):
    path: str


class Candidate(BaseModel):
    path: str
    name: str
    size: int
    format: str
    is_dir: bool


class ScanOut(BaseModel):
    path: str
    candidates: list[Candidate]
    truncated: bool


class ImportIn(BaseModel):
    path: str
    book_id: int
    format: str


@router.post("/scan", response_model=ScanOut)
def scan(payload: ScanIn) -> ScanOut:
    # Admin only (POST /api/import/...): manual import reads files from any folder the admin points at
    # (as Radarr's does); it only reads there and links or copies into the library.
    # codeql[py/path-injection]
    root = Path(payload.path).expanduser()
    if not root.exists():
        raise HTTPException(status_code=400, detail=tr("path not found: {path}", path=root))

    candidates: list[Candidate] = []
    truncated = False

    if root.is_file():
        cand = _candidate_from_file(root)
        if cand is not None:
            candidates.append(cand)
        return ScanOut(path=str(root), candidates=candidates, truncated=False)

    # Directories that look like multi-file audiobooks: treat the directory
    # itself as the candidate and skip its individual audio files in the
    # listing so we don't emit one row per chapter.
    audiobook_dirs: set[Path] = set()
    for d in [root, *(p for p in root.rglob("*") if p.is_dir())]:
        try:
            audio = [
                f for f in d.iterdir()
                if f.is_file() and f.suffix.lower() in AUDIOBOOK_EXTS
            ]
        except (PermissionError, OSError):
            continue
        if len(audio) >= 2:
            audiobook_dirs.add(d.resolve())

    for d in sorted(audiobook_dirs, key=lambda p: str(p)):
        try:
            size = sum(f.stat().st_size for f in d.rglob("*") if f.is_file())
        except (PermissionError, OSError):
            size = 0
        candidates.append(
            Candidate(
                path=str(d),
                name=d.name,
                size=size,
                format=MediaFormat.AUDIOBOOK.value,
                is_dir=True,
            )
        )
        if len(candidates) >= MAX_CANDIDATES:
            return ScanOut(path=str(root), candidates=candidates, truncated=True)

    for f in root.rglob("*"):
        if not f.is_file():
            continue
        ext = f.suffix.lower()
        if ext not in _KNOWN_EXTS:
            continue
        # Skip files inside grouped audiobook directories.
        if any(parent.resolve() in audiobook_dirs for parent in f.parents):
            continue
        cand = _candidate_from_file(f)
        if cand is None:
            continue
        candidates.append(cand)
        if len(candidates) >= MAX_CANDIDATES:
            truncated = True
            break

    return ScanOut(path=str(root), candidates=candidates, truncated=truncated)


def _candidate_from_file(f: Path) -> Candidate | None:
    ext = f.suffix.lower()
    fmt = EXT_TO_FORMAT.get(ext)
    if fmt is None:
        return None
    try:
        size = f.stat().st_size
    except OSError:
        return None
    return Candidate(path=str(f), name=f.name, size=size, format=fmt.value, is_dir=False)


@router.post("/run")
def run_import(
    payload: ImportIn, background: BackgroundTasks, session: Session = Depends(get_session)
) -> dict:
    # Admin only (POST /api/import/...): manual import reads files from any folder the admin points at
    # (as Radarr's does); it only reads there and links or copies into the library.
    # codeql[py/path-injection]
    source = Path(payload.path).expanduser()
    if not source.exists():
        raise HTTPException(status_code=400, detail=tr("path not found: {path}", path=source))

    book = session.get(Book, payload.book_id)
    if book is None:
        raise HTTPException(status_code=404, detail="book not found")

    try:
        fmt = MediaFormat(payload.format)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=tr("unknown format: {format}", format=payload.format)) from e

    # Manual import implies the user wants this format on this book — turn the
    # corresponding `want_*` flag on so the imported Edition shows up in its tab.
    flag_attr = f"want_{fmt.value}"
    if hasattr(book, flag_attr):
        setattr(book, flag_attr, True)

    # Check before a Grab exists: a manual import has no download to retry,
    # so a waiting Grab would sit "in progress" for good.
    target = library_folders.target_for(session, book, fmt)
    if not library_folders.online(target, session):
        raise HTTPException(status_code=409, detail=(
            tr("The library folder “{name}” is offline. Try again once it's back.", name=target.name)))

    grab = Grab(
        book_id=book.id,
        release_title=source.name,
        info_hash=None,
        indexer="manual",
        format=fmt,
        status=GrabStatus.GRABBED,
    )
    session.add(grab)
    session.flush()

    ok = import_grab(session, grab, source)
    if not ok:
        raise HTTPException(status_code=500, detail=grab.error or tr("import failed"))

    session.refresh(grab)
    # Like the queue watcher: tell Kavita / Audiobookshelf (if set up) to rescan.
    edition = session.query(Edition).filter(Edition.book_id == book.id, Edition.format == fmt).first()
    if edition is not None and edition.file_path:
        background.add_task(library_refresh.after_import, [edition.file_path])
    return {"ok": True, "grab_id": grab.id}
