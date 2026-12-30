"""Moving over from LazyLibrarian, Mylar3, Kapowarr and Calibre: each reader
from a made-up database (the tables and columns of the app's own schema, plus
its tables with logins, which must never be read) and from a fake API
(MockTransport), then the preview and the save. Made-up data only; no real
app is contacted."""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from bindarr import db
from bindarr.config import settings
from bindarr.db import Base, engine
from bindarr.main import app
from bindarr.models import Author, Book, Edition, LibraryFolder, MediaFormat, Series
from bindarr.services import backup, sweep
from bindarr.services import library_folders as lf
from bindarr.services.moving_over import calibre, jobs, kapowarr, lazylibrarian, mylar, safety
from bindarr.services.moving_over.core import Options, run

KEY = "made-up-moving-over-key-4f2a9c"
SECRET = "made-up-password-in-their-db"


@pytest.fixture
def world(tmp_path, monkeypatch):
    main = tmp_path / "library"
    main.mkdir()
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(settings.__class__, "library_dir", property(lambda self: main))
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    monkeypatch.setattr(jobs, "SYNC", True)
    backups = []
    monkeypatch.setattr(backup, "run_backup", lambda reason="manual": backups.append(reason) or {"filename": "b.db"})
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    for k, m in jobs.READERS.items():
        jobs._jobs[k] = jobs.Job(jobs.State(checked=m.CHECKED))
    with db.SessionLocal() as s:
        lf.ensure_main(s)
        s.commit()
    yield {"tmp": tmp_path, "backups": backups}
    Base.metadata.drop_all(engine)


def _watch(monkeypatch) -> list[str]:
    """Every SQL statement any reader runs."""
    queries: list[str] = []
    real = sqlite3.connect

    def spy(*a, **kw):
        con = real(*a, **kw)
        con.set_trace_callback(queries.append)
        return con

    monkeypatch.setattr(safety.sqlite3, "connect", spy)
    return queries


# ---- made-up databases --------------------------------------------------------------


def make_lazylibrarian(path: Path, books: Path) -> None:
    c = sqlite3.connect(path)
    c.executescript("""
    CREATE TABLE authors (AuthorID TEXT UNIQUE, AuthorName TEXT UNIQUE, AuthorImg TEXT, Status TEXT, HaveBooks INT);
    CREATE TABLE books (AuthorID TEXT, BookName TEXT, BookSub TEXT, BookDesc TEXT, BookIsbn TEXT, BookID TEXT UNIQUE,
      BookFile TEXT, BookDate TEXT, Status TEXT, AudioFile TEXT, AudioStatus TEXT, Requester TEXT);
    CREATE TABLE series (SeriesID TEXT UNIQUE, SeriesName TEXT, Status TEXT);
    CREATE TABLE member (SeriesID TEXT, BookID TEXT, WorkID TEXT, SeriesNum TEXT);
    CREATE TABLE magazines (Title TEXT UNIQUE, Regex TEXT, Status TEXT);
    CREATE TABLE issues (Title TEXT, IssueID TEXT UNIQUE, IssueAcquired TEXT, IssueDate TEXT, IssueFile TEXT);
    CREATE TABLE users (UserID TEXT, UserName TEXT, Password TEXT, hc_token TEXT);
    CREATE TABLE wanted (BookID TEXT, NZBurl TEXT);
    """)
    c.execute("INSERT INTO authors VALUES ('a1', 'Ada Quill', '', 'Active', 1)")
    c.execute("INSERT INTO authors VALUES ('a2', 'Cy Marsh', '', 'Paused', 0)")
    c.execute("INSERT INTO books VALUES ('a1','Salt','', 'A <b>salt</b> story', '9780000000017', 'b1', ?, '2001-05-02', "
              "'Open', ?, 'Open', 'pat')",
              (str(books / "Ada Quill" / "Salt" / "Salt.epub"), str(books / "Ada Quill" / "Salt" / "audio" / "01.m4b")))
    c.execute("INSERT INTO books VALUES ('a1','Brine','', '', '', 'b2', '', '2003', 'Wanted', '', 'Skipped', '')")
    c.execute("INSERT INTO books VALUES ('a2','Sneaky','', '', '', 'b3', ?, '', 'Open', '', 'Skipped', '')",
              ("/etc/../etc/passwd",))
    c.execute("INSERT INTO series VALUES ('s1', 'Sea Books', 'Active')")
    c.execute("INSERT INTO member VALUES ('s1', 'b1', '', '1')")
    c.execute("INSERT INTO member VALUES ('s1', 'b2', '', '2')")
    c.execute("INSERT INTO magazines VALUES ('Tide Weekly', '', 'Active')")
    c.execute("INSERT INTO issues VALUES ('Tide Weekly', 'i1', '', '2024-05-01', ?)",
              (str(books / "_Magazines" / "Tide Weekly" / "2024-05.pdf"),))
    c.execute("INSERT INTO users VALUES ('u1', 'pat', ?, ?)", (SECRET, SECRET))
    c.execute("INSERT INTO wanted VALUES ('b1', ?)", ("https://indexer/api?apikey=" + SECRET,))
    c.commit()
    c.close()


