import re

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import metadata
from ..db import get_session
from ..metadata import search_metadata
from ..metadata.base import BookCandidate
from ..metadata.hardcover import HardcoverBusy
from ..models import Author, Book, MediaFormat
from ..services import knobs, series_lookup, still_looking
from ..services.matching import author_key, same_title, wanted_language
from ._library import find_same_book
from ..words import tr

router = APIRouter()


def library_book(session: Session, candidate: BookCandidate, by_title: bool = True) -> Book | None:
    """The library's copy of a search result, if there is one: the same
    provider and id, or else the same ISBN-13, or else (``by_title``) the
    same book by title and author, as adding a book checks. Used by request
    apps (Requestarr) to show what's already here or already wanted."""
    book = (
        session.query(Book)
        .filter(Book.metadata_provider == candidate.provider, Book.foreign_id == candidate.foreign_id)
        .first()
    )
    if book is None:
        title = candidate.title if by_title else None
        author = candidate.authors[0] if by_title and candidate.authors else None
        book = find_same_book(session, title, author, candidate.isbn13)
    return book


def library_match(session: Session, candidate: BookCandidate, by_title: bool = True) -> dict | None:
    """``library_book`` as request apps read it, or null."""
    book = library_book(session, candidate, by_title)
    return _library_info(book) if book else None


def _library_info(book: Book) -> dict:
    acquired = {e.format for e in book.editions if e.file_path}
    return {
        "book_id": book.id,
        "monitored": book.monitored,
        "status": str(getattr(book.status, "value", book.status)),
        "want_ebook": book.want_ebook,
        "want_audiobook": book.want_audiobook,
        "has_ebook": MediaFormat.EBOOK in acquired,
        "has_audiobook": MediaFormat.AUDIOBOOK in acquired,
    }


def _norm(text: str | None) -> str:
    """A title or name for matching: lower case, letters and digits only,
    no leading "the", no subtitle."""
    t = (text or "").casefold().split(":")[0]
    t = re.sub(r"[^\w\s]", " ", t)
    t = re.sub(r"^\s*the\s+", "", t)
    return " ".join(t.split())


def _surname(name: str | None) -> str:
    """The family name, from "Dan Simmons" or "Simmons, Dan"."""
    name = name or ""
    if "," in name:
        name = name.split(",")[0]
    parts = _norm(name).split()
    return parts[-1] if parts else ""


class MatchItem(BaseModel):
    provider: str | None = Field(default=None, max_length=64)
    foreign_id: str | None = Field(default=None, max_length=128)
    isbn13: str | None = Field(default=None, max_length=13)
    title: str | None = Field(default=None, max_length=512)
    author: str | None = Field(default=None, max_length=255)


class MatchBody(BaseModel):
    items: list[MatchItem] = Field(default_factory=list, max_length=100)


@router.post("/match")
def match(body: MatchBody, session: Session = Depends(get_session)) -> dict:
    """The library's copy of each of many books (or null), in order. A book
    matches by provider and id, by ISBN-13, or by the same title and author
    surname. Lets a request app mark a whole list (Requestarr's popular
    books) in one call."""
    by_id = {}
    by_isbn = {}
    by_title: dict[str, list[tuple[str, int]]] = {}
    # Family name -> (title, id) of the author's books, for "the same book"
    # under a slightly different title, as adding a book checks.
    by_family: dict[str, list[tuple[str, int]]] = {}
    rows = session.execute(
        select(
            Book.id,
            Book.metadata_provider,
            Book.foreign_id,
            Book.isbn13,
            Book.title,
            Author.name,
            Book.want_comic,
            Book.want_magazine,
        ).join(Author, Author.id == Book.author_id)
    ).all()
    for book_id, provider, foreign_id, isbn13, title, author, comic, magazine in rows:
        if provider and foreign_id:
            by_id[(provider, foreign_id)] = book_id
        if isbn13:
            by_isbn.setdefault(isbn13, book_id)
        by_title.setdefault(_norm(title), []).append((_surname(author), book_id))
        if not (comic or magazine) and author_key(author):
            by_family.setdefault(author_key(author), []).append((title, book_id))
    found: list[int | None] = []
    for item in body.items:
        hit = by_id.get((item.provider, item.foreign_id)) if item.provider and item.foreign_id else None
        if hit is None and item.isbn13:
            hit = by_isbn.get(item.isbn13)
        if hit is None and item.title:
            surname = _surname(item.author)
            for book_surname, book_id in by_title.get(_norm(item.title), []):
                if not surname or not book_surname or surname == book_surname:
                    hit = book_id
                    break
        if hit is None and item.title and author_key(item.author):
            for title, book_id in by_family.get(author_key(item.author), []):
                if same_title(title, item.title):
                    hit = book_id
                    break
        found.append(hit)
    books = {b.id: b for b in session.query(Book).filter(Book.id.in_([f for f in found if f]))} if any(found) else {}
    return {"results": [_library_info(books[f]) if f in books else None for f in found]}


