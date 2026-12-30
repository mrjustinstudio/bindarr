"""Metadata rescan service tests.

We stub `_resolve_provider` to return a fake provider with a deterministic
get() — no network calls. Verifies fillable fields update only when null
(default) or always (force=True), that title/author/series stay frozen,
and that bulk rescan_all skips fully-populated books.
"""

from __future__ import annotations

from datetime import date

import httpx
import pytest

from bindarr import metadata
from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.metadata import BookCandidate
from bindarr.metadata import google_books as gb
from bindarr.metadata import hardcover as hc
from bindarr.models import Author, Book
from bindarr.services import rescan as rescan_service
from bindarr.services.rescan import rescan_all, rescan_book


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


class _StubProvider:
    name = "stub"

    def __init__(self, candidate):
        self._candidate = candidate

    async def search(self, query):
        return []

    async def get(self, foreign_id):
        return self._candidate

    async def author_works(self, name):
        return []


def _set_stub(monkeypatch, candidate):
    """Make _resolve_provider return the stub for any provider name."""
    monkeypatch.setattr(metadata, "_resolve_provider", lambda name: _StubProvider(candidate))


def _seed(*, cover_url=None, description=None, published_date=None, isbn13=None, publisher=None, language=None, page_count=None):
    with SessionLocal() as session:
        author = Author(name="Dan Simmons")
        session.add(author)
        session.flush()
        book = Book(
            title="Hyperion",
            author_id=author.id,
            metadata_provider="stub",
            foreign_id="abc",
            cover_url=cover_url,
            description=description,
            published_date=published_date,
            isbn13=isbn13,
            publisher=publisher,
            language=language,
            page_count=page_count,
        )
        session.add(book)
        session.commit()
        return book.id


@pytest.mark.asyncio
async def test_rescan_book_fills_nulls(monkeypatch):
    _set_stub(
        monkeypatch,
        BookCandidate(
            provider="stub",
            foreign_id="abc",
            title="Hyperion (renamed)",  # should NOT be applied
            authors=["Different Person"],  # should NOT be applied
            cover_url="https://example.com/cover.jpg",
            description="A novel.",
            published_date="1989-05-26",
            isbn13="9780553283686",
            publisher="Doubleday",
            language="en",
            page_count=482,
        ),
    )
    book_id = _seed()

    with SessionLocal() as session:
        book = session.get(Book, book_id)
        assert await rescan_book(session, book) is True

    with SessionLocal() as session:
        book = session.get(Book, book_id)
        assert book.cover_url == "https://example.com/cover.jpg"
        assert book.description == "A novel."
        assert book.published_date == date(1989, 5, 26)
        assert book.isbn13 == "9780553283686"
        assert book.publisher == "Doubleday"
        assert book.language == "en"
        assert book.page_count == 482
        # Title and authors stay frozen — these are user-curated.
        assert book.title == "Hyperion"
        assert book.author.name == "Dan Simmons"


@pytest.mark.asyncio
async def test_rescan_book_default_skips_already_set_fields(monkeypatch):
    _set_stub(
        monkeypatch,
        BookCandidate(
            provider="stub",
            foreign_id="abc",
            title="x",
            cover_url="https://NEW.example.com/cover.jpg",
            description="Updated description.",
        ),
    )
    book_id = _seed(
        cover_url="https://OLD.example.com/cover.jpg",
        description="Original description.",
    )

    with SessionLocal() as session:
        book = session.get(Book, book_id)
        assert await rescan_book(session, book) is False  # nothing to fill

    with SessionLocal() as session:
        book = session.get(Book, book_id)
        # Existing values preserved.
        assert book.cover_url == "https://OLD.example.com/cover.jpg"
        assert book.description == "Original description."


