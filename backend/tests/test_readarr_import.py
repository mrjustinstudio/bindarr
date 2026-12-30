"""Moving over from Readarr: read through its API (a fake, MockTransport) or
from a copy of readarr.db (made up here with the columns of Readarr's own
schema), preview without saving, then bring authors, books, files in place,
a quality profile and root folders. Nothing searches by itself. Made-up data
only; no real Readarr is contacted."""

from __future__ import annotations

import json
import logging
import sqlite3

import httpx
import pytest
from fastapi.testclient import TestClient

from bindarr import db
from bindarr.config import settings
from bindarr.db import Base, engine
from bindarr.main import app
from bindarr.models import Author, Book, Edition, LibraryFolder, MediaFormat
from bindarr.services import backup, grab_sweep, quality
from bindarr.services import library_folders as lf
from bindarr.services import readarr_import as ri

KEY = "made-up-readarr-key-123"


@pytest.fixture
def world(tmp_path, monkeypatch):
    main = tmp_path / "library"
    main.mkdir()
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(settings.__class__, "library_dir", property(lambda self: main))
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    monkeypatch.setattr(ri, "SYNC", True)
    backups = []
    monkeypatch.setattr(backup, "run_backup", lambda reason="manual": backups.append(reason) or {"filename": "b.db"})
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    ri._snapshot, ri._last_plan, ri._state = None, None, ri.State()
    # Readarr's books, as Readarr (in another container) sees them: /books/...
    nas = tmp_path / "nas"
    (nas / "Ada Quill").mkdir(parents=True)
    (nas / "Ada Quill" / "Salt.epub").write_bytes(b"e")
    (nas / "Bo Reed").mkdir()
    with db.SessionLocal() as s:
        lf.ensure_main(s)
        a = Author(name="Bo Reed", monitored=True)
        s.add(a)
        s.flush()
        s.add(Book(title="Lantern", author_id=a.id, want_ebook=False, want_audiobook=True, monitored=True))
        s.commit()
    yield {"nas": nas, "backups": backups, "tmp": tmp_path}
    Base.metadata.drop_all(engine)


# What a Readarr holding ebooks answers (field names from its openapi.json).
AUTHORS = [
    {"id": 1, "authorName": "Ada Quill", "monitored": True, "monitorNewItems": "new",
     "path": "/books/Ada Quill", "tags": [7]},
    {"id": 2, "authorName": "Bo Reed", "monitored": False, "monitorNewItems": "all",
     "path": "/books/Bo Reed", "tags": []},
]
BOOKS = [
    {"id": 10, "authorId": 1, "title": "Salt", "monitored": True, "releaseDate": "2019-04-02T00:00:00Z",
     "editions": [{"isbn13": "9780000000019", "monitored": True}]},
    {"id": 11, "authorId": 1, "title": "Tides", "monitored": True, "releaseDate": "2021-01-01T00:00:00Z",
     "editions": []},
    {"id": 12, "authorId": 2, "title": "Lantern", "monitored": True, "editions": []},
    {"id": 13, "authorId": 1, "title": "", "monitored": False, "editions": []},
]
FILES = {
    1: [{"bookId": 10, "path": "/books/Ada Quill/Salt.epub", "size": 1,
         "quality": {"quality": {"id": 3, "name": "EPUB"}}},
        {"bookId": 11, "path": "/books/Ada Quill/Tides.epub", "size": 1,
         "quality": {"quality": {"id": 3, "name": "EPUB"}}}],
    2: [],
}
# Worst first, as Readarr keeps them; the cutoff is EPUB (id 3).
PROFILE_ITEMS = [
    {"quality": {"id": 0, "name": "Unknown Text"}, "allowed": False, "items": []},
    {"quality": {"id": 1, "name": "PDF"}, "allowed": True, "items": []},
    {"quality": {"id": 2, "name": "MOBI"}, "allowed": True, "items": []},
    {"quality": {"id": 3, "name": "EPUB"}, "allowed": True, "items": []},
    {"quality": {"id": 4, "name": "AZW3"}, "allowed": False, "items": []},
]


