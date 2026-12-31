import logging
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session, joinedload

from ..db import get_session
from ..download import DownloadClientUnavailable, get_active_client
from ..models import Book, BookStatus, Grab, GrabStatus
from ..services import path_mappings
from ..services.logbuffer import error_text
from ..services.import_pipeline import import_grab
from ..services.queue_watcher import MANAGED_CATEGORY, poll_once
from ..words import tr

log = logging.getLogger(__name__)

router = APIRouter()

# Same threshold the Activity page uses to surface "stuck" grabs.
# Lives here so the sidebar attention badge agrees with the page —
# they should never disagree about what counts as stuck.
STUCK_THRESHOLD = timedelta(hours=24)


class GrabOut(BaseModel):
    id: int
    book_id: int
    book_title: str | None
    book_author: str | None
    book_cover_url: str | None
    release_title: str
    info_hash: str | None
    indexer: str | None
    status: GrabStatus
    error: str | None
    created_at: datetime
    imported_at: datetime | None


class ActiveGrabOut(GrabOut):
    progress: float | None = None
    client_state: str | None = None
    completed: bool = False
    # Best-effort transfer telemetry from the download client. None when
    # unavailable (download client unreachable, torrent paused/completed,
    # etc) — consumers render an em-dash rather than a misleading 0.
    download_speed_bytes_sec: int | None = None
    eta_seconds: int | None = None


def _to_out(grab: Grab) -> GrabOut:
    book = grab.book
    return GrabOut(
        id=grab.id,
        book_id=grab.book_id,
        book_title=book.title if book else None,
        book_author=(book.author.name if book and book.author else None),
        book_cover_url=book.cover_url if book else None,
        release_title=grab.release_title,
        info_hash=grab.info_hash,
        indexer=grab.indexer,
        status=grab.status,
        error=grab.error,
        created_at=grab.created_at,
        imported_at=grab.imported_at,
    )


def _q(session: Session):
    return session.query(Grab).options(joinedload(Grab.book).joinedload(Book.author))


@router.get("", response_model=list[GrabOut])
def list_queue(
    book_id: int | None = None,
    status: GrabStatus | None = None,
    limit: int = 100,
    order: str = "newest",
    session: Session = Depends(get_session),
) -> list[GrabOut]:
    """List grabs. `order=oldest` flips the default newest-first sort —
    useful for failed-grab triage where the stuck-for-weeks rows are
    the actionable ones, not the just-failed ones (which qBittorrent
    might still self-resolve)."""
    sort = Grab.created_at.asc() if order == "oldest" else Grab.created_at.desc()
    q = _q(session).order_by(sort)
    if book_id is not None:
        q = q.filter(Grab.book_id == book_id)
    if status is not None:
        q = q.filter(Grab.status == status)
    return [_to_out(g) for g in q.limit(limit).all()]


@router.get("/active", response_model=list[ActiveGrabOut])
async def list_active(session: Session = Depends(get_session)) -> list[ActiveGrabOut]:
    """In-flight grabs with progress merged in from the download client.

    A download client failure is non-fatal — we still return the grabs, just without
    progress data. The Activity page renders an indeterminate state.
    """
    grabs = (
        _q(session)
        .filter(Grab.status.in_([GrabStatus.GRABBED, GrabStatus.IMPORTING]))
        .order_by(Grab.created_at.desc())
        .all()
    )

    by_hash: dict[str, object] = {}
    try:
        client = get_active_client()
        for t in path_mappings.localize_jobs(await client.list(category=MANAGED_CATEGORY)):
            by_hash[t.client_id] = t
    except DownloadClientUnavailable:
        pass
    except Exception:
        pass  # best effort

    out: list[ActiveGrabOut] = []
    for grab in grabs:
        base = _to_out(grab).model_dump()
        torrent = by_hash.get(grab.info_hash) if grab.info_hash else None
        out.append(
            ActiveGrabOut(
                **base,
                progress=getattr(torrent, "progress", None),
                client_state=getattr(torrent, "state", None),
                completed=getattr(torrent, "completed", False),
                download_speed_bytes_sec=getattr(torrent, "download_speed_bytes_sec", None),
                eta_seconds=getattr(torrent, "eta_seconds", None),
            )
        )
    return out


@router.get("/attention")
def queue_attention(session: Session = Depends(get_session)) -> dict:
    """Lightweight counts feeding the sidebar badges.

    Three signals worth a glance from any page:
      - failed: anything in GrabStatus.FAILED. The operator usually wants
        to retry or remove these; they don't self-heal.
      - stuck:  GRABBED/IMPORTING grabs older than the 24h threshold —
        qBittorrent's resolution windows are minutes-to-hours, so 24h+
        means the operator's attention is needed.
      - wanted: monitored books the auto-grab sweep is still trying to
        acquire. Shown as a neutral count on the sidebar Wanted link
        rather than a red badge — wanted is informational, not alerting.

    Cheap by design — three count queries, no joins, no qBit round-trip.
    Polled by the sidebar so it's hit on every page; if this gets
    expensive we'd cache, but at typical library sizes the count
    queries are sub-millisecond.
    """
    failed = session.query(Grab).filter(Grab.status == GrabStatus.FAILED).count()
    stuck_cutoff = datetime.now() - STUCK_THRESHOLD
    stuck = (
        session.query(Grab)
        .filter(Grab.status.in_([GrabStatus.GRABBED, GrabStatus.IMPORTING]))
        .filter(Grab.created_at <= stuck_cutoff)
        .count()
    )
    wanted = (
        session.query(Book)
        .filter(Book.monitored.is_(True))
        .filter(Book.status == BookStatus.WANTED)
        .count()
    )
    return {"failed": failed, "stuck": stuck, "wanted": wanted}


