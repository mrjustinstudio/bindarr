"""Reading lists (Readarr's Import Lists).

A list is followed on a schedule. Each sync:

1. reads the list's books from its source (Goodreads shelf RSS, Open Library
   shelf or list, Hardcover's shelves or one of its lists, Hardcover's or Open
   Library's trending books, any RSS/Atom feed, a custom JSON address, or
   another Bindarr; a CSV upload is read once, when uploaded);
2. records new entries as ImportListItem rows;
3. for every entry not handled yet, finds the book (already in the library, or
   through the metadata providers) and marks it wanted in the list's formats.

Books are never removed when they leave a list. Deleting a book in Bindarr
marks its list entries "excluded", so a later sync does not add it back.

A source that closed for good (the New York Times Books API, Jan 2027) is
"retired": lists of that kind are paused with a note and can't be checked or
resumed, but keep their books and history until deleted.
"""

from __future__ import annotations

import asyncio
import csv
import io
import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone

import httpx
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from .. import db
from ..models import Author, Book, ImportList, ImportListItem
from . import book_status, intervals, loop_status
from .matching import author_key, normalize_title  # noqa: F401 (also imported from here)
from ..words import keep, tr

log = logging.getLogger(__name__)

KINDS = (
    "goodreads", "openlibrary", "hardcover", "hardcover_trending", "openlibrary_trending", "csv",
    "hardcover_list", "openlibrary_list", "rss", "json", "bindarr",
)
# Kinds whose `source` is required (a link, a username, an address).
NEEDS_SOURCE = ("goodreads", "openlibrary", "hardcover_list", "openlibrary_list", "rss", "json", "bindarr")
# Another Bindarr: the shelf picks which of its views to follow.
BINDARR_VIEWS = {"wanted": "/api/wanted", "ebooks": "/api/ebooks", "audiobooks": "/api/audiobooks"}
# For the trending kinds the "shelf" is the period.
DEFAULT_SHELF = {
    "goodreads": "to-read",
    "openlibrary": "want-to-read",
    "hardcover": "want-to-read",
    "hardcover_trending": "week",
    "openlibrary_trending": "weekly",
    "csv": "to-read",
    "bindarr": "wanted",
}
HARDCOVER_TRENDING = ("week", "month", "three_month", "one_year", "all")
OPENLIBRARY_TRENDING = ("daily", "weekly", "monthly", "yearly")
PERIODS = {
    "hardcover_trending": HARDCOVER_TRENDING,
    "openlibrary_trending": OPENLIBRARY_TRENDING,
    "bindarr": tuple(BINDARR_VIEWS),
}
# Books read from a trending list on each check (its top N).
TRENDING_LIMIT = 20
# Sources that closed for good, and the note their lists get.
RETIRED = {
    "nyt": keep(
        "The New York Times closed its Books API (keys stop working on Jan 4, 2027), so "
        "this list can't be checked any more. The books it added stay in Bindarr; delete "
        "the list when you like."
    ),
}
# Settings of retired sources, removed on start.
RETIRED_SETTINGS = ("nyt_api_key",)
OPENLIBRARY_SHELVES = ("want-to-read", "currently-reading", "already-read")
HARDCOVER_STATUS = {"want-to-read": 1, "currently-reading": 2, "read": 3, "did-not-finish": 5}

# Metadata look-ups per list per sync; the rest wait for the next sync.
LOOKUPS_PER_SYNC = 40
# An entry nobody could match is retried on this many syncs, then left alone
# until "Retry" is pressed.
MAX_ATTEMPTS = 3
MAX_PAGES = 30
USER_AGENT = "Bindarr (reading lists)"

HANDLED = ("added", "in_library", "excluded")


class ListSourceError(Exception):
    """The list could not be read (wrong id, private shelf, missing key...)."""


@dataclass
class ListEntry:
    key: str
    title: str
    author: str | None = None
    isbn13: str | None = None
    hardcover_id: str | None = None