def make_mylar(path: Path, comics: Path) -> None:
    c = sqlite3.connect(path)
    c.executescript("""
    CREATE TABLE comics (ComicID TEXT UNIQUE, ComicName TEXT, ComicSortName TEXT, ComicYear TEXT, Status TEXT,
      ComicPublisher TEXT, ComicLocation TEXT, Total INTEGER, TorrentID_32P TEXT);
    CREATE TABLE issues (IssueID TEXT, ComicName TEXT, IssueName TEXT, Issue_Number TEXT, Status TEXT, ComicID TEXT,
      ReleaseDate TEXT, Location TEXT, IssueDate TEXT, Int_IssueNumber INT, ComicSize TEXT);
    CREATE TABLE annuals (IssueID TEXT, Issue_Number TEXT, IssueName TEXT, IssueDate TEXT, Status TEXT, ComicID TEXT,
      Location TEXT, ComicSize TEXT, ComicName TEXT, ReleaseDate TEXT, Deleted INT DEFAULT 0);
    CREATE TABLE storyarcs (StoryArcID TEXT, ComicName TEXT, IssueNumber TEXT, StoryArc TEXT, IssueID TEXT,
      ReadingOrder INT, IssueDate TEXT);
    CREATE TABLE rssdb (Title TEXT, Link TEXT);
    CREATE TABLE snatched (IssueID TEXT, Hash TEXT);
    """)
    loc = str(comics / "Night Owl (2019)")
    c.execute("INSERT INTO comics VALUES ('12345', 'Night Owl', 'Night Owl', '2019', 'Active', 'Made Up Press', ?, 3, 'x')",
              (loc,))
    c.execute("INSERT INTO issues VALUES ('901', 'Night Owl', 'Dusk', '1', 'Downloaded', '12345', '2019-02-01', "
              "'Night Owl 001.cbz', '2019-03-01', 1000, '2048')")
    c.execute("INSERT INTO issues VALUES ('902', 'Night Owl', '', '2', 'Wanted', '12345', '0000-00-00', '', "
              "'2019-04-01', 2000, '')")
    c.execute("INSERT INTO issues VALUES ('903', 'Night Owl', '', '3', 'Downloaded', '12345', '', "
              "'../../escape.cbz', '', 3000, '')")
    c.execute("INSERT INTO annuals VALUES ('950', '1', 'Year One', '2019-12-01', 'Skipped', '12345', '', '', "
              "'Night Owl', '', 0)")
    c.execute("INSERT INTO storyarcs VALUES ('A1', 'Night Owl', '2', 'Long Night', '902', 1, '')")
    c.execute("INSERT INTO rssdb VALUES ('x', ?)", ("https://tracker/rss?passkey=" + SECRET,))
    c.commit()
    c.close()