def fake_readarr(monkeypatch, seen: list):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.headers.get("X-Api-Key") != KEY:
            return httpx.Response(401)
        path = request.url.path
        if path == "/api/v1/system/status":
            return httpx.Response(200, json={"appName": "Readarr", "version": "0.4.18.2805"})
        if path == "/api/v1/author":
            return httpx.Response(200, json=AUTHORS)
        if path == "/api/v1/book":
            return httpx.Response(200, json=BOOKS)
        if path == "/api/v1/tag":
            return httpx.Response(200, json=[{"id": 7, "label": "fantasy"}])
        if path == "/api/v1/qualityprofile":
            return httpx.Response(200, json=[{"id": 1, "name": "eBook", "cutoff": 3, "items": PROFILE_ITEMS}])
        if path == "/api/v1/rootfolder":
            return httpx.Response(200, json=[{"path": "/books", "name": "Books", "isCalibreLibrary": False}])
        if path == "/api/v1/bookfile":
            return httpx.Response(200, json=FILES[int(request.url.params["authorId"])])
        return httpx.Response(404)

    real = httpx.Client
    monkeypatch.setattr(ri.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))


def swap(world, **kw):
    return ri.Options(kind="ebook", path_from="/books", path_to=str(world["nas"]), **kw)


def test_reads_readarr_through_its_api_without_keeping_the_key(world, monkeypatch, caplog):
    seen = []
    fake_readarr(monkeypatch, seen)
    caplog.set_level(logging.DEBUG)
    snap = ri.from_api("readarr.example.test:8787", KEY)
    assert snap.version == "0.4.18.2805"
    assert [a.name for a in snap.authors] == ["Ada Quill", "Bo Reed"]
    assert snap.authors[0].tags == ["fantasy"]
    salt = next(b for b in snap.books if b.title == "Salt")
    assert salt.isbn13 == "9780000000019" and salt.files[0].quality == "EPUB"
    assert snap.profiles[0].order == ["EPUB", "MOBI", "PDF"] and snap.profiles[0].cutoff == "EPUB"
    assert snap.guess_kind() == "ebook"
    assert all(r.method == "GET" for r in seen)  # only reads
    assert all("apikey" not in str(r.url) for r in seen)
    assert KEY not in caplog.text


def test_a_wrong_key_says_so(world, monkeypatch):
    fake_readarr(monkeypatch, [])
    with pytest.raises(ri.ReadarrError, match="refused the API key"):
        ri.from_api("http://readarr.example.test", "wrong")


def test_preview_saves_nothing(world, monkeypatch):
    fake_readarr(monkeypatch, [])
    snap = ri.from_api("http://readarr.example.test", KEY)
    with db.SessionLocal() as s:
        plan = ri.run(s, snap, swap(world), save=False)
        s.rollback()
    assert (plan.authors_new, plan.authors_matched) == (1, 1)
    assert plan.books_new == 2 and plan.books_matched == 1 and plan.books_gain_format == 1
    assert plan.files_recorded == 1  # Tides.epub isn't on the NAS
    whys = {(x["what"], x["name"]): x["why"] for x in plan.left_out}
    assert "can't see this file" in whys[("File", "/books/Ada Quill/Tides.epub")]
    assert "fantasy" in whys[("Tags", "Ada Quill")]
    assert ("Book", "Readarr book 13") in whys
    with db.SessionLocal() as s:
        assert s.query(Author).count() == 1 and s.query(Book).count() == 1
        assert s.query(LibraryFolder).count() == 1