@router.delete("/{grab_id}", status_code=204)
def delete_grab(grab_id: int, session: Session = Depends(get_session)) -> None:
    grab = session.get(Grab, grab_id)
    if grab is None:
        raise HTTPException(status_code=404, detail="grab not found")
    session.delete(grab)
    session.commit()


class BulkGrabs(BaseModel):
    grab_ids: list[int]


@router.post("/bulk/delete")
def bulk_delete(
    payload: BulkGrabs, session: Session = Depends(get_session)
) -> dict:
    """Bulk-delete grab rows. Idempotent on missing IDs (returns the count
    actually deleted, not the count requested)."""
    if not payload.grab_ids:
        return {"deleted": 0}
    deleted = (
        session.query(Grab)
        .filter(Grab.id.in_(payload.grab_ids))
        .delete(synchronize_session=False)
    )
    session.commit()
    return {"deleted": deleted}


@router.post("/bulk/retry")
async def bulk_retry(
    payload: BulkGrabs, session: Session = Depends(get_session)
) -> dict:
    """Bulk-retry failed grabs. Skips non-FAILED rows and rows without
    info_hash (which would 400 from the single-grab endpoint anyway).
    Best-effort across the batch — one failure doesn't fail the rest."""
    if not payload.grab_ids:
        return {"retried": 0, "skipped": 0, "errors": []}

    grabs = (
        session.query(Grab)
        .filter(
            Grab.id.in_(payload.grab_ids),
            Grab.status == GrabStatus.FAILED,
            Grab.info_hash.isnot(None),
        )
        .all()
    )
    skipped = len(payload.grab_ids) - len(grabs)
    if not grabs:
        return {"retried": 0, "skipped": skipped, "errors": []}

    try:
        client = get_active_client()
    except DownloadClientUnavailable as e:
        # Admin only. DownloadClientUnavailable's text is Bindarr's own "set it up in Settings" message, no traceback.
        # codeql[py/stack-trace-exposure]
        return {
            "retried": 0,
            "skipped": skipped + len(grabs),
            "errors": [f"download client: {e}"],
        }

    try:
        torrents = path_mappings.localize_jobs(await client.list(category=MANAGED_CATEGORY))
    except Exception:  # noqa: BLE001
        # The client's own error can hold its address and key: log it, say less.
        log.warning("bulk retry: the download client's list failed", exc_info=True)
        return {
            "retried": 0,
            "skipped": skipped + len(grabs),
            "errors": [tr("The download client didn't answer. The log has the details.")],
        }

    by_hash = {t.client_id: t for t in torrents}
    retried = 0
    errors: list[str] = []
    for grab in grabs:
        torrent = by_hash.get(grab.info_hash) if grab.info_hash else None
        if torrent is None or not torrent.content_path:
            skipped += 1
            continue
        grab.status = GrabStatus.GRABBED
        grab.error = None
        session.commit()
        try:
            ok = import_grab(session, grab, Path(torrent.content_path))
            if ok:
                retried += 1
            else:
                errors.append(f"{grab.id}: {grab.error or 'import failed'}")
        except Exception:  # noqa: BLE001
            log.warning("bulk retry: import of grab %s failed", grab.id, exc_info=True)
            errors.append(f"{grab.id}: " + tr("The import failed. The log has the details."))
    # Admin only. errors holds set sentences, and grab.error, which import_grab only
    # sets to Bindarr's own words (ImportProblem / OutsideLibrary) or IMPORT_FAILED.
    # codeql[py/stack-trace-exposure]
    return {"retried": retried, "skipped": skipped, "errors": errors}


@router.post("/process")
async def process_queue() -> dict:
    """Run a single watcher iteration immediately (manual trigger)."""
    return await poll_once()


@router.post("/{grab_id}/retry")
async def retry_grab(
    grab_id: int, session: Session = Depends(get_session)
) -> dict:
    """Re-attempt import for a failed Grab.

    Looks up the matching download in the download client by info_hash and runs the
    import pipeline again. Useful when an auto-import failed (bad release,
    missing metadata) and the user fixed something.
    """
    grab = session.get(Grab, grab_id)
    if grab is None:
        raise HTTPException(status_code=404, detail="grab not found")
    if grab.status != GrabStatus.FAILED:
        raise HTTPException(
            status_code=400,
            detail=tr(
                "grab is in {status} state; only failed grabs can retry", status=grab.status
            ),
        )
    if not grab.info_hash:
        raise HTTPException(
            status_code=400,
            detail="grab has no info_hash (likely a non-magnet release); use manual import",
        )

    try:
        client = get_active_client()
    except DownloadClientUnavailable as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    try:
        torrents = path_mappings.localize_jobs(await client.list(category=MANAGED_CATEGORY))
    except Exception as e:
        raise HTTPException(
            status_code=502,
            detail=tr("{client} connection failed: {reason}", client=client.label, reason=error_text(e)),
        ) from e

    match = next((t for t in torrents if t.client_id == grab.info_hash), None)
    if match is None or not match.content_path:
        raise HTTPException(
            status_code=404,
            detail=tr("download not found in {client} (was it removed?)", client=client.label),
        )

    grab.status = GrabStatus.GRABBED
    grab.error = None
    session.commit()

    ok = import_grab(session, grab, Path(match.content_path))
    return {"ok": ok, "grab_id": grab.id}