def make_kapowarr(path: Path, comics: Path) -> None:
    c = sqlite3.connect(path)
    c.executescript("""
    CREATE TABLE config (key VARCHAR(100) PRIMARY KEY, value BLOB);
    CREATE TABLE credentials (id INTEGER PRIMARY KEY, source TEXT, username TEXT, email TEXT, password TEXT, api_key TEXT);
    CREATE TABLE root_folders (id INTEGER PRIMARY KEY, folder VARCHAR(254) UNIQUE NOT NULL);
    CREATE TABLE volumes (id INTEGER PRIMARY KEY, comicvine_id INTEGER NOT NULL, title VARCHAR(255) NOT NULL,
      alt_title TEXT, year INTEGER, publisher TEXT, volume_number INTEGER, description TEXT, site_url TEXT,
      monitored BOOL NOT NULL DEFAULT 0, monitor_new_issues BOOL, root_folder INTEGER, folder TEXT,
      custom_folder BOOL, last_cv_fetch INTEGER, special_version TEXT, special_version_locked BOOL);
    CREATE TABLE issues (id INTEGER PRIMARY KEY, volume_id INTEGER NOT NULL, comicvine_id INTEGER NOT NULL UNIQUE,
      issue_number VARCHAR(20), calculated_issue_number FLOAT, title TEXT, date VARCHAR(10), description TEXT,
      monitored BOOL NOT NULL DEFAULT 1);
    CREATE TABLE files (id INTEGER PRIMARY KEY, filepath TEXT UNIQUE NOT NULL, size INTEGER);
    CREATE TABLE issues_files (file_id INTEGER, issue_id INTEGER, forced BOOL, PRIMARY KEY (file_id, issue_id));
    """)
    c.execute("INSERT INTO config VALUES ('api_key', ?)", (SECRET,))
    c.execute("INSERT INTO credentials VALUES (1, 'mega', 'pat', 'p@example.com', ?, ?)", (SECRET, SECRET))
    c.execute("INSERT INTO root_folders VALUES (1, ?)", (str(comics),))
    folder = str(comics / "Grey Fox (2020)")
    c.execute("INSERT INTO volumes (id, comicvine_id, title, year, publisher, monitored, root_folder, folder) "
              "VALUES (1, 777, 'Grey Fox', 2020, 'Made Up Press', 1, 1, ?)", (folder,))
    for i, (n, cv) in enumerate([("1", 7001), ("2", 7002), ("3", 7003)], 1):
        c.execute("INSERT INTO issues VALUES (?, 1, ?, ?, ?, '', '2020-0' || ?, '', 1)", (i, cv, n, float(n), i))
    c.execute("INSERT INTO files VALUES (1, ?, 4096)", (folder + "/Grey Fox 001-002.cbz",))
    c.execute("INSERT INTO issues_files VALUES (1, 1, 0)")
    c.execute("INSERT INTO issues_files VALUES (1, 2, 0)")
    c.commit()
    c.close()


