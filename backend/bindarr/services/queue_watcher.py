"""Background watcher that imports finished grabs.

Runs as an asyncio task started in FastAPI's lifespan. Polls the download client every
`POLL_INTERVAL_SECONDS`, finds completed torrents in the `bindarr` category,
matches them to GRABBED rows by info_hash, and runs the import pipeline.

If no download client is configured the loop is a no-op — Bindarr stays useful
without a download client.
"""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

from ..db import SessionLocal
from ..download import DownloadClientUnavailable, get_active_client
from ..models import Edition, Grab, GrabStatus
from . import intervals, loop_status
from . import download_care, library_refresh, path_mappings
from .import_pipeline import import_grab

log = logging.getLogger(__name__)

MANAGED_CATEGORY = "bindarr"


def _landed(job) -> bool:
    """True once the torrent's files are all on this machine.

    The seedbox copy job brings finished torrents over a few minutes after they
    complete, holding files in rsync's .~tmp~ folders until the whole torrent is
    copied. Until the local copy has at least the torrent's size on disk, the grab
    stays GRABBED and the next poll looks again (instead of failing for good).
    """
    p = Path(job.content_path)
    try:
        if p.is_file():
            have = p.stat().st_size
        elif p.is_dir():
            have = 0
            for dirpath, dirnames, filenames in os.walk(p):
                # .rsync-partial: the copy job's --partial-dir / --delay-updates
                # holding area.
                dirnames[:] = [d for d in dirnames if d not in (".~tmp~", ".rsync-partial")]
                for f in filenames:
                    have += (Path(dirpath) / f).stat().st_size
        else:
            return False
    except OSError:
        return False
    return have > 0 and (not job.size_bytes or have >= job.size_bytes)


async def poll_once() -> dict:
    """Single watcher iteration. Safe to call manually for dev/test."""
    try:
        client = get_active_client()
    except DownloadClientUnavailable:
        return {"checked": 0, "imported": 0, "skipped": "download client not configured"}

    try:
        # Paths as Bindarr sees them (Settings > Download clients > Remote path mappings).
        torrents = path_mappings.localize_jobs(await client.list(category=MANAGED_CATEGORY))
    except Exception as e:
        log.warning("queue watcher: %s list failed: %s", client.name, e)
        return {"checked": 0, "imported": 0, "error": str(e)}

    completed_by_hash = {
        t.client_id: t for t in torrents if t.completed and t.content_path and _landed(t)
    }
    by_hash = {t.client_id: t for t in torrents}

    imported = 0
    imported_paths: list[str] = []
    care: dict = {}
    with SessionLocal() as session:
        pending = (
            session.query(Grab)
            .filter(
                Grab.status == GrabStatus.GRABBED,
                Grab.info_hash.in_(list(completed_by_hash.keys())),
            )
            .all()
        ) if completed_by_hash else []
        for grab in pending:
            torrent = completed_by_hash[grab.info_hash]
            ok = import_grab(session, grab, Path(torrent.content_path))
            if ok:
                imported += 1
                edition = (
                    session.query(Edition)
                    .filter(Edition.book_id == grab.book_id, Edition.format == grab.format)
                    .first()
                )
                if edition is not None and edition.file_path:
                    imported_paths.append(edition.file_path)

        # Stalled/failed downloads, seeding rules, and
        # removing finished public torrents (services.download_care).
        try:
            care = await download_care.run(session, client, by_hash)
        except Exception:
            log.exception("queue watcher: download care failed")
            session.rollback()

    # Tell Kavita and Audiobookshelf about the new files (each optional).
    if imported_paths:
        try:
            await library_refresh.after_import(imported_paths)
        except Exception:
            log.exception("queue watcher: library rescan failed")

    result = {"checked": len(torrents), "imported": imported}
    if completed_by_hash:
        result["pending"] = len(completed_by_hash)
    result.update({k: v for k, v in care.items() if v})
    return result


async def watcher_loop() -> None:
    log.info("queue watcher started (current interval=%ds)", intervals.get_interval("watcher"))
    try:
        while True:
            # The daily backup rides on this short loop (the rescan loop can
            # be set to a week). No-op when off or taken in the last 24 h.
            try:
                from . import backup

                await asyncio.to_thread(backup.maybe_run_auto_backup)
            except Exception:
                log.exception("queue watcher: scheduled backup check failed")
            # Likewise the daily update check (quiet when offline or off).
            try:
                from . import update_check

                await update_check.check()
            except Exception:
                log.exception("queue watcher: update check failed")
            if loop_status.is_paused("watcher"):
                # Operator paused via System → Tasks. Honor the
                # interval sleep so we re-check the pause flag on the
                # normal cadence; don't record a result (paused is a
                # state, not an iteration outcome).
                await asyncio.sleep(intervals.get_interval("watcher"))
                continue
            try:
                result = await poll_once()
            except Exception as e:
                # An unhandled exception here means a code bug, not a
                # known integration failure — record it so the operator
                # sees the loop's last_result is "error" on Schedules
                # rather than silently going stale.
                log.exception("queue watcher iteration crashed")
                result = {"error": f"crash: {e}"}
            try:
                loop_status.record_run("watcher", result)
            except Exception:
                log.exception("queue watcher iteration: failed to record status")
            await asyncio.sleep(intervals.get_interval("watcher"))
    except asyncio.CancelledError:
        log.info("queue watcher stopped")
        raise
