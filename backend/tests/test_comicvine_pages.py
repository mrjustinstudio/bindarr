"""Comic pages for request apps (Requestarr): a run with its issues, an
issue with who worked on it, a story arc, a person and their runs, and
asking for a run, an arc or an issue. ComicVine is faked at the HTTP level
with the shapes its API answers with."""

from __future__ import annotations

from urllib.parse import parse_qs

import httpx
import pytest
from fastapi.testclient import TestClient

from bindarr import metadata
from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.main import app
from bindarr.metadata import comicvine as cv
from bindarr.models import Author, Book, BookStatus, Edition, MediaFormat, Series
from bindarr.services.discovery import refresh_series_books


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    cv.clear_cache()
    yield
    Base.metadata.drop_all(engine)
    cv.clear_cache()


def _img(name):
    return {"medium_url": f"https://cv/{name}.jpg", "original_url": f"https://cv/{name}-big.jpg"}


SAGA = {"id": 99, "name": "Saga"}

ISSUES = {
    1001: {
        "id": 1001,
        "issue_number": "1",
        "name": "Chapter One",
        "image": _img("s1"),
        "cover_date": "2012-03-01",
        "volume": SAGA,
    },
    1002: {
        "id": 1002,
        "issue_number": "2",
        "name": None,
        "image": _img("s2"),
        "cover_date": "2012-04-01",
        "volume": SAGA,
    },
    1010: {
        "id": 1010,
        "issue_number": "10",
        "name": "",
        "image": {"medium_url": "https://cv/6373148-blank.png"},
        "cover_date": "2013-02-01",
        "volume": SAGA,
    },
    3001: {
        "id": 3001,
        "issue_number": "1",
        "name": "Paper",
        "image": _img("p1"),
        "cover_date": "2015-10-01",
        "volume": {"id": 200, "name": "Paper Girls"},
    },
}

VOLUMES = {
    99: {
        "id": 99,
        "name": "Saga",
        "start_year": "2012",
        "publisher": {"id": 1, "name": "Image"},
        "image": _img("saga"),
        "count_of_issues": 3,
        "deck": "Space opera.",
    },
    200: {
        "id": 200,
        "name": "Paper Girls",
        "start_year": "2015",
        "publisher": {"id": 1, "name": "Image"},
        "image": _img("pg"),
        "count_of_issues": 30,
        "deck": None,
    },
}

PEOPLE = {7: {"id": 7, "image": _img("bkv")}, 8: {"id": 8, "image": _img("fiona")}}

DETAILS = {
    "/api/volume/4050-99/": VOLUMES[99]
    | {
        "description": "<p>An epic &amp; a romance.</p><p>Second line</p>",
        "site_detail_url": "https://comicvine.gamespot.com/saga/4050-99/",
        "people": [
            {"id": 8, "name": "Fiona Staples", "count": "30"},
            {"id": 7, "name": "Brian K. Vaughan", "count": "54"},
        ],
    },
    "/api/issue/4000-1001/": ISSUES[1001]
    | {
        "description": "<p>The start.</p>",
        "person_credits": [
            {"id": 7, "name": "Brian K. Vaughan", "role": "writer"},
            {"id": 8, "name": "Fiona Staples", "role": "artist, cover"},
        ],
        "story_arc_credits": [{"id": 55, "name": "Chapter One"}],
    },
    "/api/issue/4000-3001/": ISSUES[3001]
    | {
        "person_credits": [{"id": 8, "name": "Fiona Staples", "role": "cover"}],
        "story_arc_credits": [],
    },
    "/api/story_arc/4045-55/": {
        "id": 55,
        "name": "Chapter One",
        "image": _img("arc"),
        "publisher": {"id": 1, "name": "Image"},
        "count_of_isssue_appearances": 2,
        "deck": "Where it starts.",
        "issues": [{"id": 1002, "name": None}, {"id": 1001, "name": "Chapter One"}],
    },
    "/api/person/4040-8/": {
        "id": 8,
        "name": "Fiona Staples",
        "image": _img("fiona"),
        "birth": "1985-01-01 00:00:00",
        "death": None,
        "country": "Canada",
        "count_of_isssue_appearances": 120,
        "deck": "Canadian comic artist.",
        "volume_credits": [{"id": 200, "name": "Paper Girls"}, {"id": 99, "name": "Saga"}],
        "issues": [{"id": 1001}, {"id": 1002}, {"id": 3001}],
    },
}


