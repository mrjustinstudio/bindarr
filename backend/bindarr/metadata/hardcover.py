"""Hardcover.app — community book metadata.

GraphQL API at https://api.hardcover.app/v1/graphql; requires a
bearer token (free for developers — generated from the user's
account at hardcover.app/account/api). Smaller catalog than Google
Books / OpenLibrary but with active community curation, particularly
strong for series/sequel relationships and cover art.

Wired in as a chain provider gated on `hardcover_api_key` being set.
When unset the provider is skipped entirely (matches the ComicVine
pattern in `metadata._resolve_provider`).
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass

import httpx

from ..services.matching import same_title
from .base import BookCandidate

log = logging.getLogger(__name__)

API_URL = "https://api.hardcover.app/v1/graphql"

# The fields of a book Bindarr reads. ISBNs aren't a field of `books`
# (asking for one fails the whole query): they're on the editions.
BOOK_FIELDS = """
            id
            title
            description
            release_date
            release_year
            image { url }
            contributions { author { name } }
            featured_book_series { position series { id name } }
            default_physical_edition { isbn_13 }
            default_ebook_edition { isbn_13 }
"""

# And what telling a series' books apart takes.
SERIES_BOOK_FIELDS = (
    BOOK_FIELDS
    + """
            users_count
            pages
            default_physical_edition { language { code2 } }
            default_ebook_edition { language { code2 } }
"""
)

# An author and up to 100 of their books (Hardcover's cap), most read
# first: books they wrote, not translated or narrated, leaving out books
# merged into another and partial books.
_AUTHOR_FIELDS = (
    """
    id
    name
    bio
    born_year
    death_year
    image { url }
    contributions(
      where: {
        contributable_type: {_eq: "Book"}
        contributor_role: {slug: {_eq: "author"}}
        book: {canonical_id: {_is_null: true}, is_partial_book: {_eq: false}}
      }
      order_by: {book: {users_count: desc}}
      limit: 100
    ) {
      book {"""
    + BOOK_FIELDS
    + """}
    }
"""
)
AUTHOR_BY_NAME = (
    """
query AuthorByName($name: String!) {
  authors(where: {name: {_eq: $name}}, order_by: {books_count: desc}, limit: 1) {"""
    + _AUTHOR_FIELDS
    + """}
}
"""
)
AUTHOR_BY_ID = (
    """
query AuthorById($id: Int!) {
  authors(where: {id: {_eq: $id}}, limit: 1) {"""
    + _AUTHOR_FIELDS
    + """}
}
"""
)
FIND_AUTHOR = """
query FindAuthor($q: String!) {
  search(query: $q, query_type: "Author", per_page: 1) { ids }
}
"""

# Series by name, and the series of the books a search finds.
FIND_SERIES = """
query FindSeries($q: String!) {
  by_name: search(query: $q, query_type: "Series", per_page: 25) { results }
  by_book: search(query: $q, query_type: "Book", per_page: 25) { results }
}
"""
# As Hardcover's own series page lists them: no books merged into another,
# none that hold only part of one. A series can still point at a merged copy
# and not at the book it became: `merged` has those, see series_rows.
_WHOLE = "_or: [{is_partial_book: {_is_null: true}}, {is_partial_book: {_eq: false}}]"
SERIES_BOOKS = (
    """
query SeriesBooks($ids: [Int!]!) {
  series(where: {id: {_in: $ids}, canonical_id: {_is_null: true}}) {
    id
    name
    author { name }
    book_series(
      where: {book: {canonical_id: {_is_null: true}, """
    + _WHOLE
    + """}}
      order_by: [{position: asc}, {book: {users_count: desc}}]
      limit: 250
    ) {
      position
      details
      compilation
      book {"""
    + SERIES_BOOK_FIELDS
    + """}
    }
    merged: book_series(
      where: {book: {canonical_id: {_is_null: false}}}
      order_by: [{position: asc}, {book: {users_count: desc}}]
      limit: 250
    ) {
      position
      details
      compilation
      book { canonical_id }
    }
  }
}
"""
)
BOOKS_BY_ID = (
    """
