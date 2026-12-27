"""Look after Bindarr's downloads between grab and import,
the way Sonarr/Radarr's "Completed / Failed Download Handling" does.

Runs on every queue-watcher poll, after the imports:

1. Stalled or failed downloads. A GRABBED download whose progress hasn't moved for
   `stalled_download_hours` (default 6; 0 = off), or that qBittorrent reports as
   errored, is handled like this:
   * public site: the grab is marked failed, the release goes on the blocklist,
     the torrent and its files are removed from qBittorrent, and the book is
     searched again right away (another release gets its turn).
   * private tracker or unknown: never removed (private trackers count a
     removed download as a hit and run). The grab is only flagged (its error
     text says why) and a notification goes out, once.
   Paused, stopped or queued downloads don't count as stalled: the clock
   restarts when they run again.
   A download that disappears from qBittorrent for MISSING_MINUTES is dropped
   (failed, not blocklisted), and the book is searched again.

2. Seeding rules (services.seeding): any Bindarr torrent whose share limits don't
   match its site's rule gets them set (private: no limit; public: the public rule).

3. Finished public downloads: once imported and done seeding (qBittorrent stopped
   it at the public seeding goal), the torrent and its files are removed from the
   seedbox when `remove_completed_public` is on (default). Private-tracker torrents are
   never removed by Bindarr.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..models import Grab, GrabStatus
from . import blocklist, book_status, knobs, notifications, search_backoff, seeding

log = logging.getLogger(__name__)

STALLED_HOURS_DEFAULT = 6
MISSING_MINUTES = 10
MISSING_MARK = -1.0  # progress_seen value meaning "not in qBittorrent since progress_changed_at"
FLAG_PREFIX = "Flagged: "

ERROR_STATES = {"error", "missingFiles"}
# The clock doesn't run while the download is held on purpose.
HELD_STATES = {
    "pausedDL", "stoppedDL", "queuedDL", "checkingDL", "checkingResumeData",
    "moving", "allocating",
}
SEED_DONE_STATES = {"pausedUP", "stoppedUP"}


def stalled_hours() -> int:
    return knobs.get_int("stalled_download_hours", STALLED_HOURS_DEFAULT, lo=0, hi=720)


def remove_public_enabled() -> bool:
    return knobs.get_bool("remove_completed_public", True)


async def run(session: Session, client, by_hash: dict, now: datetime | None = None) -> dict:
    """One pass. `by_hash` = every torrent in Bindarr's qBittorrent category, by hash.
    Never raises for one torrent's trouble; commits at the end."""
    now = now or datetime.now()
    out = {"failed": 0, "flagged": 0, "limits_set": 0, "removed": 0}
    pmap = None

    async def privacy(grab: Grab) -> bool | None:
        nonlocal pmap
        if grab.private is not None:
            return grab.private
        if pmap is None:
            pmap = await seeding.privacy_map()
        value = seeding.is_private(grab.indexer, pmap)
        if value is not None:
            grab.private = value
        return value

    # Only grabs sent to this client: after switching download clients, the
    # other client's downloads aren't "missing" (they just aren't listed here).
    client_name = getattr(client, "name", None)

    def mine(query):
        if not client_name:
            return query
        return query.filter(or_(Grab.download_client == client_name, Grab.download_client.is_(None)))

    label = getattr(client, "label", None) or "the download client"

    # 1. Downloads still in flight.
    active = mine(
        session.query(Grab)
        .filter(Grab.status == GrabStatus.GRABBED, Grab.info_hash.isnot(None))
    ).all()
    hours = stalled_hours()
    for grab in active:
        job = by_hash.get(grab.info_hash)
        try:
            if job is None:
                if grab.progress_seen != MISSING_MARK:
                    grab.progress_seen = MISSING_MARK
                    grab.progress_changed_at = now
                elif grab.progress_changed_at and now - grab.progress_changed_at >= timedelta(minutes=MISSING_MINUTES):
                    _drop_missing(session, grab)
                    out["failed"] += 1
                continue
            if job.completed:
                continue  # import waits for the local copy; nothing to judge
            reason = None
            if job.state in ERROR_STATES:
                reason = f"{label[:1].upper()}{label[1:]} reports the download as {job.state}"
            else:
                progress = float(job.progress or 0.0)
                seen = grab.progress_seen
                if seen is None or seen == MISSING_MARK or progress > seen + 1e-6 or job.state in HELD_STATES:
                    grab.progress_seen = progress
                    grab.progress_changed_at = now
                elif grab.progress_changed_at is None:
                    grab.progress_changed_at = now
                elif hours > 0 and now - grab.progress_changed_at >= timedelta(hours=hours):
                    reason = f"No download progress for {hours} hours (stuck at {progress * 100:.0f}%)"
            if reason is None:
                continue
            private = await privacy(grab)
            if seeding.treat_as_private(private):
                if not (grab.error or "").startswith(FLAG_PREFIX):
                    grab.error = f"{FLAG_PREFIX}{reason}. Left in {label}: private-tracker downloads are never removed."
                    _notify(grab, grab.error)
                    out["flagged"] += 1
            else:
                await _fail_public(session, client, grab, reason)
                out["failed"] += 1
        except Exception:
            log.exception("download care: grab %s", grab.id)

    # 2. Seeding rules, for every torrent Bindarr still has in qBittorrent.
    session.flush()  # SessionLocal has autoflush=False
    if seeding.rules_enabled():
        live = (
            session.query(Grab)
            .filter(
                Grab.info_hash.in_(list(by_hash.keys())),
                Grab.status.in_([GrabStatus.GRABBED, GrabStatus.IMPORTING, GrabStatus.IMPORTED]),
                Grab.removed_from_client_at.is_(None),
            )
            .all()
        ) if by_hash else []
        done: set[str] = set()
        for grab in live:
            if grab.info_hash in done:
                continue
            job = by_hash.get(grab.info_hash)
            if job is None:
                continue
            private = await privacy(grab)
            if not seeding.limits_match(job, private):
                if await seeding.apply(client, grab.info_hash, private):
                    out["limits_set"] += 1
            done.add(grab.info_hash)

    # 3. Finished public downloads.
    session.flush()  # SessionLocal has autoflush=False
    if remove_public_enabled():
        finished = mine(
            session.query(Grab)
            .filter(
                Grab.status == GrabStatus.IMPORTED,
                Grab.info_hash.isnot(None),
                Grab.removed_from_client_at.is_(None),
            )
        ).all()
        for grab in finished:
            private = await privacy(grab)
            if private is not False:
                continue  # private / unknown: never removed
            job = by_hash.get(grab.info_hash)
            if job is None:
                grab.removed_from_client_at = now  # already gone
                continue
            if job.state not in SEED_DONE_STATES:
                continue  # still seeding towards the public goal
            try:
                await client.remove(grab.info_hash, delete_files=True)
                grab.removed_from_client_at = now
                out["removed"] += 1
                log.info("download care: removed finished public torrent for grab %d (%s)", grab.id, grab.release_title)
            except Exception as e:
                log.warning("download care: could not remove torrent for grab %d: %s", grab.id, e)

    session.commit()
    return out