def test_import_brings_books_in_place_and_nothing_searches(world, monkeypatch):
    fake_readarr(monkeypatch, [])
    snap = ri.from_api("http://readarr.example.test", KEY)
    with db.SessionLocal() as s:
        plan = ri.run(s, snap, swap(world, profile_id=1), save=True)
        s.commit()
    ri.save_profile(plan)
    with db.SessionLocal() as s:
        ada = s.query(Author).filter_by(name="Ada Quill").one()
        assert ada.monitored and ada.monitor_new == "future" and ada.search_hold == "readarr"
        salt = s.query(Book).filter_by(title="Salt").one()
        assert salt.monitored and salt.want_ebook and salt.isbn13 == "9780000000019"
        assert salt.published_date.isoformat() == "2019-04-02"
        ed = s.query(Edition).filter_by(book_id=salt.id).one()
        assert ed.file_path == str(world["nas"] / "Ada Quill" / "Salt.epub") and ed.format == MediaFormat.EBOOK
        assert ed.source == "Readarr" and ed.quality == "epub"
        # A book already in Bindarr gains the format; Bo Reed stays as he was.
        lantern = s.query(Book).filter_by(title="Lantern").one()
        assert lantern.want_ebook and lantern.want_audiobook
        assert s.query(Author).filter_by(name="Bo Reed").one().monitored is True
        # Readarr's root folder (seen through the swap) is a library folder now.
        assert s.query(LibraryFolder).filter_by(path=str(world["nas"])).count() == 1
    assert (world["nas"] / "Ada Quill" / "Salt.epub").read_bytes() == b"e"  # untouched
    prof = quality.get_profile("ebook")
    assert prof.format_order == ["epub", "mobi", "pdf"] and prof.cutoff == "epub"
    # Nothing searches: held books aren't grab targets until released.
    targets = {b for b, _, _ in grab_sweep._eligible_targets(50)}
    with db.SessionLocal() as s:
        tides = s.query(Book).filter_by(title="Tides").one().id
        assert tides not in targets
        assert ri.release_hold(s) == 3
        s.commit()
    assert tides in {b for b, _, _ in grab_sweep._eligible_targets(50)}


def test_running_it_twice_makes_no_doubles(world, monkeypatch):
    fake_readarr(monkeypatch, [])
    snap = ri.from_api("http://readarr.example.test", KEY)
    for _ in range(2):
        with db.SessionLocal() as s:
            plan = ri.run(s, snap, swap(world), save=True)
            s.commit()
    assert plan.authors_new == 0 and plan.books_new == 0 and plan.files_recorded == 0 and plan.files_known == 1
    with db.SessionLocal() as s:
        assert s.query(Author).count() == 2 and s.query(Book).count() == 3 and s.query(Edition).count() == 1
        assert s.query(LibraryFolder).count() == 2


def test_without_a_hold_searches_are_allowed(world, monkeypatch):
    fake_readarr(monkeypatch, [])
    snap = ri.from_api("http://readarr.example.test", KEY)
    with db.SessionLocal() as s:
        ri.run(s, snap, swap(world, hold_searches=False), save=True)
        s.commit()
        assert s.query(Book).filter(Book.search_hold.isnot(None)).count() == 0


