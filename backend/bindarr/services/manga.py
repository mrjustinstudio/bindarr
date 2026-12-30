"""Manga: a series from AniList, its volumes (and, if asked, the chapters
not in a volume yet) as wanted items.

A manga is a Series with kind "manga". Each volume or chapter is a Book that
wants the "manga" format, titled the way Kavita reads manga ("One Piece Vol.
01", "One Piece Ch. 150"), its foreign_id "<anilist id>:v1" or ":c150".

Which volumes exist: AniList's count (for a finished manga), plus MangaDex's
volume list (it knows running ones), refreshed by the discovery sweep. When
neither knows (a licensed manga MangaDex doesn't carry), volumes can be added
by hand up to a number.

Releases are matched by name (services/serial_names): a pack ("v01-v10")
covers each volume in it. The grab sweep prefers the release that covers the
most wanted volumes, and doesn't grab a volume a pack in flight already
covers; the import files every volume of a pack the series wants.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime

from sqlalchemy.orm import Session

from ..models import Author, Book, BookStatus, Grab, GrabStatus, MediaFormat, Series
from . import book_status, serial_names
from ..words import tr

log = logging.getLogger(__name__)

PROVIDER = "anilist"
KIND = "manga"
MONITOR_OPTIONS = ("all", "future", "none")
# A runaway list (a bad aggregate) never adds more than this many at once.
MAX_ITEMS = 400

_ITEM_ID = re.compile(r":(v|c)(\d+(?:\.\d+)?)$")


def is_manga(series: Series | None) -> bool:
    return series is not None and series.kind == KIND


def names(series: Series) -> list[str]:
    out = [series.name]
    try:
        out += [n for n in json.loads(series.alt_names or "[]") if isinstance(n, str)]
    except (TypeError, ValueError):
        pass
    return [n for i, n in enumerate(out) if n and n not in out[:i]]


def _fmt_num(n: float, width: int) -> str:
    return f"{int(n):0{width}d}" if float(n).is_integer() else f"{n:g}"


def item_title(name: str, kind: str, n: float) -> str:
    return f"{name} Vol. {_fmt_num(n, 2)}" if kind == "v" else f"{name} Ch. {_fmt_num(n, 3)}"


def item_id(series: Series, kind: str, n: float) -> str:
    return f"{series.foreign_id or series.id}:{kind}{n:g}"


def item_of(book: Book) -> tuple[str, float] | None:
    """("v", 3.0) for volume 3, ("c", 150.0) for chapter 150."""
    m = _ITEM_ID.search(book.foreign_id or "")
    if m:
        return m.group(1), float(m.group(2))
    rng = serial_names.chapters(book.title)
    if rng and rng[0] == rng[1]:
        return "c", rng[0]
    rng = serial_names.volumes(book.title)
    if rng and rng[0] == rng[1]:
        return "v", rng[0]
    return None


def release_range(title: str, kind: str) -> serial_names.Range | None:
    return serial_names.volumes(title) if kind == "v" else serial_names.chapters(title)


def release_is(title: str, series: Series, kind: str, n: float) -> bool:
    """The release is this manga and covers this volume (or chapter)."""
    if not serial_names.manga_name_matches(title, names(series)):
        return False
    return serial_names.covers(release_range(title, kind), n)


# ---- Adding ------------------------------------------------------------


def _items(session: Session, series: Series) -> dict[tuple[str, float], Book]:
    out: dict[tuple[str, float], Book] = {}
    for b in session.query(Book).filter(Book.series_id == series.id).all():
        it = item_of(b)
        if it is not None:
            out[it] = b
    return out


def _new_item(series: Series, kind: str, n: float, monitored: bool) -> Book:
    return Book(
        title=item_title(series.name, kind, n),
        author_id=series.author_id,
        series_id=series.id,
        series_position=n if kind == "v" else None,
        foreign_id=item_id(series, kind, n),
        metadata_provider=PROVIDER,
        cover_url=series.cover_url,
        monitored=monitored,
        status=BookStatus.WANTED,
        want_ebook=False,
        want_manga=True,
    )


def add_items(
    session: Session, series: Series, vols: list[float], chs: list[float], monitored: bool
) -> list[Book]:
    have = _items(session, series)
    added: list[Book] = []
    for kind, nums in (("v", vols), ("c", chs)):
        for n in sorted(set(nums)):
            if (kind, n) in have or len(added) >= MAX_ITEMS:
                continue
            book = _new_item(series, kind, n, monitored)
            session.add(book)
            added.append(book)
            have[(kind, n)] = book
    session.flush()
    for b in added:
        book_status.recompute(session, b)
    return added


def find_series(session: Session, anilist_id: str) -> Series | None:
    return (
        session.query(Series)
        .filter(Series.kind == KIND, Series.metadata_provider == PROVIDER, Series.foreign_id == str(anilist_id))
        .first()
    )


async def add_series(session: Session, cand, monitor: str = "all", include_chapters: bool = False) -> tuple[Series, list[Book]]:
    """Add (or find) the manga a search result names and list its volumes.
    `monitor`: "all" wants every volume, "future" only ones that come out
    from now on, "none" lists them unwanted. Returns the series and the
    items added."""
    if monitor not in MONITOR_OPTIONS:
        raise ValueError(tr("monitor must be one of {options}", options=", ".join(MONITOR_OPTIONS)))
    series = find_series(session, cand.foreign_id)
    if series is not None:
        return series, []
    author_name = (cand.authors[0] if cand.authors else "Unknown Author").strip() or "Unknown Author"
    author = session.query(Author).filter(Author.name == author_name).first()
    if author is None:
        author = Author(name=author_name)
        session.add(author)
        session.flush()
    series = Series(
        name=cand.title.strip(),
        author_id=author.id,
        kind=KIND,
        metadata_provider=PROVIDER,
        foreign_id=str(cand.foreign_id),
        monitored=True,
        monitor_new="none" if monitor == "none" else "all",
        monitor_since=date.today(),
        include_chapters=bool(include_chapters),
        cover_url=cand.cover_url,
        description=cand.description,
        alt_names=json.dumps(list(getattr(cand, "alt_titles", None) or [])[:10]),
    )
    session.add(series)
    session.flush()
    result = await refresh(session, series, first_monitor=monitor, known_volumes=getattr(cand, "volumes", None))
    return series, result["added"]


# ---- Refreshing ----------------------------------------------------------


async def _known(series: Series, known_volumes: int | None) -> tuple[list[float], list[float]]:
    from ..metadata import anilist, mangadex

    vols: set[float] = set()
    chs: list[float] = []
    count = known_volumes
    if count is None and series.foreign_id:
        try:
            cand = await anilist.AniListProvider().get(series.foreign_id)
        except Exception as e:  # noqa: BLE001
            log.warning("manga %r: AniList lookup failed: %s", series.name, e)
            cand = None
        if cand is not None:
            count = cand.volumes
            if cand.cover_url and not series.cover_url:
                series.cover_url = cand.cover_url
            if cand.description and not series.description:
                series.description = cand.description
    if count:
        vols.update(float(n) for n in range(1, min(int(count), MAX_ITEMS) + 1))
    try:
        if not series.mangadex_id and series.foreign_id:
            series.mangadex_id = await mangadex.find_id(series.foreign_id, names(series))
        if series.mangadex_id:
            got = await mangadex.contents(series.mangadex_id)
            vols.update(got.volumes)
            chs = got.loose_chapters
    except Exception as e:  # noqa: BLE001
        log.warning("manga %r: MangaDex lookup failed: %s", series.name, e)
    if vols:
        # Volumes MangaDex skipped (licensed ones it took down) are still volumes.
        top = max(vols)
        if top.is_integer() and top <= MAX_ITEMS:
            vols.update(float(n) for n in range(1, int(top) + 1))
    return sorted(vols), [c for c in chs if c > 0]


async def refresh(
    session: Session, series: Series, first_monitor: str | None = None, known_volumes: int | None = None
) -> dict:
    """List volumes (and loose chapters, if wanted) the series doesn't have
    yet. New ones are wanted when the series wants new volumes; on the
    first listing, `first_monitor` decides ("all", "future", "none")."""
    vols, chs = await _known(series, known_volumes)
    if not series.include_chapters:
        chs = []
    if first_monitor is not None:
        monitored = first_monitor == "all"
    else:
        monitored = series.monitor_new != "none"
    added = add_items(session, series, vols, chs, monitored)
    series.last_refreshed_at = datetime.now()
    series.last_refresh_added = len(added)
    series.last_refresh_linked = 0
    session.commit()
    if added:
        log.info("manga %r: listed %d new item(s)", series.name, len(added))
    return {"added": added, "linked": []}


# ---- Grabbing ----------------------------------------------------------


def _missing(session: Session, series: Series) -> dict[tuple[str, float], Book]:
    """Wanted items of the series with no file yet."""
    out = {}
    for it, b in _items(session, series).items():
        if not (b.want_manga and b.monitored):
            continue
        if any(e.format == MediaFormat.MANGA and e.file_path for e in b.editions):
            continue
        out[it] = b
    return out


def covered_by_active_grab(session: Session, book: Book) -> bool:
    """A pack in flight for another item of the series covers this one."""
    it = item_of(book)
    if it is None or book.series_id is None:
        return False
    kind, n = it
    rows = (
        session.query(Grab.release_title)
        .join(Book, Book.id == Grab.book_id)
        .filter(
            Book.series_id == book.series_id,
            Grab.book_id != book.id,
            Grab.format == MediaFormat.MANGA,
            Grab.status.in_([GrabStatus.GRABBED, GrabStatus.IMPORTING]),
        )
        .all()
    )
    return any(serial_names.covers(release_range(t or "", kind), n) for (t,) in rows)


def filter_releases(session: Session, book: Book, releases: list) -> list:
    it = item_of(book)
    if it is None or book.series is None:
        return []
    kind, n = it
    return [r for r in releases if release_is(r.title or "", book.series, kind, n)]


def coverage_rank(session: Session, book: Book):
    """rank(release) -> how many wanted, missing items of the series the
    release covers, so a pack beats single volumes when many are wanted."""
    it = item_of(book)
    if it is None or book.series is None:
        return None
    kind = it[0]
    wanted = [n for (k, n) in _missing(session, book.series) if k == kind]

    def rank(r) -> int:
        rng = release_range(r.title or "", kind)
        return sum(1 for n in wanted if serial_names.covers(rng, n))

    return rank


def pack_items(session: Session, book: Book) -> dict[tuple[str, float], Book]:
    """Other wanted items of this book's series with no file, for filing the
    rest of a pack."""
    if book.series is None:
        return {}
    return {it: b for it, b in _missing(session, book.series).items() if b.id != book.id}


def has_file(book: Book) -> bool:
    return any(e.format == MediaFormat.MANGA and e.file_path for e in book.editions)