def make_calibre(lib: Path) -> None:
    lib.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(lib / "metadata.db")
    c.executescript("""
    CREATE TABLE books (id INTEGER PRIMARY KEY, title TEXT, sort TEXT, timestamp TEXT, pubdate TEXT,
      series_index REAL, author_sort TEXT, path TEXT, uuid TEXT, has_cover BOOL, last_modified TEXT);
    CREATE TABLE authors (id INTEGER PRIMARY KEY, name TEXT, sort TEXT, link TEXT);
    CREATE TABLE books_authors_link (id INTEGER PRIMARY KEY, book INTEGER, author INTEGER);
    CREATE TABLE data (id INTEGER PRIMARY KEY, book INTEGER, format TEXT, uncompressed_size INTEGER, name TEXT);
    CREATE TABLE identifiers (id INTEGER PRIMARY KEY, book INTEGER, type TEXT, val TEXT);
    CREATE TABLE series (id INTEGER PRIMARY KEY, name TEXT, sort TEXT, link TEXT);
    CREATE TABLE books_series_link (id INTEGER PRIMARY KEY, book INTEGER, series INTEGER);
    CREATE TABLE comments (id INTEGER PRIMARY KEY, book INTEGER, text TEXT);
    CREATE TABLE preferences (id INTEGER PRIMARY KEY, key TEXT, val TEXT);
    CREATE TABLE feeds (id INTEGER PRIMARY KEY, title TEXT, script TEXT);
    """)
    c.execute("INSERT INTO authors VALUES (1, 'Ada Quill', 'Quill, Ada', '')")
    c.execute("INSERT INTO books VALUES (1, 'Salt', 'Salt', '', '2001-05-02 00:00:00+00:00', 1.0, '', "
              "'Ada Quill/Salt (1)', 'u1', 0, '')")
    c.execute("INSERT INTO books VALUES (2, 'Undated', 'Undated', '', '0101-01-01 00:00:00+00:00', 2.0, '', "
              "'Ada Quill/Undated (2)', 'u2', 0, '')")
    c.execute("INSERT INTO books VALUES (3, 'Escape', 'Escape', '', '', 1.0, '', '../outside', 'u3', 0, '')")
    for b in (1, 2, 3):
        c.execute("INSERT INTO books_authors_link (book, author) VALUES (?, 1)", (b,))
    c.execute("INSERT INTO data (book, format, uncompressed_size, name) VALUES (1, 'EPUB', 100, 'Salt - Ada Quill')")
    c.execute("INSERT INTO data (book, format, uncompressed_size, name) VALUES (1, 'PDF', 900, 'Salt - Ada Quill')")
    c.execute("INSERT INTO data (book, format, uncompressed_size, name) VALUES (2, 'MOBI', 50, 'Undated - Ada Quill')")
    c.execute("INSERT INTO data (book, format, uncompressed_size, name) VALUES (3, 'EPUB', 50, 'x')")
    c.execute("INSERT INTO identifiers (book, type, val) VALUES (1, 'isbn', '978-0-00-000001-7')")
    c.execute("INSERT INTO series (id, name) VALUES (1, 'Sea Books')")
    c.execute("INSERT INTO books_series_link (book, series) VALUES (1, 1)")
    c.execute("INSERT INTO comments (book, text) VALUES (1, '<p>A salt story</p>')")
    c.execute("INSERT INTO preferences (key, val) VALUES ('secret', ?)", (SECRET,))
    c.execute("INSERT INTO feeds (title, script) VALUES ('x', ?)", (SECRET,))
    c.commit()
    c.close()
    (lib / "Ada Quill" / "Salt (1)").mkdir(parents=True)
    (lib / "Ada Quill" / "Salt (1)" / "Salt - Ada Quill.epub").write_bytes(b"e")
    (lib / "Ada Quill" / "Salt (1)" / "Salt - Ada Quill.pdf").write_bytes(b"p")
    (lib / "Ada Quill" / "Undated (2)").mkdir(parents=True)
    (lib / "Ada Quill" / "Undated (2)" / "Undated - Ada Quill.mobi").write_bytes(b"m")


def _files(root: Path, *rel: str) -> None:
    for r in rel:
        p = root / r
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x")


# ---- the database readers read only what they list --------------------------------


def test_lazylibrarian_db_reads_only_its_columns(world, monkeypatch):
    books = world["tmp"] / "books"
    path = world["tmp"] / "lazylibrarian.db"
    make_lazylibrarian(path, books)
    queries = _watch(monkeypatch)
    snap = lazylibrarian.from_db(path)
    text = " ".join(queries)
    for banned in ("users", "Password", "hc_token", "wanted", "NZBurl", "Requester", "SELECT *"):
        assert banned not in text
    assert {a.name for a in snap.authors} == {"Ada Quill", "Cy Marsh"}
    salt = next(b for b in snap.books if b.title == "Salt")
    assert salt.wants == {"ebook", "audiobook"} and salt.isbn13 == "9780000000017"
    assert {f.fmt for f in salt.files} == {"ebook", "audiobook"}
    audio = next(f for f in salt.files if f.fmt == "audiobook")
    assert audio.path.endswith("audio")  # the folder, as Bindarr keeps audiobooks
    assert salt.series_key and salt.position == 1.0
    assert any(s.kind == "magazine" and s.name == "Tide Weekly" for s in snap.series)
    assert any(b.issue == "2024-05-01" for b in snap.books)


def test_mylar_db_reads_only_its_columns(world, monkeypatch):
    comics = world["tmp"] / "comics"
    path = world["tmp"] / "mylar.db"
    make_mylar(path, comics)
    queries = _watch(monkeypatch)
    snap = mylar.from_db(path)
    text = " ".join(queries)
    for banned in ("rssdb", "snatched", "TorrentID_32P", "SELECT *"):
        assert banned not in text
    (s,) = snap.series
    assert s.comicvine_id == "12345" and s.monitored
    one = next(b for b in snap.books if b.key == "issue:901")
    assert one.files and one.files[0].path.endswith("Night Owl 001.cbz") and one.files[0].size == 2048
    two = next(b for b in snap.books if b.key == "issue:902")
    assert two.monitored and two.date == "2019-04-01" and not two.files
    # A Location with folders in it is listed, never opened.
    assert any("../../escape.cbz" in x["name"] for x in snap.left_out)
    # Story arcs: listed in reading order for the CSV, not brought.
    assert snap.extra_csv and "Long Night" in snap.extra_csv[0]["name"]


