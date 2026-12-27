"""Discovery sweep loop.

Periodically refreshes monitored authors' bibliographies and monitored
series. Each entity is processed in its own session so a slow provider
call doesn't hold one big transaction across the whole loop.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta

from sqlalchemy import or_

from .. import db
from ..models import Author, Series
from . import intervals, loop_status, notifications
from .discovery import refresh_author_books, refresh_series_books

SAMPLE_TITLES_PER_NOTIFICATION = 5

# Threshold for the "stale" cutoff used by sweep_once(stale_only=True)
# and the manual Refresh-stale entry point. 7 days picks up the same
# horizon the Authors/Series UI uses to color a row amber.
STALE_AFTER = timedelta(days=7)

log = logging.getLogger(__name__)


async def sweep_once(stale_only: bool = False) -> dict:
    with db.SessionLocal() as session:
        author_q = session.query(Author).filter(Author.monitored.is_(True))
        series_q = session.query(Series).filter(Series.monitored.is_(True))
        if stale_only:
            cutoff = datetime.now() - STALE_AFTER
            # null last_refreshed_at = "never refreshed since the column
            # existed" — those need attention even more than the
            # genuinely-aged ones, so pull both buckets.
            author_q = author_q.filter(
                or_(Author.last_refreshed_at.is_(None), Author.last_refreshed_at < cutoff)
            )
            series_q = series_q.filter(
                or_(Series.last_refreshed_at.is_(None), Series.last_refreshed_at < cutoff)
            )
        author_ids = [a.id for a in author_q.all()]
        series_ids = [s.id for s in series_q.all()]

    total_added = 0
    total_linked = 0
    authors_swept = 0
    series_swept = 0

    for author_id in author_ids:
        try:
            with db.SessionLocal() as session:
                author = session.get(Author, author_id)
                if author is None:
                    continue
                added = await refresh_author_books(session, author)
                total_added += len(added)
                authors_swept += 1
                if added:
                    notifications.emit(
                        "discovered",
                        added=len(added),
                        source_label=f"author: {author.name}",
                        sample_titles=[b.title for b in added[:SAMPLE_TITLES_PER_NOTIFICATION]],
                    )
        except Exception:
            log.exception("discovery refresh failed for author %d", author_id)

    for series_id in series_ids:
        try:
            with db.SessionLocal() as session:
                series = session.get(Series, series_id)
                if series is None:
                    continue
                result = await refresh_series_books(session, series)
                total_added += len(result["added"])
                total_linked += len(result["linked"])
                series_swept += 1
                if result["added"]:
                    notifications.emit(
                        "discovered",
                        added=len(result["added"]),
                        source_label=f"series: {series.name}",
                        sample_titles=[
                            b.title for b in result["added"][:SAMPLE_TITLES_PER_NOTIFICATION]
                        ],
                    )
        except Exception:
            log.exception("discovery refresh failed for series %d", series_id)

    return {
        "authors_swept": authors_swept,
        "series_swept": series_swept,
        "added": total_added,
        "linked": total_linked,
    }


async def discovery_loop() -> None:
    log.info("discovery sweep started (current interval=%ds)", intervals.get_interval("discovery"))
    try:
        while True:
            if loop_status.is_paused("discovery"):
                await asyncio.sleep(intervals.get_interval("discovery"))
                continue
            try:
                result = await sweep_once()
            except Exception as e:
                log.exception("discovery sweep iteration crashed")
                result = {"error": f"crash: {e}"}
            try:
                loop_status.record_run("discovery", result)
            except Exception:
                log.exception("discovery sweep iteration: failed to record status")
            await asyncio.sleep(intervals.get_interval("discovery"))
    except asyncio.CancelledError:
        log.info("discovery sweep stopped")
        raise