def _now() -> datetime:
    """Naive UTC, like the database's CURRENT_TIMESTAMP defaults."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


# --------------------------------------------------------------------------
# text helpers


def clean_isbn(raw: str | None) -> str | None:
    """ISBN-13 from an ISBN-10 or ISBN-13 in any punctuation; None if invalid."""
    if not raw:
        return None
    s = re.sub(r"[^0-9Xx]", "", str(raw)).upper()
    if len(s) == 10:
        body = "978" + s[:9]
    elif len(s) == 13 and s.isdigit():
        body = s[:12]
    else:
        return None
    if not body.isdigit():
        return None
    total = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(body))
    isbn = body + str((10 - total % 10) % 10)
    if len(s) == 13 and isbn != s:
        return None
    return isbn


def titles_match(item_title: str, item_author: str | None, cand_title: str, cand_authors) -> bool:
    a, b = normalize_title(item_title), normalize_title(cand_title)
    if not a or not b:
        return False
    if a != b and not (len(a) >= 6 and (b.startswith(a) or a.startswith(b))):
        return False
    want = author_key(item_author)
    if not want:
        return True
    return any(author_key(n) == want for n in (cand_authors or []))


# --------------------------------------------------------------------------
# sources


def goodreads_user_id(source: str) -> str:
    m = re.search(r"(?:/(?:list|list_rss|show)/)?(\d+)", source or "")
    if not m:
        raise ListSourceError("Goodreads needs your profile link or user number")
    return m.group(1)


def parse_goodreads_rss(xml_text: str) -> list[ListEntry]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as e:
        raise ListSourceError(f"Goodreads did not send a shelf feed ({e})") from e
    out = []
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        if not title:
            continue
        book_id = (item.findtext("book_id") or "").strip()
        isbn = clean_isbn(item.findtext("isbn13")) or clean_isbn(item.findtext("isbn"))
        out.append(
            ListEntry(
                key=f"gr:{book_id or normalize_title(title)}",
                title=title,
                author=(item.findtext("author_name") or "").strip() or None,
                isbn13=isbn,
            )
        )
    return out


def parse_openlibrary_page(data: dict) -> list[ListEntry]:
    out = []
    for e in data.get("reading_log_entries") or []:
        work = e.get("work") or {}
        title = (work.get("title") or "").strip()
        if not title:
            continue
        authors = work.get("author_names") or []
        out.append(
            ListEntry(
                key=f"ol:{work.get('key') or normalize_title(title)}",
                title=title,
                author=authors[0] if authors else None,
            )
        )
    return out


def parse_openlibrary_trending(data: dict) -> list[ListEntry]:
    """Open Library's /trending/{period}.json, in its order."""
    out, seen = [], set()
    for work in data.get("works") or []:
        if not isinstance(work, dict):
            continue
        title = (work.get("title") or "").strip()
        key = f"ol:{work.get('key') or normalize_title(title)}"
        if not title or key in seen:
            continue
        seen.add(key)
        authors = work.get("author_name") or []
        out.append(ListEntry(key=key, title=title, author=authors[0] if authors else None))
    return out[:TRENDING_LIMIT]


def parse_hardcover_trending(ids: list, data: dict) -> list[ListEntry]:
    """Hardcover's books, put back in books_trending's ranked order."""
    by_id = {}
    for book in data.get("books") or []:
        if isinstance(book, dict):
            entry = _hardcover_entry(book)
            if entry:
                by_id[entry.hardcover_id] = entry
    return [by_id[str(i)] for i in ids if str(i) in by_id][:TRENDING_LIMIT]


def parse_hardcover(data: dict) -> list[ListEntry]:
    me = data.get("me")
    user = me[0] if isinstance(me, list) and me else me or {}
    out = []
    for ub in user.get("user_books") or []:
        entry = _hardcover_entry(ub.get("book") or {})
        if entry:
            out.append(entry)
    return out


def _hardcover_entry(book: dict) -> ListEntry | None:
    """One Hardcover book (id, title, contributions, default editions)."""
    title = (book.get("title") or "").strip()
    if not title:
        return None
    authors = [
        (c.get("author") or {}).get("name")
        for c in book.get("contributions") or []
        if isinstance(c, dict)
    ]
    authors = [a for a in authors if a]
    # Books carry no ISBNs on Hardcover; their default editions do.
    isbn = None
    raws = list(book.get("isbns") or [])
    for key in ("default_physical_edition", "default_ebook_edition"):
        edition = book.get(key)
        if isinstance(edition, dict) and edition.get("isbn_13"):
            raws.append(edition["isbn_13"])
    for raw in raws:
        isbn = clean_isbn(raw)
        if isbn:
            break
    return ListEntry(
        key=f"hc:{book.get('id')}",
        title=title,
        author=authors[0] if authors else None,
        isbn13=isbn,
        hardcover_id=str(book.get("id")) if book.get("id") else None,
    )