class FakeComicVine:
    def __init__(self):
        self.calls = []
        self.status = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        q = {k: v[0] for k, v in parse_qs(request.url.query.decode()).items()}
        self.calls.append((path, q.get("filter")))
        assert q["api_key"] == "test-key"
        if self.status is not None:
            return httpx.Response(
                200, json={"status_code": self.status, "error": "nope", "results": []}
            )
        if path in DETAILS:
            return self._ok(DETAILS[path])
        if path == "/api/search/":
            assert q["resources"] == "volume"
            return self._ok([VOLUMES[99]])
        if path in ("/api/issues/", "/api/volumes/", "/api/people/"):
            kind, _, value = q["filter"].partition(":")
            table = {"/api/issues/": ISSUES, "/api/volumes/": VOLUMES, "/api/people/": PEOPLE}[path]
            if kind == "volume":
                found = [i for i in ISSUES.values() if str(i["volume"]["id"]) == value]
            else:
                found = [table[int(i)] for i in value.split("|") if int(i) in table]
            return self._ok(found)
        return httpx.Response(
            404, json={"status_code": 101, "error": "Object Not Found", "results": []}
        )

    @staticmethod
    def _ok(results):
        return httpx.Response(200, json={"status_code": 1, "error": "OK", "results": results})


@pytest.fixture
def fake(monkeypatch):
    fake = FakeComicVine()
    monkeypatch.setattr(
        cv.ComicVineProvider, "from_config", classmethod(lambda cls: cls("test-key"))
    )
    monkeypatch.setattr(
        cv.ComicVineProvider,
        "_client",
        lambda self: httpx.AsyncClient(transport=httpx.MockTransport(fake.handler)),
    )
    return fake


def _book(
    session, foreign_id, title, *, file=False, series=None, want_ebook=False, want_comic=True
):
    author = session.query(Author).filter_by(name="Saga").first() or Author(name="Saga")
    session.add(author)
    session.flush()
    book = Book(
        title=title,
        author_id=author.id,
        series_id=series.id if series else None,
        metadata_provider="comicvine",
        foreign_id=foreign_id,
        want_ebook=want_ebook,
        want_comic=want_comic,
        monitored=True,
        status=BookStatus.DOWNLOADED if file else BookStatus.WANTED,
    )
    session.add(book)
    session.flush()
    if file:
        session.add(
            Edition(book_id=book.id, format=MediaFormat.COMIC, file_path=f"/comics/{title}.cbz")
        )
    return book


# -- pages -------------------------------------------------------------------------


def test_run_page_lists_issues_in_number_order_and_marks_the_library(fake):
    with SessionLocal() as s:
        _book(s, "1002", "Saga #2", file=True)
        s.commit()
    with TestClient(app) as client:
        r = client.get("/api/comicvine/volume/99")
    assert r.status_code == 200, r.text
    data = r.json()
    assert (data["name"], data["start_year"], data["publisher"], data["issue_count"]) == (
        "Saga",
        2012,
        "Image",
        3,
    )
    assert [i["number"] for i in data["issues"]] == ["1", "2", "10"]
    first, second, tenth = data["issues"]
    assert (
        first["image"] == "https://cv/s1.jpg" and tenth["image"] is None
    )  # ComicVine's blank cover
    assert first["library"] is None
    assert second["library"]["has_comic"] is True
    assert [(p["name"], p["count"], p["image"]) for p in data["people"]] == [
        ("Brian K. Vaughan", 54, "https://cv/bkv.jpg"),
        ("Fiona Staples", 30, "https://cv/fiona.jpg"),
    ]
    assert data["description"] == "An epic & a romance.\nSecond line"
    assert data["library"] is None


def test_issue_page_gives_creators_roles_and_arcs(fake):
    with TestClient(app) as client:
        data = client.get("/api/comicvine/issue/1001").json()
    assert data["volume"] == {"id": 99, "name": "Saga"}
    assert data["credits"] == [
        {"id": 7, "name": "Brian K. Vaughan", "roles": ["Writer"], "image": "https://cv/bkv.jpg"},
        {
            "id": 8,
            "name": "Fiona Staples",
            "roles": ["Artist", "Cover"],
            "image": "https://cv/fiona.jpg",
        },
    ]
    assert data["arcs"] == [{"id": 55, "name": "Chapter One"}]
    assert data["library"] is None and data["run_library"] is None


def test_arc_page_keeps_the_arcs_order(fake):
    with TestClient(app) as client:
        data = client.get("/api/comicvine/arc/55").json()
    assert data["name"] == "Chapter One" and data["count"] == 2 and data["publisher"] == "Image"
    assert [i["id"] for i in data["issues"]] == [1002, 1001]
    assert data["issues"][0]["volume"]["name"] == "Saga"


def test_person_page_puts_their_busiest_runs_first_with_roles(fake):
    with SessionLocal() as s:
        author = Author(name="Saga")
        s.add(author)
        s.flush()
        s.add(
            Series(
                name="Saga",
                author_id=author.id,
                metadata_provider="comicvine",
                foreign_id="99",
                monitored=True,
            )
        )
        s.commit()
    with TestClient(app) as client:
        data = client.get("/api/comicvine/person/8").json()
    assert (data["name"], data["born_year"], data["death_year"], data["issue_count"]) == (
        "Fiona Staples",
        1985,
        None,
        120,
    )
    saga, paper = data["runs"]
    assert (saga["name"], saga["by_person"], saga["roles"]) == ("Saga", 2, ["Artist", "Cover"])
    assert (paper["name"], paper["by_person"], paper["roles"]) == ("Paper Girls", 1, ["Cover"])
    assert saga["library"]["monitored"] is True and paper["library"] is None


