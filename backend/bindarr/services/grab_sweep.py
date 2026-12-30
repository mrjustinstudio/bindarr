"""Auto-grab sweep.

For each monitored book, we look at its desired formats (want_ebook /
want_audiobook), skip formats that already have a downloaded Edition or an
in-flight Grab, and try to find+grab a release for the rest.

Both Prowlarr and a download client must be configured; the sweep no-ops cleanly
otherwise so a partial setup doesn't error every 30 minutes.

Format ranking, allowed extensions, and size bounds come from the user's
QualityProfile (services/quality.get_profile). `pick_release` stays a pure
function so the scoring/eligibility logic is unit-testable.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import asyncio
import logging
import re

from sqlalchemy.orm import selectinload

from .. import db, runtime_config
from ..download import DownloadClient, DownloadClientUnavailable, get_active_client
from ..indexers import (
    ProwlarrIndexer,
    ProwlarrUnavailable,
    Release,
    categories_for,
)
from ..models import Book, BookStatus, Edition, Grab, GrabStatus, MediaFormat
from . import book_status, intervals, loop_status, notifications
from . import blocklist, indexer_status, magazines, manga, search_backoff, seeding
from .import_pipeline import extract_info_hash, opf_for_edition
from .logbuffer import redact
from .matching import release_matches
from .quality import QualityProfile, get_profile, get_profile_for

log = logging.getLogger(__name__)

# Defaults — operator overrides via runtime_config flow through
# _max_per_sweep() / _min_seeders(). PER_BOOK_DELAY stays a constant
# because changing it isn't a quality lever, just a Prowlarr rate-
# limit accommodation.
MAX_PER_SWEEP_DEFAULT = 5
MIN_SEEDERS_DEFAULT = 1
PER_BOOK_DELAY_SECONDS = 1.0

# Back-compat aliases — tests import these constants directly.
MAX_PER_SWEEP = MAX_PER_SWEEP_DEFAULT
MIN_SEEDERS = MIN_SEEDERS_DEFAULT


def _max_per_sweep() -> int:
    # runtime_config reads can fail in tests that don't init the DB
    # (pick_release is a pure function used by quality-regex tests).
    # Fall back to defaults rather than raise — the picker shouldn't
    # care whether the operator's DB schema is fresh.
    try:
        raw = runtime_config.get("max_per_sweep")
    except Exception:
        return MAX_PER_SWEEP_DEFAULT
    if not raw:
        return MAX_PER_SWEEP_DEFAULT
    try:
        return max(1, min(int(raw), 100))
    except (TypeError, ValueError):
        return MAX_PER_SWEEP_DEFAULT


def _min_seeders() -> int:
    try:
        raw = runtime_config.get("min_seeders")
    except Exception:
        return MIN_SEEDERS_DEFAULT
    if not raw:
        return MIN_SEEDERS_DEFAULT
    try:
        return max(0, min(int(raw), 1000))
    except (TypeError, ValueError):
        return MIN_SEEDERS_DEFAULT

_FORMAT_PATTERN = re.compile(
    r"(?:^|[^a-z0-9])(epub|kepub|mobi|azw3|azw|pdf|m4b|m4a|mp3|flac|opus|ogg|aac|cbz|cbr|cb7)(?:[^a-z0-9]|$)",
    re.IGNORECASE,
)


def detect_format(title: str) -> str | None:
    m = _FORMAT_PATTERN.search(title)
    return m.group(1).lower() if m else None


def _format_kind_for(fmt: MediaFormat) -> str:
    if fmt == MediaFormat.AUDIOBOOK:
        return "audiobook"
    if fmt == MediaFormat.COMIC:
        return "comic"
    if fmt == MediaFormat.MAGAZINE:
        return "magazine"
    if fmt == MediaFormat.MANGA:
        return "manga"
    return "ebook"


def _is_eligible(r: Release, profile: QualityProfile, min_seeders: int) -> bool:
    if not profile.size_ok(r.size_bytes):
        return False
    if not profile.allows_format(detect_format(r.title)):
        return False
    if not profile.allows_title(r.title):
        return False
    if r.protocol == "torrent" and (r.seeders or 0) < min_seeders:
        return False
    return True


def _score(r: Release, profile: QualityProfile, prefer=None, rank=None) -> tuple:
    # `prefer(release) -> bool` puts preferred releases
    # (private trackers, when "prefer private" is on) ahead of every
    # other consideration, like Sonarr/Radarr's indexer priority.
    preferred = 1 if (prefer is not None and prefer(r)) else 0
    fmt_score = profile.score_format(detect_format(r.title))
    # prefer_regex matches sort above the format score so a preferred
    # release at format priority N beats an unpreferred release at the
    # same format. Multiplier just has to exceed any reasonable
    # protocol/seeders tiebreak; 100 covers the existing scoring shape.
    prefer_score = profile.title_boost(r.title) * 100
    seeders = r.seeders or 0
    # Prefer torrent over usenet when both are offered (the grab sweep already
    # keeps only the active download client's protocol).
    protocol_score = 1 if r.protocol == "torrent" else 0
    # `rank(release) -> int` (manga: how many wanted volumes a pack covers)
    # comes right after the private-tracker preference.
    ranked = rank(r) if rank is not None else 0
    return (preferred, ranked, prefer_score + fmt_score, protocol_score, seeders)


def pick_release(
    releases: list[Release],
    profile: QualityProfile | None = None,
    format_kind: str = "ebook",
    min_seeders: int | None = None,
    min_format: str | None = None,
    prefer=None,
    rank=None,
) -> Release | None:
    """Choose the best release, or None if nothing's acceptable.

    `min_format` (when set, an existing edition's quality) requires picks to
    score *strictly* higher — used by the upgrade flow so we never re-grab
    something that doesn't actually improve on what we already have.
    """
    p = profile if profile is not None else get_profile(format_kind)
    effective_min_seeders = min_seeders if min_seeders is not None else _min_seeders()
    eligible = [r for r in releases if _is_eligible(r, p, effective_min_seeders)]
    if min_format is not None:
        threshold = p.score_format(min_format)
        eligible = [
            r for r in eligible if p.score_format(detect_format(r.title)) > threshold
        ]
    if not eligible:
        return None
    return max(eligible, key=lambda r: _score(r, p, prefer, rank))


def _eligible_targets(limit: int) -> list[tuple[int, MediaFormat, str | None]]:
    """Return (book_id, desired_format, existing_quality) tuples.

    `existing_quality` is None for an initial grab and the current Edition's
    quality string for an upgrade. The caller passes it as `min_format` so
    pick_release rejects same-or-worse releases.
    """
    # --- Search back-off. Collect every target first, then
    # keep the ones whose wait is over (search_backoff.is_due) and take the ones
    # never searched or searched longest ago, so books that keep coming up empty
    # no longer block newer ones or burn indexer search limits every 30 minutes.
    with db.SessionLocal() as session:
        candidate_books = (
            session.query(Book)
            .filter(
                Book.monitored.is_(True),
                Book.search_hold.is_(None),  # moved over, waiting for the person's go-ahead
                Book.status.in_([
                    BookStatus.WANTED,
                    BookStatus.DOWNLOADING,
                    BookStatus.DOWNLOADED,
                ]),
            )
            .order_by(Book.created_at.asc())
            .options(selectinload(Book.editions), selectinload(Book.author), selectinload(Book.series))
            .all()
        )
        with runtime_config.cached():
            adopt_from_library(session, candidate_books)
            all_targets = _collect_targets(session, candidate_books)
        return search_backoff.pick_due(session, all_targets, limit)


def adopt_from_library(session, books) -> int:
    """Books already in the library get their copy recorded instead of a
    second one grabbed (and an edition whose file was moved away is pointed at
    the copy now there). Like Radarr finding a movie's file on disk. Returns
    how many editions were adopted."""
    from ..organize import library_scan

    from . import library_folders

    look = library_scan.LibraryLook()
    active = book_status.active_grab_keys(session)
    # Held for the whole check: the session only remembers rows something
    # still points at, and each book asks for its library folder.
    folders = library_folders.all_folders(session)  # noqa: F841
    adopted = 0
    for book in books:
        for fmt, want in (
            (MediaFormat.EBOOK, book.want_ebook),
            (MediaFormat.AUDIOBOOK, book.want_audiobook),
        ):
            if not want or (book.id, fmt) in active:
                continue
            try:
                edition = library_scan.adopt(session, book, fmt, look)
                if edition is not None:
                    book_status.recompute(session, book)
                    # Saved now: a long check must not hold the database's
                    # write lock (imports, sign-ins, discovery wait on it).
                    session.commit()
                    opf_for_edition(edition)
                    adopted += 1
            except Exception:
                session.rollback()
                log.exception("library check failed for book %d", book.id)
    return adopted


def search_query(book: Book, fmt: MediaFormat) -> str:
    """What to search the indexers for: "<author> <title>" for a book; the
    series' name for a manga volume or a magazine issue (release names put
    the volume or date their own way, so the results are matched by name)."""
    if fmt == MediaFormat.MANGA and book.series is not None:
        return book.series.name
    if fmt == MediaFormat.MAGAZINE and magazines.is_magazine(book.series):
        return book.series.name
    author_name = book.author.name if book.author else ""
    return f"{author_name} {book.title}".strip()


class _OneSearchEach:
    """One sweep asks the indexers once per query: the volumes of one manga
    (or issues of one magazine) all search for the series' name."""

    def __init__(self, indexer):
        self._indexer = indexer
        self._seen: dict[tuple, list] = {}

    async def search(self, query: str, categories=None):
        key = (query, tuple(categories or ()))
        if key not in self._seen:
            self._seen[key] = await self._indexer.search(query, categories=categories)
        return list(self._seen[key])

    def __getattr__(self, name):
        return getattr(self._indexer, name)