def parse_csv_export(text: str, shelf: str | None) -> list[ListEntry]:
    """Goodreads or StoryGraph library export. Only rows on `shelf` (Goodreads
    "Exclusive Shelf", StoryGraph "Read Status") unless shelf is blank."""
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    cols = {(c or "").strip().lower(): c for c in reader.fieldnames or []}
    if "title" not in cols:
        raise ListSourceError("The file has no Title column; use a Goodreads or StoryGraph export")
    author_col = cols.get("author") or cols.get("authors")
    isbn_cols = [cols[c] for c in ("isbn13", "isbn/uid", "isbn") if c in cols]
    shelf_col = cols.get("exclusive shelf") or cols.get("read status")
    want = (shelf or "").strip().lower()
    out, seen = [], set()
    for row in reader:
        title = (row.get(cols["title"]) or "").strip()
        if not title:
            continue
        if want and shelf_col and (row.get(shelf_col) or "").strip().lower() != want:
            continue
        author = (row.get(author_col) or "").split(",")[0].strip() if author_col else ""
        isbn = None
        for c in isbn_cols:
            isbn = clean_isbn((row.get(c) or "").strip('="'))
            if isbn:
                break
        key = f"csv:{isbn or normalize_title(title) + '|' + author_key(author)}"
        if key in seen:
            continue
        seen.add(key)
        out.append(ListEntry(key=key, title=title, author=author or None, isbn13=isbn))
    return out


def hardcover_list_ref(source: str) -> tuple[str | None, str]:
    """(username, slug) from a Hardcover list link ("hardcover.app/@me/lists/
    sci-fi"), or (None, id) for a bare list number."""
    src = (source or "").strip().rstrip("/")
    if src.isdigit():
        return None, src
    m = re.search(r"@([A-Za-z0-9_.-]+)/lists/([A-Za-z0-9_-]+)(?:[/?#][^\"\\{}]*)?$", src)
    if not m:
        raise ListSourceError("Hardcover needs the list's link, like https://hardcover.app/@you/lists/my-list")
    return m.group(1), m.group(2)


def parse_hardcover_list(data: dict) -> list[ListEntry]:
    lists = data.get("lists") or []
    if not lists:
        raise ListSourceError("Hardcover has no such list, or it is private")
    out = []
    for lb in lists[0].get("list_books") or []:
        entry = _hardcover_entry((lb or {}).get("book") or {})
        if entry:
            out.append(entry)
    return out


def openlibrary_list_path(source: str) -> str:
    """"/people/<user>/lists/OL...L" from a list link."""
    m = re.search(r"/people/([^/\s]+)/lists/(OL\d+L)", source or "")
    if not m:
        raise ListSourceError(
            "Open Library needs the list's link, like https://openlibrary.org/people/you/lists/OL123L"
        )
    return f"/people/{m.group(1)}/lists/{m.group(2)}"


def parse_openlibrary_seeds(data: dict) -> list[ListEntry]:
    """A list's seeds.json: its works and editions (authors and subjects in a
    list are skipped)."""
    out, seen = [], set()
    for e in data.get("entries") or []:
        if not isinstance(e, dict):
            continue
        kind = e.get("type")
        kind = kind.get("key", "") if isinstance(kind, dict) else str(kind or "")
        url = str(e.get("url") or "")
        if not (kind.endswith("work") or kind.endswith("edition") or url.startswith(("/works/", "/books/"))):
            continue
        title = (e.get("title") or "").strip()
        key = f"ol:{url or normalize_title(title)}"
        if not title or key in seen:
            continue
        seen.add(key)
        out.append(ListEntry(key=key, title=title))
    return out


_ISBN_IN_TEXT = re.compile(r"\b(97[89][\d-]{10,14})\b")
_ATOM = "{http://www.w3.org/2005/Atom}"
_DC = "{http://purl.org/dc/elements/1.1/}"


def _strip_tags(text: str) -> str:
    return re.sub(r"<[^>]+>", " ", text or "")