def make_readarr_db(path, nas):
    """A readarr.db with the tables and columns of Readarr's own schema
    (Datastore/Migration/001_initial_setup.cs), filled with made-up rows."""
    c = sqlite3.connect(path)
    c.executescript("""
    CREATE TABLE AuthorMetadata (Id INTEGER PRIMARY KEY, ForeignAuthorId TEXT, Name TEXT);
    CREATE TABLE Authors (Id INTEGER PRIMARY KEY, CleanName TEXT, Path TEXT, Monitored INTEGER,
        QualityProfileId INTEGER, Tags TEXT, AuthorMetadataId INTEGER, MetadataProfileId INTEGER);
    CREATE TABLE Books (Id INTEGER PRIMARY KEY, AuthorMetadataId INTEGER, ForeignBookId TEXT,
        TitleSlug TEXT, Title TEXT, ReleaseDate TEXT, Monitored INTEGER, AnyEditionOk INTEGER);
    CREATE TABLE Editions (Id INTEGER PRIMARY KEY, BookId INTEGER, ForeignEditionId TEXT, Isbn13 TEXT,
        Asin TEXT, Title TEXT, Monitored INTEGER);
    CREATE TABLE BookFiles (Id INTEGER PRIMARY KEY, EditionId INTEGER, Quality TEXT, Size INTEGER,
        Path TEXT NOT NULL);
    CREATE TABLE QualityProfiles (Id INTEGER PRIMARY KEY, Name TEXT, Cutoff INTEGER, Items TEXT,
        UpgradeAllowed INTEGER);
    CREATE TABLE RootFolders (Id INTEGER PRIMARY KEY, Path TEXT, Name TEXT, IsCalibreLibrary INTEGER);
    CREATE TABLE Tags (Id INTEGER PRIMARY KEY, Label TEXT);
    """)
    c.execute("INSERT INTO Tags VALUES (7, 'fantasy')")
    c.execute("INSERT INTO AuthorMetadata VALUES (101, 'gr1', 'Ada Quill')")
    c.execute("INSERT INTO Authors VALUES (1, 'adaquill', '/books/Ada Quill', 1, 1, '[7]', 101, 1)")
    c.execute("INSERT INTO Books VALUES (10, 101, 'gb10', 'salt', 'Salt', '2019-04-02 00:00:00Z', 1, 1)")
    c.execute("INSERT INTO Editions VALUES (500, 10, 'ge500', '9780000000019', NULL, 'Salt', 1)")
    c.execute("INSERT INTO BookFiles VALUES (1, 500, ?, 1, '/books/Ada Quill/Salt.epub')",
              (json.dumps({"quality": 3, "revision": {"version": 1}}),))
    c.execute("INSERT INTO QualityProfiles VALUES (1, 'eBook', 3, ?, 1)", (json.dumps(
        [{"quality": 1, "allowed": True, "items": []}, {"quality": 3, "allowed": True, "items": []}]),))
    c.execute("INSERT INTO RootFolders VALUES (1, '/books', 'Books', 0)")
    c.commit()
    c.close()


def test_reads_a_copy_of_readarr_db(world):
    path = world["tmp"] / "readarr.db"
    make_readarr_db(path, world["nas"])
    before = path.read_bytes()
    snap = ri.from_db(path)
    assert path.read_bytes() == before  # opened read only
    assert snap.authors[0].name == "Ada Quill" and snap.authors[0].tags == ["fantasy"]
    salt = snap.books[0]
    assert salt.author_rid == 1 and salt.isbn13 == "9780000000019"
    assert salt.files[0].quality == "EPUB" and salt.files[0].path == "/books/Ada Quill/Salt.epub"
    assert snap.profiles[0].order == ["EPUB", "PDF"] and snap.profiles[0].cutoff == "EPUB"
    with db.SessionLocal() as s:
        plan = ri.run(s, snap, swap(world), save=True)
        s.commit()
    assert plan.files_recorded == 1 and plan.books_new == 1


def test_a_file_that_is_not_readarr_db_is_refused(world):
    bad = world["tmp"] / "x.db"
    sqlite3.connect(bad).execute("CREATE TABLE other (id INTEGER)").connection.commit()
    with pytest.raises(ri.ReadarrError, match="isn't a Readarr database"):
        ri.from_db(bad)


def test_the_api_reads_previews_confirms_and_lists_what_was_left_out(world, monkeypatch):
    fake_readarr(monkeypatch, [])
    with TestClient(app) as c:
        r = c.post("/api/moving-over/readarr/connect", json={"url": "http://readarr.example.test", "api_key": KEY})
        assert r.status_code == 202
        state = c.get("/api/moving-over/readarr").json()
        assert state["phase"] == "ready" and state["kind_guess"] == "ebook"
        assert state["found"] == {"authors": 2, "books": 4, "files": 2, "folders": 1, "profiles": 1}
        assert KEY not in json.dumps(state)
        opts = {"kind": "ebook", "path_from": "/books", "path_to": str(world["nas"])}
        assert c.post("/api/moving-over/readarr/preview", json=opts).json()["plan"]["files_recorded"] == 1
        assert "before-readarr-import" not in world["backups"]
        r = c.post("/api/moving-over/readarr/confirm", json=opts)
        assert r.status_code == 202
        state = c.get("/api/moving-over/readarr").json()
        assert state["phase"] == "done" and state["held"] == 3 == state["plan"]["held"]
        assert "before-readarr-import" in world["backups"]
        csv_text = c.get("/api/moving-over/readarr/left-out.csv").text
        assert csv_text.startswith("What,Name,Why") and "Tides.epub" in csv_text
        assert c.post("/api/moving-over/readarr/release-hold").json() == {"released": 3}
        events = [e["action"] for e in c.get("/api/system/events").json()["events"]]
        assert "moved books over from" in events