def releases_for_book(session, book: Book, fmt: MediaFormat, releases: list) -> list:
    """Only releases that can be this book: its title in the release name
    (ebooks and audiobooks; comics and magazines name issues their own way),
    and not a release already grabbed for a different book."""
    author = book.author.name if book.author else None
    if fmt in (MediaFormat.EBOOK, MediaFormat.AUDIOBOOK):
        releases = [r for r in releases if release_matches(r.title, book.title, author)]
    elif fmt == MediaFormat.MANGA:
        releases = manga.filter_releases(session, book, releases)
    elif fmt == MediaFormat.MAGAZINE and magazines.is_magazine(book.series):
        releases = magazines.filter_releases(book, releases)
    if not releases:
        return releases
    titles = {r.title for r in releases if r.title}
    hashes = {r.info_hash.lower() for r in releases if r.info_hash}
    taken_titles: set[str] = set()
    taken_hashes: set[str] = set()
    rows = (
        session.query(Grab.release_title, Grab.info_hash)
        .filter(Grab.book_id != book.id, Grab.status != GrabStatus.FAILED)
        .filter(Grab.release_title.in_(list(titles)) | Grab.info_hash.in_(list(hashes) or [""]))
        .all()
    )
    for title, info_hash in rows:
        if title:
            taken_titles.add(title)
        if info_hash:
            taken_hashes.add(info_hash.lower())
    return [
        r for r in releases
        if r.title not in taken_titles and not (r.info_hash and r.info_hash.lower() in taken_hashes)
    ]