def parse_book_feed(xml_text: str) -> list[ListEntry]:
    """Any RSS or Atom feed of books: the title of each item, its author
    (author / dc:creator / "Title by Author"), and an ISBN-13 if one appears."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as e:
        raise ListSourceError(f"That address did not send an RSS or Atom feed ({e})") from e
    items = list(root.iter("item")) or list(root.iter(f"{_ATOM}entry"))
    out, seen = [], set()
    for item in items:
        title = (item.findtext("title") or item.findtext(f"{_ATOM}title") or "").strip()
        if not title:
            continue
        author = (
            item.findtext("author_name")
            or item.findtext(f"{_DC}creator")
            or item.findtext(f"{_ATOM}author/{_ATOM}name")
            or item.findtext("author")
            or ""
        ).strip()
        if "@" in author:  # RSS <author> is meant to be an email address
            m = re.search(r"\(([^)]+)\)", author)
            author = m.group(1).strip() if m else ""
        if not author:
            m = re.match(r"(.+?)\s+by\s+(.+)$", title, flags=re.IGNORECASE)
            if m:
                title, author = m.group(1).strip(), m.group(2).strip()
        text = " ".join(
            filter(None, [item.findtext("isbn13"), item.findtext("isbn"), item.findtext("description"),
                          item.findtext(f"{_ATOM}summary"), item.findtext(f"{_ATOM}content")])
        )
        isbn = None
        for raw in _ISBN_IN_TEXT.findall(_strip_tags(text)):
            isbn = clean_isbn(raw)
            if isbn:
                break
        guid = (item.findtext("guid") or item.findtext(f"{_ATOM}id") or "").strip()
        key = f"rss:{isbn or guid or normalize_title(title) + '|' + author_key(author)}"[:256]
        if key in seen:
            continue
        seen.add(key)
        out.append(ListEntry(key=key, title=title, author=author or None, isbn13=isbn))
    return out


def parse_custom_json(data) -> list[ListEntry]:
    """A custom list: a JSON array of books (or {"books": [...]}, or
    {"items": [...]}), each with a title and optionally author and isbn.
    Field names are forgiving: author / authorName / author_name / authors,
    isbn / isbn13 / isbn_13."""
    if isinstance(data, dict):
        data = data.get("books") or data.get("items") or data.get("data") or []
    if not isinstance(data, list):
        raise ListSourceError("The JSON must be a list of books, each with a title")
    out, seen = [], set()
    for row in data:
        if not isinstance(row, dict):
            continue
        title = str(row.get("title") or "").strip()
        if not title:
            continue
        author = row.get("author") or row.get("authorName") or row.get("author_name") or row.get("authors")
        if isinstance(author, list):
            author = author[0] if author else None
        if isinstance(author, dict):
            author = author.get("name")
        author = str(author).strip() if author else ""
        isbn = clean_isbn(str(row.get("isbn13") or row.get("isbn_13") or row.get("isbn") or ""))
        key = f"json:{isbn or normalize_title(title) + '|' + author_key(author)}"
        if key in seen:
            continue
        seen.add(key)
        out.append(ListEntry(key=key, title=title, author=author or None, isbn13=isbn))
    return out


def parse_bindarr_books(data) -> list[ListEntry]:
    """Another Bindarr's book list (BookOut rows)."""
    if not isinstance(data, list):
        raise ListSourceError("That Bindarr did not send a list of books")
    out = []
    for b in data:
        if not isinstance(b, dict) or not (b.get("title") or "").strip():
            continue
        isbn = clean_isbn(b.get("isbn13"))
        out.append(ListEntry(
            key=f"bd:{isbn or b.get('id') or normalize_title(b['title'])}",
            title=b["title"].strip(),
            author=(b.get("author") or "").strip() or None,
            isbn13=isbn,
        ))
    return out


def _source_url(source: str) -> str:
    url = (source or "").strip()
    if not re.match(r"https?://", url, flags=re.IGNORECASE):
        raise ListSourceError("The address must start with http:// or https://")
    return url