def test_a_readarr_db_upload(world):
    path = world["tmp"] / "readarr.db"
    make_readarr_db(path, world["nas"])
    with TestClient(app) as c:
        r = c.post("/api/moving-over/readarr/file", files={"file": ("readarr.db", path.read_bytes())})
        assert r.status_code == 202
        assert c.get("/api/moving-over/readarr").json()["found"]["books"] == 1
        bad = c.post("/api/moving-over/readarr/file", files={"file": ("x.db", b"not sqlite")})
        assert bad.status_code == 400
    assert not list(ri.upload_dir().glob("readarr-*"))  # upload removed after reading


# ---- the hold covers every way a search starts ----------------------------------------

def _imported(world, monkeypatch):
    """Bring the fake Readarr over (held), and catch what searches would run."""
    fake_readarr(monkeypatch, [])
    snap = ri.from_api("http://readarr.example.test", KEY)
    with db.SessionLocal() as s:
        ri.run(s, snap, swap(world), save=True)
        s.commit()
        ids = {b.title: b.id for b in s.query(Book)}
    searched: list[int] = []

    async def fake_run(targets):
        searched.extend(b for b, _, _ in targets)
        return {"grabbed": 0}

    monkeypatch.setattr(grab_sweep, "_run_targets", fake_run)
    return ids, searched


def test_the_scheduled_search_skips_waiting_books(world, monkeypatch):
    """The scheduled search (Bindarr's only automatic search: it also finds new
    releases, as Bindarr has no separate RSS check)."""
    import asyncio

    ids, searched = _imported(world, monkeypatch)
    asyncio.run(grab_sweep.grab_sweep_once(50))
    assert ids["Tides"] not in searched and ids["Salt"] not in searched


def test_search_all_and_a_selection_skip_waiting_books(world, monkeypatch):
    ids, searched = _imported(world, monkeypatch)
    with TestClient(app) as c:
        r = c.post("/api/wanted/bulk/search", json={"book_ids": list(ids.values())}).json()
        assert r["held"] >= 2
        c.post("/api/wanted/bulk/search?background=true", json={"book_ids": [ids["Tides"], ids["Lantern"]]})
    assert ids["Tides"] not in searched


def test_one_book_searched_by_hand_still_runs(world, monkeypatch):
    ids, searched = _imported(world, monkeypatch)
    with TestClient(app) as c:
        c.post("/api/wanted/bulk/search", json={"book_ids": [ids["Tides"]]})
    assert searched == [ids["Tides"]]


def test_a_series_search_skips_waiting_books(world, monkeypatch):
    """Magazines' and manga's "search the series" go through grab_for_books
    with the hold respected."""
    import asyncio

    ids, searched = _imported(world, monkeypatch)
    asyncio.run(grab_sweep.grab_for_books([ids["Tides"], ids["Salt"]]))
    assert searched == []