def _collect_targets(session, candidate_books) -> list[tuple[int, MediaFormat, str | None]]:
    """Every (book, format) the sweep could search, oldest book first (the original
    loop of _eligible_targets, without the early stop at `limit`)."""
    targets: list[tuple[int, MediaFormat, str | None]] = []
    active = book_status.active_grab_keys(session)
    for book in candidate_books:
        for fmt, want in (
            (MediaFormat.EBOOK, book.want_ebook),
            (MediaFormat.AUDIOBOOK, book.want_audiobook),
            (MediaFormat.COMIC, book.want_comic),
            (MediaFormat.MAGAZINE, book.want_magazine),
            (MediaFormat.MANGA, book.want_manga),
        ):
            if not want:
                continue
            if (book.id, fmt) in active:
                continue
            if fmt == MediaFormat.MANGA and manga.covered_by_active_grab(session, book):
                continue
            existing = next((e for e in book.editions if e.format == fmt and e.file_path), None)
            if existing is None:
                targets.append((book.id, fmt, None))
            else:
                # Per-author/series override applies if set —
                # operator might tighten the cutoff for one
                # series without changing the global default.
                profile = get_profile_for(book, _format_kind_for(fmt))
                if profile.is_below_cutoff(existing.quality):
                    targets.append((book.id, fmt, existing.quality))
                # else: at or above cutoff — satisfied, no upgrade
    return targets