@pytest.mark.asyncio
async def test_rescan_book_force_overwrites(monkeypatch):
    _set_stub(
        monkeypatch,
        BookCandidate(
            provider="stub",
            foreign_id="abc",
            title="x",
            cover_url="https://NEW.example.com/cover.jpg",
            description="Updated.",
        ),
    )
    book_id = _seed(
        cover_url="https://OLD.example.com/cover.jpg",
        description="Original.",
    )

    with SessionLocal() as session:
        book = session.get(Book, book_id)
        assert await rescan_book(session, book, force=True) is True

    with SessionLocal() as session:
        book = session.get(Book, book_id)
        assert book.cover_url == "https://NEW.example.com/cover.jpg"
        assert book.description == "Updated."


@pytest.mark.asyncio
async def test_rescan_book_no_op_when_provider_returns_none(monkeypatch):
    _set_stub(monkeypatch, None)
    book_id = _seed()

    with SessionLocal() as session:
        book = session.get(Book, book_id)
        assert await rescan_book(session, book) is False


@pytest.mark.asyncio
async def test_rescan_all_only_missing_skips_fully_populated(monkeypatch):
    _set_stub(
        monkeypatch,
        BookCandidate(
            provider="stub",
            foreign_id="abc",
            title="x",
            cover_url="https://example.com/c.jpg",
            description="d",
            published_date="1989",
            isbn13="9780553283686",
        ),
    )
    # Book A: fully populated (skipped)
    a_id = _seed(
        cover_url="https://existing.com/a.jpg",
        description="have",
        published_date=date(1989, 1, 1),
        isbn13="9780000000000",
        publisher="Tor Books",
        language="en",
        page_count=482,
    )
    # Book B: missing description and isbn13 (eligible)
    with SessionLocal() as session:
        author = session.query(Author).first()
        b = Book(
            title="Endymion",
            author_id=author.id,
            metadata_provider="stub",
            foreign_id="def",
            cover_url="https://existing.com/b.jpg",
            published_date=date(1996, 1, 1),
        )
        session.add(b)
        session.commit()
        b_id = b.id

    out = await rescan_all(only_missing=True, max_books=10)
    assert out["eligible"] == 1  # only B
    assert out["scanned"] == 1
    assert out["updated"] == 1

    with SessionLocal() as session:
        a = session.get(Book, a_id)
        b = session.get(Book, b_id)
        # A unchanged
        assert a.cover_url == "https://existing.com/a.jpg"
        assert a.description == "have"
        # B got the missing fields filled
        assert b.description == "d"
        assert b.isbn13 == "9780553283686"


@pytest.mark.asyncio
async def test_rescan_all_skips_books_without_provider(monkeypatch):
    _set_stub(monkeypatch, None)  # shouldn't even be called
    with SessionLocal() as session:
        author = Author(name="X")
        session.add(author)
        session.flush()
        # No metadata_provider/foreign_id → not eligible.
        book = Book(title="manual", author_id=author.id)
        session.add(book)
        session.commit()

    out = await rescan_all(only_missing=True)
    assert out["eligible"] == 0


@pytest.mark.asyncio
async def test_rescan_loop_is_cancellable(monkeypatch):
    """Smoke: the loop runs an iteration, sleeps, and stops on cancel.

    We compress the interval to a tick so the test finishes instantly,
    and confirm a CancelledError propagates out cleanly.
    """
    import asyncio

    from bindarr.services import intervals as intervals_mod
    from bindarr.services import rescan

    monkeypatch.setattr(intervals_mod, "get_interval", lambda name: 0.01)
    task = asyncio.create_task(rescan.rescan_loop())
    await asyncio.sleep(0.05)  # let one iteration + sleep happen
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.asyncio
async def test_rescan_loop_swallows_iteration_errors(monkeypatch):
    """A failing rescan_all shouldn't kill the loop."""
    import asyncio

    from bindarr.services import intervals as intervals_mod
    from bindarr.services import rescan

    async def boom(**kwargs):
        raise RuntimeError("provider fell over")

    monkeypatch.setattr(rescan, "rescan_all", boom)
    monkeypatch.setattr(intervals_mod, "get_interval", lambda name: 0.01)
    task = asyncio.create_task(rescan.rescan_loop())
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