def test_books_found_later_for_a_brought_over_author_wait_too(world, monkeypatch):
    """Readarr's "monitor new books" became the author's monitor_new; what
    discovery adds for them waits as well, until Start searching."""
    import asyncio

    from bindarr.metadata import BookCandidate
    from bindarr.services import discovery

    ids, searched = _imported(world, monkeypatch)

    async def works(name):
        return [BookCandidate(provider="google_books", foreign_id="new1", title="Brine", authors=[name],
                              published_date="2099-01-01")]

    monkeypatch.setattr(discovery, "find_author_works", works)
    with db.SessionLocal() as s:
        ada = s.query(Author).filter_by(name="Ada Quill").one()
        added = asyncio.run(discovery.refresh_author_books(s, ada))
        assert [b.title for b in added] == ["Brine"]
        brine = s.query(Book).filter_by(title="Brine").one()
        assert brine.monitored and brine.search_hold == "readarr"
        brine_id = brine.id
    asyncio.run(grab_sweep.grab_sweep_once(50))
    assert brine_id not in searched
    with db.SessionLocal() as s:
        ri.release_hold(s)
        s.commit()
        assert s.query(Author).filter_by(name="Ada Quill").one().search_hold is None
    asyncio.run(grab_sweep.grab_sweep_once(50))
    assert brine_id in searched


# ---- two Readarrs, ebooks then audiobooks ---------------------------------------------

def test_an_ebook_readarr_then_an_audiobook_readarr(world, monkeypatch):
    fake_readarr(monkeypatch, [])
    snap = ri.from_api("http://readarr.example.test", KEY)
    with db.SessionLocal() as s:
        ri.run(s, snap, swap(world), save=True)
        s.commit()
    # The second Readarr has the same authors and books, with audiobooks.
    (world["nas"] / "Ada Quill" / "Salt").mkdir()
    (world["nas"] / "Ada Quill" / "Salt" / "01.m4b").write_bytes(b"a")
    for b in snap.books:
        for f in b.files:
            f.path, f.quality = "/books/Ada Quill/Salt", "M4B"
    with db.SessionLocal() as s:
        plan = ri.run(s, snap, ri.Options(kind="audiobook", path_from="/books", path_to=str(world["nas"])), save=True)
        s.commit()
    assert plan.authors_new == 0 and plan.books_new == 0
    with db.SessionLocal() as s:
        assert s.query(Author).count() == 2 and s.query(Book).count() == 3
        salt = s.query(Book).filter_by(title="Salt").one()
        assert salt.want_ebook and salt.want_audiobook
        assert sorted(e.format.value for e in salt.editions) == ["audiobook", "ebook"]


# ---- keys and the uploaded copy -------------------------------------------------------

def test_the_key_stays_out_of_errors_logs_and_the_list(world, monkeypatch, caplog):
    fake_readarr(monkeypatch, [])
    caplog.set_level(logging.DEBUG)
    with TestClient(app) as c:
        # A key pasted into the address too, as some people do.
        bad = c.post("/api/moving-over/readarr/connect",
                     json={"url": f"http://user:{KEY}@readarr.example.test/?apikey={KEY}", "api_key": "wrong"})
        state = c.get("/api/moving-over/readarr").json()
        assert state["phase"] == "error" and "refused the API key" in state["error"]
        c.post("/api/moving-over/readarr/reset")
        c.post("/api/moving-over/readarr/connect", json={"url": "http://readarr.example.test", "api_key": KEY})
        c.post("/api/moving-over/readarr/confirm", json={"kind": "ebook"})
        everything = (bad.text + json.dumps(c.get("/api/moving-over/readarr").json())
                      + c.get("/api/moving-over/readarr/left-out.csv").text)
    assert KEY not in everything and KEY not in caplog.text
    assert ri.clean_address(f"https://u:{KEY}@host:8787/readarr/?apikey={KEY}#x") == "https://host:8787/readarr"


def test_only_admins_reach_moving_over(world):
    from bindarr import users

    assert not users.allowed("user", "GET", "/api/moving-over/readarr")
    assert not users.allowed("user", "POST", "/api/moving-over/readarr/connect")
    assert not users.allowed("user", "POST", "/api/moving-over/readarr/file")