async def fetch_entries(lst: ImportList) -> list[ListEntry]:
    """Read the list from its source. CSV lists have nothing to fetch."""
    kind, shelf = lst.kind, (lst.shelf or DEFAULT_SHELF.get(lst.kind) or "")
    if kind in RETIRED:
        raise ListSourceError(RETIRED[kind])
    headers = {"User-Agent": USER_AGENT}
    async with httpx.AsyncClient(timeout=30.0, headers=headers, follow_redirects=True) as client:
        if kind == "goodreads":
            uid = goodreads_user_id(lst.source)
            out: list[ListEntry] = []
            seen: set[str] = set()
            for page in range(1, MAX_PAGES + 1):
                r = await client.get(
                    f"https://www.goodreads.com/review/list_rss/{uid}",
                    params={"shelf": shelf, "page": page},
                )
                if r.status_code in (403, 404):
                    raise ListSourceError(
                        "Goodreads would not share that shelf; check the user number "
                        "and that the profile is public"
                    )
                r.raise_for_status()
                new = [e for e in parse_goodreads_rss(r.text) if e.key not in seen]
                if not new:
                    break
                seen.update(e.key for e in new)
                out.extend(new)
            return out
        if kind == "openlibrary":
            user = (lst.source or "").strip().strip("/").split("/")[-1]
            if not user:
                raise ListSourceError("Open Library needs your username")
            if shelf not in OPENLIBRARY_SHELVES:
                raise ListSourceError(f"Open Library shelves: {', '.join(OPENLIBRARY_SHELVES)}")
            out = []
            for page in range(1, MAX_PAGES + 1):
                r = await client.get(
                    f"https://openlibrary.org/people/{user}/books/{shelf}.json",
                    params={"page": page},
                )
                if r.status_code in (403, 404):
                    raise ListSourceError(
                        "Open Library would not share that shelf; check the username and "
                        "that your reading log is public"
                    )
                r.raise_for_status()
                new = parse_openlibrary_page(r.json())
                if not new:
                    break
                out.extend(new)
            return out
        if kind == "openlibrary_trending":
            if shelf not in OPENLIBRARY_TRENDING:
                raise ListSourceError(f"Open Library trending: {', '.join(OPENLIBRARY_TRENDING)}")
            r = await client.get(
                f"https://openlibrary.org/trending/{shelf}.json", params={"limit": TRENDING_LIMIT}
            )
            r.raise_for_status()
            return parse_openlibrary_trending(r.json())
        if kind == "hardcover_trending":
            return await _hardcover_trending(client, shelf)
        if kind == "hardcover":
            status = HARDCOVER_STATUS.get(shelf)
            if status is None:
                raise ListSourceError(f"Hardcover shelves: {', '.join(HARDCOVER_STATUS)}")
            gql = """
            query Shelf($status: Int!) {
              me {
                user_books(where: {status_id: {_eq: $status}}, limit: 1000) {
                  book { id title contributions { author { name } } default_physical_edition { isbn_13 } default_ebook_edition { isbn_13 } }
                }
              }
            }
            """
            data = await _hardcover_query(client, gql, {"status": status}, needs=("read:me:content", "read:library"))
            return parse_hardcover(data)
        if kind == "hardcover_list":
            user, ref = hardcover_list_ref(lst.source)
            fields = f"list_books(order_by: {{position: asc}}, limit: 1000) {{ book {{ {HARDCOVER_BOOK_FIELDS} }} }}"
            if user is None:
                where = f"{{id: {{_eq: {int(ref)}}}}}"
            else:
                # Both parts were checked against [A-Za-z0-9_.-] above.
                where = f'{{slug: {{_eq: "{ref}"}}, user: {{username: {{_eq: "{user}"}}}}}}'
            data = await _hardcover_query(
                client, f"query {{ lists(where: {where}, limit: 1) {{ {fields} }} }}", needs="read:lists"
            )
            return parse_hardcover_list(data)
        if kind == "openlibrary_list":
            path = openlibrary_list_path(lst.source)
            r = await client.get(f"https://openlibrary.org{path}/seeds.json", params={"limit": 1000})
            if r.status_code == 404:
                raise ListSourceError("Open Library has no such list")
            r.raise_for_status()
            return parse_openlibrary_seeds(r.json())
        if kind == "rss":
            r = await client.get(_source_url(lst.source))
            r.raise_for_status()
            return parse_book_feed(r.text)
        if kind == "json":
            r = await client.get(_source_url(lst.source), headers={"Accept": "application/json"})
            r.raise_for_status()
            try:
                data = r.json()
            except ValueError as e:
                raise ListSourceError("That address did not send JSON") from e
            return parse_custom_json(data)
        if kind == "bindarr":
            base = _source_url(lst.source).rstrip("/")
            path = BINDARR_VIEWS.get(shelf)
            if path is None:
                raise ListSourceError(f"Bindarr views: {', '.join(BINDARR_VIEWS)}")
            headers = {"X-Api-Key": lst.api_key} if getattr(lst, "api_key", None) else {}
            r = await client.get(base + path, headers=headers)
            if r.status_code in (401, 403):
                raise ListSourceError("The other Bindarr refused the API key")
            r.raise_for_status()
            try:
                data = r.json()
            except ValueError as e:
                raise ListSourceError("That address is not a Bindarr (no JSON at " + path + ")") from e
            return parse_bindarr_books(data)
        if kind == "csv":
            return []
    raise ListSourceError(f"Unknown list type {kind}")