def test_search_finds_runs_and_says_which_are_followed(fake):
    with TestClient(app) as client:
        data = client.get("/api/comicvine/search", params={"q": " saga "}).json()
    assert [r["name"] for r in data["results"]] == ["Saga"]
    assert data["results"][0]["issue_count"] == 3 and data["results"][0]["library"] is None


def test_answers_are_kept_and_problems_are_explained(fake, monkeypatch):
    with TestClient(app) as client:
        assert client.get("/api/comicvine/issue/1001").status_code == 200
        assert client.get("/api/comicvine/issue/1001").status_code == 200
        assert len([c for c in fake.calls if c[0] == "/api/issue/4000-1001/"]) == 1
        assert client.get("/api/comicvine/issue/4242").status_code == 404
        fake.status = 107
        r = client.get("/api/comicvine/volume/99")
        assert r.status_code == 429 and "hourly limit" in r.json()["detail"]
        monkeypatch.setattr(
            cv.ComicVineProvider,
            "from_config",
            classmethod(lambda cls: (_ for _ in ()).throw(cv.ComicVineUnavailable("no key"))),
        )
        r = client.get("/api/comicvine/volume/99")
        assert r.status_code == 400 and "ComicVine API key" in r.json()["detail"]


# -- asking for comics -------------------------------------------------------------


def test_want_a_run_follows_it_and_adds_every_issue_as_a_comic(fake):
    with TestClient(app) as client:
        r = client.post("/api/comicvine/want", json={"target": "4050-99"})
        assert r.status_code == 200, r.text
        data = r.json()
        assert len(data["book_ids"]) == 3
        progress = client.post(
            "/api/comicvine/progress", json={"series_id": data["series_id"]}
        ).json()
    assert progress == {"total": 3, "have": 0, "downloading": 0, "followed": True}
    with SessionLocal() as s:
        series = s.get(Series, data["series_id"])
        assert (series.metadata_provider, series.foreign_id, series.monitored) == (
            "comicvine",
            "99",
            True,
        )
        books = s.query(Book).order_by(Book.series_position).all()
        assert [(b.series_position, b.want_comic, b.want_ebook) for b in books] == [
            (1.0, True, False),
            (2.0, True, False),
            (10.0, True, False),
        ]
        assert books[0].published_date is not None


def test_want_an_arc_or_an_issue(fake):
    with TestClient(app) as client:
        arc = client.post("/api/comicvine/want", json={"target": "4045-55"}).json()
        issue = client.post("/api/comicvine/want", json={"target": "4000-1001"}).json()
        bad = client.post("/api/comicvine/want", json={"target": "4040-8"})
        progress = client.post("/api/comicvine/progress", json={"book_ids": arc["book_ids"]}).json()
    assert len(arc["book_ids"]) == 2
    assert issue["book_ids"][0] in arc["book_ids"]  # the same book, not a second one
    assert bad.status_code == 422
    assert progress == {"total": 2, "have": 0, "downloading": 0, "followed": None}
    with SessionLocal() as s:
        assert {b.want_comic for b in s.query(Book).all()} == {True}
        assert s.query(Series).filter_by(foreign_id="99").count() == 1


@pytest.mark.asyncio
async def test_refreshing_a_run_turns_old_ebook_issues_into_comics(fake):
    with SessionLocal() as s:
        author = Author(name="Saga")
        s.add(author)
        s.flush()
        series = Series(
            name="Saga",
            author_id=author.id,
            metadata_provider="comicvine",
            foreign_id="99",
            monitored=True,
        )
        s.add(series)
        s.flush()
        _book(s, "1001", "Saga #1 — Chapter One", series=series, want_ebook=True, want_comic=False)
        s.commit()
        series_id = series.id
    with SessionLocal() as s:
        result = await refresh_series_books(s, s.get(Series, series_id))
        assert len(result["added"]) == 2
        books = s.query(Book).all()
        assert all(b.want_comic and not b.want_ebook for b in books)


@pytest.mark.asyncio
async def test_a_comicvine_run_never_falls_back_to_a_book_search(monkeypatch):
    class Empty:
        name = "comicvine"

        async def volume_works(self, volume_id):
            return []

    async def no_search(name):
        raise AssertionError("searched books by the run's name")

    monkeypatch.setattr(metadata, "_resolve_provider", lambda n: Empty())
    monkeypatch.setattr("bindarr.services.discovery.find_author_works", no_search)
    with SessionLocal() as s:
        author = Author(name="Saga")
        s.add(author)
        s.flush()
        series = Series(
            name="Saga", author_id=author.id, metadata_provider="comicvine", foreign_id="99"
        )
        s.add(series)
        s.commit()
        result = await refresh_series_books(s, series)
    assert result == {"added": [], "linked": []}