query BooksById($ids: [Int!]!) {
  books(where: {id: {_in: $ids}, """
    + _WHOLE
    + """}) {"""
    + SERIES_BOOK_FIELDS
    + """}
}
"""
)

BOOKS_AS_LISTED = (
    """
query BooksAsListed($ids: [Int!]!) {
  books(where: {id: {_in: $ids}}) {"""
    + BOOK_FIELDS
    + """}
}
"""
)
# The most read edition of each book in one of these languages.
EDITIONS_IN = """
query EditionsIn($ids: [Int!]!, $languages: [String!]!) {
  editions(
    where: {book_id: {_in: $ids}, title: {_is_null: false}, language: {code2: {_in: $languages}}}
    distinct_on: book_id
    order_by: [{book_id: asc}, {users_count: desc}]
  ) {
    book_id
    title
    isbn_13
    image { url }
    language { code2 }
  }
}
"""

# Looking up series leaves this many calls for everything else (searching for
# books, above all). An account has 10 at once, and gets one back a second.
BURST = 10
SPARE = 3
SPARE_TODAY = 500
MAX_WAIT = 6.0


class HardcoverBusy(Exception):
    """Hardcover can't be asked now: too few calls left, or no answer."""


@dataclass
class SeriesHit:
    """A series a search found: by its name, or through one of its books
    (then ``title`` is the book's)."""

    id: int
    name: str
    authors: list[str]
    readers: int = 0
    title: str | None = None


@dataclass
class SeriesBook:
    """A book's place in a series. ``details`` is the place as written, "1-3"
    for a box set; ``languages`` those of its main editions (codes), and the
    library's when it has an edition in it; ``merged`` when the series still points at a copy merged into this book."""

    candidate: BookCandidate
    position: float | None = None
    details: str | None = None
    compilation: bool = False
    readers: int = 0
    pages: int | None = None
    languages: tuple[str, ...] = ()
    merged: bool = False


@dataclass
class SeriesRow:
    """``whole`` is False when some of its books couldn't be asked for."""

    id: int
    name: str
    author: str | None
    books: list[SeriesBook]
    whole: bool = True


