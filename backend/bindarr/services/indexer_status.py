"""Indexer back-off.

When an indexer refuses a grab with HTTP 429 (too many requests, a tracker's
daily cap) or a 5xx, the fault is the indexer's, not the release's. The whole
indexer is paused, for longer after each refusal in a row (as Readarr does):
5 min, 15 min, 1 h, 3 h, 6 h, 12 h, then 24 h each time. A successful grab
resets it. While an indexer is paused the grab sweep leaves its releases
alone, so a capped private tracker isn't asked again and again.

Times are naive UTC in the database and leave the API as ISO with an offset.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from ..models import IndexerStatus

STEPS = (
    timedelta(minutes=5),
    timedelta(minutes=15),
    timedelta(hours=1),
    timedelta(hours=3),
    timedelta(hours=6),
    timedelta(hours=12),
    timedelta(hours=24),
)

# How download/qbittorrent.py and sabnzbd.py word an indexer's refusal to hand
# over the .torrent or .nzb. "qBittorrent returned HTTP 503" is the download
# client's own trouble and doesn't count.
_REFUSED = re.compile(r"Download refused \(HTTP (\d{3})\)")


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def is_refusal(message: str | None) -> bool:
    """True when the indexer itself said no: 429, a grab limit, or a 5xx when
    asked for the release file."""
    m = message or ""
    low = m.lower()
    if "too many requests" in low or "grab limit" in low or "limit reached" in low:
        return True
    for code in _REFUSED.findall(m):
        n = int(code)
        if n == 429 or 500 <= n <= 599:
            return True
    return False


def pause_for(failures: int) -> timedelta:
    return STEPS[min(max(failures, 1), len(STEPS)) - 1]


def record_failure(session: Session, name: str | None, error: str, now: datetime | None = None) -> IndexerStatus | None:
    """Count a refusal and pause the indexer. Flushes; the caller commits."""
    if not name:
        return None
    now = now or utcnow()
    # Insert-or-keep in one statement: a manual grab and the sweep can both
    # count a refusal from the same indexer at once.
    session.execute(sqlite_insert(IndexerStatus).values(name=name, failures=0)
                    .on_conflict_do_nothing(index_elements=[IndexerStatus.name]))
    row = session.get(IndexerStatus, name, populate_existing=True)
    row.failures = (row.failures or 0) + 1
    row.paused_until = now + pause_for(row.failures)
    row.last_error = (error or "")[:1000]
    row.last_failure_at = now
    session.flush()
    return row


def record_success(session: Session, name: str | None, now: datetime | None = None) -> None:
    if not name:
        return
    row = session.get(IndexerStatus, name)
    if row is None:
        return
    row.failures = 0
    row.paused_until = None
    row.last_success_at = now or utcnow()
    session.flush()


def paused(session: Session, now: datetime | None = None) -> dict[str, datetime]:
    """Indexers paused right now: name -> paused_until (UTC)."""
    now = now or utcnow()
    return {
        r.name: r.paused_until
        for r in session.query(IndexerStatus).filter(IndexerStatus.paused_until > now).all()
    }


def resume(session: Session, name: str) -> bool:
    """Lift a pause by hand. The refusal count stays, so a new refusal pauses
    for the next step up. Returns False when there was nothing to lift."""
    row = session.get(IndexerStatus, name)
    if row is None or row.paused_until is None:
        return False
    row.paused_until = None
    session.flush()
    return True


def iso(dt: datetime | None) -> str | None:
    return dt.replace(tzinfo=UTC).isoformat() if dt else None


def describe(session: Session, now: datetime | None = None) -> list[dict]:
    """Every indexer that has refused a grab, for the API and health."""
    now = now or utcnow()
    out = []
    for r in session.query(IndexerStatus).order_by(IndexerStatus.name).all():
        is_paused = r.paused_until is not None and r.paused_until > now
        out.append({
            "name": r.name,
            "paused": is_paused,
            "paused_until": iso(r.paused_until) if is_paused else None,
            "failures": r.failures or 0,
            "last_error": r.last_error,
            "last_failure_at": iso(r.last_failure_at),
            "last_success_at": iso(r.last_success_at),
        })
    return out