def _retire_old_failed_grabs() -> int:
    """Drop FAILED Grab rows older than `auto_retry_after_hours` so the
    next sweep can pick up the (book, format) pair as a fresh target.

    The book's status is already 'downloading' (book_status.recompute
    treats a FAILED Grab as in-flight). Removing the FAILED row makes
    the eligibility check see the (book, format) as un-grabbed and
    re-pick it on this same sweep iteration. Operator-tunable hours;
    0 disables (manual retry only)."""
    raw = runtime_config.get("auto_retry_after_hours")
    # Default 0 (disabled) so existing operators see no behavior
    # change until they opt in via System → Tasks.
    try:
        hours = int(raw) if raw is not None else 0
    except (TypeError, ValueError):
        hours = 0
    if hours <= 0:
        return 0
    cutoff = datetime.now() - timedelta(hours=hours)
    with db.SessionLocal() as session:
        rows = (
            session.query(Grab)
            .filter(Grab.status == GrabStatus.FAILED)
            .filter(Grab.created_at <= cutoff)
            .all()
        )
        if not rows:
            return 0
        affected_books: set[int] = set()
        for r in rows:
            affected_books.add(r.book_id)
            session.delete(r)
        session.flush()
        for bid in affected_books:
            book = session.get(Book, bid)
            if book is not None:
                book_status.recompute(session, book)
        session.commit()
        return len(rows)


SCHEMA_AHEAD_SKIP = ("The database was used by a newer Bindarr, so this one runs no automatic "
                     "searches. Update Bindarr, or restore the backup made before that upgrade "
                     "(System > Backup, \"before-upgrade\"). A search you start still runs.")


def timers_paused() -> str | None:
    """Why the timed sweeps (grab, discovery) don't run, or None. A newer
    database may carry rules this build doesn't know (books waiting after a
    move-over), so nothing starts by itself; searches a person starts run."""
    from .. import db as _db

    return SCHEMA_AHEAD_SKIP if _db.SCHEMA_AHEAD else None


async def grab_sweep_once(max_per_sweep: int | None = None) -> dict:
    if max_per_sweep is None:
        max_per_sweep = _max_per_sweep()
    # Retire stale failed grabs first so this sweep can re-pick them.
    # Database work over every book: on a worker thread, so a large library
    # (50,000 books took over a minute) never stops Bindarr answering pages.
    await asyncio.to_thread(_migrate_blocklist_once)  # before failed rows can be retired
    retired = await asyncio.to_thread(_retire_old_failed_grabs)
    targets = await asyncio.to_thread(_eligible_targets, max_per_sweep)
    result = await _run_targets(targets)
    if retired:
        result = {**result, "retried": retired}
    return result


