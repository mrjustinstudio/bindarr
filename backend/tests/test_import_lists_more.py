"""Reading lists from Hardcover lists, Open Library lists, RSS/Atom feeds,
custom JSON and another Bindarr. Every source is a fake (MockTransport)."""

from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from bindarr import runtime_config
from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.main import app
from bindarr.models import ImportList
from bindarr.services import import_lists as svc

KEY = "other-bindarr-key"
_REAL = httpx.AsyncClient


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def _fake_web(monkeypatch, handler):
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: _REAL(transport=httpx.MockTransport(handler), **kw))


# -- parsing ------------------------------------------------------------------


def test_hardcover_list_ref():
    assert svc.hardcover_list_ref("https://hardcover.app/@reader_1/lists/sci-fi-picks/") == ("reader_1", "sci-fi-picks")
    assert svc.hardcover_list_ref("1234") == (None, "1234")
    with pytest.raises(svc.ListSourceError):
        svc.hardcover_list_ref('https://hardcover.app/@x/lists/a"}')
    with pytest.raises(svc.ListSourceError):
        svc.hardcover_list_ref("my list")


def test_openlibrary_list_path():
    assert svc.openlibrary_list_path("https://openlibrary.org/people/jo/lists/OL12L/Summer") == "/people/jo/lists/OL12L"
    with pytest.raises(svc.ListSourceError):
        svc.openlibrary_list_path("https://openlibrary.org/people/jo")


def test_parse_openlibrary_seeds_keeps_works_and_editions():
    entries = svc.parse_openlibrary_seeds({"entries": [
        {"url": "/works/OL1W", "title": "Dune", "type": "work"},
        {"url": "/books/OL2M", "title": "Emma", "type": {"key": "/type/edition"}},
        {"url": "/authors/OL3A", "title": "Frank Herbert", "type": "author"},
        {"url": "/subjects/sf", "title": "Science fiction", "type": "subject"},
        {"url": "/works/OL1W", "title": "Dune", "type": "work"},
    ]})
    assert [(e.key, e.title) for e in entries] == [("ol:/works/OL1W", "Dune"), ("ol:/books/OL2M", "Emma")]


def test_parse_book_feed_rss_and_atom():
    rss = """<?xml version="1.0"?><rss xmlns:dc="http://purl.org/dc/elements/1.1/"><channel>
      <item><title>Dune</title><dc:creator>Frank Herbert</dc:creator>
        <description>&lt;p&gt;ISBN 978-0-441-17271-9&lt;/p&gt;</description></item>
      <item><title>Piranesi by Susanna Clarke</title><guid>g2</guid></item>
      <item><title>Emma</title><author>editor@example.com (Jane Austen)</author></item>
      <item><title></title></item>
    </channel></rss>"""
    got = svc.parse_book_feed(rss)
    assert [(e.title, e.author, e.isbn13) for e in got] == [
        ("Dune", "Frank Herbert", "9780441172719"),
        ("Piranesi", "Susanna Clarke", None),
        ("Emma", "Jane Austen", None),
    ]
    assert got[0].key == "rss:9780441172719" and got[1].key == "rss:g2"

    atom = """<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Circe</title>
      <author><name>Madeline Miller</name></author><id>urn:1</id></entry></feed>"""
    assert [(e.title, e.author) for e in svc.parse_book_feed(atom)] == [("Circe", "Madeline Miller")]
    with pytest.raises(svc.ListSourceError):
        svc.parse_book_feed("<html>not a feed")


def test_parse_custom_json_is_forgiving():
    got = svc.parse_custom_json({"books": [
        {"title": "Dune", "authorName": "Frank Herbert", "isbn": "0441172717"},
        {"title": "Circe", "authors": [{"name": "Madeline Miller"}]},
        {"title": "Emma", "author_name": "Jane Austen", "isbn13": "978-0-14-143958-7"},
        {"author": "nobody"},
        "junk",
    ]})
    assert [(e.title, e.author, e.isbn13) for e in got] == [
        ("Dune", "Frank Herbert", "9780441172719"),
        ("Circe", "Madeline Miller", None),
        ("Emma", "Jane Austen", "9780141439587"),
    ]
    with pytest.raises(svc.ListSourceError):
        svc.parse_custom_json({"books": "nope"})


# -- fetching -----------------------------------------------------------------


async def test_hardcover_list_fetch_by_link(monkeypatch):
    runtime_config.set_("hardcover_api_key", "tok")
    asked = []

    def handler(request):
        asked.append(json.loads(request.content)["query"])
        return httpx.Response(200, json={"data": {"lists": [{"list_books": [
            {"book": {"id": 7, "title": "Armada", "contributions": [{"author": {"name": "Ernest Cline"}}],
                      "default_ebook_edition": {"isbn_13": "9780804137256"}}},
        ]}]}})

    _fake_web(monkeypatch, handler)
    lst = ImportList(name="t", kind="hardcover_list", source="https://hardcover.app/@me/lists/picks")
    entries = await svc.fetch_entries(lst)
    assert 'slug: {_eq: "picks"}' in asked[0] and 'username: {_eq: "me"}' in asked[0]
    assert [(e.key, e.title, e.author, e.isbn13) for e in entries] == [
        ("hc:7", "Armada", "Ernest Cline", "9780804137256"),
    ]