HARDCOVER_API = "https://api.hardcover.app/v1/graphql"
HARDCOVER_BOOK_FIELDS = (
    "id title contributions { author { name } } "
    "default_physical_edition { isbn_13 } default_ebook_edition { isbn_13 }"
)


async def _hardcover_query(
    client: httpx.AsyncClient, gql: str, variables: dict | None = None, *,
    needs: str | tuple[str, ...] = "read:catalog",
) -> dict:
    """One Hardcover call with the key from Settings > Metadata. A refused key
    (401) is said as such (and shown on System > Status), and while it is
    refused the lists don't ask with it (services/key_health.py). A key
    without the permission this call `needs` says so: "This Hardcover key
    can't read lists. Give it read:lists ..." (the key itself still works)."""
    from . import key_health

    token = key_health.saved_key("hardcover")
    if not token:
        raise ListSourceError("Add your Hardcover API key in Settings > Metadata first")
    try:
        key_health.guard("hardcover", token)
        body = {"query": gql, **({"variables": variables} if variables else {})}
        r = await client.post(HARDCOVER_API, headers={"Authorization": f"Bearer {token}"}, json=body)
        key_health.check("hardcover", token, r)
    except key_health.KeyRefused as e:
        raise ListSourceError(str(e)) from e
    if r.status_code == 429:
        raise ListSourceError("Hardcover says too many requests today; the next check tries again")
    if key_health.missing_permission(r):
        raise ListSourceError(key_health.cant(needs))
    r.raise_for_status()
    body = r.json()
    if body.get("errors"):
        raise ListSourceError(f"Hardcover: {body['errors'][0].get('message', 'error')}")
    return body.get("data") or {}


async def _hardcover_trending(client: httpx.AsyncClient, period: str) -> list[ListEntry]:
    """Hardcover's books_trending (the books most readers finished in the
    period), then the books themselves. Two requests a check."""
    if period not in HARDCOVER_TRENDING:
        raise ListSourceError(f"Hardcover trending: {', '.join(HARDCOVER_TRENDING)}")
    # period is one of the fixed words above, so it can go in the query as is.
    data = await _hardcover_query(
        client, f"query {{ books_trending(duration: {period}, limit: {TRENDING_LIMIT}) {{ ids error }} }}"
    )
    trending = data.get("books_trending") or {}
    if trending.get("error"):
        raise ListSourceError(f"Hardcover: {trending['error']}")
    ids = []
    for raw in trending.get("ids") or []:
        try:
            ids.append(int(raw))
        except (TypeError, ValueError):
            continue
    ids = ids[:TRENDING_LIMIT]
    if not ids:
        return []
    books = await _hardcover_query(
        client,
        f"query {{ books(where: {{id: {{_in: [{', '.join(map(str, ids))}]}}}}) {{ {HARDCOVER_BOOK_FIELDS} }} }}",
    )
    return parse_hardcover_trending(ids, books)


# --------------------------------------------------------------------------
# matching and adding


class LibraryIndex:
    """Books already in Bindarr, by ISBN and by (title, author) key."""

    def __init__(self, session: Session) -> None:
        self.by_isbn: dict[str, int] = {}
        self.by_title: dict[tuple[str, str], int] = {}
        self.by_bare_title: dict[str, list[int]] = {}
        rows = session.query(Book.id, Book.title, Book.isbn13, Author.name).join(
            Author, Book.author_id == Author.id
        )
        for book_id, title, isbn, author in rows:
            self.add(book_id, title, isbn, author)

    def add(self, book_id: int, title: str, isbn: str | None, author: str | None) -> None:
        if isbn:
            self.by_isbn.setdefault(isbn, book_id)
        t = normalize_title(title)
        if t:
            self.by_title.setdefault((t, author_key(author)), book_id)
            self.by_bare_title.setdefault(t, []).append(book_id)

    def find(self, entry: ListEntry) -> int | None:
        if entry.isbn13 and entry.isbn13 in self.by_isbn:
            return self.by_isbn[entry.isbn13]
        t = normalize_title(entry.title)
        if not t:
            return None
        if entry.author:
            return self.by_title.get((t, author_key(entry.author)))
        ids = self.by_bare_title.get(t) or []
        return ids[0] if len(ids) == 1 else None


