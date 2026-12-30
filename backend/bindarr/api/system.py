import asyncio
import logging
import os
import signal
import time
from datetime import datetime, timedelta
from pathlib import Path

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, PlainTextResponse
from sqlalchemy import and_, case, distinct, exists, func
from sqlalchemy.orm import Session, joinedload

from .. import __version__, db, runtime_config, users
from ..config import settings
from ..db import engine, get_session
from .. import download
from .download_clients import run_test as run_download_client_test
from ..indexers import ProwlarrIndexer, ProwlarrUnavailable
from ..models import (
    Author,
    Book,
    BookStatus,
    Edition,
    Grab,
    GrabStatus,
    MediaFormat,
    Series,
)
from ..services import backup as _backup
from ..services import book_status, connection_tests
from ..services import calibre as _calibre
from ..services import events as _events
from ..services.grab_sweep import grab_sweep_once
from ..services.quality import get_profile
from ..services.loop_status import all_status, record_run, set_paused
from ..services.queue_watcher import poll_once
from ..services.import_lists import sync_all as sync_import_lists
from ..services.rescan import rescan_all
from ..services.sweep import sweep_once
from ..services.logbuffer import redact
from ..words import keep, tr, tr_n

log = logging.getLogger(__name__)


_LOOP_RUNNERS = {
    "watcher": poll_once,
    "grab": grab_sweep_once,
    "discovery": sweep_once,
    "rescan": lambda: rescan_all(only_missing=True),
    "lists": sync_import_lists,
}

router = APIRouter()


@router.get("/system/status")
def status() -> dict:
    return {
        "app": "bindarr",
        "version": __version__,
        "media_types": ["ebook", "audiobook", "comic", "magazine", "manga"],
        # A newer Bindarr used this database: timed searches are paused
        # (grab_sweep.timers_paused) and admins see a banner.
        "schema_ahead": db.SCHEMA_AHEAD,
    }


async def _probe_prowlarr() -> dict:
    """Status payload for the Prowlarr integration. configured/ok are
    distinct: not-configured means the operator hasn't set a URL yet, ok
    means we successfully reached and authenticated. Errors render
    inline on the dashboard so the operator can act without bouncing
    to Settings."""
    if not runtime_config.get_with_fallback("prowlarr_url"):
        return {"configured": False, "ok": False, "error": None}
    try:
        indexer = ProwlarrIndexer.from_config()
    except ProwlarrUnavailable as e:
        return {"configured": True, "ok": False, "error": tr(str(e))}
    try:
        info = await indexer.test()
    except httpx.HTTPStatusError as e:
        if e.response.status_code in (401, 403):
            return {"configured": True, "ok": False, "error": tr("Authentication failed")}
        return {"configured": True, "ok": False, "error": f"HTTP {e.response.status_code}"}
    except httpx.HTTPError as e:
        return {
            "configured": True,
            "ok": False,
            "error": tr("Connection failed: {reason}", reason=redact(str(e))),
        }
    return {"configured": True, "ok": True, "error": None, **info}


async def _probe_download_client() -> dict:
    """Status payload for the active download client (qBittorrent, Deluge,
    Transmission or SABnzbd). Same shape as the Prowlarr probe, plus the
    client's `name` and `label`."""
    name = download.active_name()
    if name is None:
        return {"configured": False, "ok": False, "error": None, "name": None, "label": None}
    meta = {"name": name, "label": download.client_label(name)}
    if not download.CLIENTS[name].is_configured():
        return {"configured": False, "ok": False, "error": None, **meta}
    result = await run_download_client_test(name)
    return {"configured": True, "error": None, **result, **meta}


_PROBE_KEY = "_health_probe"


def _probe_db_write() -> dict:
    """Write a row, read it back and delete it in one transaction, then
    commit: a real write to the file that leaves nothing behind (an older
    build kept a row per call). Catches a read-only, full or locked file."""
    from .. import db as _dbm
    from ..models import Setting

    try:
        with _dbm.SessionLocal() as session:
            row = session.merge(Setting(key=_PROBE_KEY, value="ok"))
            session.flush()
            if session.get(Setting, _PROBE_KEY).value != "ok":
                return {"ok": False, "error": tr("round-trip mismatch")}
            session.delete(row)
            session.commit()
        return {"ok": True}
    except Exception:  # noqa: BLE001
        # The exception's own text stays in the log (it can hold paths).
        log.warning("health: the database couldn't be written", exc_info=True)
        return {"ok": False, "error": tr("Bindarr couldn't write to its database. The log has the details.")}


def remove_probe_rows() -> int:
    """Rows older builds' health probe left in settings (_health_probe_<hex>).
    Run once at startup."""
    from sqlalchemy import or_

    from .. import db as _dbm
    from ..models import Setting

    try:
        with _dbm.SessionLocal() as session:
            n = (
                session.query(Setting)
                .filter(or_(Setting.key == _PROBE_KEY, Setting.key.like("\\_health\\_probe\\_%", escape="\\")))
                .delete(synchronize_session=False)
            )
            session.commit()
        if n:
            log.info("startup: removed %d leftover health-check rows", n)
        return n
    except Exception:  # noqa: BLE001
        log.warning("startup: couldn't remove leftover health-check rows", exc_info=True)
        return 0


def _probe_disk_space() -> dict:
    """Free space on the filesystem holding library_dir.

    Operators with full disks see auto-grab pile up FAILED imports
    and have to dig through logs to figure out why. Surfacing
    free-bytes here lets the Dashboard health card show the failure
    mode at a glance.
    """
    import shutil as _shutil
    library = settings.library_dir
    try:
        # Probe library_dir's parent if library_dir doesn't exist yet.
        target = library if library.exists() else library.parent
        usage = _shutil.disk_usage(str(target))
        return {
            "ok": True,
            "free_bytes": usage.free,
            "total_bytes": usage.total,
            "low_space": usage.free < 1 * 1024 * 1024 * 1024,  # under 1 GB
        }
    except Exception:  # noqa: BLE001
        log.warning("health: the library disk couldn't be read", exc_info=True)
        return {"ok": False, "error": tr("Bindarr couldn't read the library disk. The log has the details.")}


@router.get("/system/health")
async def system_health() -> dict:
    """Snapshot of integration reachability for the Dashboard health card.

    Probes Prowlarr + qBittorrent concurrently — neither is required for
    Bindarr to be useful (manual import, manual grab) so a failure here
    doesn't block the rest of the dashboard. Distinct from
    /api/system/status which is a static app-info endpoint.

    Also runs lightweight self-checks (DB write probe, library_dir disk
    space) so a stuck SQLite file or full disk surfaces at the same
    glance the operator uses to verify Prowlarr / qBittorrent."""
    prowlarr, download_client = await asyncio.gather(
        _probe_prowlarr(), _probe_download_client()
    )
    # Admin only. No traceback: the probes send set messages, Bindarr's own "set it up" words, an HTTP
    # status, or a connection error's reason passed through logbuffer.redact (a reason is what an admin
    # needs to fix the address).
    # codeql[py/stack-trace-exposure]
    return {
        "prowlarr": prowlarr,
        "download_client": download_client,
        # Older name of the same probe, kept for existing dashboards/scripts.
        "qbittorrent": download_client,
        "db_write": _probe_db_write(),
        "disk_space": _probe_disk_space(),
        "indexers": _probe_indexers(),
    }


def _probe_indexers() -> dict:
    """Indexers paused after refusing grabs (services/indexer_status.py)."""
    from .. import db
    from ..services import indexer_status

    try:
        with db.SessionLocal() as session:
            rows = indexer_status.describe(session)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e), "paused": []}
    paused = [r for r in rows if r["paused"]]
    return {"ok": not paused, "paused": paused}


@router.post("/system/discovery/run")
async def run_discovery() -> dict:
    """Run a full discovery sweep across all monitored authors immediately."""
    return await sweep_once()


@router.post("/system/grab/run")
async def run_grab_sweep() -> dict:
    """Run an auto-grab sweep over wanted+monitored books immediately."""
    return await grab_sweep_once()


