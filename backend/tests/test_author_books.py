"""An author's books for a request app's author page (Requestarr), and the
Hardcover fields behind it: series, and ISBNs from editions."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from bindarr import metadata
from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.main import app
from bindarr.metadata import hardcover as hc
from bindarr.models import Author, Book, BookStatus


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def _book_row(book_id, title, *, series=None, position=None, authors=("Brandon Sanderson",)):
    return {
        "id": book_id,
        "title": title,
        "description": f"About {title}.",
        "release_date": "2006-07-17",
        "release_year": 2006,
        "image": {"url": f"https://img/{book_id}.jpg"},
        "contributions": [{"author": {"name": a}} for a in authors],
        "featured_book_series": (
            {"position": position, "series": {"id": 99, "name": series}} if series else None
        ),
        "default_physical_edition": {"isbn_13": f"97800000000{book_id:02d}"},
        "default_ebook_edition": None,
    }


# -- Hardcover's fields --------------------------------------------------------


def test_book_row_gives_series_and_the_edition_isbn():
    cand = hc._hit_to_candidate(_book_row(1, "The Final Empire", series="Mistborn", position=1))
    assert cand.series == "Mistborn"
    assert cand.series_position == 1.0
    assert cand.series_foreign_id == "99"
    assert cand.isbn13 == "9780000000001"
    assert cand.published_date == "2006-07-17"
    assert cand.authors == ["Brandon Sanderson"]


def test_search_hit_series_shapes():
    hit = {
        "id": 5,
        "title": "The Well of Ascension",
        "author_names": ["Brandon Sanderson"],
        "isbns": ["9780765316882"],
        "release_year": 2007,
        "featured_series": {"position": 2, "series": {"id": 99, "name": "Mistborn"}},
    }
    cand = hc._hit_to_candidate(hit)
    assert (cand.series, cand.series_position, cand.isbn13) == ("Mistborn", 2.0, "9780765316882")
    assert cand.authors == ["Brandon Sanderson"]
    assert cand.published_date == "2007"
    # The series itself, with the position beside it.
    flat = hc._hit_to_candidate(
        {"id": 6, "title": "X", "featured_series": {"id": 7, "name": "Cosmere"}, "featured_series_position": 3}
    )
    assert (flat.series, flat.series_position, flat.series_foreign_id) == ("Cosmere", 3.0, "7")
    assert hc._hit_to_candidate({"id": 8, "title": "Y", "featured_series": None}).series is None


def test_lookup_query_never_asks_books_for_isbns(monkeypatch):
    """Hardcover's books have no isbns field; asking for one fails the
    whole query, so every lookup came back empty."""
    sent = []

    async def fake_post(self, query, variables):
        sent.append(query)
        return {"books": [_book_row(1, "The Final Empire", series="Mistborn", position=1)]}

    monkeypatch.setattr(hc.HardcoverProvider, "_post", fake_post)
    import asyncio

    cand = asyncio.run(hc.HardcoverProvider("t").get("1"))
    assert cand.title == "The Final Empire" and cand.series == "Mistborn"
    assert "isbns" not in sent[0]
    assert "featured_book_series" in sent[0]


def test_author_bibliography_by_name_then_by_search(monkeypatch):
    calls = []
    author = {
        "id": 204214,
        "name": "Brandon Sanderson",
        "bio": "Writes long books.",
        "born_year": 1975,
        "death_year": None,
        "image": {"url": "https://img/a.jpg"},
        "contributions": [
            {"book": _book_row(1, "The Final Empire", series="Mistborn", position=1)},
            {"book": _book_row(2, "Elantris")},
            {"book": None},
        ],
    }

    async def fake_post(self, query, variables):
        calls.append(variables)
        if "AuthorByName" in query:
            return {"authors": [author] if variables["name"] == "Brandon Sanderson" else []}
        if "FindAuthor" in query:
            return {"search": {"ids": ["204214"]}}
        return {"authors": [author] if variables["id"] == 204214 else []}

    monkeypatch.setattr(hc.HardcoverProvider, "_post", fake_post)
    import asyncio

    provider = hc.HardcoverProvider("t")
    info, books = asyncio.run(provider.author_bibliography("Brandon Sanderson"))
    assert info == {
        "name": "Brandon Sanderson",
        "bio": "Writes long books.",
        "born_year": 1975,
        "death_year": None,
        "image": "https://img/a.jpg",
    }
    assert [b.title for b in books] == ["The Final Empire", "Elantris"]
    assert len(calls) == 1

    calls.clear()
    info, books = asyncio.run(provider.author_bibliography("brandon sanderson"))
    assert info["name"] == "Brandon Sanderson" and len(books) == 2
    assert calls == [{"name": "brandon sanderson"}, {"q": "brandon sanderson"}, {"id": 204214}]


def test_author_bibliography_nothing_found(monkeypatch):
    async def fake_post(self, query, variables):
        return {"authors": []} if "authors" in query else {"search": {"ids": []}}

    monkeypatch.setattr(hc.HardcoverProvider, "_post", fake_post)
    import asyncio

    assert asyncio.run(hc.HardcoverProvider("t").author_bibliography("Nobody")) == (None, [])


def test_hardcover_want_to_read_reads_isbn_from_editions():
    from bindarr.services.import_lists import parse_hardcover

    entries = parse_hardcover(
        {
            "me": [
                {
                    "user_books": [
                        {
                            "book": {
                                "id": 42,
                                "title": "Armada",
                                "contributions": [{"author": {"name": "Ernest Cline"}}],
                                "default_physical_edition": {"isbn_13": "9780804137256"},
                            }
                        }
                    ]
                }
            ]
        }
    )
    assert entries[0].isbn13 == "9780804137256"


# -- the API -------------------------------------------------------------------


class _Hardcover:
    name = "hardcover"

    def __init__(self, info, books):
        self.info, self.books = info, books

    async def author_bibliography(self, name):
        return self.info, list(self.books)


class _Google:
    name = "google_books"

    def __init__(self, books):
        self.books = books

    async def search(self, query):
        return []

    async def get(self, foreign_id):
        return None

    async def author_works(self, name):
        return list(self.books)


def _cand(provider, fid, title, *, authors=("Brandon Sanderson",), series=None, position=None, language=None):
    return metadata.BookCandidate(
        provider=provider,
        foreign_id=fid,
        title=title,
        authors=list(authors),
        series=series,
        series_position=position,
        language=language,
    )


def test_author_api_marks_the_library_and_drops_repeats(monkeypatch):
    books = [
        _cand("hardcover", "1", "Mistborn: The Final Empire", series="Mistborn", position=1),
        _cand("hardcover", "9", "Mistborn: Secret History", series="Mistborn", position=3.5),
        _cand("hardcover", "10", "Mistborn - The Final Empire!"),
        _cand("hardcover", "2", "Elantris"),
        _cand("hardcover", "3", "Someone Else's Book", authors=["Jane Doe"]),
    ]
    info = {"name": "Brandon Sanderson", "bio": None, "born_year": 1975, "death_year": None, "image": None}
    stub = _Hardcover(info, books)
    monkeypatch.setattr(metadata, "_resolve_provider", lambda n: stub if n == "hardcover" else None)
    with SessionLocal() as s:
        a = Author(name="Brandon Sanderson")
        s.add(a)
        s.flush()
        s.add(
            Book(
                title="Elantris",
                author_id=a.id,
                metadata_provider="hardcover",
                foreign_id="2",
                want_ebook=True,
                monitored=True,
                status=BookStatus.WANTED,
            )
        )
        s.commit()
    with TestClient(app) as client:
        r = client.get("/api/search/author", params={"name": " Brandon Sanderson "})
    assert r.status_code == 200
    data = r.json()
    assert data["name"] == "Brandon Sanderson"
    assert data["provider"] == "hardcover"
    assert data["author"]["born_year"] == 1975
    titles = [b["title"] for b in data["results"]]
    assert titles == ["Mistborn: The Final Empire", "Mistborn: Secret History", "Elantris"]
    first, _, elantris = data["results"]
    assert (first["series"], first["series_position"]) == ("Mistborn", 1.0)
    assert first["library"] is None
    assert elantris["library"]["want_ebook"] is True and elantris["library"]["has_ebook"] is False


def test_author_api_without_hardcover_uses_the_chain(monkeypatch):
    google = _Google([_cand("google_books", "g1", "Elantris"), _cand("google_books", "g2", "Warbreaker")])
    monkeypatch.setattr(metadata, "_resolve_provider", lambda n: google if n == "google_books" else None)
    with TestClient(app) as client:
        data = client.get("/api/search/author", params={"name": "Brandon Sanderson"}).json()
    assert data["provider"] == "google_books"
    assert data["author"] is None
    assert [b["title"] for b in data["results"]] == ["Elantris", "Warbreaker"]
    assert all(b["series"] is None for b in data["results"])


def test_author_api_nothing_found_and_bad_names(monkeypatch):
    monkeypatch.setattr(metadata, "_resolve_provider", lambda n: None)
    with TestClient(app) as client:
        data = client.get("/api/search/author", params={"name": "Nobody Atall"}).json()
        assert data == {"name": "Nobody Atall", "provider": None, "author": None, "results": []}
        assert client.get("/api/search/author", params={"name": "x"}).status_code == 422
        assert client.get("/api/search/author", params={"name": "x" * 256}).status_code == 422
        assert client.get("/api/search/author").status_code == 422


def test_author_api_leaves_out_other_languages(monkeypatch):
    google = _Google(
        [
            _cand("google_books", "g1", "Elantris", language="en"),
            _cand("google_books", "g2", "Elantris (Spanish)", language="es"),
            _cand("google_books", "g3", "\u05d0\u05dc\u05e0\u05d8\u05e8\u05d9\u05e1"),
            _cand("google_books", "g4", "Warbreaker"),
        ]
    )
    monkeypatch.setattr(metadata, "_resolve_provider", lambda n: google if n == "google_books" else None)
    with TestClient(app) as client:
        data = client.get("/api/search/author", params={"name": "Brandon Sanderson"}).json()
    assert [b["title"] for b in data["results"]] == ["Elantris", "Warbreaker"]