def test_kapowarr_db_reads_only_its_columns(world, monkeypatch):
    comics = world["tmp"] / "comics"
    path = world["tmp"] / "Kapowarr.db"
    make_kapowarr(path, comics)
    queries = _watch(monkeypatch)
    snap = kapowarr.from_db(path)
    text = " ".join(queries)
    for banned in ("config", "credentials", "password", "api_key", "SELECT *"):
        assert banned not in text
    assert snap.roots == [str(comics)]
    (s,) = snap.series
    assert s.comicvine_id == "777"
    with_file = [b for b in snap.books if b.files]
    assert len(with_file) == 1  # one file holding issues 1 and 2: recorded once
    assert any("several issues" in x["why"] for x in snap.left_out)


def test_calibre_reads_only_its_columns_from_a_checked_copy(world, monkeypatch):
    lib = world["tmp"] / "Calibre Library"
    make_calibre(lib)
    queries = _watch(monkeypatch)
    snap = calibre.from_library(str(lib), world["tmp"] / "work")
    text = " ".join(queries)
    for banned in ("preferences", "feeds", "SELECT *"):
        assert banned not in text
    assert "quick_check" in text  # the copy was checked before it was read
    salt = next(b for b in snap.books if b.title == "Salt")
    assert salt.isbn13 == "9780000000017" and salt.description == "A salt story"
    assert [f.quality for f in salt.files] == ["epub"]  # one per book, the best
    assert any("keeps the EPUB" in x["why"] for x in snap.left_out)
    undated = next(b for b in snap.books if b.title == "Undated")
    assert undated.date is None  # Calibre's "no date"
    assert not list((world["tmp"] / "work").iterdir())  # the copy is gone


def test_a_reader_cant_read_a_table_it_doesnt_list(world):
    path = world["tmp"] / "Kapowarr.db"
    make_kapowarr(path, world["tmp"] / "comics")
    ro = safety.ReadOnlyDb(path, kapowarr.DB_TABLES, "Kapowarr")
    with pytest.raises(sqlite3.DatabaseError):
        ro.rows("SELECT value FROM config")
    with pytest.raises(sqlite3.DatabaseError):
        ro.rows("SELECT password FROM credentials")
    with pytest.raises(sqlite3.DatabaseError):
        ro.rows("SELECT description FROM volumes")  # a column it doesn't list
    ro.close()


# ---- a database another program has open -------------------------------------------


def test_calibre_busy_or_half_written_is_refused(world):
    lib = world["tmp"] / "Calibre Library"
    make_calibre(lib)
    (lib / "metadata.db-journal").write_bytes(b"half a write")
    with pytest.raises(safety.SourceError, match="Close Calibre"):
        calibre.from_library(str(lib), world["tmp"] / "work")


def test_a_damaged_copy_never_reaches_the_preview(world):
    lib = world["tmp"] / "Calibre Library"
    make_calibre(lib)
    raw = (lib / "metadata.db").read_bytes()
    (lib / "metadata.db").write_bytes(raw[:4096] + b"\x00" * 1024 + raw[5120:])
    try:
        calibre.from_library(str(lib), world["tmp"] / "work")
    except safety.SourceError:
        pass
    else:  # SQLite may read past a damaged page; then the data must still be whole
        pytest.fail("a damaged library was read")