@router.get("")
async def search(
    q: str = Query(..., min_length=2),
    format: str | None = None,
    provider: str | None = None,
    with_library: bool = False,
    session: Session = Depends(get_session),
) -> dict:
    """Search for a book across configured metadata providers.

    `format` (ebook/audiobook/comic/magazine) routes the query through the
    matching per-format provider chain — comics get ComicVine first when
    the API key is configured. Omit `format` to use the default chain.
    `provider` overrides everything and queries a single named provider.
    `with_library=true` adds a `library` entry to each result: the
    matching book in the library, or null.
    """
    results = await search_metadata(q, format_kind=format, provider=provider)
    out = []
    for r in results:
        item = r.model_dump()
        if with_library:
            by_title = format not in ("comic", "magazine")
            item["library"] = library_match(session, r, by_title=by_title)
        out.append(item)
    return {"query": q, "format": format, "results": out}


def _title_key(title: str | None) -> str:
    """A title for spotting the same book twice: lower case, letters and
    digits only. Unlike _norm it keeps the subtitle, so "Mistborn: The
    Final Empire" and "Mistborn: Secret History" stay apart."""
    t = re.sub(r"[^\w\s]", " ", (title or "").casefold())
    return " ".join(t.split())


@router.get("/author")
async def author_books(
    name: str = Query(..., min_length=2, max_length=255),
    session: Session = Depends(get_session),
) -> dict:
    """Every book by one author, for a request app's author page (Requestarr):
    each with its series when the source knows it, and the library's copy
    (or null). Hardcover answers when its key is set; otherwise Google Books
    or Open Library, without series. The same title twice is shown once,
    and books whose authors don't share the name's surname are left out, as
    are editions outside the library's languages (Settings, default
    English)."""
    name = name.strip()
    provider, info, books = await metadata.author_bibliography(name)
    surname = _surname(name)
    languages = knobs.library_languages()
    seen: set[str] = set()
    out = []
    for book in books:
        if surname and book.authors and not any(_surname(a) == surname for a in book.authors):
            continue
        if not wanted_language(book.title, book.language, languages):
            continue
        key = _title_key(book.title)
        if not key or key in seen:
            continue
        seen.add(key)
        item = book.model_dump()
        item["library"] = library_match(session, book)
        out.append(item)
    return {"name": name, "provider": provider, "author": info, "results": out}


@router.get("/series")
async def find_series(q: str = Query(..., min_length=2, max_length=255)) -> dict:
    """The series a book search is about, at most three, best first: by the
    series' own name, or through a book of it. Each has its main books in
    reading order and its extras (short stories, companions, box sets), as
    read_series returns them, with why each book is where it is; `considered`
    has every series found and why it shows or doesn't. From Hardcover, kept
    for a day; without its key there are none. 503 when Hardcover can't say
    now. What the library has is asked with POST /match."""
    try:
        provider, results, considered = await series_lookup.search(q.strip())
    except HardcoverBusy as e:
        raise HTTPException(status_code=503, detail=str(e)) from e
    return {"query": q, "provider": provider, "results": results, "considered": considered}


@router.get("/series/{series_id}")
async def one_series(series_id: int = Path(gt=0, lt=2**31)) -> dict:
    """One series by its Hardcover id (a book's ``series_foreign_id``)."""
    try:
        found = await series_lookup.one(series_id)
    except HardcoverBusy as e:
        raise HTTPException(status_code=503, detail=str(e)) from e
    if found is None:
        raise HTTPException(status_code=404, detail="series not found")
    return found


@router.get("/lookup")
async def lookup(
    provider: str = Query(..., min_length=1, max_length=64),
    foreign_id: str = Query(..., min_length=1, max_length=128),
    session: Session = Depends(get_session),
) -> dict:
    """One book by its provider and provider id, plus the library's copy
    (or null) with where its automatic searches stand (``searches``). Lets
    a request app re-read a search result by id instead of trusting what a
    browser sent back."""
    instance = metadata._resolve_provider(provider)
    if instance is None:
        raise HTTPException(status_code=404, detail=tr("unknown metadata provider {provider}", provider=provider))
    try:
        candidate = await instance.get(foreign_id)
    except Exception as e:  # a provider outage is a 502, not a crash
        raise HTTPException(status_code=502, detail=tr("{provider} lookup failed", provider=provider)) from e
    if candidate is None:
        raise HTTPException(status_code=404, detail="book not found at provider")
    book = library_book(session, candidate)
    library = _library_info(book) | {"searches": still_looking.searches(session, book)} if book else None
    return {"candidate": candidate.model_dump(), "library": library}