class HardcoverProvider:
    name = "hardcover"
    # What Hardcover last said is left: calls now, calls today, and when.
    _left: tuple[float | None, float | None, float] = (None, None, 0.0)

    @classmethod
    def from_config(cls) -> HardcoverProvider | None:
        from ..services import key_health

        token = key_health.saved_key("hardcover")
        if not token:
            return None
        return cls(token)

    def __init__(self, token: str) -> None:
        from ..services import key_health

        # Hardcover's page shows the key as "Bearer ...": sent once, not twice.
        self.token = token = key_health.clean("hardcover", token)
        self._headers = {"Authorization": f"Bearer {token}"}

    async def _post(self, query: str, variables: dict) -> dict:
        from ..services import key_health

        # A key Hardcover refused isn't sent again until it changes, Test is
        # pressed, or a day has passed (raises KeyRefused, an httpx.HTTPError).
        key_health.guard("hardcover", self.token)
        async with httpx.AsyncClient(timeout=15.0) as client:
            r = await client.post(
                API_URL,
                headers=self._headers,
                json={"query": query, "variables": variables},
            )
            HardcoverProvider._left = (
                _number(r.headers.get("X-RateLimit-Remaining")),
                _number(r.headers.get("X-RateLimit-Daily-Remaining")),
                time.monotonic(),
            )
            key_health.check("hardcover", self.token, r)
            if key_health.missing_permission(r):
                # The key works but may not search the catalog: say which
                # permission, not "refused" and not "no books".
                log.warning("%s", key_health.cant("read:catalog"))
                return {}
            r.raise_for_status()
            data = r.json()
            if "errors" in data:
                log.warning("hardcover graphql errors: %s", data["errors"])
                return {}
            return data.get("data") or {}

    async def search(self, query: str) -> list[BookCandidate]:
        gql = """
        query Search($q: String!) {
          search(query: $q, query_type: "book", per_page: 25) {
            results
          }
        }
        """
        try:
            data = await self._post(gql, {"q": query})
        except httpx.HTTPError:
            return []
        # Hardcover's search returns a JSON-encoded `results` payload —
        # the shape mirrors Algolia hits. We only consume the fields
        # our existing chain expects; everything else is ignored.
        results = data.get("search", {}).get("results") or {}
        hits = (
            results.get("hits") or []
            if isinstance(results, dict)
            else []
        )
        out: list[BookCandidate] = []
        for hit in hits:
            doc = hit.get("document") or hit
            cand = _hit_to_candidate(doc)
            if cand is not None:
                out.append(cand)
        return out

    async def get(self, foreign_id: str) -> BookCandidate | None:
        gql = (
            """
        query Get($id: Int!) {
          books(where: {id: {_eq: $id}}, limit: 1) {"""
            + BOOK_FIELDS
            + """}
        }
        """
        )
        try:
            data = await self._post(gql, {"id": int(foreign_id)})
        except (ValueError, httpx.HTTPError):
            return None
        rows = data.get("books") or []
        if not rows:
            return None
        return _row_to_candidate(rows[0])

    async def get_many(self, foreign_ids: list[str]) -> dict[str, BookCandidate]:
        """These books by id, in one call; ones Hardcover doesn't have are
        missing. Raises HardcoverBusy when it can't say now."""
        ids = [int(i) for i in foreign_ids if i.isdecimal()]
        if not ids:
            return {}
        data = await self._careful(BOOKS_AS_LISTED, {"ids": ids}, 1)
        found = [_row_to_candidate(row) for row in data.get("books") or []]
        return {book.foreign_id: book for book in found if book}

    async def author_works(self, author_name: str) -> list[BookCandidate]:
        # The discovery sweep keeps using google_books/open_library for
        # bibliographies (its books are keyed on their ids); request apps
        # get Hardcover's through author_bibliography. Returning [] keeps
        # the chain falling through.
        return []

    async def author_bibliography(self, author_name: str) -> tuple[dict | None, list[BookCandidate]]:
        """An author's details and books, most read first, each with its
        series. Found by exact name, else by Hardcover's author search.
        Costs one or two requests of the daily allowance."""
        try:
            data = await self._post(AUTHOR_BY_NAME, {"name": author_name})
            rows = data.get("authors") or []
            if not rows:
                found = await self._post(FIND_AUTHOR, {"q": author_name})
                ids = (found.get("search") or {}).get("ids") or []
                if not ids:
                    return None, []
                data = await self._post(AUTHOR_BY_ID, {"id": int(ids[0])})
                rows = data.get("authors") or []
        except (ValueError, TypeError, httpx.HTTPError):
            return None, []
        if not rows:
            return None, []
        row = rows[0]
        image = row.get("image") or {}
        info = {
            "name": row.get("name") or author_name,
            "bio": row.get("bio") or None,
            "born_year": row.get("born_year"),
            "death_year": row.get("death_year"),
            "image": image.get("url") if isinstance(image, dict) else None,
        }
        books = []
        for c in row.get("contributions") or []:
            book = c.get("book") if isinstance(c, dict) else None
            cand = _hit_to_candidate(book) if isinstance(book, dict) else None
            if cand is not None:
                books.append(cand)
        return info, books

    async def _room(self, calls: int) -> None:
        """Wait until this many calls leave some for book searches."""
        now, today, at = HardcoverProvider._left
        if today is not None and today < SPARE_TODAY:
            raise HardcoverBusy("few Hardcover calls left today")
        if now is not None:
            short = calls + SPARE - min(BURST, now + time.monotonic() - at)
            if short > 0:
                await asyncio.sleep(min(short, MAX_WAIT))

    async def _careful(self, query: str, variables: dict, calls: int) -> dict:
        """_post for extras: after any book search, and a failure is said
        rather than taken for "nothing found"."""
        from ..services import key_health

        await self._room(calls)
        try:
            data = await self._post(query, variables)
        except key_health.KeyRefused as e:
            raise HardcoverBusy(str(e)) from e
        except (httpx.HTTPError, ValueError) as e:
            raise HardcoverBusy("Hardcover didn't answer") from e
        if not data:
            raise HardcoverBusy("Hardcover couldn't answer")
        return data

    async def find_series(self, query: str) -> list[SeriesHit]:
        """Series a search finds, by name and through books. Two calls."""
        data = await self._careful(FIND_SERIES, {"q": query}, 2)
        out = []
        for doc in _documents(data.get("by_name")):
            series_id = _number(doc.get("id"))
            if series_id and isinstance(doc.get("name"), str):
                author = doc.get("author_name")
                out.append(
                    SeriesHit(
                        id=int(series_id),
                        name=doc["name"],
                        authors=[author] if isinstance(author, str) else [],
                        readers=int(_number(doc.get("readers_count")) or 0),
                    )
                )
        for doc in _documents(data.get("by_book")):
            book = _hit_to_candidate(doc)
            series_id = _number(book.series_foreign_id) if book else None
            if series_id:
                out.append(
                    SeriesHit(
                        id=int(series_id),
                        name=book.series,
                        authors=book.authors,
                        readers=int(_number(doc.get("users_count")) or 0),
                        title=book.title,
                    )
                )
        return out

    async def series_rows(self, ids: list[int], languages: set[str]) -> list[SeriesRow]:
        """These series with their books, by place, most read first. One call;
        one more when a series points at merged copies of books it doesn't
        list itself, and one when a book may be listed in another language
        than the library's."""
        data = await self._careful(SERIES_BOOKS, {"ids": ids}, 1)
        rows = data.get("series") or []
        # Each series' places with a merged copy: the book it became -> the place.
        became: list[dict[int, dict]] = []
        for row in rows:
            listed = {(e.get("book") or {}).get("id") for e in row.get("book_series") or []}
            places: dict[int, dict] = {}
            for entry in row.get("merged") or []:
                book_id = (entry.get("book") or {}).get("canonical_id")
                if book_id and book_id not in listed:
                    places.setdefault(book_id, entry)
            became.append(places)
        books, whole = await self._books_by_id(sorted({i for places in became for i in places}))
        out = []
        for row, places in zip(rows, became, strict=True):
            entries = [_series_book(e, e.get("book")) for e in row.get("book_series") or []]
            entries += [_series_book(e, books.get(i), merged=True) for i, e in places.items()]
            out.append(
                SeriesRow(
                    id=int(row["id"]),
                    name=row["name"],
                    author=(row.get("author") or {}).get("name"),
                    books=[e for e in entries if e],
                    whole=whole or not places,
                )
            )
        if languages and not await self._in_our_language([b for row in out for b in row.books], languages):
            for row in out:
                row.whole = False
        return out

    async def _in_our_language(self, books: list[SeriesBook], languages: set[str]) -> bool:
        """A book listed by a foreign title gets the title, ISBN and cover of
        its edition in one of these languages, if it has one. False when
        Hardcover couldn't say."""
        unsure = [b for b in books if not languages & set(b.languages) and b.candidate.foreign_id.isdecimal()]
        if not unsure:
            return True
        ids = sorted({int(b.candidate.foreign_id) for b in unsure})
        try:
            data = await self._careful(EDITIONS_IN, {"ids": ids, "languages": sorted(languages)}, 1)
        except HardcoverBusy as e:
            log.info("hardcover: titles in the library's language left out: %s", e)
            return False
        editions = {str(e.get("book_id")): e for e in data.get("editions") or [] if e.get("title")}
        for book in unsure:
            edition = editions.get(book.candidate.foreign_id)
            if edition is None:
                continue
            code = (edition.get("language") or {}).get("code2")
            if isinstance(code, str) and code:
                book.languages = (*book.languages, code.lower())
            if not same_title(edition["title"], book.candidate.title):
                image = edition.get("image") or {}
                book.candidate = book.candidate.model_copy(
                    update={
                        "title": edition["title"],
                        "isbn13": edition.get("isbn_13") or book.candidate.isbn13,
                        "cover_url": image.get("url") or book.candidate.cover_url,
                    }
                )
        return True

    async def _books_by_id(self, ids: list[int]) -> tuple[dict[int, dict], bool]:
        """(`books` rows by id, whether Hardcover could say)."""
        if not ids:
            return {}, True
        try:
            data = await self._careful(BOOKS_BY_ID, {"ids": ids[:100]}, 1)
        except HardcoverBusy as e:
            log.info("hardcover: merged books of a series left out: %s", e)
            return {}, False
        return {d["id"]: d for d in data.get("books") or [] if d.get("id")}, True

    async def volume_works(self, volume_id: str) -> list[BookCandidate]:
        return []