# ---- bulk rescan with explicit book_ids ----------------------------------


@pytest.mark.asyncio
async def test_rescan_all_with_book_ids_scopes_to_subset(monkeypatch):
    """Passing book_ids skips _eligible_book_ids — caller has already
    decided who to refresh. Both fully-populated and partially-populated
    rows in the list still get rescanned (the only_missing gate doesn't
    apply when the caller is explicit)."""
    _set_stub(
        monkeypatch,
        BookCandidate(
            provider="stub",
            foreign_id="abc",
            title="x",
            cover_url="https://stub.com/cov.jpg",
            description="filled",
            published_date="1989",
            isbn13="9780553283686",
            publisher="Tor Books",
            language="en",
            page_count=482,
        ),
    )
    # Book A is missing description; without book_ids it'd be in scope.
    a_id = _seed(cover_url="https://existing.com/a.jpg")
    # Book B is fully populated; without book_ids it'd be skipped.
    with SessionLocal() as session:
        author = session.query(Author).first()
        b = Book(
            title="Endymion",
            author_id=author.id,
            metadata_provider="stub",
            foreign_id="def",
            cover_url="https://have.com/b.jpg",
            description="have",
            published_date=date(1996, 1, 1),
            isbn13="9780000000000",
            publisher="Tor",
            language="en",
            page_count=500,
        )
        session.add(b)
        session.commit()
        b_id = b.id

    # Pass only B's id. only_missing should be ignored.
    out = await rescan_all(book_ids=[b_id])
    assert out["eligible"] == 1
    assert out["scanned"] == 1
    # B was fully populated — fillable nulls have nothing to update,
    # but the call still ran. updated may be 0 (no nulls to fill).

    # A should be untouched because it wasn't in book_ids.
    with SessionLocal() as session:
        a = session.get(Book, a_id)
        assert a.description is None  # unchanged


@pytest.mark.asyncio
async def test_rescan_all_book_ids_tolerates_missing_ids(monkeypatch):
    """Stale ids in the list get silently skipped — the bulk endpoint
    accepts whatever the caller sends."""
    _set_stub(
        monkeypatch,
        BookCandidate(
            provider="stub",
            foreign_id="abc",
            title="x",
            description="d",
        ),
    )
    real_id = _seed()
    out = await rescan_all(book_ids=[real_id, 99999, 88888])
    # eligible count reflects the input list size; scanned reflects
    # only books that actually exist.
    assert out["eligible"] == 3
    assert out["scanned"] == 1


def _seed_many(provider, count, first=1):
    with SessionLocal() as session:
        author = Author(name=f"Author of {provider}")
        session.add(author)
        session.flush()
        for n in range(first, first + count):
            session.add(Book(title=f"Book {n}", author_id=author.id, metadata_provider=provider, foreign_id=str(n)))
        session.commit()


def _pages(provider_name, foreign_id):
    return BookCandidate(provider=provider_name, foreign_id=foreign_id, title="x", description=f"About {foreign_id}.")


@pytest.fixture
def waits(monkeypatch):
    """No real waiting; how long each wait would have been."""
    out = []

    async def sleep(seconds):
        out.append(seconds)

    monkeypatch.setattr(rescan_service.asyncio, "sleep", sleep)
    return out


def _providers(monkeypatch, **by_name):
    monkeypatch.setattr(metadata, "_resolve_provider", by_name.get)


