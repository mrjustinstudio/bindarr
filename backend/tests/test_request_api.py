"""The pieces a request app (Requestarr) uses: search results marked with
the library's copy, one-book lookup by id, and a search that runs after
the response."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from bindarr import metadata, runtime_config
from bindarr.api import wanted as wanted_api
from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.main import app
from bindarr.models import Author, Book, BookStatus, Edition, Grab, GrabStatus, MediaFormat, SearchState
from bindarr.services import loop_status


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


HYPERION = metadata.BookCandidate(
    provider="google_books",
    foreign_id="gb-1",
    title="Hyperion",
    authors=["Dan Simmons"],
    isbn13="9780553283686",
)
ENDYMION = metadata.BookCandidate(provider="google_books", foreign_id="gb-2", title="Endymion")


class _Provider:
    name = "google_books"

    def __init__(self, results, by_id=None, fail=False):
        self._results = results
        self._by_id = by_id or {}
        self._fail = fail

    async def search(self, query):
        return list(self._results)

    async def get(self, foreign_id):
        if self._fail:
            raise RuntimeError("upstream down")
        return self._by_id.get(foreign_id)

    async def author_works(self, name):
        return []


@pytest.fixture
def provider(monkeypatch):
    p = _Provider([HYPERION, ENDYMION], {"gb-1": HYPERION})
    monkeypatch.setattr(metadata, "_resolve_provider", lambda n: p if n == "google_books" else None)
    return p


def _have_hyperion(*, ebook_file: bool, provider="google_books", foreign_id="gb-1") -> int:
    with SessionLocal() as s:
        a = Author(name="Dan Simmons")
        s.add(a)
        s.flush()
        b = Book(
            title="Hyperion",
            author_id=a.id,
            metadata_provider=provider,
            foreign_id=foreign_id,
            isbn13="9780553283686",
            want_ebook=True,
            status=BookStatus.DOWNLOADED if ebook_file else BookStatus.WANTED,
        )
        s.add(b)
        s.flush()
        if ebook_file:
            s.add(Edition(book_id=b.id, format=MediaFormat.EBOOK, file_path="/books/hyperion.epub"))
        s.commit()
        return b.id


def test_search_marks_what_the_library_has(provider):
    book_id = _have_hyperion(ebook_file=True)
    with TestClient(app) as c:
        r = c.get("/api/search?q=hyperion&with_library=true")
    assert r.status_code == 200
    results = {x["foreign_id"]: x for x in r.json()["results"]}
    assert results["gb-1"]["library"] == {
        "book_id": book_id,
        "monitored": True,
        "status": "downloaded",
        "want_ebook": True,
        "want_audiobook": False,
        "has_ebook": True,
        "has_audiobook": False,
    }
    assert results["gb-2"]["library"] is None


def test_search_matches_by_isbn_when_the_provider_differs(provider):
    book_id = _have_hyperion(ebook_file=False, provider="open_library", foreign_id="OL1W")
    with TestClient(app) as c:
        r = c.get("/api/search?q=hyperion&with_library=true")
    lib = {x["foreign_id"]: x["library"] for x in r.json()["results"]}
    assert lib["gb-1"]["book_id"] == book_id
    assert lib["gb-1"]["has_ebook"] is False


def test_search_without_the_flag_is_unchanged(provider):
    with TestClient(app) as c:
        r = c.get("/api/search?q=hyperion")
    assert all("library" not in x for x in r.json()["results"])


def test_lookup_returns_the_book_and_library_copy(provider):
    with TestClient(app) as c:
        r = c.get("/api/search/lookup?provider=google_books&foreign_id=gb-1")
        assert r.status_code == 200
        assert r.json()["candidate"]["title"] == "Hyperion"
        assert r.json()["library"] is None
        book_id = _have_hyperion(ebook_file=False)
        r = c.get("/api/search/lookup?provider=google_books&foreign_id=gb-1")
        assert r.json()["library"]["book_id"] == book_id


@pytest.mark.parametrize(
    ("query", "status"),
    [
        ("provider=google_books&foreign_id=nope", 404),
        ("provider=nobody&foreign_id=gb-1", 404),
        ("provider=google_books", 422),
    ],
)
def test_lookup_misses(provider, query, status):
    with TestClient(app) as c:
        assert c.get(f"/api/search/lookup?{query}").status_code == status


def test_lookup_upstream_failure_is_502(monkeypatch):
    p = _Provider([], fail=True)
    monkeypatch.setattr(metadata, "_resolve_provider", lambda n: p)
    with TestClient(app) as c:
        assert c.get("/api/search/lookup?provider=google_books&foreign_id=gb-1").status_code == 502


def test_bulk_search_in_background_answers_at_once(monkeypatch):
    seen = []

    async def fake_grab(ids, respect_hold=True):
        seen.append(ids)
        return {"checked": len(ids)}

    monkeypatch.setattr(wanted_api, "grab_for_books", fake_grab)
    with TestClient(app) as c:
        r = c.post("/api/wanted/bulk/search?background=true", json={"book_ids": [5, 6]})
    assert r.status_code == 200
    assert r.json() == {"queued": 2}
    # TestClient runs background tasks before returning.
    assert seen == [[5, 6]]


def test_match_marks_a_whole_list_by_id_isbn_or_title_and_author(provider):
    book_id = _have_hyperion(ebook_file=True)
    items = [
        {"provider": "google_books", "foreign_id": "gb-1"},
        {"provider": "open_library", "foreign_id": "OL1W", "isbn13": "9780553283686"},
        {"provider": "open_library", "foreign_id": "OL2W", "title": "Hyperion: A Novel", "author": "Simmons, Dan"},
        {"provider": "open_library", "foreign_id": "OL3W", "title": "The Hyperion", "author": "Dan Simmons"},
        {"provider": "open_library", "foreign_id": "OL4W", "title": "Hyperion", "author": "Someone Else"},
        {"provider": "open_library", "foreign_id": "OL5W", "title": "Endymion", "author": "Dan Simmons"},
    ]
    with TestClient(app) as c:
        r = c.post("/api/search/match", json={"items": items})
    assert r.status_code == 200
    got = r.json()["results"]
    assert [x and x["book_id"] for x in got] == [book_id, book_id, book_id, book_id, None, None]
    assert got[0]["has_ebook"] is True


def test_match_with_an_empty_library_or_list(provider):
    with TestClient(app) as c:
        assert c.post("/api/search/match", json={"items": []}).json() == {"results": []}
        r = c.post("/api/search/match", json={"items": [{"title": "Hyperion"}]})
        assert r.json() == {"results": [None]}
        assert c.post("/api/search/match", json={"items": [{}] * 101}).status_code == 422


def test_match_finds_the_same_book_under_a_longer_title(provider):
    book_id = _have_hyperion(ebook_file=True)
    with SessionLocal() as s:
        a = s.query(Author).filter(Author.name == "Dan Simmons").one()
        s.add(Book(title="The Fall of Hyperion", author_id=a.id, want_comic=True, status=BookStatus.WANTED))
        s.commit()
    items = [
        {"provider": "hardcover", "foreign_id": "h1", "title": "Hyperion (Hyperion Cantos, #1)", "author": "Dan Simmons"},
        {"provider": "hardcover", "foreign_id": "h2", "title": "Hyperion (Hyperion Cantos, #1)", "author": "Jane Doe"},
        # Comics are never matched by title.
        {"provider": "hardcover", "foreign_id": "h3", "title": "The Fall of Hyperion (Hyperion Cantos, #2)", "author": "Dan Simmons"},
    ]
    with TestClient(app) as c:
        got = c.post("/api/search/match", json={"items": items}).json()["results"]
    assert [x and x["book_id"] for x in got] == [book_id, None, None]


def test_search_marks_the_same_book_under_another_record(monkeypatch):
    book_id = _have_hyperion(ebook_file=True)
    other = metadata.BookCandidate(
        provider="google_books", foreign_id="gb-9", title="Hyperion (Hyperion Cantos #1)", authors=["Dan Simmons"]
    )
    p = _Provider([other])
    monkeypatch.setattr(metadata, "_resolve_provider", lambda n: p if n == "google_books" else None)
    with TestClient(app) as c:
        found = c.get("/api/search?q=hyperion&with_library=true").json()["results"]
        comics = c.get("/api/search?q=hyperion&with_library=true&format=comic").json()["results"]
    assert found[0]["library"]["book_id"] == book_id
    assert all(x["library"] is None for x in comics)


# --- where the automatic searches stand ("still looking") ------------------------


@pytest.fixture
def can_search():
    for key, value in (("prowlarr_url", "http://prowlarr.test"), ("prowlarr_api_key", "x"),
                       ("qbittorrent_url", "http://qbit.test")):
        runtime_config.set_(key, value)


@contextmanager
def _quiet():
    """The app without its background loops, whose sweep would search for real."""
    yield TestClient(app)


def _searched(book_id, fmt, hours_ago, misses):
    with SessionLocal() as s:
        at = datetime.now() - timedelta(hours=hours_ago)
        s.add(SearchState(book_id=book_id, format=fmt, last_searched_at=at, misses=misses))
        s.commit()


def test_one_book_says_where_its_searches_stand(can_search):
    book_id = _have_hyperion(ebook_file=False)
    with _quiet() as c:
        # Never searched yet.
        assert c.get(f"/api/ebooks/{book_id}").json()["searches"] == [
            {"format": "ebook", "looking": True, "last_searched_at": None, "misses": 0}
        ]
        _searched(book_id, MediaFormat.EBOOK, 2, 4)
        c.patch(f"/api/ebooks/{book_id}", json={"want_audiobook": True})
        audio, ebook = c.get(f"/api/audiobooks/{book_id}").json()["searches"]
        assert (audio["format"], audio["looking"], audio["misses"]) == ("audiobook", True, 0)
        assert (ebook["looking"], ebook["misses"]) == (True, 4)
        # In UTC, so a request app can show it in anyone's own time.
        at = datetime.fromisoformat(ebook["last_searched_at"])
        assert at.utcoffset() == timedelta(0)
        assert abs(datetime.now(UTC) - at - timedelta(hours=2)) < timedelta(minutes=1)
        # Nothing about where it looked or what it saw.
        assert set(ebook) == {"format", "looking", "last_searched_at", "misses"}
        # A list doesn't work it out for every book.
        assert c.get("/api/ebooks").json()[0]["searches"] is None


def test_looking_only_when_it_will_search_again(can_search):
    book_id = _have_hyperion(ebook_file=False)
    _searched(book_id, MediaFormat.EBOOK, 2, 4)

    def looking():
        return c.get(f"/api/ebooks/{book_id}").json()["searches"][0]["looking"]

    with _quiet() as c:
        assert looking() is True
        c.patch(f"/api/ebooks/{book_id}", json={"monitored": False})
        assert looking() is False
        c.patch(f"/api/ebooks/{book_id}", json={"monitored": True})
        assert looking() is True
        loop_status.set_paused("grab", True)
        assert looking() is False
        loop_status.set_paused("grab", False)
        runtime_config.set_("prowlarr_url", "")
        assert looking() is False
        runtime_config.set_("prowlarr_url", "http://prowlarr.test")
        with SessionLocal() as s:
            s.add(Grab(book_id=book_id, release_title="x", format=MediaFormat.EBOOK, status=GrabStatus.GRABBED))
            s.commit()
        assert looking() is False
        # No longer wanted: nothing is said about it at all.
        c.patch(f"/api/ebooks/{book_id}", json={"want_ebook": False})
        assert c.get(f"/api/ebooks/{book_id}").json()["searches"] == []


def test_lookup_says_where_the_searches_stand(provider, can_search):
    book_id = _have_hyperion(ebook_file=False)
    _searched(book_id, MediaFormat.EBOOK, 1, 1)
    with _quiet() as c:
        lib = c.get("/api/search/lookup?provider=google_books&foreign_id=gb-1").json()["library"]
    assert [(s["format"], s["looking"], s["misses"]) for s in lib["searches"]] == [("ebook", True, 1)]


def test_a_book_thats_here_has_no_searches(provider, can_search):
    book_id = _have_hyperion(ebook_file=True)
    with _quiet() as c:
        assert c.get(f"/api/ebooks/{book_id}").json()["searches"] == []
        lib = c.get("/api/search/lookup?provider=google_books&foreign_id=gb-1").json()["library"]
    assert lib["searches"] == []
