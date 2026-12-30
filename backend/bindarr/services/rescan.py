"""Metadata rescan.

Re-fetches a Book's metadata from its originating provider and updates
fillable fields. Two flavors:

  rescan_book(session, book, force=False)
    Single book. Calls provider.get(book.foreign_id). Returns True if
    anything changed.

  rescan_all(only_missing=True, max_books=500)
    Iterates books with provider+foreign_id, scoped to those with at
    least one null fillable field by default. Each book gets its own
    session so a slow provider call doesn't block the whole batch.
    Half-second pacing between calls to stay polite to upstream APIs.
    A provider that can answer for many books at once (``get_many``, only
    Hardcover) is asked for 50 at a time, so its allowance stays free for
    people's searches. One that says it has had enough isn't asked again
    until the next rescan.

Fillable fields: cover_url, description, published_date, isbn13,
publisher, language, page_count. We deliberately leave title,
authors, series_id, monitored, want_*, and status alone — those
are user-curated, and provider-side rebrands or re-issues with
different metadata shouldn't silently rewrite them.
"""

from __future__ import annotations

import asyncio
import logging

import httpx
from sqlalchemy import or_
from sqlalchemy.orm import Session

from pathlib import Path

from .. import db, metadata
from ..metadata import BookCandidate
from ..metadata.hardcover import HardcoverBusy
from ..models import Book, Edition
from .. import runtime_config
from . import backup as _backup
from . import intervals, key_health, loop_status, notifications
from .dates import parse_partial_date
from .import_pipeline import measure_path

log = logging.getLogger(__name__)

PER_BOOK_DELAY_SECONDS = 0.5
BOOKS_AT_ONCE = 50
PER_BATCH_DELAY_SECONDS = 3.0
DEFAULT_MAX_BOOKS = 500


def _locked_fields(book: Book) -> set[str]:
    """Field names the operator has marked as locked. Locked fields
    are never overwritten by the rescan loop, even with force=True —
    operator-pinned values win until they're explicitly unlocked."""
    raw = book.field_locks
    if not raw:
        return set()
    try:
        import json as _json
        parsed = _json.loads(raw)
    except _json.JSONDecodeError:
        return set()
    if not isinstance(parsed, list):
        return set()
    return {str(f) for f in parsed if isinstance(f, str)}


async def rescan_book(session: Session, book: Book, force: bool = False) -> bool:
    """Update Book metadata from its provider. Returns True if changed."""
    if not book.foreign_id or not book.metadata_provider:
        return False

    provider = metadata._resolve_provider(book.metadata_provider)
    if provider is None:
        return False

    try:
        candidate = await provider.get(book.foreign_id)
    except key_health.KeyRefused as e:
        # The site refused the key (said once, and on System > Status), or
        # Bindarr didn't ask because it did: not "no answer".
        (log.warning if e.fresh else log.debug)("rescan: %s", e)
        return False
    except httpx.HTTPError as e:
        # An outside service being slow or down isn't our fault: one line.
        log.warning("rescan: %s didn't answer for %s: %s", book.metadata_provider, book.foreign_id, _why(e))
        return False
    except Exception:
        log.exception(
            "rescan: provider %s failed for %s", book.metadata_provider, book.foreign_id
        )
        return False

    return candidate is not None and _fill(session, book, candidate, force)


def _why(e: Exception) -> str:
    """A short reason for an outside service's failure ("ReadTimeout")."""
    text = str(e).strip()
    return f"{e.__class__.__name__}: {text}" if text else e.__class__.__name__


