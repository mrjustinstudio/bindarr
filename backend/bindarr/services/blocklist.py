"""Sonarr/Radarr-style blocklist.

A release lands here when it could not be added to the download client, or its
download stalled, errored or vanished. The grab sweep never picks a blocklisted
release again for that book and format; removing the entry (Activity page)
allows it again.

One exception: an indexer's daily grab limit (Prowlarr answers 429, e.g. a
tracker's few-a-day cap) is not the release's fault, so such a failure only keeps the
release aside for LIMIT_HOURS instead of blocklisting it.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from ..models import BlocklistEntry, Grab, GrabStatus, MediaFormat

LIMIT_HOURS = 20
LIMIT_TAG = "[limit] "


def is_limit_error(message: str | None) -> bool:
    m = (message or "").lower()
    return (
        "429" in m
        or "grab limit" in m
        or "limit reached" in m
        or "too many requests" in m
    )


def add(
    session: Session,
    book_id: int,
    fmt: MediaFormat,
    release_title: str,
    indexer: str | None,
    reason: str | None,
) -> BlocklistEntry | None:
    """Add an entry unless the same (book, format, title) is already there. Flushes so
    a second add in the same session sees it; caller commits."""
    if not release_title:
        return None
    existing = (
        session.query(BlocklistEntry)
        .filter(
            BlocklistEntry.book_id == book_id,
            BlocklistEntry.format == fmt,
            BlocklistEntry.release_title == release_title,
        )
        .first()
    )
    if existing is not None:
        return existing
    entry = BlocklistEntry(
        book_id=book_id,
        format=fmt,
        release_title=release_title,
        indexer=indexer,
        reason=(reason or "")[:2000] or None,
    )
    session.add(entry)
    session.flush()
    return entry


def skip_titles(session: Session, book_id: int, fmt: MediaFormat, now: datetime | None = None) -> set[str]:
    """Release titles the sweep must not pick for this book and format."""
    now = now or datetime.now()
    titles = {
        t
        for (t,) in session.query(BlocklistEntry.release_title)
        .filter(BlocklistEntry.book_id == book_id, BlocklistEntry.format == fmt)
        .all()
    }
    cutoff = now - timedelta(hours=LIMIT_HOURS)
    for title, error, created in (
        session.query(Grab.release_title, Grab.error, Grab.created_at)
        .filter(
            Grab.book_id == book_id,
            Grab.format == fmt,
            Grab.status == GrabStatus.FAILED,
        )
        .all()
    ):
        if (error or "").startswith(LIMIT_TAG) and created is not None and created >= cutoff:
            titles.add(title)
    return titles


def migrate_failed_grabs(session: Session) -> int:
    """One-off: FAILED grabs recorded before the blocklist existed (an older build
    skipped them by title) become blocklist entries, so behaviour carries over and
    the operator can see and clear them. Grab-limit failures are left out.
    Idempotent. Caller commits."""
    added = 0
    rows = (
        session.query(Grab)
        .filter(Grab.status == GrabStatus.FAILED)
        .all()
    )
    for g in rows:
        if not g.release_title or (g.error or "").startswith(LIMIT_TAG) or is_limit_error(g.error):
            continue
        already = (
            session.query(BlocklistEntry.id)
            .filter(
                BlocklistEntry.book_id == g.book_id,
                BlocklistEntry.format == g.format,
                BlocklistEntry.release_title == g.release_title,
            )
            .first()
        )
        if already is not None:
            continue
        add(session, g.book_id, g.format, g.release_title, g.indexer, g.error)
        added += 1
    return added