def test_an_uploaded_half_copy_is_refused(world):
    path = world["tmp"] / "mylar.db"
    make_mylar(path, world["tmp"] / "comics")
    raw = path.read_bytes()
    with TestClient(app) as c:
        r = c.post("/api/moving-over/mylar/file", files={"file": ("mylar.db", raw[: len(raw) // 2])})
        assert r.status_code == 202
        state = c.get("/api/moving-over/mylar").json()
    assert state["phase"] == "error" and state["plan"] is None
    assert not list(jobs.upload_path("mylar", "x").parent.glob("mylar-*"))


# ---- paths from their database --------------------------------------------------------


def test_paths_outside_the_chosen_folder_are_left_out_never_opened(world, monkeypatch):
    books = world["tmp"] / "books"
    path = world["tmp"] / "lazylibrarian.db"
    make_lazylibrarian(path, books)
    _files(books, "Ada Quill/Salt/Salt.epub", "Ada Quill/Salt/audio/01.m4b", "_Magazines/Tide Weekly/2024-05.pdf")
    opened = []
    real_exists = safety.os.path.exists
    monkeypatch.setattr("bindarr.services.moving_over.core.os.path.exists",
                        lambda p: opened.append(str(p)) or real_exists(p))
    snap = lazylibrarian.from_db(path)
    with db.SessionLocal() as s:
        plan = run(s, snap, Options(path_to=str(books)), save=False)
        s.rollback()
    assert any("passwd" in x["name"] and ".." in x["why"] for x in plan.left_out)
    assert not any("passwd" in p for p in opened)
    assert plan.files_recorded == 3


def test_inside_refuses_dotdot_links_and_other_folders(tmp_path):
    root = tmp_path / "lib"
    root.mkdir()
    (root / "a.epub").write_bytes(b"x")
    assert safety.inside(str(root / "a.epub"), [str(root)])
    assert safety.inside(str(root / ".." / "lib" / "a.epub"), [str(root)]) is None
    assert safety.inside(str(tmp_path / "other" / "a.epub"), [str(root)]) is None
    assert safety.inside("relative/a.epub", [str(root)]) is None
    assert safety.inside(str(root / "a\x00.epub"), [str(root)]) is None
    try:
        (root / "out").symlink_to(tmp_path, target_is_directory=True)
    except (OSError, NotImplementedError):
        return  # no symlinks for this user (Windows without the right)
    assert safety.inside(str(root / "out" / "x.epub"), [str(root)]) is None


# ---- the keys --------------------------------------------------------------------------


def _fake(app_name: str, redirect_to: str | None = None):
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        if redirect_to:
            return httpx.Response(302, headers={"location": redirect_to})
        q = dict(req.url.params)
        if app_name == "mylar":
            cmd = q.get("cmd")
            data = {"getVersion": {"current_version": "abc123"},
                    "getIndex": [{"id": "12345", "name": "Night Owl", "status": "Active", "year": "2019",
                                  "publisher": "Made Up Press"}],
                    "getComic": {"comic": [{}], "issues": [{"id": "901", "number": "1", "status": "Downloaded",
                                                            "issueDate": "2019-03-01"}], "annuals": []}}[cmd]
            return httpx.Response(200, json={"success": True, "data": data})
        if app_name == "lazylibrarian":
            cmd = q.get("cmd")
            data = {"getVersion": {"Success": True, "current_version": "5af3463"},
                    "getIndex": [{"AuthorID": "a1", "AuthorName": "Ada Quill", "Status": "Active"}],
                    "getAuthor": {"author": [{}], "books": [{"AuthorID": "a1", "BookID": "b1", "BookName": "Salt",
                                                           "Status": "Wanted", "AudioStatus": "Skipped"}]},
                    "getMagazines": [{"Title": "Tide Weekly", "Status": "Active"}],
                    "getIssues": {"magazine": [{}], "issues": [{"Title": "Tide Weekly", "IssueID": "i1",
                                                               "IssueDate": "2024-05-01"}]}}[cmd]
            return httpx.Response(200, json=data)
        path = req.url.path
        if path.endswith("/system/about"):
            return httpx.Response(200, json={"error": None, "result": {"version": "V1.3.2"}})
        if path.endswith("/rootfolder"):
            return httpx.Response(200, json={"error": None, "result": [{"id": 1, "folder": "/comics"}]})
        if path.endswith("/volumes"):
            return httpx.Response(200, json={"error": None, "result": [{"id": 1}]})
        return httpx.Response(200, json={"error": None, "result": {
            "id": 1, "comicvine_id": 777, "title": "Grey Fox", "monitored": True, "issues": [
                {"id": 1, "comicvine_id": 7001, "issue_number": "1", "calculated_issue_number": 1.0,
                 "monitored": True, "files": [{"id": 1, "filepath": "/comics/Grey Fox/1.cbz", "size": 9}]}]}})

    return seen, httpx.MockTransport(handler)


@pytest.mark.parametrize("name,module", [("mylar", mylar), ("lazylibrarian", lazylibrarian), ("kapowarr", kapowarr)])
def test_the_key_stays_out_of_every_log_line(world, caplog, name, module):
    seen, transport = _fake(name)
    caplog.set_level(logging.DEBUG)
    snap = module.from_api(f"http://{name}.local:8090/", KEY, transport=transport)
    assert snap.books and seen
    assert all(KEY in str(r.url) for r in seen)  # it has to go in the address for these three
    assert any("HTTP Request" in r.getMessage() for r in caplog.records)  # httpx did log the address
    for r in caplog.records:
        assert KEY not in r.getMessage()
        assert KEY not in (r.exc_text or "")


@pytest.mark.parametrize("name,module", [("mylar", mylar), ("lazylibrarian", lazylibrarian), ("kapowarr", kapowarr)])
def test_a_redirect_to_another_host_isnt_followed(world, caplog, name, module):
    seen, transport = _fake(name, redirect_to="http://elsewhere.example/api")
    caplog.set_level(logging.DEBUG)
    with pytest.raises(safety.SourceError) as e:
        module.from_api(f"http://{name}.local:8090", KEY, transport=transport)
    assert "elsewhere.example" in str(e.value) and KEY not in str(e.value)
    assert all(r.url.host == f"{name}.local" for r in seen)
    assert all(KEY not in r.getMessage() for r in caplog.records)


def test_an_unreachable_app_says_so_without_the_key(world):
    def boom(req):
        raise httpx.ConnectError("refused " + str(req.url))

    with pytest.raises(safety.SourceError) as e:
        mylar.from_api("http://mylar.local:8090", KEY, transport=httpx.MockTransport(boom))
    assert KEY not in str(e.value) and "ConnectError" in str(e.value)
    assert e.value.__cause__ is None and e.value.__suppress_context__


def test_a_pasted_key_in_the_address_is_dropped(world):
    seen, transport = _fake("kapowarr")
    kapowarr.from_api("http://kapowarr.local:5656/?api_key=other-key-77&x=1", KEY, transport=transport)
    assert all("other-key-77" not in str(r.url) for r in seen)


# ---- the import -------------------------------------------------------------------------


def test_lazylibrarian_import_is_held_and_safe_twice(world):
    books = world["tmp"] / "books"
    path = world["tmp"] / "lazylibrarian.db"
    make_lazylibrarian(path, books)
    _files(books, "Ada Quill/Salt/Salt.epub", "Ada Quill/Salt/audio/01.m4b", "_Magazines/Tide Weekly/2024-05.pdf")
    snap = lazylibrarian.from_db(path)
    o = Options(path_to=str(books), folders=False)
    for _ in range(2):
        with db.SessionLocal() as s:
            run(s, snap, o, save=True)
            s.commit()
    with db.SessionLocal() as s:
        salt = s.query(Book).filter(Book.title == "Salt").one()
        assert salt.want_ebook and salt.want_audiobook
        assert {e.format for e in salt.editions if e.file_path} == {MediaFormat.EBOOK, MediaFormat.AUDIOBOOK}
        brine = s.query(Book).filter(Book.title == "Brine").one()
        assert brine.search_hold == "lazylibrarian" and brine.monitored
        assert salt.series is not None and salt.series.name == "Sea Books"
        mag = s.query(Series).filter(Series.kind == "magazine").one()
        assert mag.name == "Tide Weekly"
        assert s.query(Book).filter(Book.series_id == mag.id).count() == 1
        assert s.query(Book).count() == 4  # Salt, Brine, Sneaky, one issue; nothing twice
        assert s.query(Edition).filter(Edition.file_path.isnot(None)).count() == 3


def test_mylar_runs_spread_their_first_comicvine_refresh(world):
    comics = world["tmp"] / "comics"
    path = world["tmp"] / "mylar.db"
    make_mylar(path, comics)
    _files(comics, "Night Owl (2019)/Night Owl 001.cbz")
    snap = mylar.from_db(path)
    with db.SessionLocal() as s:
        plan = run(s, snap, Options(path_to=str(comics)), save=False)
        s.rollback()
    assert plan.comicvine_series == 1 and plan.public()["comicvine_hours"] >= 1
    with db.SessionLocal() as s:
        run(s, snap, Options(path_to=str(comics)), save=True)
        s.commit()
    with db.SessionLocal() as s:
        series = s.query(Series).one()
        assert series.metadata_provider == "comicvine" and series.foreign_id == "12345"
        assert series.last_refreshed_at is not None
        one = s.query(Book).filter(Book.foreign_id == "901").one()
        assert one.want_comic and one.series_position == 1.0 and one.editions[0].file_path.endswith("001.cbz")


def test_the_sweep_refreshes_at_most_a_hundred_comicvine_runs(world, monkeypatch):
    with db.SessionLocal() as s:
        a = Author(name="Made Up Press")
        s.add(a)
        s.flush()
        for n in range(sweep.COMICVINE_PER_SWEEP + 20):
            s.add(Series(name=f"Run {n}", author_id=a.id, monitored=True, metadata_provider="comicvine",
                         foreign_id=str(n)))
        s.add(Series(name="Plain", author_id=a.id, monitored=True))
        s.commit()
    done = []

    async def fake(session, series):
        done.append(series.name)
        return {"added": [], "linked": []}

    monkeypatch.setattr(sweep, "refresh_series_books", fake)
    monkeypatch.setattr(sweep, "refresh_author_books", lambda *a, **k: [])
    import asyncio

    asyncio.run(sweep.sweep_once())
    assert len([d for d in done if d.startswith("Run")]) == sweep.COMICVINE_PER_SWEEP
    assert "Plain" in done


def test_calibre_through_the_api_follow_off_by_default(world):
    lib = world["tmp"] / "Calibre Library"
    make_calibre(lib)
    with TestClient(app) as c:
        r = c.post("/api/moving-over/calibre/folder", json={"path": str(lib)})
        assert r.status_code == 202
        state = c.get("/api/moving-over/calibre").json()
        assert state["phase"] == "ready" and state["checked"] == calibre.CHECKED
        assert state["options"]["follow_authors"] is False and state["options"]["read_only_folders"] is True
        assert state["plan"]["files_recorded"] == 2
        # The person ticks "Follow these authors": the preview says how many.
        r = c.post("/api/moving-over/calibre/preview", json={"follow_authors": True})
        assert r.json()["plan"]["follow_authors"] == 1
        r = c.post("/api/moving-over/calibre/confirm", json={"follow_authors": False})
        assert r.status_code == 202
        assert c.get("/api/moving-over/calibre").json()["phase"] == "done"
        csv_text = c.get("/api/moving-over/calibre/left-out.csv").text
        assert "Escape" in csv_text or "outside" in csv_text
    # The app's own backup timer may run too ("scheduled"); the move-over makes one.
    assert [b for b in world["backups"] if b != "scheduled"] == ["before-calibre-import"]
    with db.SessionLocal() as s:
        folder = s.query(LibraryFolder).filter(LibraryFolder.path == str(lib)).one()
        assert folder.read_only
        ada = s.query(Author).filter(Author.name == "Ada Quill").one()
        assert not ada.monitored and ada.search_hold is None
        salt = s.query(Book).filter(Book.title == "Salt").one()
        assert salt.editions[0].file_path.endswith("Salt - Ada Quill.epub")
        assert salt.search_hold == "calibre"


def test_csv_cells_cant_run_as_formulas(world):
    j = jobs._jobs["mylar"]
    from bindarr.services.moving_over.core import Plan

    j.plan = Plan(left_out=[{"what": "File", "name": "=HYPERLINK(\"http://x\")", "why": "+1"}])
    text = jobs.left_out_csv("mylar")
    assert "'=HYPERLINK" in text and "'+1" in text


def test_a_user_cant_reach_moving_over(world):
    from bindarr import users

    assert not users.allowed("user", "GET", "/api/moving-over/mylar")
    assert not users.allowed("user", "POST", "/api/moving-over/calibre/folder")
