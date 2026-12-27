"""Reading lists: parsing each source, matching, syncing and the API."""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.main import app
from bindarr.metadata.base import BookCandidate
from bindarr.models import Author, Book, ImportList, ImportListItem
from bindarr.services import import_lists as svc
from bindarr.services.import_lists import (
    ListEntry,
    author_key,
    clean_isbn,
    normalize_title,
    parse_csv_export,
    parse_goodreads_rss,
    parse_hardcover,
    parse_hardcover_trending,
    parse_openlibrary_page,
    parse_openlibrary_trending,
    titles_match,
)


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield


# -- text helpers ---------------------------------------------------------


def test_normalize_title():
    assert normalize_title("The Hobbit, or There and Back Again") == "hobbit or there and back again"
    assert normalize_title("Dune: Deluxe Edition") == "dune"
    assert normalize_title("Mistborn (Mistborn, #1)") == "mistborn"
    assert normalize_title("Les Misérables") == "les miserables"
    assert normalize_title("Pride & Prejudice") == "pride and prejudice"
    assert normalize_title(None) == ""


def test_author_key():
    assert author_key("J.R.R. Tolkien") == "tolkien"
    assert author_key("Martin Luther King Jr.") == "king"
    assert author_key("  ") == ""


def test_clean_isbn():
    assert clean_isbn("0-306-40615-2") == "9780306406157"
    assert clean_isbn("978-0-306-40615-7") == "9780306406157"
    assert clean_isbn('="9780306406157"') == "9780306406157"
    assert clean_isbn("9780306406158") is None  # bad check digit
    assert clean_isbn("12345") is None
    assert clean_isbn("") is None


def test_titles_match():
    assert titles_match("Project Hail Mary", "Andy Weir", "Project Hail Mary: A Novel", ["Andy Weir"])
    assert not titles_match("Project Hail Mary", "Andy Weir", "Project Hail Mary", ["Someone Else"])
    assert not titles_match("Dune", "Frank Herbert", "Dune Messiah", ["Frank Herbert"])
    assert titles_match("Armada", None, "Armada", [])


# -- sources --------------------------------------------------------------

GOODREADS_RSS = """<?xml version="1.0"?>
<rss version="2.0"><channel><title>Shelf</title>
<item><title>Project Hail Mary</title><book_id>54493401</book_id>
<author_name>Andy Weir</author_name><isbn>0593135202</isbn></item>
<item><title><![CDATA[Dune (Dune, #1)]]></title><book_id>44767458</book_id>
<author_name>Frank Herbert</author_name><isbn></isbn></item>
</channel></rss>"""


def test_parse_goodreads_rss():
    entries = parse_goodreads_rss(GOODREADS_RSS)
    assert [e.key for e in entries] == ["gr:54493401", "gr:44767458"]
    assert entries[0].author == "Andy Weir"
    assert entries[0].isbn13 == "9780593135204"
    assert entries[1].isbn13 is None
    assert entries[1].title == "Dune (Dune, #1)"


def test_parse_goodreads_rss_rejects_html():
    with pytest.raises(svc.ListSourceError):
        parse_goodreads_rss("<html><body>Sign in</body>")


def test_goodreads_user_id():
    assert svc.goodreads_user_id("12345") == "12345"
    assert svc.goodreads_user_id("https://www.goodreads.com/review/list/12345-jo?shelf=to-read") == "12345"
    assert svc.goodreads_user_id("https://www.goodreads.com/user/show/987-jo") == "987"
    with pytest.raises(svc.ListSourceError):
        svc.goodreads_user_id("jo")


def test_parse_openlibrary_and_hardcover():
    ol = parse_openlibrary_page(
        {"reading_log_entries": [{"work": {"title": "Dune", "key": "/works/OL893415W", "author_names": ["Frank Herbert"]}}]}
    )
    assert ol[0].key == "ol:/works/OL893415W" and ol[0].author == "Frank Herbert"
    assert parse_openlibrary_page({"reading_log_entries": []}) == []

    hc = parse_hardcover(
        {"me": [{"user_books": [{"book": {"id": 42, "title": "Armada", "isbns": ["bad", "9780804137256"],
                                          "contributions": [{"author": {"name": "Ernest Cline"}}]}}]}]}
    )
    assert hc[0].key == "hc:42" and hc[0].hardcover_id == "42"
    assert hc[0].isbn13 == "9780804137256" and hc[0].author == "Ernest Cline"