def _migrate_blocklist_once() -> None:
    """Turn FAILED grabs from before the blocklist existed
    into blocklist entries, once."""
    try:
        if runtime_config.get("blocklist_migrated") == "1":
            return
        with db.SessionLocal() as session:
            n = blocklist.migrate_failed_grabs(session)
            session.commit()
        runtime_config.set_("blocklist_migrated", "1")
        if n:
            log.info("blocklist: %d earlier failed release(s) carried over", n)
    except Exception:
        log.exception("blocklist: one-off carry-over failed")


async def grab_for_books(book_ids: list[int], *, respect_hold: bool = True) -> dict:
    """Bulk per-book grab: same picker as the sweep, restricted to a set of
    books the user explicitly selected on the Wanted page. Builds (book,
    format) targets for every wanted format on each selected monitored book
    that isn't already in flight or satisfied above cutoff.

    Books waiting after a move-over (search_hold) are left out of a search
    of many books (Search all, a selection, a series); respect_hold=False is
    for a search the person starts on one book.
    """
    held = 0
    if respect_hold and book_ids:
        with db.SessionLocal() as session:
            waiting = {i for (i,) in session.query(Book.id).filter(
                Book.id.in_(book_ids), Book.search_hold.isnot(None))}
        held = len(waiting)
        book_ids = [i for i in book_ids if i not in waiting]
    targets = _targets_for_book_ids(book_ids)
    result = await _run_targets(targets)
    return {**result, "held": held} if held else result


def _targets_for_book_ids(book_ids: list[int]) -> list[tuple[int, MediaFormat, str | None]]:
    targets: list[tuple[int, MediaFormat, str | None]] = []
    if not book_ids:
        return targets
    with db.SessionLocal() as session:
        books = session.query(Book).filter(Book.id.in_(book_ids)).all()
        for book in books:
            if not book.monitored:
                continue
            for fmt, want in (
                (MediaFormat.EBOOK, book.want_ebook),
                (MediaFormat.AUDIOBOOK, book.want_audiobook),
                (MediaFormat.COMIC, book.want_comic),
                (MediaFormat.MAGAZINE, book.want_magazine),
                (MediaFormat.MANGA, book.want_manga),
            ):
                if not want:
                    continue
                if book_status.has_active_grab_for_format(session, book.id, fmt):
                    continue
                if fmt == MediaFormat.MANGA and manga.covered_by_active_grab(session, book):
                    continue
                existing = (
                    session.query(Edition)
                    .filter(
                        Edition.book_id == book.id,
                        Edition.format == fmt,
                        Edition.file_path.isnot(None),
                    )
                    .first()
                )
                if existing is None:
                    targets.append((book.id, fmt, None))
                else:
                    profile = get_profile_for(book, _format_kind_for(fmt))
                    if profile.is_below_cutoff(existing.quality):
                        targets.append((book.id, fmt, existing.quality))
    return targets


async def _run_targets(
    targets: list[tuple[int, MediaFormat, str | None]],
) -> dict:
    if not targets:
        return {"checked": 0, "grabbed": 0}

    try:
        indexer = ProwlarrIndexer.from_config()
    except ProwlarrUnavailable:
        return {"checked": len(targets), "grabbed": 0, "skipped": "prowlarr not configured"}
    try:
        client = get_active_client()
    except DownloadClientUnavailable:
        return {"checked": len(targets), "grabbed": 0, "skipped": "download client not configured"}

    indexer = _OneSearchEach(indexer)
    grabbed = 0
    for i, (book_id, fmt, existing_quality) in enumerate(targets):
        if i > 0:
            await asyncio.sleep(PER_BOOK_DELAY_SECONDS)
        try:
            if await _grab_one(book_id, fmt, existing_quality, indexer, client):
                grabbed += 1
        except Exception:
            log.exception("grab sweep: unexpected failure for book %d (%s)", book_id, fmt)

    # Best-effort: roll up any FAILED grabs from the last 24h into a
    # single Discord notification when digest mode is on. No-op when
    # digest mode is off or when it's been less than 24h since the last
    # digest, so safe to call every sweep tick.
    try:
        await notifications.maybe_send_failure_digest()
    except Exception:
        log.exception("grab sweep: failure digest send raised")

    return {"checked": len(targets), "grabbed": grabbed}