async def _fail_public(session: Session, client, grab: Grab, reason: str) -> None:
    grab.status = GrabStatus.FAILED
    grab.error = reason
    blocklist.add(session, grab.book_id, grab.format, grab.release_title, grab.indexer, reason)
    try:
        await client.remove(grab.info_hash, delete_files=True)
        grab.removed_from_client_at = datetime.now()
    except Exception as e:
        log.warning("download care: could not remove failed torrent for grab %d: %s", grab.id, e)
    search_backoff.reset(session, grab.book_id, grab.format)
    if grab.book is not None:
        book_status.recompute(session, grab.book)
    _notify(grab, f"{reason}. Removed and blocklisted; another release will be searched.")
    log.info("download care: grab %d failed (%s): %s", grab.id, grab.release_title, reason)


def _drop_missing(session: Session, grab: Grab) -> None:
    reason = f"The download disappeared from qBittorrent (gone for {MISSING_MINUTES}+ minutes)"
    grab.status = GrabStatus.FAILED
    grab.error = reason
    grab.removed_from_client_at = datetime.now()
    search_backoff.reset(session, grab.book_id, grab.format)
    if grab.book is not None:
        book_status.recompute(session, grab.book)
    _notify(grab, reason + ". It will be searched again.")
    log.info("download care: grab %d dropped: %s", grab.id, reason)


def _notify(grab: Grab, reason: str) -> None:
    book = grab.book
    notifications.emit(
        "grab_failed",
        book_title=book.title if book else "?",
        book_author=book.author.name if book is not None and book.author else None,
        cover_url=book.cover_url if book else None,
        format=grab.format.value if grab.format else "",
        release_title=grab.release_title,
        reason=reason,
    )