def test_parse_trending_lists():
    works = [
        {"key": "/works/OL1W", "title": "Dune", "author_name": ["Frank Herbert", "Someone"]},
        {"key": "/works/OL1W", "title": "Dune"},  # listed twice
        {"key": "/works/OL2W", "title": ""},
        {"key": "/works/OL3W", "title": "Piranesi"},
    ] + [{"key": f"/works/OL{n}W", "title": f"Book {n}"} for n in range(10, 40)]
    ol = parse_openlibrary_trending({"works": works})
    assert [e.key for e in ol[:2]] == ["ol:/works/OL1W", "ol:/works/OL3W"]
    assert ol[0].author == "Frank Herbert" and ol[1].author is None
    assert len(ol) == svc.TRENDING_LIMIT == 20
    assert parse_openlibrary_trending({}) == []

    books = {
        "books": [
            {"id": 7, "title": "Second", "contributions": [{"author": {"name": "B"}}]},
            {"id": 5, "title": "First", "default_ebook_edition": {"isbn_13": "9780306406157"}},
            {"id": 9, "title": ""},
        ]
    }
    hc = parse_hardcover_trending([5, 7, 9, 11], books)
    assert [(e.key, e.title, e.hardcover_id) for e in hc] == [("hc:5", "First", "5"), ("hc:7", "Second", "7")]
    assert hc[0].isbn13 == "9780306406157" and hc[1].author == "B"


_REAL_ASYNC_CLIENT = httpx.AsyncClient


def _fake_web(monkeypatch, handler):
    monkeypatch.setattr(
        svc.httpx,
        "AsyncClient",
        lambda **kw: _REAL_ASYNC_CLIENT(transport=httpx.MockTransport(handler), **kw),
    )


async def test_open_library_trending_fetch(monkeypatch):
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, json={"works": [{"key": "/works/OL5W", "title": "Dune", "author_name": ["Frank Herbert"]}]})

    _fake_web(monkeypatch, handler)
    lst = ImportList(name="t", kind="openlibrary_trending", source="", shelf="monthly")
    entries = await svc.fetch_entries(lst)
    assert seen == ["https://openlibrary.org/trending/monthly.json?limit=20"]
    assert [(e.key, e.author) for e in entries] == [("ol:/works/OL5W", "Frank Herbert")]

    with pytest.raises(svc.ListSourceError):
        await svc.fetch_entries(ImportList(name="t", kind="openlibrary_trending", source="", shelf="hourly"))


async def test_hardcover_trending_fetch(monkeypatch):
    from bindarr.models import Setting

    asked = []

    def handler(request):
        assert request.headers["Authorization"] == "Bearer tok"
        query = __import__("json").loads(request.content)["query"]
        asked.append(query)
        if "books_trending" in query:
            return httpx.Response(200, json={"data": {"books_trending": {"ids": [42, 7], "error": None}}})
        return httpx.Response(
            200,
            json={"data": {"books": [
                {"id": 7, "title": "Armada", "contributions": [{"author": {"name": "Ernest Cline"}}]},
                {"id": 42, "title": "Project Hail Mary", "contributions": [{"author": {"name": "Andy Weir"}}]},
            ]}},
        )

    _fake_web(monkeypatch, handler)
    lst = ImportList(name="t", kind="hardcover_trending", source="", shelf="month")
    with pytest.raises(svc.ListSourceError, match="Hardcover API key"):
        await svc.fetch_entries(lst)
    with SessionLocal() as s:
        s.add(Setting(key="hardcover_api_key", value="tok"))
        s.commit()

    entries = await svc.fetch_entries(lst)
    assert [e.title for e in entries] == ["Project Hail Mary", "Armada"]
    assert entries[0].key == "hc:42" and entries[0].hardcover_id == "42"
    assert "books_trending(duration: month, limit: 20)" in asked[0]
    assert "_in: [42, 7]" in asked[1]

    def refused(request):
        return httpx.Response(200, json={"data": {"books_trending": {"ids": [], "error": "bad duration"}}})

    _fake_web(monkeypatch, refused)
    with pytest.raises(svc.ListSourceError, match="bad duration"):
        await svc.fetch_entries(lst)


def test_parse_csv_goodreads_and_storygraph():
    goodreads = (
        "Book Id,Title,Author,ISBN,ISBN13,Exclusive Shelf\n"
        '1,Project Hail Mary,Andy Weir,"=""0593135202""","=""9780593135204""",to-read\n'
        "2,Dune,Frank Herbert,,,read\n"
    )
    rows = parse_csv_export(goodreads, "to-read")
    assert [(r.title, r.isbn13) for r in rows] == [("Project Hail Mary", "9780593135204")]
    assert len(parse_csv_export(goodreads, "")) == 2

    storygraph = "﻿Title,Authors,ISBN/UID,Read Status\nArmada,\"Ernest Cline, Someone\",9780804137256,to-read\n"
    rows = parse_csv_export(storygraph, "to-read")
    assert rows[0].author == "Ernest Cline" and rows[0].isbn13 == "9780804137256"

    with pytest.raises(svc.ListSourceError):
        parse_csv_export("Name,Writer\nx,y\n", "to-read")


