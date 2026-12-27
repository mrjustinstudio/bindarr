"""Which series a search is about, and the books in a series, for request
apps (Requestarr's series cards). From Hardcover, the only source here that
knows series; without its key there are no answers.

What counts as a main book: one at a whole-number place in the series (1, 2,
3…), as Hardcover counts them, and not a box set or omnibus. Two books at the
same place are editions of one: the most read stays. Short stories,
companions and box sets are extras. A copy merged into another book shows as
that book, and books that hold only part of one never show. A book listed by
a foreign title gets the title of its edition in the library's language.

A series whose books are mostly in better matches already, such as a
chronological list of one series, doesn't get a card of its own. A "universe"
that adds mostly other books does, after the series themselves.

Every answer says why: each book carries ``why`` and the ``facts`` from
Hardcover behind it, ``left_out`` lists the books that don't show, and
``considered`` the series a search looked at. The rules live in this file
only (_box_reason, _is_out, read_series, _tier, _pick), so a wrong one is
found by reading an answer and fixed here. Checked against eight real
searches on 16 December 2026, twice.

Hardcover allows a free account 5,000 lookups a day and 60 a minute, so
answers are kept for a day and one search is looked up at a time. Searching
for books comes first: see HardcoverProvider._room.
"""

from __future__ import annotations

import asyncio
import difflib
import re
import time
from collections import Counter
from datetime import UTC, date, datetime

from .. import metadata
from ..metadata.hardcover import SeriesBook, SeriesHit, SeriesRow
from . import knobs
from .dates import parse_partial_date
from .matching import same_title, title_key, wanted_language, words

MAX_CARDS = 3
# Looked up before the best are picked: some turn out to hold one book.
MAX_LOOKED_UP = 5
MAX_EXTRAS = 25
# A series whose books hardly anybody reads, next to a well-read match, is
# noise: a long series that happens to have a book called "Foundation". Not
# when an author was searched for: their other series count however few read it.
MIN_SHARE = 0.05
# And so is one with fewer readers than this in all, such as fan fiction,
# unless its own name, or a book's title, is just what was searched for.
MIN_READERS = 25
# With this much of its books in better matches, a series only repeats them.
REPEATS = 0.5
DAY = 24 * 3600
EMPTY_TTL = 600
KEEP = 200

_SMALL_WORDS = {"the", "a", "an", "of", "and", "in", "to", "book", "books", "series", "saga", "trilogy"}
_BOX_TITLE = re.compile(
    r"\b(box(ed)? ?sets?|omnibus|bundle|trilogy|quartet"
    r"|complete (series|collection|saga|set|novels|works)"
    r"|(series|saga|books?|novels?) collection"
    r"|\d+[- ]books? (set|collection|bundle)"
    r"|(books?|volumes?|vols?\.?) \d+ ?(-|–|—|&|to|and|through) ?\d+)\b",
    re.I,
)
# "1-3" or "1, 2": how Hardcover writes the place of several books in one.
_RANGE = re.compile(r"\d\s*(-|–|—|,|&|\+)\s*\d")
# "Salt and Cinder: Book Two of the Lantern Coast" is "Salt and Cinder".
_NUMBERED = re.compile(
    r"\s*[:,(]\s*(book|volume|vol\.?|part) (\d+|one|two|three|four|five|six|seven|eight|nine|ten)\b.*$", re.I
)

# Lists that put the books of several series in another order.
_LIST_NAME = re.compile(r"\b(universe|chronolog\w*|(publication|reading|internal|story) order)\b", re.I)

# search words -> (good until, (series ids, best first; what was considered))
_found: dict[str, tuple[float, tuple[list[int], list[dict]]]] = {}
# series id -> (good until, the series, or None when Hardcover has no such one)
_kept: dict[int, tuple[float, dict | None]] = {}
_turn = asyncio.Lock()


def clear_cache() -> None:
    _found.clear()
    _kept.clear()


def _fresh(store: dict, key):
    hit = store.get(key)
    return hit if hit and hit[0] > time.monotonic() else None