def _fill(session: Session, book: Book, candidate: BookCandidate, force: bool) -> bool:
    """Write what the provider knows into the book. Returns True if changed."""
    locked = _locked_fields(book)
    changed = False

    def should_update(field: str, current_value) -> bool:
        if field in locked:
            return False
        return force or not current_value

    if should_update("cover_url", book.cover_url) and candidate.cover_url:
        if candidate.cover_url != book.cover_url:
            book.cover_url = candidate.cover_url
            changed = True

    if should_update("description", book.description) and candidate.description:
        if candidate.description != book.description:
            book.description = candidate.description
            changed = True

    if "published_date" not in locked and (force or book.published_date is None):
        new_date = parse_partial_date(candidate.published_date)
        if new_date is not None and new_date != book.published_date:
            book.published_date = new_date
            changed = True

    if should_update("isbn13", book.isbn13) and candidate.isbn13:
        if candidate.isbn13 != book.isbn13:
            book.isbn13 = candidate.isbn13
            changed = True

    if should_update("publisher", book.publisher) and candidate.publisher:
        if candidate.publisher != book.publisher:
            book.publisher = candidate.publisher
            changed = True

    if should_update("language", book.language) and candidate.language:
        if candidate.language != book.language:
            book.language = candidate.language
            changed = True

    if should_update("page_count", book.page_count) and candidate.page_count:
        if candidate.page_count != book.page_count:
            book.page_count = candidate.page_count
            changed = True

    if changed:
        session.commit()
    return changed


def _eligible_book_ids(only_missing: bool, max_books: int) -> list[int]:
    with db.SessionLocal() as session:
        q = (
            session.query(Book.id)
            .filter(Book.foreign_id.isnot(None))
            .filter(Book.metadata_provider.isnot(None))
        )
        if only_missing:
            q = q.filter(
                or_(
                    Book.cover_url.is_(None),
                    Book.description.is_(None),
                    Book.published_date.is_(None),
                    Book.isbn13.is_(None),
                    Book.publisher.is_(None),
                    Book.language.is_(None),
                    Book.page_count.is_(None),
                )
            )
        return [row[0] for row in q.limit(max_books).all()]


async def rescan_all(
    only_missing: bool = True,
    max_books: int = DEFAULT_MAX_BOOKS,
    force: bool = False,
    book_ids: list[int] | None = None,
) -> dict:
    """Bulk rescan. Returns {scanned, updated, eligible}.

    Default scopes to books missing at least one fillable field; pass
    only_missing=False to revisit every book (combine with force=True to
    overwrite existing values from the provider).

    If `book_ids` is provided, the scope is exactly that list (filtered
    by existence in the DB). The `only_missing` and `max_books` knobs
    are ignored in that case — caller has already decided who to
    refresh.
    """
    if book_ids is None:
        book_ids = _eligible_book_ids(only_missing, max_books)
    scanned = 0
    updated = 0
    waiting = 0  # left for the next rescan, because their provider is busy
    asked = 0
    for provider_name, ids in _by_provider(book_ids).items():
        provider = metadata._resolve_provider(provider_name) if provider_name else None
        at_once = BOOKS_AT_ONCE if hasattr(provider, "get_many") else 1
        for start in range(0, len(ids), at_once):
            batch = ids[start : start + at_once]
            if asked:
                await asyncio.sleep(PER_BATCH_DELAY_SECONDS if at_once > 1 else PER_BOOK_DELAY_SECONDS)
            asked += 1
            try:
                found = await _ask(provider, batch)
            except _TooMany as e:
                left = len(ids) - start
                log.warning("rescan: %s can't answer now (%s); %d book(s) wait for the next rescan", provider_name, e, left)
                waiting += left
                break
            for book_id in batch:
                scanned += 1
                try:
                    with db.SessionLocal() as session:
                        book = session.get(Book, book_id)
                        if book is not None and book_id in found and _fill(session, book, found[book_id], force):
                            updated += 1
                except Exception:
                    log.exception("rescan: unexpected failure for book %d", book_id)

    result = {"scanned": scanned, "updated": updated, "eligible": len(book_ids)}
    return {**result, "waiting": waiting} if waiting else result


class _TooMany(Exception):
    """The provider has had enough questions for now."""