# -- sync -----------------------------------------------------------------


def _make_list(**kw) -> int:
    with SessionLocal() as s:
        lst = ImportList(name="To read", kind=kw.pop("kind", "goodreads"), source="123", **kw)
        s.add(lst)
        s.commit()
        return lst.id


def _patch_fetch(monkeypatch, entries):
    async def fake_fetch(lst):
        return list(entries)

    monkeypatch.setattr(svc, "fetch_entries", fake_fetch)


def _patch_metadata(monkeypatch, cands, calls=None):
    async def fake_search(query, format_kind=None, provider=None):
        if calls is not None:
            calls.append(query)
        return list(cands)

    import bindarr.metadata as metadata

    monkeypatch.setattr(metadata, "search_metadata", fake_search)


PHM = BookCandidate(provider="open_library", foreign_id="OL1W", title="Project Hail Mary", authors=["Andy Weir"],
                    isbn13="9780593135204")


async def test_sync_adds_new_books_and_skips_known(monkeypatch):
    list_id = _make_list(want_ebook=True, want_audiobook=True)
    _patch_fetch(monkeypatch, [ListEntry("gr:1", "Project Hail Mary", "Andy Weir", "9780593135204")])
    calls = []
    _patch_metadata(monkeypatch, [PHM], calls)

    r = await svc.sync_list(list_id)
    assert r["added"] == 1 and r["new"] == 1 and r["error"] is None
    with SessionLocal() as s:
        book = s.query(Book).one()
        assert book.want_ebook and book.want_audiobook
        item = s.query(ImportListItem).one()
        assert item.status == "added" and item.book_id == book.id

    # Second sync: nothing new, nothing looked up again.
    r = await svc.sync_list(list_id)
    assert r["added"] == 0 and r["new"] == 0
    assert len(calls) == 1


async def test_sync_uses_books_already_in_library(monkeypatch):
    with SessionLocal() as s:
        a = Author(name="Andy Weir")
        s.add(a)
        s.flush()
        s.add(Book(title="Project Hail Mary", author_id=a.id, want_ebook=True, want_audiobook=False))
        s.commit()
    list_id = _make_list(want_ebook=False, want_audiobook=True)
    _patch_fetch(monkeypatch, [ListEntry("gr:1", "Project Hail Mary (Hardcover)", "Andy Weir")])
    calls = []
    _patch_metadata(monkeypatch, [PHM], calls)

    r = await svc.sync_list(list_id)
    assert r["in_library"] == 1 and r["added"] == 0 and calls == []
    with SessionLocal() as s:
        book = s.query(Book).one()
        assert book.want_ebook and book.want_audiobook  # audiobook turned on, ebook kept


async def test_unmatched_entries_are_retried_then_left(monkeypatch):
    list_id = _make_list()
    _patch_fetch(monkeypatch, [ListEntry("gr:9", "A Book Nobody Has", "No One")])
    _patch_metadata(monkeypatch, [PHM])
    for _ in range(svc.MAX_ATTEMPTS + 2):
        await svc.sync_list(list_id)
    with SessionLocal() as s:
        item = s.query(ImportListItem).one()
        assert item.status == "not_found" and item.attempts == svc.MAX_ATTEMPTS


async def test_source_error_is_recorded(monkeypatch):
    list_id = _make_list()

    async def broken(lst):
        raise svc.ListSourceError("Goodreads would not share that shelf")

    monkeypatch.setattr(svc, "fetch_entries", broken)
    r = await svc.sync_list(list_id)
    assert r["error"] == "Goodreads would not share that shelf"
    with SessionLocal() as s:
        lst = s.get(ImportList, list_id)
        assert lst.last_error == r["error"] and lst.last_synced_at is not None


async def test_deleted_books_are_not_added_again(monkeypatch):
    list_id = _make_list()
    _patch_fetch(monkeypatch, [ListEntry("gr:1", "Project Hail Mary", "Andy Weir")])
    _patch_metadata(monkeypatch, [PHM])
    await svc.sync_list(list_id)
    with SessionLocal() as s:
        book = s.query(Book).one()
        svc.exclude_books(s, [book.id])
        s.delete(book)
        s.commit()
    r = await svc.sync_list(list_id)
    assert r["added"] == 0
    with SessionLocal() as s:
        assert s.query(Book).count() == 0
        assert s.query(ImportListItem).one().status == "excluded"


# -- API ------------------------------------------------------------------