async def _grab_one(
    book_id: int,
    fmt: MediaFormat,
    existing_quality: str | None,
    indexer: ProwlarrIndexer,
    client: DownloadClient,
) -> bool:
    with db.SessionLocal() as session:
        book = session.get(Book, book_id)
        if book is None or not book.monitored:
            return False
        if book_status.has_active_grab_for_format(session, book.id, fmt):
            return False

        if fmt == MediaFormat.MANGA and manga.covered_by_active_grab(session, book):
            return False

        author_name = book.author.name if book.author else ""
        query = search_query(book, fmt)
        format_kind = _format_kind_for(fmt)
        categories = categories_for(format_kind)
        # Series override > author override > global. The book → series
        # → author chain is loaded by the caller's session; lazy-loads
        # are safe here because we're inside the per-book session.
        profile = get_profile_for(book, format_kind)

        try:
            releases = await indexer.search(query, categories=categories)
        except Exception as e:
            log.warning("grab sweep: prowlarr search failed for %s [%s]: %s", query, format_kind, e)
            # Stamp the attempt (no miss counted).
            search_backoff.record(session, book.id, fmt, None)
            session.commit()
            return False

        # Never re-pick a blocklisted release for this book and format, nor one
        # that just hit an indexer's daily grab limit; the next best one gets its
        # turn instead.
        skip = blocklist.skip_titles(session, book.id, fmt)
        if skip:
            releases = [r for r in releases if r.title not in skip]
        # Only results the download client can take: torrents for qBittorrent /
        # Deluge / Transmission, NZBs for SABnzbd.
        releases = [r for r in releases if r.protocol == client.protocol]
        # Leave alone any indexer that is paused after refusing grabs (429 or
        # 5xx); asking it again only earns another refusal.
        paused_now = indexer_status.paused(session)
        if paused_now and releases:
            before = len(releases)
            releases = [r for r in releases if r.indexer not in paused_now]
            if not releases:
                log.info(
                    "grab sweep: all %d releases for %s are on paused indexers (%s)",
                    before, query, ", ".join(sorted(paused_now)),
                )
                search_backoff.record(session, book.id, fmt, None)
                session.commit()
                return False
        found = len(releases)
        releases = releases_for_book(session, book, fmt, releases)
        if len(releases) < found:
            log.info(
                "grab sweep: %d of %d releases for %s are another book or already taken",
                found - len(releases), found, query,
            )
        # Which sites are private trackers (Prowlarr's flag), for "prefer private" and the
        # seeding rule.
        pmap = await seeding.privacy_map()
        prefer = None
        if seeding.prefer_private():
            def prefer(r, _pmap=pmap):
                return seeding.is_private(r.indexer, _pmap) is True
        release = pick_release(
            releases,
            profile=profile,
            format_kind=format_kind,
            min_format=existing_quality,
            prefer=prefer,
            rank=manga.coverage_rank(session, book) if fmt == MediaFormat.MANGA else None,
        )
        if release is None:
            log.info(
                "grab sweep: no acceptable %s release for %s%s",
                format_kind,
                query,
                f" (upgrade from {existing_quality})" if existing_quality else "",
            )
            search_backoff.record(session, book.id, fmt, False)
            session.commit()
            return False

        url = release.magnet_url or release.download_url
        if not url:
            return False

        try:
            resolved_hash = await client.add(url, category="bindarr")
        except Exception as e:
            log.warning("grab sweep: %s add failed for %s [%s]: %s", client.name, query, format_kind, e)
            raw = str(e)
            # Stored and shown in History (Users too) and sent in alerts: the
            # client's error can hold the tracker's download address with its
            # passkey, so keys are blanked. The refusal check reads the raw text.
            error = redact(raw)[:1990]
            # An indexer that refuses (429 or 5xx) is paused as a whole and the
            # release is only set aside: the fault is the indexer's. One
            # "indexer paused" alert replaces a grab_failed for every release.
            refused = indexer_status.is_refusal(raw)
            if refused:
                status = indexer_status.record_failure(session, release.indexer, error)
                if status is not None:
                    log.warning(
                        "grab sweep: indexer %s paused until %s UTC after %d refusal(s)",
                        status.name, status.paused_until, status.failures,
                    )
                    notifications.emit(
                        "indexer_paused",
                        indexer=status.name,
                        paused_until=indexer_status.iso(status.paused_until),
                        failures=status.failures,
                        reason=error[:300],
                        book_title=book.title,
                        release_title=release.title,
                    )
            else:
                notifications.emit(
                    "grab_failed",
                    book_title=book.title,
                    book_author=author_name or None,
                    cover_url=book.cover_url,
                    format=format_kind,
                    release_title=release.title,
                    reason=f"{client.label} rejected the release: {error}",
                )
            # --- Remember the failure (shown in History). The release goes on
            # the blocklist so later sweeps skip it, except after an indexer's
            # refusal, which only sets it aside for blocklist.LIMIT_HOURS.
            session.add(
                Grab(
                    book_id=book.id,
                    release_title=release.title,
                    info_hash=None,
                    indexer=release.indexer,
                    download_client=client.name,
                    format=fmt,
                    status=GrabStatus.FAILED,
                    error=(blocklist.LIMIT_TAG + error) if refused else error,
                )
            )
            if not refused:
                blocklist.add(session, book.id, fmt, release.title, release.indexer, error)
            search_backoff.record(session, book.id, fmt, None)
            book_status.recompute(session, book)
            session.commit()
            return False

        # qBit's snapshot+diff resolves info_hash for .torrent / .nzb
        # URLs that don't carry the hash inline; magnet links fall
        # through to the URL parser as a fast path.
        info_hash = resolved_hash or (
            extract_info_hash(release.magnet_url, release.download_url)
            if client.protocol == "torrent" else None
        )
        # Seeding rule for this site (private: no limit; public:
        # stop right after finishing), remembered on the grab.
        private = seeding.is_private(release.indexer, pmap)
        await seeding.apply(client, info_hash, private)
        session.add(
            Grab(
                book_id=book.id,
                release_title=release.title,
                info_hash=info_hash,
                indexer=release.indexer,
                download_client=client.name,
                format=fmt,
                status=GrabStatus.GRABBED,
                private=private,
            )
        )
        indexer_status.record_success(session, release.indexer)
        search_backoff.record(session, book.id, fmt, True)
        book_status.recompute(session, book)
        session.commit()
        log.info("grab sweep: grabbed %r [%s] for book %d", release.title, format_kind, book_id)
        return True


async def grab_sweep_loop() -> None:
    log.info("grab sweep started (current interval=%ds)", intervals.get_interval("grab"))
    try:
        while True:
            if loop_status.is_paused("grab"):
                await asyncio.sleep(intervals.get_interval("grab"))
                continue
            try:
                result = {"skipped": why} if (why := timers_paused()) else await grab_sweep_once()
            except Exception as e:
                log.exception("grab sweep iteration crashed")
                result = {"error": f"crash: {e}"}
            try:
                loop_status.record_run("grab", result)
            except Exception:
                log.exception("grab sweep iteration: failed to record status")
            await asyncio.sleep(intervals.get_interval("grab"))
    except asyncio.CancelledError:
        log.info("grab sweep stopped")
        raise