async def find_candidate(entry: ListEntry, format_kind: str):
    """Best metadata match for a list entry, or None."""
    from ..metadata import search_metadata

    if entry.hardcover_id:
        try:
            from ..metadata.hardcover import HardcoverProvider

            provider = HardcoverProvider.from_config()
            if provider is not None:
                cand = await provider.get(entry.hardcover_id)
                if cand is not None:
                    return cand
        except Exception:
            log.warning("hardcover lookup failed for %s", entry.title, exc_info=True)
    if entry.isbn13:
        for cand in await search_metadata(entry.isbn13, format_kind=format_kind):
            if titles_match(entry.title, None, cand.title, cand.authors):
                return cand
    query = f"{entry.title} {entry.author or ''}".strip()
    for cand in await search_metadata(query, format_kind=format_kind):
        if titles_match(entry.title, entry.author, cand.title, cand.authors):
            return cand
    return None


def _want_formats(book: Book, lst: ImportList) -> bool:
    """Turn on the list's formats for an existing book. True if anything changed."""
    changed = False
    if lst.want_ebook and not book.want_ebook:
        book.want_ebook = changed = True
    if lst.want_audiobook and not book.want_audiobook:
        book.want_audiobook = changed = True
    return changed


def save_entries(session: Session, lst: ImportList, entries: list[ListEntry]) -> int:
    """Record entries not seen before on this list. Returns how many were new."""
    known = {
        k for (k,) in session.query(ImportListItem.item_key).filter(ImportListItem.list_id == lst.id)
    }
    new = 0
    for e in entries:
        key = e.key[:256]  # stored trimmed, so compared trimmed
        if key in known:
            continue
        known.add(key)
        # Insert-or-keep: the lists loop and "Sync now" can save the same
        # list at once.
        result = session.execute(
            sqlite_insert(ImportListItem)
            .values(
                list_id=lst.id,
                item_key=key,
                title=e.title[:512],
                author=(e.author or None) and e.author[:256],
                isbn13=e.isbn13,
                status="pending",
            )
            .on_conflict_do_nothing(index_elements=[ImportListItem.list_id, ImportListItem.item_key])
        )
        new += result.rowcount or 0
    session.flush()
    return new


async def process_pending(list_id: int, limit: int = LOOKUPS_PER_SYNC) -> dict:
    """Handle entries still pending (or not found, under MAX_ATTEMPTS)."""
    from ..api._library import CandidateIn, add_book

    added = in_library = not_found = 0
    with db.SessionLocal() as session:
        lst = session.get(ImportList, list_id)
        if lst is None:
            return {"added": 0, "in_library": 0, "not_found": 0}
        if not (lst.want_ebook or lst.want_audiobook):
            return {"added": 0, "in_library": 0, "not_found": 0, "skipped": "no formats chosen"}
        primary = "ebook" if lst.want_ebook else "audiobook"
        items = (
            session.query(ImportListItem)
            .filter(
                ImportListItem.list_id == list_id,
                ImportListItem.status.in_(("pending", "not_found")),
                ImportListItem.attempts < MAX_ATTEMPTS,
            )
            .order_by(ImportListItem.id)
            .limit(limit)
            .all()
        )
        index = LibraryIndex(session)
        for item in items:
            entry = ListEntry(
                key=item.item_key,
                title=item.title,
                author=item.author,
                isbn13=item.isbn13,
                hardcover_id=item.item_key[3:] if item.item_key.startswith("hc:") else None,
            )
            item.attempts += 1
            item.updated_at = _now()
            book_id = index.find(entry)
            if book_id is not None:
                book = session.get(Book, book_id)
                if book is not None:
                    if _want_formats(book, lst):
                        book_status.recompute(session, book)
                    item.book_id, item.status, item.note = book.id, "in_library", None
                    in_library += 1
                    session.commit()
                    continue
            try:
                cand = await find_candidate(entry, primary)
            except Exception as e:
                log.warning("reading list %s: look-up failed for %r: %s", lst.name, item.title, e)
                cand = None
            if cand is None:
                item.status, item.note = "not_found", "No match in the metadata providers"
                not_found += 1
                session.commit()
                continue
            payload = CandidateIn(
                **cand.model_dump(),
                also_audiobook=bool(lst.want_ebook and lst.want_audiobook),
            )
            book = add_book(session, primary, payload)
            index.add(book.id, book.title, book.isbn13, book.author.name if book.author else None)
            item.book_id, item.status, item.note = book.id, "added", None
            added += 1
            log.info("reading list %s: added %s", lst.name, book.title)
            session.commit()
        lst.last_added = added
        session.commit()
    return {"added": added, "in_library": in_library, "not_found": not_found}