def _by_provider(book_ids: list[int]) -> dict[str | None, list[int]]:
    """These books by the provider that knows them (None: no provider)."""
    out: dict[str | None, list[int]] = {}
    with db.SessionLocal() as session:
        for book_id in book_ids:
            book = session.get(Book, book_id)
            if book is not None:
                out.setdefault(book.metadata_provider if book.foreign_id else None, []).append(book_id)
    return out


async def _ask(provider, book_ids: list[int]) -> dict[int, BookCandidate]:
    """What the provider knows about these books, by our id."""
    if provider is None:
        return {}
    with db.SessionLocal() as session:
        theirs = {i: book.foreign_id for i in book_ids if (book := session.get(Book, i)) and book.foreign_id}
    if not theirs:
        return {}
    try:
        if hasattr(provider, "get_many"):
            found = await provider.get_many(list(theirs.values()))
        else:
            found = {foreign_id: await provider.get(foreign_id) for foreign_id in theirs.values()}
    except HardcoverBusy as e:
        raise _TooMany(str(e)) from e
    except key_health.KeyRefused as e:
        raise _TooMany(str(e)) from e
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 429:
            raise _TooMany("too many requests") from e
        log.warning("rescan: provider %s failed for %s: %s", provider.name, list(theirs.values()), e)
        return {}
    except httpx.HTTPError as e:
        # A timeout or a dropped connection at the provider: one line, no traceback.
        log.warning("rescan: %s didn't answer for %s: %s", provider.name, list(theirs.values()), _why(e))
        return {}
    except Exception:
        log.exception("rescan: provider %s failed for %s", provider.name, list(theirs.values()))
        return {}
    return {i: found[foreign_id] for i, foreign_id in theirs.items() if found.get(foreign_id)}


def _audit_interval_hours() -> int:
    """How often the audit walk + alert runs. 0 disables. Default 24h
    matches the rescan loop cadence so the existing rescan-loop
    tail call still fires daily even when this knob isn't set."""
    raw = runtime_config.get("audit_interval_hours")
    if not raw:
        return 24
    try:
        return max(0, min(int(raw), 720))
    except (TypeError, ValueError):
        return 24


def maybe_emit_audit_alert() -> dict:
    """Compare current library-audit counts against the last seen and
    fire a notification if either has risen.

    Counts are persisted in runtime_config so the comparison survives
    restarts. Drops in either count don't fire — the operator already
    knows when they fix things; alerts are for new badness only.

    The work is gated on `audit_interval_hours` (default 24h) — the
    rescan-loop tail calls this on every tick but the actual walk
    only happens once per interval. This lets operators run the
    rescan loop more frequently for size_bytes / metadata refills
    without re-walking every Edition's file_path on each pass.

    Returns a small dict for the rescan loop's last_result so the
    Schedules panel surfaces what we did.
    """
    interval = _audit_interval_hours()
    if interval == 0:
        return {"missing": 0, "duplicates": 0, "new_missing": 0, "new_duplicates": 0, "skipped": "disabled"}
    last_at_raw = runtime_config.get("audit_last_run_at")
    if last_at_raw:
        try:
            from datetime import datetime, timedelta
            last_at = datetime.fromisoformat(last_at_raw)
            if datetime.now() - last_at < timedelta(hours=interval):
                return {
                    "missing": _read_int("audit_last_missing", default=0),
                    "duplicates": _read_int("audit_last_duplicate_paths", default=0),
                    "new_missing": 0,
                    "new_duplicates": 0,
                    "skipped": "within interval",
                }
        except ValueError:
            pass

    missing = 0
    by_path: dict[str, int] = {}
    with db.SessionLocal() as session:
        rows = (
            session.query(Edition)
            .filter(Edition.file_path.isnot(None))
            .all()
        )
        from . import library_folders
        folder_state = library_folders.state(session)
        for edition in rows:
            # A file in an offline library folder isn't missing.
            if not folder_state.offline_path(edition.file_path) and not Path(edition.file_path).exists():
                missing += 1
            by_path[edition.file_path] = by_path.get(edition.file_path, 0) + 1
    duplicate_paths = sum(1 for c in by_path.values() if c > 1)

    last_missing = _read_int("audit_last_missing", default=0)
    last_duplicates = _read_int("audit_last_duplicate_paths", default=0)
    new_missing = max(0, missing - last_missing)
    new_duplicates = max(0, duplicate_paths - last_duplicates)

    runtime_config.set_("audit_last_missing", str(missing))
    runtime_config.set_("audit_last_duplicate_paths", str(duplicate_paths))
    from datetime import datetime as _dt
    runtime_config.set_("audit_last_run_at", _dt.now().replace(microsecond=0).isoformat())

    if new_missing > 0 or new_duplicates > 0:
        notifications.emit(
            "library_audit_alert",
            missing=missing,
            duplicates=duplicate_paths,
            new_missing=new_missing,
            new_duplicates=new_duplicates,
        )
    return {
        "missing": missing,
        "duplicates": duplicate_paths,
        "new_missing": new_missing,
        "new_duplicates": new_duplicates,
    }