def test_the_uploaded_copy_never_outlives_the_run(world):
    path = world["tmp"] / "readarr.db"
    make_readarr_db(path, world["nas"])
    up = ri.upload_dir()
    with TestClient(app) as c:
        c.post("/api/moving-over/readarr/file", files={"file": ("readarr.db", path.read_bytes())})
        assert not list(up.glob("readarr-*"))  # deleted once read
        # Too big, or not SQLite: refused, and nothing is left behind.
        assert c.post("/api/moving-over/readarr/file", files={"file": ("x.db", b"not sqlite")}).status_code == 400
    assert not list(up.glob("readarr-*"))
    # Left over from a stop between upload and reading: gone on Cancel and at start-up.
    (up / "readarr-left.db").write_bytes(b"x")
    ri.reset()
    assert not list(up.glob("readarr-*"))
    (up / "readarr-left.db").write_bytes(b"x")
    with TestClient(app):
        pass
    assert not list(up.glob("readarr-*"))
    # The folder isn't part of a backup (backups copy the database only).
    assert up.parent.parent == settings.data_dir and up.name == "moving-over"


def test_an_upload_over_the_limit_is_refused(world, monkeypatch):
    path = world["tmp"] / "readarr.db"
    make_readarr_db(path, world["nas"])
    monkeypatch.setattr(ri, "MAX_UPLOAD", 1024)
    with TestClient(app) as c:
        r = c.post("/api/moving-over/readarr/file", files={"file": ("readarr.db", path.read_bytes() + b"\0" * 4096)})
    assert r.status_code == 413
    assert not list(ri.upload_dir().glob("readarr-*"))


def test_reading_readarr_db_leaves_its_secrets_alone(world):
    """readarr.db keeps Readarr's API key (Config), users and download client
    passwords; none of those tables is read, and RootFolders' Calibre login isn't."""
    path = world["tmp"] / "readarr.db"
    make_readarr_db(path, world["nas"])
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE Config (Id INTEGER PRIMARY KEY, Key TEXT, Value TEXT)")
    c.execute("INSERT INTO Config VALUES (1, 'apikey', ?)", (KEY,))
    c.execute("ALTER TABLE RootFolders ADD COLUMN CalibreSettings TEXT")
    c.execute("UPDATE RootFolders SET CalibreSettings = ?", (json.dumps({"password": KEY}),))
    c.commit()
    c.close()
    queries: list[str] = []
    real = sqlite3.connect

    def spy(*a, **kw):
        con = real(*a, **kw)
        con.set_trace_callback(queries.append)
        return con

    import unittest.mock as um

    with um.patch.object(ri.sqlite3, "connect", spy):
        snap = ri.from_db(path)
    assert snap.authors
    text = " ".join(queries)
    assert "Config" not in text and "Users" not in text and "DownloadClients" not in text
    assert "CalibreSettings" not in text and "SELECT *" not in text


def test_left_out_csv_never_runs_as_a_formula():
    """Names come from someone else's database: a cell a spreadsheet would
    run gets a ' in front."""
    from bindarr.services import readarr_import as ri

    plan = ri.Plan()
    plan.left_out = [{"what": "book", "name": '=HYPERLINK("http://x","y")', "why": "+1"},
                     {"what": "book", "name": "@SUM(A1)", "why": "-2"},
                     {"what": "book", "name": "Plain title", "why": "fine"}]
    text = ri.left_out_csv(plan)
    assert "'=HYPERLINK" in text and "'+1" in text and "'@SUM" in text and "'-2" in text
    assert "Plain title" in text and "'Plain" not in text


def test_readarr_waits_while_another_move_over_runs(monkeypatch):
    from bindarr.services import readarr_import as ri
    from bindarr.services.moving_over import jobs

    monkeypatch.setattr(jobs, "busy", lambda: True)
    with pytest.raises(ri.ReadarrError):
        ri.start_read(lambda progress: None)


def test_recycle_log_never_runs_as_a_formula(tmp_path):
    """The recycle bin's _moves_log.csv names files from downloads."""
    from bindarr.organize import recycle

    recycle._log(tmp_path, ["2026-12-30", "=cmd|' /C calc'!A0", "@x", "replaced"])
    text = (tmp_path / recycle.LOG_NAME).read_text(encoding="utf-8")
    assert "'=cmd" in text and "'@x" in text