async def sync_list(list_id: int) -> dict:
    """Read one list from its source and handle its new entries."""
    with db.SessionLocal() as session:
        lst = session.get(ImportList, list_id)
        if lst is None:
            raise LookupError(list_id)
        snapshot = ImportList(
            id=lst.id, name=lst.name, kind=lst.kind, source=lst.source, shelf=lst.shelf
        )
    error = None
    new = 0
    try:
        entries = await fetch_entries(snapshot)
    except ListSourceError as e:
        error, entries = str(e), []
    except httpx.HTTPError as e:
        error, entries = f"Could not reach the list ({type(e).__name__})", []
    with db.SessionLocal() as session:
        lst = session.get(ImportList, list_id)
        if lst is None:
            raise LookupError(list_id)
        if entries:
            new = save_entries(session, lst, entries)
        lst.last_synced_at = _now()
        lst.last_error = error
        session.commit()
    if error:
        log.warning("reading list %s: %s", snapshot.name, error)
    result = await process_pending(list_id)
    # The error is stored in English; the reply shows it in the page's language.
    shown = tr(error) if error else error
    result.update({"list": snapshot.name, "on_list": len(entries), "new": new, "error": shown})
    return result


def retire_closed_sources(session: Session) -> int:
    """Pause the lists of sources that closed for good, with a note, and drop
    those sources' saved settings (keys). Returns how many lists were paused."""
    from ..models import Setting

    paused = 0
    for lst in session.query(ImportList).filter(ImportList.kind.in_(tuple(RETIRED))):
        note = RETIRED[lst.kind]
        if lst.enabled or lst.last_error != note:
            lst.enabled = False
            lst.last_error = note
            paused += 1
    session.query(Setting).filter(Setting.key.in_(RETIRED_SETTINGS)).delete(
        synchronize_session=False
    )
    session.commit()
    return paused


async def sync_all() -> dict:
    with db.SessionLocal() as session:
        retire_closed_sources(session)
        ids = [i for (i,) in session.query(ImportList.id).filter(ImportList.enabled.is_(True))]
    totals = {"lists": len(ids), "added": 0, "errors": 0}
    for list_id in ids:
        try:
            r = await sync_list(list_id)
        except Exception:
            log.exception("reading list %s: sync failed", list_id)
            totals["errors"] += 1
            continue
        totals["added"] += r.get("added", 0)
        totals["errors"] += 1 if r.get("error") else 0
    return totals


def _retire_on_start() -> None:
    try:
        with db.SessionLocal() as session:
            paused = retire_closed_sources(session)
        if paused:
            log.warning("reading lists: paused %d list(s) whose source closed", paused)
    except Exception:
        log.exception("reading lists: could not pause closed sources")


async def import_list_loop() -> None:
    await asyncio.to_thread(_retire_on_start)
    # Let startup work (imports, repairs) settle before the first sync.
    await asyncio.sleep(60)
    log.info("reading lists started (interval=%ds)", intervals.get_interval("lists"))
    while True:
        if not loop_status.is_paused("lists"):
            try:
                result = await sync_all()
            except Exception:
                log.exception("reading lists: sync failed")
                result = {"error": "sync failed"}
            try:
                loop_status.record_run("lists", result)
            except Exception:
                log.exception("reading lists: failed to record status")
        await asyncio.sleep(intervals.get_interval("lists"))


def exclude_books(session: Session, book_ids) -> None:
    """Called when books are deleted: their list entries stay excluded so a
    later sync does not add them back."""
    ids = [b for b in book_ids if b is not None]
    if not ids:
        return
    session.query(ImportListItem).filter(ImportListItem.book_id.in_(ids)).update(
        {
            ImportListItem.status: "excluded",
            ImportListItem.book_id: None,
            ImportListItem.note: "Deleted in Bindarr; will not be added again",
        },
        synchronize_session=False,
    )