def _read_int(key: str, *, default: int) -> int:
    raw = runtime_config.get(key)
    if not raw:
        return default
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def backfill_edition_sizes(max_editions: int = 1000) -> dict:
    """Stamp size_bytes on existing Editions that don't have it yet.

    Reads files from disk; idempotent. Skips Editions whose file_path
    has gone away (deleted out from under us) — leaves size_bytes null
    so the operator can notice and clean up rather than recording 0.
    """
    scanned = 0
    updated = 0
    missing = 0
    with db.SessionLocal() as session:
        rows = (
            session.query(Edition)
            .filter(Edition.file_path.isnot(None))
            .filter(Edition.size_bytes.is_(None))
            .limit(max_editions)
            .all()
        )
        for edition in rows:
            scanned += 1
            path = Path(edition.file_path)
            if not path.exists():
                missing += 1
                continue
            size = measure_path(path)
            if size > 0:
                edition.size_bytes = size
                updated += 1
        session.commit()
    return {"scanned": scanned, "updated": updated, "missing_files": missing}


async def rescan_loop() -> None:
    """Background loop: fill missing metadata for books in the library.

    Runs `rescan_all(only_missing=True)` every `intervals.get_interval("rescan")`
    seconds (default 24h, tunable in Settings). Only fills nulls — never
    overwrites — so the loop is safe to run indefinitely against a stable
    library. Manual `force=True` runs from Settings stay the path for
    "refresh everything from scratch."
    """
    log.info("metadata rescan loop started (current interval=%ds)", intervals.get_interval("rescan"))
    try:
        while True:
            if loop_status.is_paused("rescan"):
                await asyncio.sleep(intervals.get_interval("rescan"))
                continue
            try:
                result = await rescan_all(only_missing=True)
                # Cheap, idempotent — fills size_bytes on legacy editions and
                # editions whose file changed on disk between scans.
                size_result = backfill_edition_sizes()
                if size_result["updated"]:
                    result = {**result, "sized": size_result["updated"]}
                # Walks the same Edition rows; reports any newly-missing
                # files or new duplicate paths via notification. Ignored
                # if the operator hasn't enabled the event.
                audit = maybe_emit_audit_alert()
                if audit["new_missing"] or audit["new_duplicates"]:
                    result = {**result, "audit_alerts": audit}
                # Daily auto-backup snapshot. No-op when disabled or
                # within the 24h cooldown — safe even though rescan
                # ticks more often than once a day on shorter intervals.
                snapshot = _backup.maybe_run_auto_backup()
                if snapshot is not None:
                    result = {**result, "backup": snapshot["filename"]}
            except Exception as e:
                log.exception("rescan loop iteration crashed")
                result = {"error": f"crash: {e}"}
            try:
                loop_status.record_run("rescan", result)
            except Exception:
                log.exception("rescan loop iteration: failed to record status")
            await asyncio.sleep(intervals.get_interval("rescan"))
    except asyncio.CancelledError:
        log.info("metadata rescan loop stopped")
        raise