def _keep(store: dict, key, value, ttl: float) -> None:
    if len(store) >= KEEP:
        for old in sorted(store, key=lambda k: store[k][0])[: KEEP // 4]:
            del store[old]
    store[key] = (time.monotonic() + ttl, value)


# --- which series a search is about ---------------------------------------------


def _main_words(text: str | None) -> list[str]:
    """The words that tell titles and names apart, "keeper's" as "keepers"."""
    every = words(re.sub("['\u2019]", "", text or ""))
    return [w for w in every if w not in _SMALL_WORDS] or every


def _asked(query: str) -> list[str]:
    """What a search asks for, without a book's number ("… 2")."""
    asked = _main_words(query)
    return [w for w in asked if not (w.isdigit() and len(w) < 3)] or asked


def _near(word: str, have: list[str]) -> bool:
    """The word, or a slip of the finger away from one."""
    return word in have or (len(word) > 3 and bool(difflib.get_close_matches(word, have, 1, 0.8)))


def _covers(asked: list[str], have: list[str]) -> bool:
    return all(_near(w, have) for w in asked)


def _same(asked: list[str], have: list[str]) -> bool:
    return len(asked) == len(have) and _covers(asked, have) and _covers(have, asked)


def _tier(hit: SeriesHit, asked: list[str]) -> int | None:
    """How well a series matches a search, 0 best; None is no match: its
    name is what was searched for (0), it holds the book that was (1), or the
    words are in its name (2), in a book's title (3) or only in the author's
    name (4)."""
    if hit.title is None:
        text = _main_words(hit.name)
        if _same(asked, text):
            return 0
        partly = 2
    else:
        text = _main_words(hit.title)
        if _same(asked, text) or _same(asked, _main_words(hit.title.split(":")[0])):
            return 1
        partly = 3
    who = [w for name in hit.authors for w in _main_words(name)]
    if not _covers(asked, text + who):
        return None
    return partly if any(_near(w, text) for w in asked) else 4


def _rank(hits: list[SeriesHit], query: str) -> dict[int, tuple[int, bool, int]]:
    """series id -> (how well it matches, whether its name says it's a list of
    other series' books, minus its readers), best first."""
    asked = _asked(query)
    best: dict[int, tuple[int, bool, int]] = {}
    if not asked:
        return best
    for hit in hits:
        tier = _tier(hit, asked)
        if tier is None:
            continue
        was = best.get(hit.id, (tier, False, 0))
        best[hit.id] = (min(tier, was[0]), bool(_LIST_NAME.search(hit.name)), min(-hit.readers, was[2]))
    return dict(sorted(best.items(), key=lambda kv: kv[1]))


def _spelled(hits: list[SeriesHit], asked: list[str]) -> str | None:
    """The search with its typing slips put right, going by what it found;
    None when there are none."""
    have: Counter[str] = Counter()
    for hit in hits:
        have.update({w for text in (hit.name, hit.title, *hit.authors) for w in _main_words(text)})
    put_right = []
    for word in asked:
        near = [] if word in have or len(word) < 4 else difflib.get_close_matches(word, have, 5, 0.8)
        # The closest, and of equally close ones the most common.
        close = {w: (difflib.SequenceMatcher(None, w, word).ratio(), have[w]) for w in near}
        put_right.append(max(near, key=close.get) if near else word)
    return None if put_right == asked else " ".join(put_right)


# --- the books in a series --------------------------------------------------------


def _box_reason(book: SeriesBook) -> str | None:
    """Why it's a box set, or None when it isn't one."""
    if book.compilation:
        return "Hardcover marks it as a box set"
    if book.details and _RANGE.search(book.details):
        return f"it holds books {book.details}"
    title = _BOX_TITLE.search(book.candidate.title)
    return f"its title says so: {title.group(0)}" if title else None


def _is_out(book: SeriesBook, today: date, unknown: bool) -> bool:
    """Released already; ``unknown`` is the answer without any date. An ISBN
    says nothing: books announced years ahead have one."""
    when = parse_partial_date(book.candidate.published_date)
    return when <= today if when else unknown


def _foreign(book: SeriesBook, languages: set[str]) -> bool:
    """Its editions are known to be in other languages only."""
    return bool(languages and book.languages) and not languages & set(book.languages)


def _facts(book: SeriesBook) -> dict:
    """What Hardcover says, as the rules read it."""
    return {
        "position": book.position,
        "details": book.details,
        "compilation": book.compilation,
        "released": book.candidate.published_date,
        "isbn": bool(book.candidate.isbn13),
        "languages": list(book.languages),
        "pages": book.pages,
        "readers": book.readers,
        "main_series": book.candidate.series,
        "merged": book.merged,
    }


def _entry(book: SeriesBook, kind: str, why: str, out: bool) -> dict:
    return {
        "kind": kind,
        "why": why,
        "facts": _facts(book),
        "position": book.position,
        # "1-3" for a box set with books 1 to 3.
        "holds": book.details if kind == "box" and book.details and _RANGE.search(book.details) else None,
        "out": out,
        "book": book.candidate.model_dump(),
    }


def read_series(row: SeriesRow, languages: set[str], today: date) -> dict:
    """A series as request apps get it: its main books in reading order, and
    the extras (``kind`` "story", "companion" or "box"). ``left_out`` has the
    rest, with why."""
    left_out: list[dict] = []

    def leave_out(book: SeriesBook, why: str) -> None:
        left_out.append(
            {"id": book.candidate.foreign_id, "title": book.candidate.title, "why": why, "facts": _facts(book)}
        )

    places: dict[float, SeriesBook] = {}
    rest: list[tuple[str, str, SeriesBook]] = []
    for book in sorted(row.books, key=lambda b: (_foreign(b, languages), -b.readers)):
        place = book.position
        box = _box_reason(book)
        if not wanted_language(book.candidate.title, book.candidate.language, languages):
            leave_out(book, "another language")
        elif box:
            rest.append(("box", box, book))
        elif place is None:
            rest.append(("companion", "it has no place in the series", book))
        elif place < 1 or place != int(place):
            rest.append(("story", f"its place is {place:g}, not a whole number from 1", book))
        elif place in places:
            better = "which is in the library's language" if _foreign(book, languages) else "which more people read"
            leave_out(book, f"same place as {places[place].candidate.title}, {better}")
        else:
            places[place] = book
    main = [places[p] for p in sorted(places)]
    ids = {b.candidate.foreign_id for b in main}
    extras: list[tuple[str, str, SeriesBook]] = []
    seen: dict[str, str] = {}
    for kind, why, book in rest:
        title = book.candidate.title
        spans = kind == "box" and book.details and _RANGE.search(book.details)
        key = book.details if spans else title_key(title) or title
        plain = _NUMBERED.sub("", title)
        twin = next((b for b in main if kind != "box" and same_title(plain, b.candidate.title)), None)
        if book.candidate.foreign_id in ids:
            leave_out(book, "it's already a main book")
        elif _foreign(book, languages):
            leave_out(book, f"another language: {', '.join(book.languages)}")
        elif key in seen:
            leave_out(book, f"same as {seen[key]}, which more people read")
        elif twin:
            leave_out(book, f"same title as the main book {twin.candidate.title}")
        elif len(extras) >= MAX_EXTRAS:
            leave_out(book, f"only the {MAX_EXTRAS} most read extras are listed")
        else:
            seen[key] = title
            extras.append((kind, why, book))
    extras.sort(key=lambda e: (e[2].position is None, e[2].position or 0, e[2].candidate.title))
    # A main book without a date is out when a later one is; the last one of a
    # series without a date is still to come.
    out: dict[float, bool] = {}
    later = False
    for place in sorted(places, reverse=True):
        out[place] = _is_out(places[place], today, later)
        later = later or out[place]
    return {
        "id": row.id,
        "name": row.name,
        "author": row.author,
        "readers": sum(b.readers for b in main),
        "books": [_entry(b, "main", f"its place is {b.position:g}", out[b.position]) for b in main],
        "extras": [_entry(b, kind, why, _is_out(b, today, True)) for kind, why, b in extras],
        "left_out": left_out,
    }


async def _look_up(provider, ids: list[int]) -> None:
    missing = [i for i in ids if _fresh(_kept, i) is None]
    if not missing:
        return
    languages, today = knobs.library_languages(), datetime.now(UTC).date()
    rows = {r.id: r for r in await provider.series_rows(missing, languages)}
    for i in missing:
        row = rows.get(i)
        ttl = DAY if row and row.whole else EMPTY_TTL
        _keep(_kept, i, read_series(row, languages, today) if row else None, ttl)


def _provider():
    return metadata._resolve_provider("hardcover")


async def one(series_id: int) -> dict | None:
    """A series by its Hardcover id, or None. Raises HardcoverBusy when
    Hardcover can't say now."""
    provider = _provider()
    if provider is None:
        return None
    async with _turn:
        await _look_up(provider, [series_id])
    hit = _kept.get(series_id)
    return hit[1] if hit else None


async def search(query: str) -> tuple[str | None, list[dict], list[dict]]:
    """(the source, up to three series a search is about, best first, and
    every series it looked at, with why each shows or doesn't). Raises
    HardcoverBusy when Hardcover can't say now."""
    provider = _provider()
    if provider is None:
        return None, [], []
    key = " ".join(query.casefold().split())
    async with _turn:
        hit = _fresh(_found, key)
        if hit is None or any(_fresh(_kept, i) is None for i in hit[1][0]):
            picked, considered = await _pick(provider, query)
            _keep(_found, key, (picked, considered), DAY if picked else EMPTY_TTL)
            hit = _found[key]
    picked, considered = hit[1]
    return provider.name, [_kept[i][1] for i in picked if i in _kept and _kept[i][1]], considered


_MATCH = (
    "its name is what was searched for",
    "it holds the book that was searched for",
    "the words are in its name",
    "the words are in a book's title",
    "the words are the author's name",
)


def _gathers(series: dict) -> bool:
    """A list of other series' books: its name says so, or most of its books
    have another series as their main one."""
    home = [e["book"]["series_foreign_id"] for e in series["books"]]
    elsewhere = sum(1 for i in home if i and i != str(series["id"]))
    return bool(_LIST_NAME.search(series["name"])) or elsewhere > len(home) / 2


async def _pick(provider, query: str) -> tuple[list[int], list[dict]]:
    """(the series to show, best first; every series found, with why)."""
    hits = await provider.find_series(query)
    ranked = _rank(hits, query)
    if not any(tier < 2 for tier, *_ in ranked.values()) and (spelled := _spelled(hits, _asked(query))):
        # Hardcover finds little for "lantren", and not what's most read.
        hits += await provider.find_series(spelled)
        ranked = _rank(hits, spelled)
    ids = list(ranked)[:MAX_LOOKED_UP]
    if ids:
        await _look_up(provider, ids)
    found = [(i, s) for i in ids if (s := _kept[i][1]) and len(s["books"]) > 1]
    found.sort(key=lambda f: (ranked[f[0]][0], _gathers(f[1]), -f[1]["readers"]))
    each = {i: s["readers"] / len(s["books"]) for i, s in found}
    most = max(each.values(), default=0)
    picked: list[int] = []
    shown: set[str] = set()
    why_not: dict[int, str] = {}
    for i, series in found:
        theirs = {e["book"]["foreign_id"] for e in series["books"]}
        if len(theirs & shown) >= REPEATS * len(theirs):
            why_not[i] = f"{len(theirs & shown)} of its {len(theirs)} books are in better matches"
        elif ranked[i][0] < 4 and each[i] < most * MIN_SHARE:
            why_not[i] = "hardly anybody reads its books, next to the others"
        elif ranked[i][0] > 1 and series["readers"] < MIN_READERS:
            why_not[i] = "hardly anybody reads it"
        elif len(picked) >= MAX_CARDS:
            why_not[i] = f"only the best {MAX_CARDS} show"
        else:
            shown |= theirs
            picked.append(i)
    considered = []
    for i, name in {h.id: h.name for h in reversed(hits)}.items():
        tier = ranked.get(i)
        if tier is None:
            not_shown = "it doesn't have the words searched for"
        elif i not in ids:
            not_shown = f"only the best {MAX_LOOKED_UP} are looked up"
        else:
            gone = None if _kept[i][1] else "Hardcover doesn't list its books (merged into another, or gone)"
            not_shown = why_not.get(i) or gone or (None if i in picked else "it has fewer than two main books")
        considered.append(
            {
                "id": i,
                "name": name,
                "match": _MATCH[tier[0]] if tier else None,
                "readers_per_book": round(each[i]) if i in each else None,
                "shown": i in picked,
                "why_not": not_shown,
            }
        )
    place = {i: n for n, i in enumerate(picked)}
    rank = {i: n for n, i in enumerate(ranked)}
    considered.sort(key=lambda c: (place.get(c["id"], len(place)), rank.get(c["id"], len(rank))))
    return picked, considered