@router.get("/system/stats")
def system_stats(session: Session = Depends(get_session)) -> dict:
    """Aggregated library snapshot for the dashboard."""
    total_books = session.query(func.count(Book.id)).scalar() or 0

    status_counts = {
        s.value: 0 for s in BookStatus
    }
    for status, count in (
        session.query(Book.status, func.count(Book.id)).group_by(Book.status).all()
    ):
        status_counts[status.value] = count

    formats: dict[str, dict] = {}
    for kind, want_col, fmt in (
        ("ebook", Book.want_ebook, MediaFormat.EBOOK),
        ("audiobook", Book.want_audiobook, MediaFormat.AUDIOBOOK),
        ("comic", Book.want_comic, MediaFormat.COMIC),
        ("magazine", Book.want_magazine, MediaFormat.MAGAZINE),
        ("manga", Book.want_manga, MediaFormat.MANGA),
    ):
        wanted = session.query(func.count(Book.id)).filter(want_col.is_(True)).scalar() or 0
        have = (
            session.query(func.count(distinct(Edition.book_id)))
            .filter(Edition.format == fmt, Edition.file_path.isnot(None))
            .scalar()
            or 0
        )
        size_bytes = (
            session.query(func.coalesce(func.sum(Edition.size_bytes), 0))
            .filter(Edition.format == fmt, Edition.file_path.isnot(None))
            .scalar()
            or 0
        )
        formats[kind] = {"wanted": wanted, "have": have, "size_bytes": int(size_bytes)}

    library_size_bytes = (
        session.query(func.coalesce(func.sum(Edition.size_bytes), 0))
        .filter(Edition.file_path.isnot(None))
        .scalar()
    ) or 0

    # Per-quality breakdown: groups imported editions by (format, quality)
    # so the Dashboard can show "epub: 42 books, 180 MB" etc. Editions
    # whose quality field is null get bucketed under "unknown" — happens
    # for legacy rows imported before quality was stamped.
    quality_rows = (
        session.query(
            Edition.format,
            Edition.quality,
            func.count(Edition.id),
            func.coalesce(func.sum(Edition.size_bytes), 0),
        )
        .filter(Edition.file_path.isnot(None))
        .group_by(Edition.format, Edition.quality)
        .all()
    )
    qualities = sorted(
        [
            {
                "format": fmt.value,
                "quality": quality or "unknown",
                "count": int(count),
                "size_bytes": int(total),
            }
            for fmt, quality, count, total in quality_rows
        ],
        key=lambda row: (-row["size_bytes"], row["format"], row["quality"]),
    )

    # Per-indexer breakdown: Edition.source holds the indexer name that
    # supplied the release (or "prowlarr" as a generic fallback when an
    # individual indexer wasn't recorded). Manually-imported editions
    # may have null source — bucketed as "manual" since the user
    # placed them, not an indexer.
    indexer_rows = (
        session.query(
            Edition.source,
            func.count(Edition.id),
            func.coalesce(func.sum(Edition.size_bytes), 0),
        )
        .filter(Edition.file_path.isnot(None))
        .group_by(Edition.source)
        .all()
    )
    indexers = sorted(
        [
            {
                "source": source or "manual",
                "count": int(count),
                "size_bytes": int(total),
            }
            for source, count, total in indexer_rows
        ],
        key=lambda row: (-row["size_bytes"], row["source"]),
    )

    # Per-download-client breakdown: which client fetched the payload.
    # Stamped on Edition.download_client at import time (copied from
    # Grab.download_client). Manually-imported editions and any legacy
    # rows fall into the "manual" bucket — they didn't go through a
    # download client.
    client_rows = (
        session.query(
            Edition.download_client,
            func.count(Edition.id),
            func.coalesce(func.sum(Edition.size_bytes), 0),
        )
        .filter(Edition.file_path.isnot(None))
        .group_by(Edition.download_client)
        .all()
    )
    download_clients = sorted(
        [
            {
                "client": client or "manual",
                "count": int(count),
                "size_bytes": int(total),
            }
            for client, count, total in client_rows
        ],
        key=lambda row: (-row["size_bytes"], row["client"]),
    )

    # Per-monitor-state breakdown: how much disk is dedicated to books
    # the user is still watching versus archived/unmonitored ones. Useful
    # for spotting unmonitored bloat — large libraries accumulating
    # editions for books no longer being tracked.
    monitor_rows = (
        session.query(
            Book.monitored,
            func.count(Edition.id),
            func.coalesce(func.sum(Edition.size_bytes), 0),
        )
        .join(Edition, Edition.book_id == Book.id)
        .filter(Edition.file_path.isnot(None))
        .group_by(Book.monitored)
        .all()
    )
    monitor_by_state = {bool(state): (int(count), int(total)) for state, count, total in monitor_rows}
    monitor_states = [
        {
            "state": state,
            "count": monitor_by_state.get(state == "monitored", (0, 0))[0],
            "size_bytes": monitor_by_state.get(state == "monitored", (0, 0))[1],
        }
        for state in ("monitored", "unmonitored")
    ]

    # Per-author-monitor-state breakdown: same shape as monitor_states
    # but split by Author.monitored, joining through Book. Useful for
    # spotting libraries that auto-grow from monitored authors versus
    # ones built from one-off adds without the auto-discovery loop.
    author_monitor_rows = (
        session.query(
            Author.monitored,
            func.count(Edition.id),
            func.coalesce(func.sum(Edition.size_bytes), 0),
        )
        .join(Book, Book.author_id == Author.id)
        .join(Edition, Edition.book_id == Book.id)
        .filter(Edition.file_path.isnot(None))
        .group_by(Author.monitored)
        .all()
    )
    author_by_state = {bool(state): (int(count), int(total)) for state, count, total in author_monitor_rows}
    author_monitor_states = [
        {
            "state": state,
            "count": author_by_state.get(state == "monitored", (0, 0))[0],
            "size_bytes": author_by_state.get(state == "monitored", (0, 0))[1],
        }
        for state in ("monitored", "unmonitored")
    ]

    # Per-series-monitor-state breakdown. Three buckets so the totals
    # still reconcile to library_size_bytes: monitored series,
    # unmonitored series, and "no_series" for standalone books with a
    # null series_id (no Series row to derive a state from). Useful
    # for spotting libraries leaning on series subscriptions versus
    # one-off adds.
    series_state_case = case(
        (Book.series_id.is_(None), "no_series"),
        (Series.monitored.is_(True), "monitored"),
        else_="unmonitored",
    )
    series_monitor_rows = (
        session.query(
            series_state_case.label("state"),
            func.count(Edition.id),
            func.coalesce(func.sum(Edition.size_bytes), 0),
        )
        .select_from(Edition)
        .join(Book, Book.id == Edition.book_id)
        .outerjoin(Series, Series.id == Book.series_id)
        .filter(Edition.file_path.isnot(None))
        .group_by("state")
        .all()
    )
    series_by_state = {key: (int(count), int(total)) for key, count, total in series_monitor_rows}
    series_monitor_states = [
        {
            "state": state,
            "count": series_by_state.get(state, (0, 0))[0],
            "size_bytes": series_by_state.get(state, (0, 0))[1],
        }
        for state in ("monitored", "unmonitored", "no_series")
    ]

    # Per-ISBN-presence breakdown: how much library has clean ISBN13
    # metadata versus none. Useful for spotting how much would benefit
    # from a metadata rescan, since ISBN is the cleanest cross-provider
    # identifier we collect.
    isbn_case = case((Book.isbn13.is_(None), "without_isbn"), else_="with_isbn")
    isbn_rows = (
        session.query(
            isbn_case.label("state"),
            func.count(Edition.id),
            func.coalesce(func.sum(Edition.size_bytes), 0),
        )
        .select_from(Edition)
        .join(Book, Book.id == Edition.book_id)
        .filter(Edition.file_path.isnot(None))
        .group_by("state")
        .all()
    )
    isbn_by_state = {key: (int(count), int(total)) for key, count, total in isbn_rows}
    isbn_states = [
        {
            "state": state,
            "count": isbn_by_state.get(state, (0, 0))[0],
            "size_bytes": isbn_by_state.get(state, (0, 0))[1],
        }
        for state in ("with_isbn", "without_isbn")
    ]

    # Per-cover-presence breakdown: how much library lacks artwork.
    # Same axis logic as isbn_states; cover_url is the candidate
    # field most rescan-worthy after ISBN since the UI surfaces
    # covers everywhere (BookCard, AuthorDetail collage, drawer).
    cover_case = case((Book.cover_url.is_(None), "without_cover"), else_="with_cover")
    cover_rows = (
        session.query(
            cover_case.label("state"),
            func.count(Edition.id),
            func.coalesce(func.sum(Edition.size_bytes), 0),
        )
        .select_from(Edition)
        .join(Book, Book.id == Edition.book_id)
        .filter(Edition.file_path.isnot(None))
        .group_by("state")
        .all()
    )
    cover_by_state = {key: (int(count), int(total)) for key, count, total in cover_rows}
    cover_states = [
        {
            "state": state,
            "count": cover_by_state.get(state, (0, 0))[0],
            "size_bytes": cover_by_state.get(state, (0, 0))[1],
        }
        for state in ("with_cover", "without_cover")
    ]

    # Per-description-presence breakdown: how much library has a
    # populated description blurb versus none. Same axis logic as
    # isbn/cover; rounds out the trio of rescan-fillable Book fields.
    desc_case = case((Book.description.is_(None), "without_description"), else_="with_description")
    desc_rows = (
        session.query(
            desc_case.label("state"),
            func.count(Edition.id),
            func.coalesce(func.sum(Edition.size_bytes), 0),
        )
        .select_from(Edition)
        .join(Book, Book.id == Edition.book_id)
        .filter(Edition.file_path.isnot(None))
        .group_by("state")
        .all()
    )
    desc_by_state = {key: (int(count), int(total)) for key, count, total in desc_rows}
    description_states = [
        {
            "state": state,
            "count": desc_by_state.get(state, (0, 0))[0],
            "size_bytes": desc_by_state.get(state, (0, 0))[1],
        }
        for state in ("with_description", "without_description")
    ]

    # Per-publisher breakdown: groups imported editions by Book.publisher.
    # Free-form provider-supplied string — punctuation/case variants will
    # show up as distinct rows (Tor / Tor Books / Tor.com), which is
    # honest output: cleanup is the operator's call, not ours. Books
    # without a publisher bucket as "unknown".
    publisher_rows = (
        session.query(
            Book.publisher,
            func.count(Edition.id),
            func.coalesce(func.sum(Edition.size_bytes), 0),
        )
        .select_from(Edition)
        .join(Book, Book.id == Edition.book_id)
        .filter(Edition.file_path.isnot(None))
        .group_by(Book.publisher)
        .all()
    )
    publishers = sorted(
        [
            {
                "publisher": publisher or "unknown",
                "count": int(count),
                "size_bytes": int(total),
            }
            for publisher, count, total in publisher_rows
        ],
        key=lambda row: (-row["size_bytes"], row["publisher"]),
    )

    # Per-language breakdown: groups imported editions by Book.language.
    # Codes are normalized to ISO 639-1 in the metadata layer so en/eng
    # don't show up as twins; anything unmappable falls through as the
    # raw provider code rather than getting silently bucketed elsewhere.
    # Null buckets as "unknown".
    language_rows = (
        session.query(
            Book.language,
            func.count(Edition.id),
            func.coalesce(func.sum(Edition.size_bytes), 0),
        )
        .select_from(Edition)
        .join(Book, Book.id == Edition.book_id)
        .filter(Edition.file_path.isnot(None))
        .group_by(Book.language)
        .all()
    )
    languages = sorted(
        [
            {
                "language": lang or "unknown",
                "count": int(count),
                "size_bytes": int(total),
            }
            for lang, count, total in language_rows
        ],
        key=lambda row: (-row["size_bytes"], row["language"]),
    )

    # Per-page-count breakdown: bucket Book.page_count into reading-effort
    # ranges. Disjoint windows that sum to library_size_bytes. Books with
    # null page_count (provider didn't supply, or pre-this-column rows)
    # land in "unknown". Boundaries chosen for trade fiction shape:
    # novellas < 100, standard novels ~300, doorstoppers and tomes 800+.
    page_case = case(
        (Book.page_count.is_(None), "unknown"),
        (Book.page_count <= 100, "0_to_100"),
        (Book.page_count <= 300, "101_to_300"),
        (Book.page_count <= 500, "301_to_500"),
        (Book.page_count <= 800, "501_to_800"),
        else_="801_plus",
    )
    page_rows = (
        session.query(
            page_case.label("range"),
            func.count(Edition.id),
            func.coalesce(func.sum(Edition.size_bytes), 0),
        )
        .select_from(Edition)
        .join(Book, Book.id == Edition.book_id)
        .filter(Edition.file_path.isnot(None))
        .group_by("range")
        .all()
    )
    by_page_range = {key: (int(count), int(total)) for key, count, total in page_rows}
    PAGE_RANGE_KEYS = ("0_to_100", "101_to_300", "301_to_500", "501_to_800", "801_plus", "unknown")
    page_count_ranges = [
        {
            "range": key,
            "count": by_page_range.get(key, (0, 0))[0],
            "size_bytes": by_page_range.get(key, (0, 0))[1],
        }
        for key in PAGE_RANGE_KEYS
    ]

    # Per-publication-era breakdown: bucket imported editions by the
    # year of Book.published_date. Pull raw years from SQLite via
    # strftime — at most ~250 distinct values per library, so doing
    # the era bucketing in Python keeps the SQL trivially portable
    # and lets us iterate on era boundaries without SQL gymnastics.
    # Buckets are disjoint and sum to library_size_bytes; null
    # published_date lands in "unknown".
    era_rows = (
        session.query(
            func.strftime("%Y", Book.published_date).label("year"),
            func.count(Edition.id),
            func.coalesce(func.sum(Edition.size_bytes), 0),
        )
        .select_from(Edition)
        .join(Book, Book.id == Edition.book_id)
        .filter(Edition.file_path.isnot(None))
        .group_by("year")
        .all()
    )

    def _era_key(year_str: str | None) -> str:
        if not year_str:
            return "unknown"
        try:
            year = int(year_str)
        except ValueError:
            return "unknown"
        if year < 1900:
            return "pre_1900"
        if year < 1950:
            return "1900_1949"
        if year < 1980:
            return "1950_1979"
        if year < 2000:
            return "1980_1999"
        if year < 2010:
            return "2000_2009"
        if year < 2020:
            return "2010_2019"
        return "2020_plus"

    era_totals: dict[str, tuple[int, int]] = {}
    for year, count, total in era_rows:
        key = _era_key(year)
        prev_count, prev_size = era_totals.get(key, (0, 0))
        era_totals[key] = (prev_count + int(count), prev_size + int(total))
    ERA_KEYS = (
        "pre_1900", "1900_1949", "1950_1979", "1980_1999",
        "2000_2009", "2010_2019", "2020_plus", "unknown",
    )
    publication_eras = [
        {
            "era": key,
            "count": era_totals.get(key, (0, 0))[0],
            "size_bytes": era_totals.get(key, (0, 0))[1],
        }
        for key in ERA_KEYS
    ]

    # Per-decade breakdown: finer-grained sibling of publication_eras.
    # Reuses the same (year, count, size) rows we already pulled — no
    # second query — and floors year to decade. Variable-length: one
    # row per non-empty decade plus a single "unknown" row when there
    # are null published_dates. Sorted chronologically because decades
    # in numeric order tell a more useful "library shape over time"
    # story than size-desc, and the unknown row is appended last.
    decade_totals: dict[int | None, tuple[int, int]] = {}
    for year, count, total in era_rows:
        decade: int | None
        try:
            decade = (int(year) // 10 * 10) if year else None
        except ValueError:
            decade = None
        prev_count, prev_size = decade_totals.get(decade, (0, 0))
        decade_totals[decade] = (prev_count + int(count), prev_size + int(total))
    decades_list = sorted(
        [(d, c, s) for d, (c, s) in decade_totals.items() if d is not None],
        key=lambda r: r[0],
    )
    decades = [
        {"decade": d, "count": c, "size_bytes": s}
        for d, c, s in decades_list
    ]
    if None in decade_totals:
        c, s = decade_totals[None]
        decades.append({"decade": None, "count": c, "size_bytes": s})

    # Per-decade published vs added: same chronological decade axis
    # but with both timelines side by side. The "added" side keys off
    # Book.created_at (when the row landed in the catalog) — a different
    # question from Edition.downloaded_at (when the file landed on
    # disk), which time_periods already covers. Useful for spotting
    # "what kinds of decades am I currently filling in" patterns —
    # e.g. an operator adding lots of pre-2000 backlist in 2024.
    added_year_rows = (
        session.query(
            func.strftime("%Y", Book.created_at).label("year"),
            func.count(Edition.id),
            func.coalesce(func.sum(Edition.size_bytes), 0),
        )
        .select_from(Edition)
        .join(Book, Book.id == Edition.book_id)
        .filter(Edition.file_path.isnot(None))
        .group_by("year")
        .all()
    )
    added_decade_totals: dict[int | None, tuple[int, int]] = {}
    for year, count, total in added_year_rows:
        try:
            decade_key = (int(year) // 10 * 10) if year else None
        except ValueError:
            decade_key = None
        prev_count, prev_size = added_decade_totals.get(decade_key, (0, 0))
        added_decade_totals[decade_key] = (prev_count + int(count), prev_size + int(total))

    # Standalone per-decade-added view (parallel shape to `decades`).
    # `decades` keys off published_date, this keys off created_at —
    # i.e. when the row joined the catalog. Sorted chronologically
    # with unknown last; in practice `created_at` is server_default
    # NOW() so unknown should never populate, but the schema permits
    # it so we surface the bucket honestly when it does.
    decades_added_list = sorted(
        [(d, c, s) for d, (c, s) in added_decade_totals.items() if d is not None],
        key=lambda r: r[0],
    )
    decades_added = [
        {"decade": d, "count": c, "size_bytes": s}
        for d, c, s in decades_added_list
    ]
    if None in added_decade_totals:
        c, s = added_decade_totals[None]
        decades_added.append({"decade": None, "count": c, "size_bytes": s})

    # Union of decades on either axis. Chronological with None last.
    all_decades = set(decade_totals) | set(added_decade_totals)
    chronological = sorted(d for d in all_decades if d is not None)
    decade_published_vs_added = [
        {
            "decade": d,
            "published_count": decade_totals.get(d, (0, 0))[0],
            "published_size_bytes": decade_totals.get(d, (0, 0))[1],
            "added_count": added_decade_totals.get(d, (0, 0))[0],
            "added_size_bytes": added_decade_totals.get(d, (0, 0))[1],
        }
        for d in chronological
    ]
    if None in all_decades:
        decade_published_vs_added.append({
            "decade": None,
            "published_count": decade_totals.get(None, (0, 0))[0],
            "published_size_bytes": decade_totals.get(None, (0, 0))[1],
            "added_count": added_decade_totals.get(None, (0, 0))[0],
            "added_size_bytes": added_decade_totals.get(None, (0, 0))[1],
        })

    # Per-time-of-day breakdown: when do imports actually land on disk?
    # Buckets the hour-of-day of Edition.downloaded_at into four
    # part-of-day windows. Useful for spotting "everything finishes
    # overnight while I sleep" patterns versus "I add stuff after
    # work." Pulls (hour, count, size) via strftime — same approach
    # as the year aggregations — and buckets in Python so window
    # edits stay cheap. Disjoint, sums to library_size_bytes; null
    # downloaded_at lands in "unknown".
    hour_rows = (
        session.query(
            func.strftime("%H", Edition.downloaded_at).label("hour"),
            func.count(Edition.id),
            func.coalesce(func.sum(Edition.size_bytes), 0),
        )
        .filter(Edition.file_path.isnot(None))
        .group_by("hour")
        .all()
    )

    def _tod_key(hour_str: str | None) -> str:
        if not hour_str:
            return "unknown"
        try:
            hour = int(hour_str)
        except ValueError:
            return "unknown"
        if hour < 6:
            return "night"
        if hour < 12:
            return "morning"
        if hour < 18:
            return "afternoon"
        return "evening"

    tod_totals: dict[str, tuple[int, int]] = {}
    for hour, count, total in hour_rows:
        key = _tod_key(hour)
        prev_count, prev_size = tod_totals.get(key, (0, 0))
        tod_totals[key] = (prev_count + int(count), prev_size + int(total))
    TOD_KEYS = ("night", "morning", "afternoon", "evening", "unknown")
    time_of_day = [
        {
            "period": key,
            "count": tod_totals.get(key, (0, 0))[0],
            "size_bytes": tod_totals.get(key, (0, 0))[1],
        }
        for key in TOD_KEYS
    ]

    # Per-hour-of-day breakdown: same data as the four-bucket time_of_day
    # above, but at full 24-hour resolution. Reuses the (hour, count,
    # size) rows already pulled — no fresh DB query. 25 fixed rows: 0..23
    # plus unknown. Lets the operator see whether the loop's 30s tick
    # really clusters on the hour boundary as the qBittorrent watcher's
    # cadence implies, or stretches across the wall clock.
    hour_buckets: dict[int | None, tuple[int, int]] = {}
    for hour, count, total in hour_rows:
        try:
            key = int(hour) if hour else None
        except ValueError:
            key = None
        if key is not None and not (0 <= key <= 23):
            key = None
        prev_count, prev_size = hour_buckets.get(key, (0, 0))
        hour_buckets[key] = (prev_count + int(count), prev_size + int(total))
    hours_of_day = [
        {
            "hour": h,
            "count": hour_buckets.get(h, (0, 0))[0],
            "size_bytes": hour_buckets.get(h, (0, 0))[1],
        }
        for h in range(24)
    ]
    if None in hour_buckets:
        c, s = hour_buckets[None]
        hours_of_day.append({"hour": None, "count": c, "size_bytes": s})
    else:
        hours_of_day.append({"hour": None, "count": 0, "size_bytes": 0})

    # Per-minute-of-hour breakdown: 61 rows (00..59 plus unknown).
    # Most useful signal here is "do my imports cluster at predictable
    # minute marks?" — the watcher loop ticks every 30s, so a healthy
    # cron-like distribution biases imports toward :00 and :30.
    # Fresh strftime '%M' query — minute isn't pulled anywhere else.
    minute_rows = (
        session.query(
            func.strftime("%M", Edition.downloaded_at).label("minute"),
            func.count(Edition.id),
            func.coalesce(func.sum(Edition.size_bytes), 0),
        )
        .filter(Edition.file_path.isnot(None))
        .group_by("minute")
        .all()
    )
    minute_buckets: dict[int | None, tuple[int, int]] = {}
    for minute, count, total in minute_rows:
        try:
            key = int(minute) if minute else None
        except ValueError:
            key = None
        if key is not None and not (0 <= key <= 59):
            key = None
        prev_count, prev_size = minute_buckets.get(key, (0, 0))
        minute_buckets[key] = (prev_count + int(count), prev_size + int(total))
    minutes_of_hour = [
        {
            "minute": m,
            "count": minute_buckets.get(m, (0, 0))[0],
            "size_bytes": minute_buckets.get(m, (0, 0))[1],
        }
        for m in range(60)
    ]
    if None in minute_buckets:
        c, s = minute_buckets[None]
        minutes_of_hour.append({"minute": None, "count": c, "size_bytes": s})
    else:
        minutes_of_hour.append({"minute": None, "count": 0, "size_bytes": 0})

    # Per-second-of-minute breakdown: 61 rows (00..59 plus unknown).
    # The floor of useful temporal granularity — imports clustering on
    # specific seconds within a minute would point at upstream cadence
    # the operator hasn't otherwise noticed. Mostly noise for typical
    # libraries but harmless to expose. Sums reconcile to
    # library_size_bytes.
    second_rows = (
        session.query(
            func.strftime("%S", Edition.downloaded_at).label("second"),
            func.count(Edition.id),
            func.coalesce(func.sum(Edition.size_bytes), 0),
        )
        .filter(Edition.file_path.isnot(None))
        .group_by("second")
        .all()
    )
    second_buckets: dict[int | None, tuple[int, int]] = {}
    for second, count, total in second_rows:
        try:
            key = int(second) if second else None
        except ValueError:
            key = None
        if key is not None and not (0 <= key <= 59):
            key = None
        prev_count, prev_size = second_buckets.get(key, (0, 0))
        second_buckets[key] = (prev_count + int(count), prev_size + int(total))
    seconds_of_minute = [
        {
            "second": s,
            "count": second_buckets.get(s, (0, 0))[0],
            "size_bytes": second_buckets.get(s, (0, 0))[1],
        }
        for s in range(60)
    ]
    if None in second_buckets:
        c, s = second_buckets[None]
        seconds_of_minute.append({"second": None, "count": c, "size_bytes": s})
    else:
        seconds_of_minute.append({"second": None, "count": 0, "size_bytes": 0})

    # Per-day-of-week breakdown: same axis (Edition.downloaded_at) but
    # bucketed by weekday. SQLite strftime('%w', ...) returns 0=Sunday
    # through 6=Saturday — we map to ISO order (Monday-first) so the
    # week reads conventionally on the Dashboard. Disjoint, sums to
    # library_size_bytes; null downloaded_at lands in "unknown".
    dow_rows = (
        session.query(
            func.strftime("%w", Edition.downloaded_at).label("dow"),
            func.count(Edition.id),
            func.coalesce(func.sum(Edition.size_bytes), 0),
        )
        .filter(Edition.file_path.isnot(None))
        .group_by("dow")
        .all()
    )
    # SQLite %w 0..6 → day name. Sunday is 0 in SQLite output.
    SQLITE_DOW_TO_NAME = {
        "0": "sun", "1": "mon", "2": "tue", "3": "wed",
        "4": "thu", "5": "fri", "6": "sat",
    }
    dow_totals: dict[str, tuple[int, int]] = {}
    for dow, count, total in dow_rows:
        key = SQLITE_DOW_TO_NAME.get(dow or "", "unknown")
        prev_count, prev_size = dow_totals.get(key, (0, 0))
        dow_totals[key] = (prev_count + int(count), prev_size + int(total))
    DOW_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun", "unknown")
    day_of_week = [
        {
            "day": key,
            "count": dow_totals.get(key, (0, 0))[0],
            "size_bytes": dow_totals.get(key, (0, 0))[1],
        }
        for key in DOW_KEYS
    ]

    # Per-month-of-year breakdown: when in the calendar year does the
    # library actually grow? Same axis (Edition.downloaded_at) bucketed
    # by month. SQLite strftime('%m') returns "01".."12" — we coerce
    # to int 1..12. Sums reconcile to library_size_bytes; null
    # downloaded_at lands in "unknown".
    month_rows = (
        session.query(
            func.strftime("%m", Edition.downloaded_at).label("month"),
            func.count(Edition.id),
            func.coalesce(func.sum(Edition.size_bytes), 0),
        )
        .filter(Edition.file_path.isnot(None))
        .group_by("month")
        .all()
    )
    month_totals: dict[int | None, tuple[int, int]] = {}
    for month, count, total in month_rows:
        try:
            key = int(month) if month else None
        except ValueError:
            key = None
        if key is not None and not (1 <= key <= 12):
            key = None
        prev_count, prev_size = month_totals.get(key, (0, 0))
        month_totals[key] = (prev_count + int(count), prev_size + int(total))
    month_of_year = [
        {
            "month": m,
            "count": month_totals.get(m, (0, 0))[0],
            "size_bytes": month_totals.get(m, (0, 0))[1],
        }
        for m in range(1, 13)
    ]
    if None in month_totals:
        c, s = month_totals[None]
        month_of_year.append({"month": None, "count": c, "size_bytes": s})
    else:
        month_of_year.append({"month": None, "count": 0, "size_bytes": 0})

    # Per-week-of-year breakdown: finer-grained sibling of month_of_year.
    # SQLite '%W' returns 00..53 with Monday as first day of week —
    # not strictly ISO 8601 but close enough for "which weeks of the
    # calendar year do imports cluster." Variable-length: only weeks
    # with content surface, plus an unknown row when null
    # downloaded_at exists. Cross-year imports in the same week
    # number fold together (Mar week 10, 2024 + Mar week 10, 2023 →
    # week 10 row, count=2).
    week_rows = (
        session.query(
            func.strftime("%W", Edition.downloaded_at).label("week"),
            func.count(Edition.id),
            func.coalesce(func.sum(Edition.size_bytes), 0),
        )
        .filter(Edition.file_path.isnot(None))
        .group_by("week")
        .all()
    )
    week_totals: dict[int | None, tuple[int, int]] = {}
    for week, count, total in week_rows:
        try:
            key = int(week) if week else None
        except ValueError:
            key = None
        if key is not None and not (0 <= key <= 53):
            key = None
        prev_count, prev_size = week_totals.get(key, (0, 0))
        week_totals[key] = (prev_count + int(count), prev_size + int(total))
    weeks_list = sorted(
        [(w, c, s) for w, (c, s) in week_totals.items() if w is not None],
        key=lambda r: r[0],
    )
    weeks_of_year = [
        {"week": w, "count": c, "size_bytes": s}
        for w, c, s in weeks_list
    ]
    if None in week_totals:
        c, s = week_totals[None]
        weeks_of_year.append({"week": None, "count": c, "size_bytes": s})

    # Per-year-month breakdown: actual time-series of library growth.
    # Distinct from month_of_year (which folds across years) and from
    # time_periods (which is rolling-window age). One row per
    # year-month with content, sorted chronologically with unknown
    # last. Useful for spotting growth bursts on the calendar
    # ("imported a lot in March 2024") rather than seasonal patterns.
    ym_rows = (
        session.query(
            func.strftime("%Y-%m", Edition.downloaded_at).label("ym"),
            func.count(Edition.id),
            func.coalesce(func.sum(Edition.size_bytes), 0),
        )
        .filter(Edition.file_path.isnot(None))
        .group_by("ym")
        .all()
    )
    ym_totals: dict[str | None, tuple[int, int]] = {}
    for ym, count, total in ym_rows:
        # Validate format defensively — anything that isn't a YYYY-MM
        # string folds into unknown rather than poisoning the sort.
        key: str | None
        if isinstance(ym, str) and len(ym) == 7 and ym[4] == "-":
            try:
                int(ym[:4])
                int(ym[5:])
                key = ym
            except ValueError:
                key = None
        else:
            key = None
        prev_count, prev_size = ym_totals.get(key, (0, 0))
        ym_totals[key] = (prev_count + int(count), prev_size + int(total))
    ym_list = sorted(
        [(k, c, s) for k, (c, s) in ym_totals.items() if k is not None],
    )
    year_months = [
        {"year_month": k, "count": c, "size_bytes": s}
        for k, c, s in ym_list
    ]
    if None in ym_totals:
        c, s = ym_totals[None]
        year_months.append({"year_month": None, "count": c, "size_bytes": s})

    # Per-year breakdown: keyed off the year of Edition.downloaded_at.
    # Sits between decades (10-year buckets) and year_months (calendar
    # months). Variable-length: one row per non-empty year plus an
    # unknown row at end. Sorted chronologically. Reuses the year
    # aggregation we already pulled for time_of_day's parent buckets,
    # but pulls fresh — strftime '%Y' on downloaded_at is a different
    # query target from the publication-year extracted earlier.
    year_only_rows = (
        session.query(
            func.strftime("%Y", Edition.downloaded_at).label("year"),
            func.count(Edition.id),
            func.coalesce(func.sum(Edition.size_bytes), 0),
        )
        .filter(Edition.file_path.isnot(None))
        .group_by("year")
        .all()
    )
    year_totals: dict[int | None, tuple[int, int]] = {}
    for year, count, total in year_only_rows:
        try:
            key = int(year) if year else None
        except ValueError:
            key = None
        prev_count, prev_size = year_totals.get(key, (0, 0))
        year_totals[key] = (prev_count + int(count), prev_size + int(total))
    years_list = sorted(
        [(y, c, s) for y, (c, s) in year_totals.items() if y is not None],
        key=lambda r: r[0],
    )
    years = [
        {"year": y, "count": c, "size_bytes": s}
        for y, c, s in years_list
    ]
    if None in year_totals:
        c, s = year_totals[None]
        years.append({"year": None, "count": c, "size_bytes": s})

    # Per-quarter breakdown: aggregates the year_month buckets into
    # year-quarter rows ("2024-Q1", "2024-Q2", ...). Reuses ym_totals
    # — no fresh DB query — by mapping each YYYY-MM key's month to
    # quarter (1-3 → Q1, 4-6 → Q2, 7-9 → Q3, 10-12 → Q4). Sits
    # between year_months and years for "library growth at quarterly
    # cadence" — useful for spotting seasonal-but-not-monthly patterns
    # like "I always import a lot Q4 but the months bounce around."
    quarter_totals: dict[str | None, tuple[int, int]] = {}
    for ym_key, (c, s) in ym_totals.items():
        if ym_key is None:
            qk: str | None = None
        else:
            year_part, month_part = ym_key.split("-")
            month = int(month_part)
            qnum = (month - 1) // 3 + 1
            qk = f"{year_part}-Q{qnum}"
        prev_count, prev_size = quarter_totals.get(qk, (0, 0))
        quarter_totals[qk] = (prev_count + c, prev_size + s)
    quarter_list = sorted(
        [(k, c, s) for k, (c, s) in quarter_totals.items() if k is not None],
    )
    quarters = [
        {"quarter": k, "count": c, "size_bytes": s}
        for k, c, s in quarter_list
    ]
    if None in quarter_totals:
        c, s = quarter_totals[None]
        quarters.append({"quarter": None, "count": c, "size_bytes": s})

    # Per-half-year breakdown: aggregates ym_totals into year-half rows
    # ("2024-H1" / "2024-H2"). Coarser than quarters, finer than years
    # — useful for half-yearly review patterns. Months 1-6 → H1,
    # 7-12 → H2. Sums reconcile to library_size_bytes.
    half_totals: dict[str | None, tuple[int, int]] = {}
    for ym_key, (c, s) in ym_totals.items():
        if ym_key is None:
            hk: str | None = None
        else:
            year_part, month_part = ym_key.split("-")
            month = int(month_part)
            hnum = 1 if month <= 6 else 2
            hk = f"{year_part}-H{hnum}"
        prev_count, prev_size = half_totals.get(hk, (0, 0))
        half_totals[hk] = (prev_count + c, prev_size + s)
    half_list = sorted(
        [(k, c, s) for k, (c, s) in half_totals.items() if k is not None],
    )
    halves = [
        {"half": k, "count": c, "size_bytes": s}
        for k, c, s in half_list
    ]
    if None in half_totals:
        c, s = half_totals[None]
        halves.append({"half": None, "count": c, "size_bytes": s})

    # Per-year-week (weekly timeline) breakdown: each calendar week
    # stays distinct across years. Distinct from weeks_of_year (which
    # folds 2023-W10 + 2024-W10 → one bucket). Same SQLite '%W'
    # week semantics. Variable-length sorted chronologically with
    # unknown last. Sums reconcile to library_size_bytes.
    yw_rows = (
        session.query(
            func.strftime("%Y-%W", Edition.downloaded_at).label("yw"),
            func.count(Edition.id),
            func.coalesce(func.sum(Edition.size_bytes), 0),
        )
        .filter(Edition.file_path.isnot(None))
        .group_by("yw")
        .all()
    )
    yw_totals: dict[str | None, tuple[int, int]] = {}
    for yw, count, total in yw_rows:
        # Validate "YYYY-WW" defensively before sorting on it.
        key: str | None
        if isinstance(yw, str) and len(yw) == 7 and yw[4] == "-":
            try:
                int(yw[:4])
                int(yw[5:])
                key = yw
            except ValueError:
                key = None
        else:
            key = None
        prev_count, prev_size = yw_totals.get(key, (0, 0))
        yw_totals[key] = (prev_count + int(count), prev_size + int(total))
    yw_list = sorted(
        [(k, c, s) for k, (c, s) in yw_totals.items() if k is not None],
    )
    year_weeks = [
        {"year_week": k, "count": c, "size_bytes": s}
        for k, c, s in yw_list
    ]
    if None in yw_totals:
        c, s = yw_totals[None]
        year_weeks.append({"year_week": None, "count": c, "size_bytes": s})

    # Per-day (daily timeline) breakdown: each calendar day is its
    # own row. Cardinality scales with library age — a five-year
    # library could yield hundreds of rows. Output is honest;
    # frontend just scrolls. Variable-length, sorted chronologically
    # with unknown last. Sums reconcile to library_size_bytes.
    day_rows = (
        session.query(
            func.strftime("%Y-%m-%d", Edition.downloaded_at).label("day"),
            func.count(Edition.id),
            func.coalesce(func.sum(Edition.size_bytes), 0),
        )
        .filter(Edition.file_path.isnot(None))
        .group_by("day")
        .all()
    )
    day_totals: dict[str | None, tuple[int, int]] = {}
    for day, count, total in day_rows:
        # Validate "YYYY-MM-DD" defensively before sorting on it.
        key: str | None
        if (
            isinstance(day, str)
            and len(day) == 10
            and day[4] == "-"
            and day[7] == "-"
        ):
            try:
                int(day[:4])
                int(day[5:7])
                int(day[8:])
                key = day
            except ValueError:
                key = None
        else:
            key = None
        prev_count, prev_size = day_totals.get(key, (0, 0))
        day_totals[key] = (prev_count + int(count), prev_size + int(total))
    days_list = sorted(
        [(k, c, s) for k, (c, s) in day_totals.items() if k is not None],
    )
    days = [
        {"day": k, "count": c, "size_bytes": s}
        for k, c, s in days_list
    ]
    if None in day_totals:
        c, s = day_totals[None]
        days.append({"day": None, "count": c, "size_bytes": s})

    # Per-book-status breakdown: groups imported editions by Book.status
    # (wanted/downloading/downloaded/missing). Editions almost always
    # belong to "downloaded" books, but MISSING is a real bucket — the
    # operator marked or the recompute classified content as needing
    # attention. WANTED+content can briefly appear during state-recompute
    # lag and is worth surfacing rather than hiding.
    book_status_rows = (
        session.query(
            Book.status,
            func.count(Edition.id),
            func.coalesce(func.sum(Edition.size_bytes), 0),
        )
        .join(Edition, Edition.book_id == Book.id)
        .filter(Edition.file_path.isnot(None))
        .group_by(Book.status)
        .all()
    )
    by_book_status = {st.value: (int(count), int(total)) for st, count, total in book_status_rows}
    statuses = [
        {
            "status": st.value,
            "count": by_book_status.get(st.value, (0, 0))[0],
            "size_bytes": by_book_status.get(st.value, (0, 0))[1],
        }
        for st in BookStatus
    ]

    # Per-grab-status breakdown: count grabs in each GrabStatus.
    # size_bytes is meaningful only for IMPORTED — other statuses have
    # no Edition row yet (or just a placeholder without file_path), so
    # we report 0 there rather than fabricating a number. For IMPORTED
    # we sum distinct Edition.size_bytes whose (book_id, format) has
    # at least one IMPORTED grab — matching the schema invariant of
    # one Edition per (book, format) means we don't double-count when
    # the same book has been re-grabbed for upgrades.
    grab_status_counts = dict(
        session.query(Grab.status, func.count(Grab.id)).group_by(Grab.status).all()
    )
    imported_size = (
        session.query(func.coalesce(func.sum(Edition.size_bytes), 0))
        .filter(
            Edition.file_path.isnot(None),
            exists().where(
                and_(
                    Grab.book_id == Edition.book_id,
                    Grab.format == Edition.format,
                    Grab.status == GrabStatus.IMPORTED,
                )
            ),
        )
        .scalar()
        or 0
    )
    grab_statuses = [
        {
            "status": gs.value,
            "count": int(grab_status_counts.get(gs, 0)),
            "size_bytes": int(imported_size) if gs == GrabStatus.IMPORTED else 0,
        }
        for gs in GrabStatus
    ]

    # Per-download-age breakdown: bucket imported editions by how long
    # ago they landed on disk. Disjoint windows that sum to
    # library_size_bytes — answers "how much have I added recently"
    # while preserving the invariant that breakdowns reconcile to the
    # library total. Editions whose downloaded_at is null (legacy rows
    # or pre-import placeholders that still made it past the
    # file_path filter) bucket as "never".
    now = datetime.now()
    period_case = case(
        (Edition.downloaded_at.is_(None), "never"),
        (Edition.downloaded_at >= now - timedelta(days=7), "last_7d"),
        (Edition.downloaded_at >= now - timedelta(days=30), "8_to_30d"),
        (Edition.downloaded_at >= now - timedelta(days=90), "31_to_90d"),
        (Edition.downloaded_at >= now - timedelta(days=365), "91_to_365d"),
        else_="older",
    )
    period_rows = (
        session.query(
            period_case.label("period"),
            func.count(Edition.id),
            func.coalesce(func.sum(Edition.size_bytes), 0),
        )
        .filter(Edition.file_path.isnot(None))
        .group_by("period")
        .all()
    )
    by_period = {key: (int(count), int(total)) for key, count, total in period_rows}
    PERIOD_KEYS = ("last_7d", "8_to_30d", "31_to_90d", "91_to_365d", "older", "never")
    time_periods = [
        {
            "period": key,
            "count": by_period.get(key, (0, 0))[0],
            "size_bytes": by_period.get(key, (0, 0))[1],
        }
        for key in PERIOD_KEYS
    ]

    # Per-author-book-count distribution: how concentrated is the
    # library across authors? Roll up to (author_id, distinct book
    # count with content, total size of their editions) then bucket
    # the *authors* by their book count: 1, 2-5, 6-10, 11-25, 26+.
    # Surfaces "deep-dive collector" vs "one-shot sampler" shape.
    # Per-bucket: author_count (how many authors land here),
    # book_count (sum across those authors), size_bytes (their disk).
    author_rollup = (
        session.query(
            Book.author_id,
            func.count(distinct(Book.id)).label("book_count"),
            func.coalesce(func.sum(Edition.size_bytes), 0).label("total_bytes"),
        )
        .join(Edition, Edition.book_id == Book.id)
        .filter(Edition.file_path.isnot(None))
        .group_by(Book.author_id)
        .all()
    )

    def _author_depth_key(book_count: int) -> str:
        if book_count == 1:
            return "1"
        if book_count <= 5:
            return "2_to_5"
        if book_count <= 10:
            return "6_to_10"
        if book_count <= 25:
            return "11_to_25"
        return "26_plus"

    AUTHOR_DEPTH_KEYS = ("1", "2_to_5", "6_to_10", "11_to_25", "26_plus")
    depth_totals: dict[str, dict[str, int]] = {
        k: {"author_count": 0, "book_count": 0, "size_bytes": 0}
        for k in AUTHOR_DEPTH_KEYS
    }
    for _author_id, book_count, total_bytes in author_rollup:
        key = _author_depth_key(int(book_count))
        bucket = depth_totals[key]
        bucket["author_count"] += 1
        bucket["book_count"] += int(book_count)
        bucket["size_bytes"] += int(total_bytes)
    author_book_count_ranges = [
        {"range": k, **depth_totals[k]} for k in AUTHOR_DEPTH_KEYS
    ]

    # Per-series-book-count distribution: how complete are the series
    # collections? Same shape as the author depth distribution but
    # keyed off Book.series_id. Standalone books (series_id IS NULL)
    # are excluded entirely — they have no series-depth concept and
    # would inflate the "1 book" bucket misleadingly. As a result
    # the per-bucket size_bytes sum does NOT reconcile to
    # library_size_bytes — it reconciles to "library size in series"
    # which is exactly what this breakdown is asking about.
    series_rollup = (
        session.query(
            Book.series_id,
            func.count(distinct(Book.id)).label("book_count"),
            func.coalesce(func.sum(Edition.size_bytes), 0).label("total_bytes"),
        )
        .join(Edition, Edition.book_id == Book.id)
        .filter(Edition.file_path.isnot(None), Book.series_id.isnot(None))
        .group_by(Book.series_id)
        .all()
    )
    SERIES_DEPTH_KEYS = ("1", "2_to_5", "6_to_10", "11_to_25", "26_plus")
    series_depth_totals: dict[str, dict[str, int]] = {
        k: {"series_count": 0, "book_count": 0, "size_bytes": 0}
        for k in SERIES_DEPTH_KEYS
    }
    for _series_id, book_count, total_bytes in series_rollup:
        # Reuses the author-depth bucketing function — boundaries are the same.
        key = _author_depth_key(int(book_count))
        bucket = series_depth_totals[key]
        bucket["series_count"] += 1
        bucket["book_count"] += int(book_count)
        bucket["size_bytes"] += int(total_bytes)
    series_book_count_ranges = [
        {"range": k, **series_depth_totals[k]} for k in SERIES_DEPTH_KEYS
    ]

    # Per-publisher-book-count distribution: how concentrated is the
    # library across publishers? Same shape as author/series depth,
    # keyed off Book.publisher. Books with null publisher are excluded
    # entirely — depth is meaningless for "unknown imprint." Punctuation/
    # case variants of the same imprint count as separate publishers
    # here (no normalization), matching the stance taken in the
    # publishers list breakdown. Per-bucket size sums reconcile to
    # "library size with known publisher" — a subset of
    # library_size_bytes.
    publisher_rollup = (
        session.query(
            Book.publisher,
            func.count(distinct(Book.id)).label("book_count"),
            func.coalesce(func.sum(Edition.size_bytes), 0).label("total_bytes"),
        )
        .join(Edition, Edition.book_id == Book.id)
        .filter(Edition.file_path.isnot(None), Book.publisher.isnot(None))
        .group_by(Book.publisher)
        .all()
    )
    PUBLISHER_DEPTH_KEYS = ("1", "2_to_5", "6_to_10", "11_to_25", "26_plus")
    publisher_depth_totals: dict[str, dict[str, int]] = {
        k: {"publisher_count": 0, "book_count": 0, "size_bytes": 0}
        for k in PUBLISHER_DEPTH_KEYS
    }
    for _publisher, book_count, total_bytes in publisher_rollup:
        key = _author_depth_key(int(book_count))
        bucket = publisher_depth_totals[key]
        bucket["publisher_count"] += 1
        bucket["book_count"] += int(book_count)
        bucket["size_bytes"] += int(total_bytes)
    publisher_book_count_ranges = [
        {"range": k, **publisher_depth_totals[k]} for k in PUBLISHER_DEPTH_KEYS
    ]

    # Per-language-book-count distribution: how concentrated is the
    # library across languages? Same shape as author/series/publisher
    # depth, keyed off Book.language. Books with null language are
    # excluded — the depth question doesn't apply to "unknown
    # language." Codes are already normalized in the metadata layer
    # (en/eng → en) so the bucketing is honest.
    language_rollup = (
        session.query(
            Book.language,
            func.count(distinct(Book.id)).label("book_count"),
            func.coalesce(func.sum(Edition.size_bytes), 0).label("total_bytes"),
        )
        .join(Edition, Edition.book_id == Book.id)
        .filter(Edition.file_path.isnot(None), Book.language.isnot(None))
        .group_by(Book.language)
        .all()
    )
    LANGUAGE_DEPTH_KEYS = ("1", "2_to_5", "6_to_10", "11_to_25", "26_plus")
    language_depth_totals: dict[str, dict[str, int]] = {
        k: {"language_count": 0, "book_count": 0, "size_bytes": 0}
        for k in LANGUAGE_DEPTH_KEYS
    }
    for _language, book_count, total_bytes in language_rollup:
        key = _author_depth_key(int(book_count))
        bucket = language_depth_totals[key]
        bucket["language_count"] += 1
        bucket["book_count"] += int(book_count)
        bucket["size_bytes"] += int(total_bytes)
    language_book_count_ranges = [
        {"range": k, **language_depth_totals[k]} for k in LANGUAGE_DEPTH_KEYS
    ]

    # Per-indexer-book-count distribution: how concentrated are
    # acquisitions across indexers? For each Edition.source, count
    # distinct book_ids (one source can supply ebook + audiobook for
    # the same title — that's one book, two editions) then bucket
    # the indexers. Editions with null source (manual imports)
    # excluded — "manual" isn't an indexer with a depth concept.
    indexer_rollup = (
        session.query(
            Edition.source,
            func.count(distinct(Edition.book_id)).label("book_count"),
            func.coalesce(func.sum(Edition.size_bytes), 0).label("total_bytes"),
        )
        .filter(Edition.file_path.isnot(None), Edition.source.isnot(None))
        .group_by(Edition.source)
        .all()
    )
    INDEXER_DEPTH_KEYS = ("1", "2_to_5", "6_to_10", "11_to_25", "26_plus")
    indexer_depth_totals: dict[str, dict[str, int]] = {
        k: {"indexer_count": 0, "book_count": 0, "size_bytes": 0}
        for k in INDEXER_DEPTH_KEYS
    }
    for _source, book_count, total_bytes in indexer_rollup:
        key = _author_depth_key(int(book_count))
        bucket = indexer_depth_totals[key]
        bucket["indexer_count"] += 1
        bucket["book_count"] += int(book_count)
        bucket["size_bytes"] += int(total_bytes)
    indexer_book_count_ranges = [
        {"range": k, **indexer_depth_totals[k]} for k in INDEXER_DEPTH_KEYS
    ]

    # Per-download-client-book-count distribution: same shape as the
    # indexer depth breakdown but keyed off Edition.download_client.
    # In v1 with only qbittorrent wired this typically yields a single
    # populated bucket — useful diagnostic when multi-client support
    # lands. Same distinct-book counting (one client supplying ebook +
    # audiobook of the same title is one book, not two). Manual
    # imports (null download_client) excluded.
    client_rollup = (
        session.query(
            Edition.download_client,
            func.count(distinct(Edition.book_id)).label("book_count"),
            func.coalesce(func.sum(Edition.size_bytes), 0).label("total_bytes"),
        )
        .filter(Edition.file_path.isnot(None), Edition.download_client.isnot(None))
        .group_by(Edition.download_client)
        .all()
    )
    CLIENT_DEPTH_KEYS = ("1", "2_to_5", "6_to_10", "11_to_25", "26_plus")
    client_depth_totals: dict[str, dict[str, int]] = {
        k: {"client_count": 0, "book_count": 0, "size_bytes": 0}
        for k in CLIENT_DEPTH_KEYS
    }
    for _client, book_count, total_bytes in client_rollup:
        key = _author_depth_key(int(book_count))
        bucket = client_depth_totals[key]
        bucket["client_count"] += 1
        bucket["book_count"] += int(book_count)
        bucket["size_bytes"] += int(total_bytes)
    download_client_book_count_ranges = [
        {"range": k, **client_depth_totals[k]} for k in CLIENT_DEPTH_KEYS
    ]

    # Per-format-multiplicity book distribution: how many distinct
    # formats does each book have imported content for? Answers the
    # marquee Bindarr question — what fraction of library has
    # actually realized the multi-format pairing goal versus single-
    # format adds. Books with no imported editions don't appear (the
    # file_path-not-null filter excludes them). Four fixed rows
    # (1..4 formats) — Book carries exactly four want_* flags so
    # 4 is the schema ceiling.
    book_format_count_rollup = (
        session.query(
            Book.id,
            func.count(distinct(Edition.format)).label("fmt_count"),
            func.coalesce(func.sum(Edition.size_bytes), 0).label("total_bytes"),
        )
        .join(Edition, Edition.book_id == Book.id)
        .filter(Edition.file_path.isnot(None))
        .group_by(Book.id)
        .all()
    )
    multiplicity_totals: dict[int, dict[str, int]] = {
        k: {"book_count": 0, "size_bytes": 0} for k in (1, 2, 3, 4)
    }
    for _book_id, fmt_count, total_bytes in book_format_count_rollup:
        n = int(fmt_count)
        if 1 <= n <= 4:
            bucket = multiplicity_totals[n]
            bucket["book_count"] += 1
            bucket["size_bytes"] += int(total_bytes)
    format_multiplicity_ranges = [
        {"formats": n, **multiplicity_totals[n]} for n in (1, 2, 3, 4)
    ]

    # Top-N author leaderboard: who is eating the most disk? Reuses the
    # same per-author rollup as author_book_count_ranges but sorted by
    # size descending and capped at the top 10. Long tail collapses to
    # one "All other authors" row (author_id=None) with summed counts.
    # Sums across the leaderboard + rollup reconcile to
    # library_size_bytes. Practical operator question:
    # "should I unmonitor anyone to reclaim space?"
    TOP_N = 10
    leaderboard_rollup = (
        session.query(
            Book.author_id,
            func.count(distinct(Book.id)).label("book_count"),
            func.coalesce(func.sum(Edition.size_bytes), 0).label("total_bytes"),
        )
        .join(Edition, Edition.book_id == Book.id)
        .filter(Edition.file_path.isnot(None))
        .group_by(Book.author_id)
        .all()
    )
    sorted_authors = sorted(
        [(aid, int(bc), int(tb)) for aid, bc, tb in leaderboard_rollup],
        key=lambda r: -r[2],
    )
    # Resolve author names for the top-N only — avoids loading every
    # author when the long tail rolls up into one row anyway.
    top_slice = sorted_authors[:TOP_N]
    rest_slice = sorted_authors[TOP_N:]
    author_names: dict[int, str] = {}
    if top_slice:
        ids = [aid for aid, _, _ in top_slice]
        for a in session.query(Author).filter(Author.id.in_(ids)).all():
            author_names[a.id] = a.name
    top_author_rows = [
        {
            "author_id": aid,
            "name": author_names.get(aid, "Unknown Author"),
            "book_count": bc,
            "size_bytes": tb,
        }
        for aid, bc, tb in top_slice
    ]
    if rest_slice:
        rest_books = sum(bc for _, bc, _ in rest_slice)
        rest_bytes = sum(tb for _, _, tb in rest_slice)
        top_author_rows.append({
            "author_id": None,
            "name": tr("All other authors ({count})", count=len(rest_slice)),
            "book_count": rest_books,
            "size_bytes": rest_bytes,
        })
    top_authors = {
        "rows": top_author_rows,
        "total_authors": len(sorted_authors),
    }

    # Top-N series leaderboard: same shape as top_authors but keyed
    # off Book.series_id. Standalone books (null series_id) excluded
    # — this is "top *series*", not "library content broken down by
    # series." Sums reconcile to "library size in series", a subset
    # of library_size_bytes.
    series_lb_rollup = (
        session.query(
            Book.series_id,
            func.count(distinct(Book.id)).label("book_count"),
            func.coalesce(func.sum(Edition.size_bytes), 0).label("total_bytes"),
        )
        .join(Edition, Edition.book_id == Book.id)
        .filter(Edition.file_path.isnot(None), Book.series_id.isnot(None))
        .group_by(Book.series_id)
        .all()
    )
    sorted_series = sorted(
        [(sid, int(bc), int(tb)) for sid, bc, tb in series_lb_rollup],
        key=lambda r: -r[2],
    )
    top_series_slice = sorted_series[:TOP_N]
    rest_series_slice = sorted_series[TOP_N:]
    series_meta: dict[int, tuple[str, int]] = {}
    if top_series_slice:
        ids = [sid for sid, _, _ in top_series_slice]
        for s in session.query(Series).filter(Series.id.in_(ids)).all():
            series_meta[s.id] = (s.name, s.author_id)
    top_series_rows = [
        {
            "series_id": sid,
            "name": series_meta.get(sid, ("Unknown Series", None))[0],
            "author_id": series_meta.get(sid, (None, None))[1],
            "book_count": bc,
            "size_bytes": tb,
        }
        for sid, bc, tb in top_series_slice
    ]
    if rest_series_slice:
        rest_books = sum(bc for _, bc, _ in rest_series_slice)
        rest_bytes = sum(tb for _, _, tb in rest_series_slice)
        top_series_rows.append({
            "series_id": None,
            "name": tr("All other series ({count})", count=len(rest_series_slice)),
            "author_id": None,
            "book_count": rest_books,
            "size_bytes": rest_bytes,
        })
    top_series = {
        "rows": top_series_rows,
        "total_series": len(sorted_series),
    }

    # Top-N publisher leaderboard: same Pareto shape as top_authors /
    # top_series but keyed off the free-form Book.publisher string.
    # No FK / detail page to link to — the row renders as plain text.
    # Books with null publisher excluded entirely; punctuation/case
    # variants stay distinct (no normalization), matching the rest
    # of the publisher breakdowns.
    publisher_lb_rollup = (
        session.query(
            Book.publisher,
            func.count(distinct(Book.id)).label("book_count"),
            func.coalesce(func.sum(Edition.size_bytes), 0).label("total_bytes"),
        )
        .join(Edition, Edition.book_id == Book.id)
        .filter(Edition.file_path.isnot(None), Book.publisher.isnot(None))
        .group_by(Book.publisher)
        .all()
    )
    sorted_publishers = sorted(
        [(pub, int(bc), int(tb)) for pub, bc, tb in publisher_lb_rollup],
        key=lambda r: -r[2],
    )
    top_publisher_slice = sorted_publishers[:TOP_N]
    rest_publisher_slice = sorted_publishers[TOP_N:]
    top_publisher_rows = [
        {"publisher": pub, "book_count": bc, "size_bytes": tb}
        for pub, bc, tb in top_publisher_slice
    ]
    if rest_publisher_slice:
        rest_books = sum(bc for _, bc, _ in rest_publisher_slice)
        rest_bytes = sum(tb for _, _, tb in rest_publisher_slice)
        top_publisher_rows.append({
            "publisher": None,
            "name": tr("All other publishers ({count})", count=len(rest_publisher_slice)),
            "book_count": rest_books,
            "size_bytes": rest_bytes,
        })
    top_publishers = {
        "rows": top_publisher_rows,
        "total_publishers": len(sorted_publishers),
    }

    # Top-N language leaderboard: same Pareto shape, keyed off
    # Book.language. Codes are normalized to ISO 639-1 in the metadata
    # layer so en/eng don't show up as twins. Books with null
    # language excluded. Cardinality is typically modest (most libraries
    # have <30 languages) but the rollup still kicks in past 10 for
    # consistency with the other leaderboards.
    language_lb_rollup = (
        session.query(
            Book.language,
            func.count(distinct(Book.id)).label("book_count"),
            func.coalesce(func.sum(Edition.size_bytes), 0).label("total_bytes"),
        )
        .join(Edition, Edition.book_id == Book.id)
        .filter(Edition.file_path.isnot(None), Book.language.isnot(None))
        .group_by(Book.language)
        .all()
    )
    sorted_languages = sorted(
        [(lang, int(bc), int(tb)) for lang, bc, tb in language_lb_rollup],
        key=lambda r: -r[2],
    )
    top_language_slice = sorted_languages[:TOP_N]
    rest_language_slice = sorted_languages[TOP_N:]
    top_language_rows = [
        {"language": lang, "book_count": bc, "size_bytes": tb}
        for lang, bc, tb in top_language_slice
    ]
    if rest_language_slice:
        rest_books = sum(bc for _, bc, _ in rest_language_slice)
        rest_bytes = sum(tb for _, _, tb in rest_language_slice)
        top_language_rows.append({
            "language": None,
            "name": tr("All other languages ({count})", count=len(rest_language_slice)),
            "book_count": rest_books,
            "size_bytes": rest_bytes,
        })
    top_languages = {
        "rows": top_language_rows,
        "total_languages": len(sorted_languages),
    }

    # Top-N indexer leaderboard: same Pareto shape, keyed off
    # Edition.source. Distinct book_id count per source — same
    # semantic as the indexer depth breakdown (one source supplying
    # ebook + audiobook of the same title is one book, not two).
    # Manual imports (null source) excluded.
    indexer_lb_rollup = (
        session.query(
            Edition.source,
            func.count(distinct(Edition.book_id)).label("book_count"),
            func.coalesce(func.sum(Edition.size_bytes), 0).label("total_bytes"),
        )
        .filter(Edition.file_path.isnot(None), Edition.source.isnot(None))
        .group_by(Edition.source)
        .all()
    )
    sorted_indexers = sorted(
        [(src, int(bc), int(tb)) for src, bc, tb in indexer_lb_rollup],
        key=lambda r: -r[2],
    )
    top_indexer_slice = sorted_indexers[:TOP_N]
    rest_indexer_slice = sorted_indexers[TOP_N:]
    top_indexer_rows = [
        {"source": src, "book_count": bc, "size_bytes": tb}
        for src, bc, tb in top_indexer_slice
    ]
    if rest_indexer_slice:
        rest_books = sum(bc for _, bc, _ in rest_indexer_slice)
        rest_bytes = sum(tb for _, _, tb in rest_indexer_slice)
        top_indexer_rows.append({
            "source": None,
            "name": tr("All other indexers ({count})", count=len(rest_indexer_slice)),
            "book_count": rest_books,
            "size_bytes": rest_bytes,
        })
    top_indexers = {
        "rows": top_indexer_rows,
        "total_indexers": len(sorted_indexers),
    }

    # Top-N download client leaderboard: same Pareto shape, keyed off
    # Edition.download_client. Same distinct-book counting as the
    # indexer leaderboard. Manual imports (null) excluded. In v1
    # with only qbittorrent wired this typically yields one populated
    # row — useful diagnostic for when multi-client support lands.
    client_lb_rollup = (
        session.query(
            Edition.download_client,
            func.count(distinct(Edition.book_id)).label("book_count"),
            func.coalesce(func.sum(Edition.size_bytes), 0).label("total_bytes"),
        )
        .filter(Edition.file_path.isnot(None), Edition.download_client.isnot(None))
        .group_by(Edition.download_client)
        .all()
    )
    sorted_clients = sorted(
        [(c, int(bc), int(tb)) for c, bc, tb in client_lb_rollup],
        key=lambda r: -r[2],
    )
    top_client_slice = sorted_clients[:TOP_N]
    rest_client_slice = sorted_clients[TOP_N:]
    top_client_rows = [
        {"client": c, "book_count": bc, "size_bytes": tb}
        for c, bc, tb in top_client_slice
    ]
    if rest_client_slice:
        rest_books = sum(bc for _, bc, _ in rest_client_slice)
        rest_bytes = sum(tb for _, _, tb in rest_client_slice)
        top_client_rows.append({
            "client": None,
            "name": tr("All other clients ({count})", count=len(rest_client_slice)),
            "book_count": rest_books,
            "size_bytes": rest_bytes,
        })
    top_download_clients = {
        "rows": top_client_rows,
        "total_clients": len(sorted_clients),
    }

    # Top-N largest books leaderboard: which individual titles are
    # heaviest on disk? Different from the per-author Pareto — one
    # author with 100 small books can dominate that view while a
    # single audiobook box-set or huge comic compilation hides
    # inside their footprint. Rolled up at the Book level summing
    # all editions per book. Long-tail rollup; sums reconcile to
    # library_size_bytes.
    book_lb_rollup = (
        session.query(
            Book.id,
            Book.title,
            Book.author_id,
            func.count(Edition.id).label("edition_count"),
            func.coalesce(func.sum(Edition.size_bytes), 0).label("total_bytes"),
        )
        .join(Edition, Edition.book_id == Book.id)
        .filter(Edition.file_path.isnot(None))
        .group_by(Book.id)
        .all()
    )
    sorted_books = sorted(
        [(bid, title, aid, int(ec), int(tb)) for bid, title, aid, ec, tb in book_lb_rollup],
        key=lambda r: -r[4],
    )
    top_books_slice = sorted_books[:TOP_N]
    rest_books_slice = sorted_books[TOP_N:]
    # Resolve author names for the leaderboard slice in one query.
    book_author_names: dict[int, str] = {}
    if top_books_slice:
        author_ids = [aid for _, _, aid, _, _ in top_books_slice]
        for a in session.query(Author).filter(Author.id.in_(author_ids)).all():
            book_author_names[a.id] = a.name
    top_books_rows = [
        {
            "book_id": bid,
            "title": title,
            "author_id": aid,
            "author": book_author_names.get(aid, "Unknown Author"),
            "edition_count": ec,
            "size_bytes": tb,
        }
        for bid, title, aid, ec, tb in top_books_slice
    ]
    if rest_books_slice:
        rest_books = len(rest_books_slice)
        rest_editions = sum(ec for _, _, _, ec, _ in rest_books_slice)
        rest_bytes = sum(tb for _, _, _, _, tb in rest_books_slice)
        top_books_rows.append({
            "book_id": None,
            "title": tr("All other books ({count})", count=rest_books),
            "author_id": None,
            "author": None,
            "edition_count": rest_editions,
            "size_bytes": rest_bytes,
        })
    top_books = {
        "rows": top_books_rows,
        "total_books": len(sorted_books),
    }

    # Top-N largest editions leaderboard: which single file is heaviest?
    # Different from top_books (which sums editions per book) — one
    # 4 GB PDF will dominate this view even if its book has only that
    # one edition. Two-query approach: one for the top-N slice (cheap
    # ORDER BY + LIMIT, doesn't need full table scan), one for the
    # total count + total size to compute the rollup. Avoids loading
    # every edition into memory just to discard most of them.
    top_editions_raw = (
        session.query(
            Edition.id,
            Edition.book_id,
            Edition.format,
            Edition.quality,
            Edition.size_bytes,
            Edition.source,
            Edition.download_client,
            Book.title,
            Book.author_id,
        )
        .join(Book, Book.id == Edition.book_id)
        .filter(Edition.file_path.isnot(None))
        .order_by(func.coalesce(Edition.size_bytes, 0).desc())
        .limit(TOP_N)
        .all()
    )
    edition_total_count, edition_total_bytes = (
        session.query(
            func.count(Edition.id),
            func.coalesce(func.sum(Edition.size_bytes), 0),
        )
        .filter(Edition.file_path.isnot(None))
        .one()
    )
    edition_total_count = int(edition_total_count or 0)
    edition_total_bytes = int(edition_total_bytes or 0)

    edition_author_names: dict[int, str] = {}
    if top_editions_raw:
        author_ids = list({row.author_id for row in top_editions_raw})
        for a in session.query(Author).filter(Author.id.in_(author_ids)).all():
            edition_author_names[a.id] = a.name
    top_editions_rows = [
        {
            "edition_id": row.id,
            "book_id": row.book_id,
            "book_title": row.title,
            "author_id": row.author_id,
            "author": edition_author_names.get(row.author_id, "Unknown Author"),
            "format": row.format.value if row.format else None,
            "quality": row.quality,
            "source": row.source,
            "download_client": row.download_client,
            "size_bytes": int(row.size_bytes or 0),
        }
        for row in top_editions_raw
    ]
    if edition_total_count > TOP_N:
        top_size_total = sum(r["size_bytes"] for r in top_editions_rows)
        rest_count = edition_total_count - TOP_N
        rest_bytes = edition_total_bytes - top_size_total
        top_editions_rows.append({
            "edition_id": None,
            "book_id": None,
            "book_title": tr("All other editions ({count})", count=rest_count),
            "author_id": None,
            "author": None,
            "format": None,
            "quality": None,
            "source": None,
            "download_client": None,
            "size_bytes": rest_bytes,
        })
    top_editions = {
        "rows": top_editions_rows,
        "total_editions": edition_total_count,
    }

    # Top-N authors by multi-format coverage: who's gone deepest on
    # the marquee Bindarr feature (multi-format pairing per book)?
    # Distinct from top_authors (sorted by total size) and from the
    # author-depth distribution (just book count): this ranks by how
    # many of an author's books have ≥2 formats acquired. Reuses the
    # per-book format-count rollup (already pulled for
    # format_multiplicity_ranges) and aggregates per author.
    multi_author_totals: dict[int, dict[str, int]] = {}
    for book_id, fmt_count, total_bytes in book_format_count_rollup:
        # Need the author for each book — look it up from the same
        # session. Cheap because we already have a small set of book IDs.
        # Actually: book_format_count_rollup gives us (book_id, count, size)
        # but not author_id. Pull author_id with a separate lookup.
        pass
    # One query mapping book_id → author_id for the books we already rolled up.
    book_author_map: dict[int, int] = {}
    if book_format_count_rollup:
        ids = [bid for bid, _, _ in book_format_count_rollup]
        for bid, aid in session.query(Book.id, Book.author_id).filter(Book.id.in_(ids)).all():
            book_author_map[bid] = aid
    for book_id, fmt_count, total_bytes in book_format_count_rollup:
        aid = book_author_map.get(book_id)
        if aid is None:
            continue
        bucket = multi_author_totals.setdefault(
            aid,
            {"total_books": 0, "multi_format_books": 0, "size_bytes": 0},
        )
        bucket["total_books"] += 1
        if int(fmt_count) >= 2:
            bucket["multi_format_books"] += 1
            bucket["size_bytes"] += int(total_bytes)
    # Sort by multi-format book count desc, then size desc, then author_id
    # for a stable ordering when ties exist.
    sorted_multi_authors = sorted(
        multi_author_totals.items(),
        key=lambda kv: (-kv[1]["multi_format_books"], -kv[1]["size_bytes"], kv[0]),
    )
    # Drop authors with zero multi-format books — they have nothing to
    # report on this axis. The total counter stays accurate to the
    # population that *could* show up.
    eligible_multi_authors = [
        (aid, agg) for aid, agg in sorted_multi_authors if agg["multi_format_books"] > 0
    ]
    top_mfa_slice = eligible_multi_authors[:TOP_N]
    rest_mfa_slice = eligible_multi_authors[TOP_N:]
    multi_author_names: dict[int, str] = {}
    if top_mfa_slice:
        ids = [aid for aid, _ in top_mfa_slice]
        for a in session.query(Author).filter(Author.id.in_(ids)).all():
            multi_author_names[a.id] = a.name
    top_mfa_rows = [
        {
            "author_id": aid,
            "name": multi_author_names.get(aid, "Unknown Author"),
            "total_books": agg["total_books"],
            "multi_format_books": agg["multi_format_books"],
            "size_bytes": agg["size_bytes"],
        }
        for aid, agg in top_mfa_slice
    ]
    if rest_mfa_slice:
        rest_total_books = sum(agg["total_books"] for _, agg in rest_mfa_slice)
        rest_multi = sum(agg["multi_format_books"] for _, agg in rest_mfa_slice)
        rest_bytes = sum(agg["size_bytes"] for _, agg in rest_mfa_slice)
        top_mfa_rows.append({
            "author_id": None,
            "name": tr("All other multi-format authors ({count})", count=len(rest_mfa_slice)),
            "total_books": rest_total_books,
            "multi_format_books": rest_multi,
            "size_bytes": rest_bytes,
        })
    top_multi_format_authors = {
        "rows": top_mfa_rows,
        "total_authors_with_multi_format": len(eligible_multi_authors),
    }

    # Per-completeness breakdown: for each book with at least one
    # imported edition, did the operator's full intent (the want_*
    # flags) get realized? "complete" — every desired format has
    # an Edition with file_path. "partial" — at least one but not
    # all. Books with zero acquired editions don't appear here at
    # all (the file_path-not-null filter excludes them); the
    # comparison is against intent, not against catalog presence.
    # Sums reconcile to library_size_bytes.
    completeness_rows = (
        session.query(
            Book.id,
            Book.want_ebook,
            Book.want_audiobook,
            Book.want_comic,
            Book.want_magazine,
            Book.want_manga,
            func.count(distinct(Edition.format)).label("acquired_count"),
            func.coalesce(func.sum(Edition.size_bytes), 0).label("total_bytes"),
        )
        .join(Edition, Edition.book_id == Book.id)
        .filter(Edition.file_path.isnot(None))
        .group_by(Book.id)
        .all()
    )
    completeness_totals = {
        "complete": {"book_count": 0, "size_bytes": 0},
        "partial": {"book_count": 0, "size_bytes": 0},
    }
    for row in completeness_rows:
        wanted_count = sum(
            1 for flag in (row.want_ebook, row.want_audiobook, row.want_comic, row.want_magazine, row.want_manga)
            if flag
        )
        acquired = int(row.acquired_count)
        # Edge case: a book with zero want_* flags but at least one
        # acquired edition (manual-import path turns the matching
        # want_* on, but legacy rows might violate this). Counting it
        # as "complete" since there's no intent left unfulfilled.
        if wanted_count == 0 or acquired >= wanted_count:
            key = "complete"
        else:
            key = "partial"
        completeness_totals[key]["book_count"] += 1
        completeness_totals[key]["size_bytes"] += int(row.total_bytes)
    completeness = [
        {"state": k, **completeness_totals[k]} for k in ("complete", "partial")
    ]

    # Per-edition-size distribution: bucket each Edition by its own
    # size_bytes into file-size ranges (binary multiples). Distinct
    # question from the per-format and per-quality breakdowns —
    # those sum sizes within a category; this one slices by
    # individual file size to show how the library shape is
    # composed (many small ebooks vs a few large audiobooks).
    # Editions whose size_bytes is null (the backfill helper leaves
    # those when the file went missing on disk) bucket as "unknown".
    KIB = 1024
    MIB = KIB * 1024
    GIB = MIB * 1024
    size_case = case(
        (Edition.size_bytes.is_(None), "unknown"),
        (Edition.size_bytes < MIB, "tiny"),
        (Edition.size_bytes < 10 * MIB, "small"),
        (Edition.size_bytes < 100 * MIB, "medium"),
        (Edition.size_bytes < GIB, "large"),
        else_="huge",
    )
    size_bucket_rows = (
        session.query(
            size_case.label("range"),
            func.count(Edition.id),
            func.coalesce(func.sum(Edition.size_bytes), 0),
        )
        .filter(Edition.file_path.isnot(None))
        .group_by("range")
        .all()
    )
    by_size_bucket = {key: (int(count), int(total)) for key, count, total in size_bucket_rows}
    EDITION_SIZE_KEYS = ("tiny", "small", "medium", "large", "huge", "unknown")
    edition_size_ranges = [
        {
            "range": key,
            "count": by_size_bucket.get(key, (0, 0))[0],
            "size_bytes": by_size_bucket.get(key, (0, 0))[1],
        }
        for key in EDITION_SIZE_KEYS
    ]

    # Per-quality-profile breakdown: each of the four profiles
    # (ebook/audiobook/comic/magazine) splits its editions into
    # at-or-above-cutoff and below-cutoff buckets, surfacing upgrade
    # eligibility. Cutoff logic lives in QualityProfile.is_below_cutoff
    # so we can't push it down to SQL — pull (quality, count, size)
    # per format and bucket in Python. When a profile has no cutoff
    # set, is_below_cutoff returns False uniformly, so every edition
    # lands in the at-or-above bucket.
    quality_profiles = []
    for kind, fmt_enum in (
        ("ebook", MediaFormat.EBOOK),
        ("audiobook", MediaFormat.AUDIOBOOK),
        ("comic", MediaFormat.COMIC),
        ("magazine", MediaFormat.MAGAZINE),
        ("manga", MediaFormat.MANGA),
    ):
        profile = get_profile(kind)
        rows = (
            session.query(
                Edition.quality,
                func.count(Edition.id),
                func.coalesce(func.sum(Edition.size_bytes), 0),
            )
            .filter(Edition.format == fmt_enum, Edition.file_path.isnot(None))
            .group_by(Edition.quality)
            .all()
        )
        at_count = at_size = 0
        below_count = below_size = 0
        for quality, count, total in rows:
            if profile.is_below_cutoff(quality):
                below_count += int(count)
                below_size += int(total)
            else:
                at_count += int(count)
                at_size += int(total)
        quality_profiles.append({
            "format": kind,
            "cutoff": profile.cutoff,
            "at_or_above": {"count": at_count, "size_bytes": at_size},
            "below": {"count": below_count, "size_bytes": below_size},
        })

    monitored_authors = (
        session.query(func.count(Author.id)).filter(Author.monitored.is_(True)).scalar() or 0
    )
    monitored_series = (
        session.query(func.count(Series.id)).filter(Series.monitored.is_(True)).scalar() or 0
    )
    monitored_books = (
        session.query(func.count(Book.id)).filter(Book.monitored.is_(True)).scalar() or 0
    )

    active_grabs = (
        session.query(func.count(Grab.id))
        .filter(Grab.status.in_([GrabStatus.GRABBED, GrabStatus.IMPORTING]))
        .scalar()
        or 0
    )
    failed_grabs = (
        session.query(func.count(Grab.id)).filter(Grab.status == GrabStatus.FAILED).scalar()
        or 0
    )
    week_ago = datetime.now() - timedelta(days=7)
    imported_last_7d = (
        session.query(func.count(Grab.id))
        .filter(Grab.status == GrabStatus.IMPORTED, Grab.imported_at >= week_ago)
        .scalar()
        or 0
    )

    return {
        "totals": {
            "books": total_books,
            "monitored_books": monitored_books,
            "monitored_authors": monitored_authors,
            "monitored_series": monitored_series,
        },
        "status": status_counts,
        "formats": formats,
        "grabs": {
            "active": active_grabs,
            "failed": failed_grabs,
            "imported_last_7d": imported_last_7d,
        },
        "library_size_bytes": int(library_size_bytes),
        "qualities": qualities,
        "indexers": indexers,
        "download_clients": download_clients,
        "monitor_states": monitor_states,
        "author_monitor_states": author_monitor_states,
        "series_monitor_states": series_monitor_states,
        "isbn_states": isbn_states,
        "cover_states": cover_states,
        "description_states": description_states,
        "publishers": publishers,
        "languages": languages,
        "page_count_ranges": page_count_ranges,
        "edition_size_ranges": edition_size_ranges,
        "author_book_count_ranges": author_book_count_ranges,
        "series_book_count_ranges": series_book_count_ranges,
        "publisher_book_count_ranges": publisher_book_count_ranges,
        "language_book_count_ranges": language_book_count_ranges,
        "indexer_book_count_ranges": indexer_book_count_ranges,
        "download_client_book_count_ranges": download_client_book_count_ranges,
        "format_multiplicity_ranges": format_multiplicity_ranges,
        "top_authors": top_authors,
        "top_series": top_series,
        "top_publishers": top_publishers,
        "top_languages": top_languages,
        "top_indexers": top_indexers,
        "top_download_clients": top_download_clients,
        "top_books": top_books,
        "top_editions": top_editions,
        "top_multi_format_authors": top_multi_format_authors,
        "completeness": completeness,
        "publication_eras": publication_eras,
        "decades": decades,
        "decades_added": decades_added,
        "decade_published_vs_added": decade_published_vs_added,
        "time_of_day": time_of_day,
        "hours_of_day": hours_of_day,
        "minutes_of_hour": minutes_of_hour,
        "seconds_of_minute": seconds_of_minute,
        "day_of_week": day_of_week,
        "month_of_year": month_of_year,
        "weeks_of_year": weeks_of_year,
        "year_months": year_months,
        "years": years,
        "quarters": quarters,
        "halves": halves,
        "year_weeks": year_weeks,
        "days": days,
        "statuses": statuses,
        "grab_statuses": grab_statuses,
        "time_periods": time_periods,
        "quality_profiles": quality_profiles,
    }


@router.get("/system/loops")
def loop_status() -> dict:
    """Last/next run timestamps and last results for the four background loops."""
    return all_status()


@router.post("/system/discovery/run-stale")
async def run_discovery_stale_only() -> dict:
    """Discovery sweep restricted to monitored rows that haven't been
    refreshed in the last 7 days (or never).

    Pairs with the "Stalest first" sort + "Last refreshed" column on
    Authors/Series. The full sweep already runs on a 6h schedule —
    this is for the operator who wants to drain just the stale tail
    without rerunning everything (and burning through provider quota).
    """
    result = await sweep_once(stale_only=True)
    record_run("discovery", result)
    return result


@router.post("/system/loops/{name}/run")
async def run_loop(name: str) -> dict:
    """Trigger a single loop iteration immediately.

    Wraps the per-loop runners (poll_once, grab_sweep_once, sweep_once,
    rescan_all) under one URL pattern so the Settings UI can dispatch by
    loop name. Records the run via loop_status — same path the background
    loops take, so the Schedules panel updates as if the loop fired itself.

    Run-now bypasses the pause flag — operator's intent here is "do one
    cycle now, regardless of whether the auto-loop is paused."
    """
    runner = _LOOP_RUNNERS.get(name)
    if runner is None:
        raise HTTPException(
            status_code=400,
            detail=tr("unknown loop: {name}. Valid: {valid}", name=name, valid=sorted(_LOOP_RUNNERS)),
        )
    result = await runner()
    record_run(name, result)
    return result


@router.post("/system/loops/pause-all")
def pause_all_loops() -> dict:
    """Pause every background loop in one shot. Run-now per loop still
    works individually; this is a maintenance-window switch."""
    for name in _LOOP_RUNNERS:
        set_paused(name, True)
    return {"paused": sorted(_LOOP_RUNNERS)}


@router.post("/system/loops/resume-all")
def resume_all_loops() -> dict:
    for name in _LOOP_RUNNERS:
        set_paused(name, False)
    return {"resumed": sorted(_LOOP_RUNNERS)}


@router.post("/system/loops/{name}/pause")
def pause_loop(name: str) -> dict:
    if name not in _LOOP_RUNNERS:
        raise HTTPException(
            status_code=400,
            detail=tr("unknown loop: {name}. Valid: {valid}", name=name, valid=sorted(_LOOP_RUNNERS)),
        )
    set_paused(name, True)
    return {"name": name, "paused": True}


@router.post("/system/loops/{name}/resume")
def resume_loop(name: str) -> dict:
    if name not in _LOOP_RUNNERS:
        raise HTTPException(
            status_code=400,
            detail=tr("unknown loop: {name}. Valid: {valid}", name=name, valid=sorted(_LOOP_RUNNERS)),
        )
    set_paused(name, False)
    return {"name": name, "paused": False}


@router.post("/system/metadata/rescan")
async def run_metadata_rescan(
    only_missing: bool = True,
    max_books: int = 500,
    force: bool = False,
) -> dict:
    """Bulk-rescan books with provider+foreign_id, filling missing metadata.

    only_missing=true (default) restricts to books with at least one null
    fillable field (cover/description/published_date/isbn13). Pass
    only_missing=false + force=true to overwrite existing values from the
    provider. Capped at max_books per call to keep upstream APIs happy.
    """
    return await rescan_all(only_missing=only_missing, max_books=max_books, force=force)


def _db_size_bytes() -> int:
    # SQLite ships the DB plus -wal / -shm sidecars when WAL mode is on.
    # The user-facing "DB size" should include them so the reclaimed
    # number after VACUUM looks honest. Missing files are 0.
    total = 0
    db = settings.db_path
    for p in (db, db.with_suffix(db.suffix + "-wal"), db.with_suffix(db.suffix + "-shm")):
        if p.exists():
            total += p.stat().st_size
    return total


@router.get("/system/db/info")
def db_info() -> dict:
    """Quick stat block on the SQLite file (path + on-disk size)."""
    return {
        "path": str(settings.db_path),
        "size_bytes": _db_size_bytes(),
    }


def _edition_summary(edition: Edition) -> dict:
    """Per-edition row shape shared by the audit drill-downs (missing,
    duplicates). Centralized so both lists agree on field names — the
    frontend renders the same row component for either."""
    book = edition.book
    return {
        "edition_id": edition.id,
        "book_id": book.id if book else None,
        "book_title": book.title if book else None,
        "book_author": book.author.name if (book and book.author) else None,
        "format": (
            edition.format.value
            if hasattr(edition.format, "value")
            else str(edition.format)
        ),
        "file_path": edition.file_path,
    }


@router.get("/system/connection-tests")
def system_connection_tests() -> dict:
    """Return the persisted result of the most recent Test for each
    integration. Empty when nothing's ever been tested. Backs the
    "tested X ago" line on Settings → Indexers and Download clients."""
    return connection_tests.get_all()


@router.get("/metrics", response_class=PlainTextResponse)
def metrics(session: Session = Depends(get_session)) -> PlainTextResponse:
    """Prometheus text-format metrics.

    Hand-rolled exposition (no prometheus_client dep): single counter/
    gauge per metric, labels-free, sufficient for grafana dashboards.
    Exposed under /api/metrics so the existing CORS / static mount
    rules apply uniformly."""
    lines: list[str] = []

    def metric(name: str, help_: str, mtype: str, value: float | int) -> None:
        lines.append(f"# HELP {name} {help_}")
        lines.append(f"# TYPE {name} {mtype}")
        lines.append(f"{name} {value}")

    # Library-shape gauges.
    metric("bindarr_books_total", "Total Book rows", "gauge",
           session.query(Book).count())
    metric("bindarr_books_monitored", "Monitored Book rows", "gauge",
           session.query(Book).filter(Book.monitored.is_(True)).count())
    metric("bindarr_authors_total", "Total Author rows", "gauge",
           session.query(Author).count())
    metric("bindarr_series_total", "Total Series rows", "gauge",
           session.query(Series).count())
    metric("bindarr_editions_total", "Edition rows with file_path", "gauge",
           session.query(Edition).filter(Edition.file_path.isnot(None)).count())
    # Library size on disk: sum of edition.size_bytes (None treated as 0).
    size_total = session.query(func.coalesce(func.sum(Edition.size_bytes), 0)).scalar() or 0
    metric("bindarr_library_size_bytes", "Sum of Edition.size_bytes", "gauge", int(size_total))

    # Grab-state counters/gauges.
    for status in (
        GrabStatus.GRABBED,
        GrabStatus.IMPORTING,
        GrabStatus.IMPORTED,
        GrabStatus.FAILED,
    ):
        n = session.query(Grab).filter(Grab.status == status).count()
        metric(
            f"bindarr_grabs_{status.value}",
            f"Grab rows in status={status.value}",
            "gauge",
            n,
        )

    # Library audit summary (cheap — just counts, no path checks).
    # Operators scraping this don't need fresh disk-walk numbers; the
    # rescan-loop's audit alert path keeps last-seen counts in
    # runtime_config and we surface those directly.
    last_missing = runtime_config.get("audit_last_missing") or "0"
    last_dupes = runtime_config.get("audit_last_duplicate_paths") or "0"
    try:
        metric("bindarr_audit_missing", "Editions whose file is missing on disk (last sweep)", "gauge", int(last_missing))
    except ValueError:
        pass
    try:
        metric("bindarr_audit_duplicates", "Edition file_paths shared across rows (last sweep)", "gauge", int(last_dupes))
    except ValueError:
        pass

    body = "\n".join(lines) + "\n"
    return PlainTextResponse(content=body, media_type="text/plain; version=0.0.4")


@router.post("/system/calibre/scan")
def calibre_scan(path: str) -> dict:
    """Read-only preview of a Calibre library at `path`. Returns total
    book count + a small sample so the operator can verify the path
    before committing to an import."""
    library_root = Path(path)
    # Admin only (Settings > Maintenance > Calibre import): the library folder is the admin's choice.
    # Paths read from its metadata.db are kept inside it (services/calibre.py, inside()).
    # codeql[py/path-injection]
    if not library_root.is_dir():
        raise HTTPException(status_code=400, detail=tr("not a directory: {path}", path=path))
    try:
        return _calibre.scan_calibre_library(library_root)
    except FileNotFoundError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/system/calibre/import")
def calibre_import(path: str) -> dict:
    """Register every resolvable Calibre book as a Bindarr Author/
    Book/Edition. Source = 'calibre' on each Edition.

    Files on disk are not moved — Bindarr's editions point at the
    Calibre library paths directly. Operator can later move/migrate
    files using the per-edition path repair or rename actions."""
    library_root = Path(path)
    # Admin only (Settings > Maintenance > Calibre import): the library folder is the admin's choice.
    # Paths read from its metadata.db are kept inside it (services/calibre.py, inside()).
    # codeql[py/path-injection]
    if not library_root.is_dir():
        raise HTTPException(status_code=400, detail=tr("not a directory: {path}", path=path))
    try:
        return _calibre.import_calibre_library(library_root)
    except FileNotFoundError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.get("/system/library/audit")
def library_audit(session: Session = Depends(get_session)) -> dict:
    """Find Editions whose file_path is missing or shared with another row.

    Two failure modes worth surfacing:

    - missing: file_path no longer on disk. Common after operators move/
      rename/delete library content outside Bindarr. The Cleanup endpoint
      can drop these in a confirmable bulk action.
    - duplicates: two or more Edition rows pointing at the same path.
      Rare but real (botched manual import, schema migration mishap) —
      grouped here so the operator can see which book the shared path
      really belongs to and clean up the rest by hand.

    Read-only. The audit never mutates rows; both signals deserve a
    human deciding rather than an auto-cleanup.
    """
    rows = (
        session.query(Edition)
        .options(joinedload(Edition.book))
        .filter(Edition.file_path.isnot(None))
        .all()
    )
    missing: list[dict] = []
    offline = 0
    by_path: dict[str, list[Edition]] = {}
    # Several library folders: a file in an offline folder isn't missing.
    from ..services import library_folders
    folder_state = library_folders.state(session)
    for edition in rows:
        if folder_state.offline_path(edition.file_path):
            offline += 1
        elif not Path(edition.file_path).exists():
            missing.append(_edition_summary(edition))
        by_path.setdefault(edition.file_path, []).append(edition)

    duplicates: list[dict] = []
    for path, group in by_path.items():
        if len(group) <= 1:
            continue
        duplicates.append(
            {
                "file_path": path,
                "editions": [_edition_summary(e) for e in group],
            }
        )

    return {
        "total_editions": len(rows),
        "missing_count": len(missing),
        "offline_count": offline,
        "missing": missing,
        "duplicate_count": len(duplicates),
        "duplicates": duplicates,
    }


@router.post("/system/library/rename-to-template")
def library_rename_to_template(
    session: Session = Depends(get_session),
) -> dict:
    """Walk every Edition with a file_path and rename it to the
    canonical position under the current path templates.

    Useful after the operator changes a path template — existing
    files don't move automatically, this surfaces the bulk migration.
    Same safety as per-edition rename: refuses to overwrite an
    existing different file at the destination, mkdir-p's parent
    dirs, leaves on-disk content alone when already canonical.
    """
    from ..organize.importer import render_path

    moved = 0
    skipped_already_canonical = 0
    skipped_target_exists = 0
    skipped_source_missing = 0
    skipped_read_only = 0
    from ..services import library_folders
    rows = (
        session.query(Edition)
        .options(joinedload(Edition.book).joinedload(Book.author))
        .options(joinedload(Edition.book).joinedload(Book.series))
        .filter(Edition.file_path.isnot(None))
        .all()
    )
    for edition in rows:
        src = Path(edition.file_path)
        if not src.exists():
            skipped_source_missing += 1
            continue
        book = edition.book
        if book is None:
            continue
        try:
            base = library_folders.rename_base(session, src)
        except library_folders.FolderError:
            skipped_read_only += 1
            continue
        target = render_path(
            book, edition,
            source_suffix=src.suffix if src.is_file() else None,
            base=base,
        )
        if target == src:
            skipped_already_canonical += 1
            continue
        if target.exists():
            skipped_target_exists += 1
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            import shutil as _sh
            _sh.move(str(src), str(target))
            edition.file_path = str(target)
            moved += 1
        except OSError:
            log = logging.getLogger(__name__)
            log.exception("rename-to-template: move failed for edition %s", edition.id)
    if moved:
        session.commit()
    return {
        "moved": moved,
        "already_canonical": skipped_already_canonical,
        "target_exists": skipped_target_exists,
        "source_missing": skipped_source_missing,
        "read_only": skipped_read_only,
        "total": len(rows),
    }


@router.post("/system/library/audit/cleanup")
def library_audit_cleanup(session: Session = Depends(get_session)) -> dict:
    """Delete Edition rows whose file_path is no longer on disk.

    Server-side re-verification is intentional: between the moment the
    operator runs an audit and the moment they click Cleanup, a missing
    file might have come back (mounted volume, fixed symlink). We
    re-walk and only remove rows that are *still* missing right now.

    Each removed edition triggers a book_status recompute so books that
    were "downloaded" because of a phantom edition flip back to
    "wanted" and auto-grab can try again. Files are never touched —
    audit only ever removes the database row.
    """
    rows = (
        session.query(Edition)
        .filter(Edition.file_path.isnot(None))
        .all()
    )
    affected_book_ids: set[int] = set()
    removed = 0
    from ..services import library_folders
    folder_state = library_folders.state(session)
    for edition in rows:
        # An offline library folder's files are only out of reach.
        if folder_state.offline_path(edition.file_path) or Path(edition.file_path).exists():
            continue
        affected_book_ids.add(edition.book_id)
        session.delete(edition)
        removed += 1

    if removed:
        # Flush deletions before recomputing so the recompute sees the
        # post-delete edition set rather than the pre-delete one.
        session.flush()
        for book_id in affected_book_ids:
            book = session.get(Book, book_id)
            if book is not None:
                book_status.recompute(session, book)
        session.commit()
    return {
        "removed": removed,
        "books_recomputed": len(affected_book_ids),
    }


# Magic bytes for a SQLite 3 file. Used as a cheap sanity check on
# uploads to catch obvious wrong-file mistakes (e.g., uploading a JSON
# export by mistake) before we stage the swap.
SQLITE_MAGIC = b"SQLite format 3\x00"

# Filename used to stage a pending restore. Lifespan startup looks for
# this exact name and applies it before init_db.
RESTORE_PENDING_FILENAME = "bindarr.db.restore-pending"


def _backup_before_restore() -> str | None:
    """Every restore first backs up the database as it is now, so a wrong
    restore can be undone from the list. Fails the restore if it can't."""
    if not settings.db_path.exists():
        return None
    try:
        return _backup.run_backup("before-restore")["filename"]
    except Exception as e:  # noqa: BLE001
        raise HTTPException(
            status_code=500,
            detail=tr(
                "Couldn't back up the current database first, so nothing was restored: {reason}",
                reason=str(e),
            ),
        ) from e


# The biggest database a restore takes, as the move-overs (2 GB).
MAX_RESTORE = 2 * 1024**3


@router.post("/system/db/restore", max_body_size=MAX_RESTORE + 1024 * 1024)
async def db_restore(file: UploadFile) -> dict:
    """Stage an uploaded SQLite file for next-startup restore.

    Restoring a SQLite DB while it's open under a live engine is
    unsafe: in-flight requests, prepared statements, and the WAL all
    refer to the existing file. We side-step by writing the upload to
    `bindarr.db.restore-pending` and letting lifespan startup apply it
    on the next process restart — at which point the engine doesn't
    exist yet. The current DB rotates to `bindarr.db.bak-<stamp>` so
    the restore is reversible if it landed wrong.

    Validates the SQLite header before staging so the operator gets
    immediate feedback on a typo'd upload rather than discovering it
    on next restart.
    """
    head = await file.read(len(SQLITE_MAGIC))
    if head != SQLITE_MAGIC:
        raise HTTPException(
            status_code=400,
            detail="not a SQLite database (header mismatch)",
        )
    before = _backup_before_restore()
    pending = settings.data_dir / RESTORE_PENDING_FILENAME
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    # Stream the rest into the pending file. Don't trust an in-memory
    # read for arbitrarily large DBs.
    size = len(head)
    try:
        with pending.open("wb") as out:
            out.write(head)
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_RESTORE:
                    raise HTTPException(status_code=413, detail=tr("That file is bigger than Bindarr takes (2 GB)."))
                out.write(chunk)
    except BaseException:
        pending.unlink(missing_ok=True)
        raise
    return {
        "staged": True,
        "backup_before": before,
        "pending_path": str(pending),
        "size_bytes": pending.stat().st_size,
        "note": tr("Restart Bindarr to apply. The current DB will be rotated to bindarr.db.bak-<timestamp>."),
    }


@router.get("/system/db/backups")
def db_backups_list() -> dict:
    """Inventory of auto-rotated snapshot files.

    Backups land in <data_dir>/backups/. Listed newest-first so the UI
    can render the operator's most recent recovery point at the top.
    The `auto_backup_last_run_at` timestamp surfaces alongside so the
    panel can show "next snapshot in N hours" without hitting a
    separate endpoint.
    """
    return {
        "backups": _backup.list_backups(),
        "last_auto_run_at": runtime_config.get("auto_backup_last_run_at"),
        "last_run_at": runtime_config.get("backup_last_run_at"),
        "restore_pending": (settings.data_dir / RESTORE_PENDING_FILENAME).exists(),
    }


@router.post("/system/db/backups/run")
def db_backups_run() -> dict:
    """Take a snapshot now (bypasses the 24h cooldown). Manual escape
    hatch the operator can hit before risky changes."""
    return _backup.run_backup()


@router.get("/system/db/backups/{filename}/download")
def db_backups_download(filename: str) -> FileResponse:
    """Serve a specific snapshot file. Filename validation lives in
    resolve_backup so path-traversal attempts (../etc/passwd etc.)
    return 404 rather than touching anything outside backups/."""
    path = _backup.resolve_backup(filename)
    if path is None:
        raise HTTPException(status_code=404, detail="backup not found")
    return FileResponse(
        path=str(path),
        media_type="application/octet-stream",
        filename=filename,
    )


@router.post("/system/db/backups/{filename}/restore")
def db_backups_restore(filename: str) -> dict:
    """Stage an on-disk snapshot for next-startup restore.

    Same restart-applied flow as POST /system/db/restore (where
    `bindarr.db.restore-pending` is the staging filename); this just
    skips the upload round-trip when the source file is already on
    disk in the backups directory.
    """
    path = _backup.resolve_backup(filename)
    if path is None:
        raise HTTPException(status_code=404, detail="backup not found")
    before = _backup_before_restore()
    pending = settings.data_dir / RESTORE_PENDING_FILENAME
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    # Plain file copy — small enough that streaming buys nothing.
    pending.write_bytes(path.read_bytes())
    return {
        "staged": True,
        "from_filename": filename,
        "backup_before": before,
        "pending_path": str(pending),
        "note": tr("Restart Bindarr to apply. The current DB will be rotated to bindarr.db.bak-<timestamp>."),
    }


@router.delete("/system/db/backups/{filename}")
def db_backups_delete(filename: str) -> dict:
    """Remove a single snapshot file. Idempotent on missing names —
    same response for "didn't exist" and "deleted just now"."""
    path = _backup.resolve_backup(filename)
    if path is None:
        return {"deleted": False, "reason": tr("not found")}
    _backup.delete_backup(path)
    return {"deleted": True, "filename": filename}


@router.get("/system/db/backup")
def db_backup() -> FileResponse:
    """Stream the live SQLite file as a download.

    Checkpoints WAL into the main file first so the dump captures
    everything an open transaction would normally write later. Filename
    embeds the date so multiple backups land alongside each other in the
    operator's downloads folder without overwriting.
    """
    db_path = settings.db_path
    if not db_path.exists():
        raise HTTPException(status_code=404, detail="database file not found")
    # PRAGMA wal_checkpoint(FULL) flushes the WAL into the main DB and
    # truncates the WAL file. Safe even when the loops are running —
    # SQLite handles concurrent readers/writers around it.
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.exec_driver_sql("PRAGMA wal_checkpoint(FULL)")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return FileResponse(
        path=str(db_path),
        media_type="application/octet-stream",
        filename=f"bindarr-backup-{stamp}.db",
    )


@router.post("/system/db/vacuum")
def db_vacuum() -> dict:
    """Run SQLite VACUUM to reclaim space + PRAGMA optimize for index health.

    VACUUM rebuilds the database file from scratch — slow on huge DBs but
    Bindarr's is small (low MB even for big libraries). Cannot run inside
    a transaction, so we route through an autocommit connection.
    """
    size_before = _db_size_bytes()
    start = time.monotonic()
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.exec_driver_sql("VACUUM")
        conn.exec_driver_sql("PRAGMA optimize")
    duration = time.monotonic() - start
    size_after = _db_size_bytes()
    return {
        "size_before_bytes": size_before,
        "size_after_bytes": size_after,
        "reclaimed_bytes": max(0, size_before - size_after),
        "duration_seconds": round(duration, 3),
    }


# ---- Real-time event stream ----------------------------------------------
#
# WebSocket subscribers receive every event published via
# services.events.publish(). The frontend filters by `type` client-
# side. Lifecycle: subscribe on connect, drain queue in a loop,
# unsubscribe on disconnect / error.

def _ws_is_user(websocket: WebSocket) -> bool:
    """The socket was opened by a signed-in User (not an admin, the API key
    or sign-in off)."""
    from ..security import SESSION_COOKIE, session_who

    who = session_who(websocket.cookies.get(SESSION_COOKIE) or "")
    return who is not None and not who.is_admin


def _scrubbed(event):
    from ..users import scrub_paths

    if isinstance(event, dict):
        return {k: _scrubbed(v) for k, v in event.items()}
    if isinstance(event, list):
        return [_scrubbed(v) for v in event]
    return scrub_paths(event) if isinstance(event, str) else event


@router.websocket("/ws/events")
async def ws_events(websocket: WebSocket) -> None:
    """Push event stream for the frontend.

    Single endpoint; clients filter on `event.type`. We send a small
    `{"type": "hello"}` greeting on connect so the frontend can
    distinguish "connected" from "still trying to connect".

    Auth: same posture as HTTP via security.websocket_auth_ok —
    cookie OR X-Api-Key OR open mode. Unauthorized clients get a
    handshake-time close (4401) rather than a connection accept.
    """
    from ..security import websocket_auth_ok

    if not websocket_auth_ok(websocket):
        # 4401 is in the application-defined close-code range
        # (4000-4999) and is the convention several frameworks use
        # to signal "auth failed at handshake".
        await websocket.close(code=4401, reason="auth required")
        return

    await websocket.accept()
    queue = _events.subscribe()
    user_role = _ws_is_user(websocket)
    try:
        await websocket.send_json({"type": "hello"})
        while True:
            event = await queue.get()
            # A User sees no folder paths here either (as in /api/history):
            # an import error names the file it failed on.
            await websocket.send_json(_scrubbed(event) if user_role else event)
    except WebSocketDisconnect:
        return
    except Exception:
        # Any send/recv failure: log and let the finally drop the
        # subscription. We don't try to recover — clients reconnect.
        import logging
        logging.getLogger(__name__).exception("ws/events: connection ended with error")
    finally:
        _events.unsubscribe(queue)


# ---- Lifecycle: restart / shutdown ---------------------------------------
#
# Both endpoints schedule a SIGTERM after the response flushes. The
# difference is purely orchestrator-shaped:
#   - Restart: container's restart policy (e.g. `unless-stopped`)
#     brings it back up. Bindarr exits 0; lifespan tears down cleanly.
#   - Shutdown: same SIGTERM. Operators with `--restart=unless-stopped`
#     should `docker stop` from the host to keep it down — that's the
#     correct lifecycle ownership and matches how Sonarr/Radarr have
#     always behaved when wrapped under systemd.
#
# Tests can swap _do_lifecycle_signal with a no-op via monkeypatch so
# the test process doesn't actually receive SIGTERM.

def _record_lifecycle(request: Request, action: str) -> None:
    """System → Events: who restarted or shut down Bindarr."""
    try:
        from .. import db as _db
        from ..security import who

        with _db.SessionLocal() as session:
            users.record(session, who(request), action)
            session.commit()
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).warning("lifecycle: couldn't write the event", exc_info=True)


async def _do_lifecycle_signal(reason: str, delay: float = 0.5) -> None:
    """Sleep briefly so the response can flush, then SIGTERM self.

    The async sleep also lets the FastAPI handler return to the client
    before the loop receives cancel — operators see an HTTP 200 instead
    of a connection-reset.
    """
    log = logging.getLogger(__name__)
    log.warning("lifecycle: %s requested via API — sending SIGTERM in %.1fs", reason, delay)
    await asyncio.sleep(delay)
    # Let a folder scan or confirm finish its current item and commit
    # (each item is one short write); requests in flight finish anyway,
    # as uvicorn waits for them on SIGTERM.
    from ..services import folder_scan

    await asyncio.to_thread(folder_scan.stop_all, 30.0)
    os.kill(os.getpid(), signal.SIGTERM)


_STARTED = f"{os.getpid()}-{time.time():.3f}"


def in_container() -> bool:
    """True inside Docker or Podman, where Shut down would only start
    Bindarr again (restart: unless-stopped), so the menu offers Restart only."""
    return (Path("/.dockerenv").exists() or Path("/run/.containerenv").exists()
            or bool(os.environ.get("container")))


@router.get("/system/lifecycle")
def lifecycle() -> dict:
    """What the user menu offers admins (DESIGN-RULES B1.4)."""
    docker = in_container()
    # started changes on every start, so a page waiting on a restart can
    # tell the new Bindarr from the old one still finishing.
    return {"in_container": docker, "can_shut_down": not docker, "started": _STARTED}


@router.post("/system/restart")
async def restart(request: Request) -> dict:
    """Schedule a graceful shutdown; orchestrator restarts.

    Returns immediately. The actual exit happens ~500ms later so the
    HTTP response flushes. Behavior with no orchestrator (bare-metal,
    no systemd) is the same as Shutdown — the daemon just exits.
    """
    _record_lifecycle(request, "restarted Bindarr")
    asyncio.create_task(_do_lifecycle_signal("restart"))
    return {"status": "restarting", "via": "SIGTERM", "note": tr("Container/service restart policy decides whether bindarr comes back up.")}


@router.post("/system/shutdown")
async def shutdown(request: Request) -> dict:
    """Schedule a graceful shutdown.

    With Docker `--restart unless-stopped` (the default we ship in
    docker-compose.yml), the container will come back up — `docker
    stop` from the host is the supported way to keep it down. This
    endpoint is here for parity with the *arr stack and for bare-metal
    operators who want a clean stop without shell access.
    """
    _record_lifecycle(request, "shut down Bindarr")
    asyncio.create_task(_do_lifecycle_signal("shutdown"))
    return {"status": "shutting down", "via": "SIGTERM", "note": tr("If your orchestrator restarts on clean exit (Docker --restart=unless-stopped, systemd Restart=always), use the host-side stop command to keep it down.")}


# ---- Status page: update check, checks, open health ------------------------


@router.get("/system/update")
def update_status() -> dict:
    """The last daily update check (services/update_check.py). No request."""
    from ..services import update_check

    return update_check.status()


@router.get("/system/updates")
def update_history() -> dict:
    """System > Updates: every release with its change notes, which one this
    is, and how to install (Bindarr never updates itself). No request."""
    from ..services import update_check

    return update_check.releases()


@router.post("/system/update/check")
async def update_check_now() -> dict:
    """Ask GitHub now, even when the daily check is off."""
    from ..services import update_check

    return await update_check.check(force=True) or update_check.status()


def _local_checks() -> list[dict]:
    """Checks that need no network: each {id, label, ok, level, detail}.
    level "fail" makes /api/health fail; "warn" shows on the Status page."""
    from .. import migrations
    from .. import db as _db
    from ..services import indexer_status

    out: list[dict] = []

    def add(id_, label, ok, detail=None, level="fail"):
        out.append({"id": id_, "label": tr(label), "ok": bool(ok), "level": level, "detail": detail})

    w = _probe_db_write()
    add("db_write", keep("Database can be written"), w.get("ok"), w.get("error"))
    d = _probe_disk_space()
    if d.get("ok"):
        add("disk_space", keep("Library disk has room"), not d.get("low_space"),
            tr("{mb} MB free", mb=d.get("free_bytes", 0) // (1024 * 1024)) if d.get("low_space") else None)
    else:
        add("disk_space", keep("Library disk can be read"), False, d.get("error"))
    try:
        ms = migrations.status(_db.engine)
        detail = None
        if ms["newer_than_build"]:
            detail = tr("The database is at schema {schema}, newer than this build "
                        "({latest}): a newer Bindarr used it. Automatic searches and discovery are "
                        "paused. Update Bindarr, or restore the backup made before that upgrade "
                        "(System > Backup, \"before-upgrade\").",
                        schema=ms["schema_version"], latest=ms["latest"])
        elif ms["pending"]:
            detail = tr("Migrations not applied: {pending}. Restart Bindarr.", pending=ms["pending"])
        add("schema", keep("Database schema is current"), not detail, detail)
    except Exception:  # noqa: BLE001
        log.warning("health: the schema couldn't be read", exc_info=True)
        add("schema", keep("Database schema is current"), False,
            tr("Bindarr couldn't read the database schema. The log has the details."))
    if (settings.data_dir / RESTORE_PENDING_FILENAME).exists():
        add("restore_pending", keep("No restore waiting"), False,
            tr("A restore is staged and applies at the next restart."), level="warn")
    if _backup._enabled():
        last = runtime_config.get("backup_last_run_at") or runtime_config.get("auto_backup_last_run_at")
        stale = True
        if last:
            try:
                stale = datetime.now() - datetime.fromisoformat(last) > timedelta(hours=48)
            except ValueError:
                pass
        add("backup", keep("A backup in the last 2 days"), not stale,
            tr("No backup yet.") if not last else (tr("Last backup {time}.", time=last) if stale else None),
            level="warn")
    try:
        from .. import db as _db2

        with _db2.SessionLocal() as session:
            paused = [r for r in indexer_status.describe(session) if r["paused"]]
        add("indexers", keep("No indexer paused"), not paused,
            ", ".join(
                tr("{indexer} is paused until {until} UTC", indexer=r["name"],
                   until=datetime.fromisoformat(r["paused_until"]).strftime("%Y-%m-%d %H:%M"))
                for r in paused
            ) or None, level="warn")
    except Exception as e:  # noqa: BLE001
        add("indexers", keep("No indexer paused"), False, str(e), level="warn")
    try:
        from .. import db as _db3
        from ..services import library_folders

        with _db3.SessionLocal() as session:
            fs = library_folders.state(session)
            down = [f.name for f in fs.folders if f.id in fs.offline_ids]
        # A warning, not a failure: books there are out of reach, not gone,
        # and nothing is cleaned up or downloaded again because of it.
        add("library_folders", keep("Every library folder can be reached"), not down,
            tr_n(len(down),
                 "Offline: {names}. Bindarr waits for it and changes nothing there meanwhile.",
                 "Offline: {names}. Bindarr waits for them and changes nothing there meanwhile.",
                 names=", ".join(down)) if down else None, level="warn")
    except Exception as e:  # noqa: BLE001
        add("library_folders", keep("Every library folder can be reached"), False, str(e), level="warn")
    from ..services import key_health

    refused = key_health.warnings()
    add("metadata_keys", keep("Metadata sites take their API keys"), not refused,
        " ".join(refused) or None, level="warn")
    if refused:
        out[-1]["link"] = "/settings/metadata"
    return out


@router.get("/system/checks")
def system_checks() -> dict:
    """Everything the Status page shows: version, update, database, backups,
    next jobs and the local checks. Needs sign-in or the API key."""
    from .. import migrations
    from .. import db as _db
    from ..services import update_check

    checks = _local_checks()
    backups = _backup.list_backups()
    # Admin only. Each check's detail is a set message; exception text stays in the log (_local_checks).
    # codeql[py/stack-trace-exposure]
    return {
        "version": __version__,
        "update": update_check.status(),
        "db": {
            "path": str(settings.db_path),
            "size_bytes": _db_size_bytes(),
            **migrations.status(_db.engine),
        },
        "backup": {
            "enabled": _backup._enabled(),
            "count": len(backups),
            "last": backups[0] if backups else None,
        },
        "loops": all_status(),
        "checks": checks,
        "ok": all(c["ok"] for c in checks if c["level"] == "fail"),
    }


HEALTH_CACHE_SECONDS = 5
_HEALTH_CACHE: list = []  # [monotonic time, ok]


@router.get("/health")
def health():
    """Open without sign-in, for uptime monitors and container health checks:
    only ok/fail and the version. Details are at /api/system/checks."""
    # Open without sign-in: one answer is kept for a few seconds, so a flood
    # of calls is not a flood of database writes.
    now = time.monotonic()
    if _HEALTH_CACHE and now - _HEALTH_CACHE[0] < HEALTH_CACHE_SECONDS:
        ok = _HEALTH_CACHE[1]
    else:
        try:
            ok = all(c["ok"] for c in _local_checks() if c["level"] == "fail")
        except Exception:  # noqa: BLE001
            ok = False
        _HEALTH_CACHE[:] = [now, ok]
    from fastapi.responses import JSONResponse

    return JSONResponse(
        {"status": "ok" if ok else "fail", "version": __version__},
        status_code=200 if ok else 503,
    )