def _series_book(entry: dict, doc: dict | None, *, merged: bool = False) -> SeriesBook | None:
    """A book's place (a `book_series` row) with the book (a `books` row)."""
    book = _hit_to_candidate(doc) if isinstance(doc, dict) else None
    if book is None:
        return None
    editions = [doc.get("default_physical_edition") or {}, doc.get("default_ebook_edition") or {}]
    codes = [(e.get("language") or {}).get("code2") for e in editions]
    return SeriesBook(
        candidate=book,
        position=_number(entry.get("position")),
        details=entry.get("details") if isinstance(entry.get("details"), str) else None,
        compilation=bool(entry.get("compilation")),
        readers=int(_number(doc.get("users_count")) or 0),
        pages=int(_number(doc.get("pages")) or 0) or None,
        languages=tuple(dict.fromkeys(c.lower() for c in codes if isinstance(c, str) and c)),
        merged=merged,
    )


def _number(value) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _documents(found: dict | None) -> list[dict]:
    """The hits of a search: Hardcover passes on Typesense's answer."""
    results = (found or {}).get("results")
    hits = results.get("hits") if isinstance(results, dict) else None
    docs = [h.get("document") or h for h in hits or [] if isinstance(h, dict)]
    return [d for d in docs if isinstance(d, dict)]


