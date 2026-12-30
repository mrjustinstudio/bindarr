"""Logs page API: recent log lines (filterable) and the log files on disk."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse

from ..services import logbuffer
from ..words import tr

router = APIRouter()

LevelName = str


@router.get("/system/logs")
def get_logs(
    level: LevelName | None = Query(None, description="Minimum level: DEBUG, INFO, WARNING, ERROR"),
    q: str | None = Query(None, max_length=200, description="Text to look for"),
    before_id: int | None = Query(None, ge=1, description="Only lines older than this id"),
    limit: int = Query(200, ge=1, le=1000),
) -> dict:
    if level and not logbuffer.level_number(level):
        raise HTTPException(status_code=400, detail=tr("Unknown level {level}", level=repr(level)))
    entries = logbuffer.buffer.query(level=level, q=q, before_id=before_id, limit=limit)
    return {
        "entries": entries,
        "has_more": len(entries) == limit,
        "kept": len(logbuffer.buffer),
        "capacity": logbuffer.MAX_RECORDS,
        "counts": logbuffer.buffer.counts(),
        "files_on": logbuffer.log_dir() is not None,
    }


@router.delete("/system/logs")
def clear_logs() -> dict:
    """Empty the in-memory list. Log files are kept."""
    return {"cleared": logbuffer.buffer.clear()}


@router.get("/system/logs/files")
def get_log_files() -> dict:
    d = logbuffer.log_dir()
    return {"folder": str(d) if d else None, "files": logbuffer.list_files()}


@router.get("/system/logs/files/{name}")
def download_log_file(name: str) -> FileResponse:
    p = logbuffer.file_path(name)
    if p is None:
        raise HTTPException(status_code=404, detail="No such log file")
    # Admin only; p comes from logbuffer.file_path, which only accepts bindarr.log[.N] in the log folder.
    # codeql[py/path-injection]
    return FileResponse(p, media_type="text/plain; charset=utf-8", filename=name)