def test_api_create_validate_upload_and_delete():
    with TestClient(app) as client:
        bad = client.post("/api/import-lists", json={"name": "x", "kind": "goodreads", "source": "jo"})
        assert bad.status_code == 400
        none = client.post(
            "/api/import-lists",
            json={"name": "x", "kind": "goodreads", "source": "12345", "want_ebook": False},
        )
        assert none.status_code == 400
        assert client.post("/api/import-lists", json={"name": "x", "kind": "fax"}).status_code == 400

        r = client.post("/api/import-lists", json={"name": "My shelf", "kind": "goodreads", "source": "12345"})
        assert r.status_code == 201
        body = r.json()
        assert body["shelf"] == "to-read" and body["want_ebook"] is True

        csv_text = "Title,Author,ISBN13,Exclusive Shelf\nDune,Frank Herbert,,to-read\nArmada,Ernest Cline,,read\n"
        up = client.post(
            "/api/import-lists/csv",
            data={"name": "Export", "shelf": "to-read", "want_audiobook": "true"},
            files={"file": ("goodreads_library_export.csv", csv_text, "text/csv")},
        )
        assert up.status_code == 201, up.text
        assert up.json()["counts"] == {"pending": 1}
        items = client.get(f"/api/import-lists/{up.json()['id']}/items").json()
        assert [i["title"] for i in items] == ["Dune"]

        lists = client.get("/api/import-lists").json()
        assert {x["name"] for x in lists} == {"My shelf", "Export"}
        assert client.patch(f"/api/import-lists/{body['id']}", json={"enabled": False}).json()["enabled"] is False
        assert client.delete(f"/api/import-lists/{body['id']}").json() == {"deleted": True}
        assert client.get(f"/api/import-lists/{body['id']}/items").status_code == 404

        trend = client.post("/api/import-lists", json={"name": "Hot", "kind": "openlibrary_trending"})
        assert trend.status_code == 201 and trend.json()["shelf"] == "weekly"
        hc = client.post("/api/import-lists", json={"name": "HC", "kind": "hardcover_trending", "shelf": "one_year"})
        assert hc.status_code == 201 and hc.json()["shelf"] == "one_year"
        assert client.post(
            "/api/import-lists", json={"name": "x", "kind": "hardcover_trending", "shelf": "daily"}
        ).status_code == 400
        assert client.patch(f"/api/import-lists/{trend.json()['id']}", json={"shelf": "week"}).status_code == 400
        assert client.patch(f"/api/import-lists/{trend.json()['id']}", json={"shelf": "daily"}).json()["shelf"] == "daily"

        settings_view = client.get("/api/settings").json()
        assert "nyt_api_key_set" not in settings_view
        assert settings_view["interval_bounds"]["lists"]["default"] == 12 * 3600


def test_closed_source_lists_are_paused_with_a_note():
    """The New York Times closed its Books API: an old NYT list is paused with
    a note, keeps its books, can't be resumed or checked, and its key goes."""
    from bindarr.models import Setting

    with SessionLocal() as s:
        lst = ImportList(name="NYT fiction", kind="nyt", source="hardcover-fiction", enabled=True)
        s.add(lst)
        s.flush()
        s.add(ImportListItem(list_id=lst.id, item_key="nyt:1", title="The Women", status="added"))
        s.add(Setting(key="nyt_api_key", value="old"))
        s.commit()
        list_id = lst.id

    with TestClient(app) as client:
        assert client.post(
            "/api/import-lists", json={"name": "x", "kind": "nyt", "source": "hardcover-fiction"}
        ).status_code == 400
        with SessionLocal() as s:
            assert svc.retire_closed_sources(s) in (0, 1)  # start-up may have done it already
        row = next(x for x in client.get("/api/import-lists").json() if x["id"] == list_id)
        assert row["enabled"] is False and row["retired"] is True
        assert row["last_error"] == svc.RETIRED["nyt"]
        assert row["counts"] == {"added": 1}

        resume = client.patch(f"/api/import-lists/{list_id}", json={"enabled": True})
        assert resume.status_code == 409
        assert client.patch(f"/api/import-lists/{list_id}", json={"name": "Old NYT"}).status_code == 200

        check = client.post(f"/api/import-lists/{list_id}/sync", json={}).json()
        assert check["error"] == svc.RETIRED["nyt"] and check["new"] == 0

        put = client.put("/api/settings", json={"nyt_api_key": "new"})
        assert put.status_code in (200, 400, 422)
        with SessionLocal() as s:
            assert s.get(Setting, "nyt_api_key") is None
            assert s.get(ImportList, list_id).enabled is False

        assert client.delete(f"/api/import-lists/{list_id}").json() == {"deleted": True}