async def test_hardcover_list_missing_says_so(monkeypatch):
    runtime_config.set_("hardcover_api_key", "tok")
    _fake_web(monkeypatch, lambda r: httpx.Response(200, json={"data": {"lists": []}}))
    with pytest.raises(svc.ListSourceError, match="no such list"):
        await svc.fetch_entries(ImportList(name="t", kind="hardcover_list", source="99"))


async def test_openlibrary_list_fetch(monkeypatch):
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, json={"entries": [{"url": "/works/OL1W", "title": "Dune", "type": "work"}]})

    _fake_web(monkeypatch, handler)
    lst = ImportList(name="t", kind="openlibrary_list", source="https://openlibrary.org/people/jo/lists/OL12L")
    entries = await svc.fetch_entries(lst)
    assert seen == ["https://openlibrary.org/people/jo/lists/OL12L/seeds.json?limit=1000"]
    assert [e.title for e in entries] == ["Dune"]


async def test_rss_and_json_fetch(monkeypatch):
    def handler(request):
        if request.url.path.endswith(".rss"):
            return httpx.Response(200, text="<rss><channel><item><title>Dune by Frank Herbert</title></item></channel></rss>")
        if request.url.path.endswith(".json"):
            return httpx.Response(200, json=[{"title": "Circe", "author": "Madeline Miller"}])
        return httpx.Response(200, text="<html>")

    _fake_web(monkeypatch, handler)
    rss = await svc.fetch_entries(ImportList(name="t", kind="rss", source="https://feeds.test/b.rss"))
    assert [(e.title, e.author) for e in rss] == [("Dune", "Frank Herbert")]
    js = await svc.fetch_entries(ImportList(name="t", kind="json", source="https://feeds.test/b.json"))
    assert [(e.title, e.author) for e in js] == [("Circe", "Madeline Miller")]
    with pytest.raises(svc.ListSourceError, match="JSON"):
        await svc.fetch_entries(ImportList(name="t", kind="json", source="https://feeds.test/page"))


async def test_another_bindarr_fetch_sends_the_key(monkeypatch):
    seen = []

    def handler(request):
        seen.append((request.url.path, request.headers.get("x-api-key")))
        if request.headers.get("x-api-key") != KEY:
            return httpx.Response(401)
        return httpx.Response(200, json=[
            {"id": 3, "title": "Dune", "author": "Frank Herbert", "isbn13": "9780441172719"},
            {"id": 4, "title": "Circe", "author": "Madeline Miller", "isbn13": None},
        ])

    _fake_web(monkeypatch, handler)
    lst = ImportList(name="t", kind="bindarr", source="http://other.test:8000/", shelf="audiobooks", api_key=KEY)
    entries = await svc.fetch_entries(lst)
    assert seen == [("/api/audiobooks", KEY)]
    assert [(e.key, e.author) for e in entries] == [("bd:9780441172719", "Frank Herbert"), ("bd:4", "Madeline Miller")]

    lst.api_key = "wrong"
    with pytest.raises(svc.ListSourceError, match="refused"):
        await svc.fetch_entries(lst)


# -- API ----------------------------------------------------------------------


def test_create_validates_sources_and_keeps_the_key_write_only():
    with TestClient(app) as http:
        bad = [
            {"kind": "rss", "source": "feeds.test/b.rss"},
            {"kind": "json", "source": ""},
            {"kind": "hardcover_list", "source": "picks"},
            {"kind": "openlibrary_list", "source": "https://openlibrary.org/people/jo"},
            {"kind": "bindarr", "source": "http://other.test", "shelf": "comics"},
        ]
        for body in bad:
            r = http.post("/api/import-lists", json={"name": "x", **body})
            assert r.status_code == 400, body

        r = http.post("/api/import-lists", json={
            "name": "Friend", "kind": "bindarr", "source": "http://other.test:8000", "api_key": KEY,
        })
        assert r.status_code == 201, r.text
        assert KEY not in r.text
        made = r.json()
        assert made["api_key_set"] is True and made["shelf"] == "wanted"
        assert KEY not in http.get("/api/import-lists").text
        with SessionLocal() as s:
            assert s.get(ImportList, made["id"]).api_key == KEY

        r = http.patch(f"/api/import-lists/{made['id']}", json={"api_key": ""})
        assert r.json()["api_key_set"] is False

        r = http.post("/api/import-lists", json={
            "name": "Feed", "kind": "rss", "source": "https://feeds.test/b.rss", "api_key": KEY,
        })
        assert r.status_code == 201 and r.json()["api_key_set"] is False