def _hit_to_candidate(doc: dict) -> BookCandidate | None:
    """A book from a search hit or a `books` row (BOOK_FIELDS)."""
    title = doc.get("title")
    if not title:
        return None
    foreign_id = str(doc.get("id") or "")
    authors = []
    for c in doc.get("contributions") or []:
        a = c.get("author") if isinstance(c, dict) else None
        if a and a.get("name") and a["name"] not in authors:
            authors.append(a["name"])
    if not authors:
        authors = [n for n in doc.get("author_names") or [] if isinstance(n, str) and n]
    image = doc.get("image") or {}
    series, position, series_id = _series(doc)
    released = doc.get("release_date") or doc.get("release_year")
    return BookCandidate(
        provider="hardcover",
        foreign_id=foreign_id,
        title=title,
        authors=authors,
        description=doc.get("description"),
        cover_url=image.get("url") if isinstance(image, dict) else None,
        published_date=str(released) if released else None,
        isbn13=_first_isbn(doc.get("isbns")) or _edition_isbn(doc),
        series=series,
        series_position=position,
        series_foreign_id=series_id,
    )


def _series(doc: dict) -> tuple[str | None, float | None, str | None]:
    """The book's featured series, position and Hardcover series id. A
    `books` row has featured_book_series {position, series {id, name}};
    a search hit has featured_series (the same shape, or the series
    itself) and featured_series_position."""
    entry = doc.get("featured_book_series") or doc.get("featured_series")
    if not isinstance(entry, dict):
        return None, None, None
    inner = entry.get("series") if isinstance(entry.get("series"), dict) else entry
    name = inner.get("name")
    if not isinstance(name, str) or not name.strip():
        return None, None, None
    raw = entry.get("position", doc.get("featured_series_position"))
    try:
        position = float(raw) if raw is not None else None
    except (TypeError, ValueError):
        position = None
    series_id = inner.get("id")
    return name.strip(), position, (str(series_id) if series_id is not None else None)


def _edition_isbn(doc: dict) -> str | None:
    """Books carry no ISBNs on Hardcover; their default editions do."""
    for key in ("default_physical_edition", "default_ebook_edition"):
        edition = doc.get(key)
        if isinstance(edition, dict) and edition.get("isbn_13"):
            return str(edition["isbn_13"])
    return None


def _row_to_candidate(row: dict) -> BookCandidate | None:
    return _hit_to_candidate(row)


def _first_isbn(value) -> str | None:
    if not value:
        return None
    if isinstance(value, list) and value:
        first = value[0]
        return str(first) if first else None
    if isinstance(value, str):
        return value
    return None