@pytest.mark.asyncio
async def test_hardcover_books_are_asked_for_many_at_once(monkeypatch, waits):
    """One question a book used up Hardcover's calls for minutes after every
    start, and people's searches got no answer."""
    asked = []

    async def post(self, query, variables):
        asked.append(variables["ids"])
        rows = [{"id": i, "title": "x", "description": f"About {i}."} for i in variables["ids"] if i != 7]
        return {"books": rows}

    monkeypatch.setattr(hc.HardcoverProvider, "_post", post)
    monkeypatch.setattr(hc.HardcoverProvider, "_left", (None, None, 0.0))
    _providers(monkeypatch, hardcover=hc.HardcoverProvider("t"))
    _seed_many("hardcover", 120)
    assert await rescan_all() == {"scanned": 120, "updated": 119, "eligible": 120}
    assert [len(ids) for ids in asked] == [50, 50, 20]
    assert waits == [rescan_service.PER_BATCH_DELAY_SECONDS] * 2
    with SessionLocal() as session:
        assert session.query(Book).filter_by(foreign_id="88").one().description == "About 88."
        assert session.query(Book).filter_by(foreign_id="7").one().description is None


@pytest.mark.asyncio
async def test_a_busy_provider_is_left_alone_until_the_next_rescan(monkeypatch, waits):
    class Google:
        name = "google_books"
        asked: list[str] = []

        async def get(self, foreign_id):
            self.asked.append(foreign_id)
            if len(self.asked) == 2:
                request = httpx.Request("GET", "https://books.test")
                raise httpx.HTTPStatusError("429", request=request, response=httpx.Response(429, request=request))
            return _pages(self.name, foreign_id)

    class Hardcover:
        name = "hardcover"

        async def get_many(self, foreign_ids):
            raise hc.HardcoverBusy("few Hardcover calls left today")

    class OpenLibrary:
        name = "open_library"

        async def get(self, foreign_id):
            return _pages(self.name, foreign_id)

    _providers(monkeypatch, google_books=Google(), hardcover=Hardcover(), open_library=OpenLibrary())
    _seed_many("google_books", 5)
    _seed_many("hardcover", 3, first=20)
    _seed_many("open_library", 2, first=30)
    # 1 of 5 from Google and both from Open Library; the rest wait.
    assert await rescan_all() == {"scanned": 3, "updated": 3, "eligible": 10, "waiting": 7}
    assert Google.asked == ["1", "2"]


@pytest.mark.asyncio
async def test_google_books_gets_its_key_for_one_book_too(monkeypatch):
    seen = []

    def answer(request):
        seen.append(dict(request.url.params))
        return httpx.Response(200, json={"id": "abc", "volumeInfo": {"title": "x"}, "items": []})

    client = httpx.AsyncClient
    monkeypatch.setattr(gb.httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(answer), **kw))
    key = ["made-up"]
    from bindarr import runtime_config as _rc

    monkeypatch.setattr(_rc, "get_with_fallback", lambda name: key[0])
    assert (await gb.GoogleBooksProvider().get("abc")).foreign_id == "abc"
    await gb.GoogleBooksProvider().search("emberfall")
    key[0] = None
    await gb.GoogleBooksProvider().get("abc")
    assert seen == [{"key": "made-up"}, {"q": "emberfall", "maxResults": "20", "key": "made-up"}, {}]



@pytest.mark.asyncio
async def test_a_provider_timeout_is_one_warning_line(caplog):
    """An outside service being slow is a WARNING on one line, not an ERROR
    with a traceback (those stay for Bindarr's own faults)."""
    import logging

    class Slow:
        name = "open_library"

        async def get(self, foreign_id):
            raise httpx.ReadTimeout("timed out")

    with SessionLocal() as s:
        a = Author(name="Ada Quill")
        s.add(a)
        s.flush()
        b = Book(title="Salt", author_id=a.id, foreign_id="OL1W", metadata_provider="open_library")
        s.add(b)
        s.commit()
        book_id = b.id
    caplog.set_level(logging.DEBUG)
    assert await rescan_service._ask(Slow(), [book_id]) == {}
    records = [r for r in caplog.records if r.name == rescan_service.log.name]
    assert records and all(r.levelno == logging.WARNING and r.exc_info is None for r in records)
    assert "ReadTimeout" in records[-1].getMessage()
