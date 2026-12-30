"""A User never sees a folder path (DESIGN-RULES A8).

Signs in as a User and calls every GET route the role table lets a User
read, found by walking the app's routes, so a new route is covered by
itself. Made-up data has files on disk-like paths for every media type,
grabs with errors that name folders, and a data folder of its own. No
answer may contain any of those folders.
"""

from __future__ import annotations

import re
from datetime import date, datetime

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from bindarr import db, runtime_config, users
from bindarr.config import settings
from bindarr.db import Base, engine
from bindarr.main import app
from bindarr.models import Author, Book, Edition, Grab, GrabStatus, LibraryFolder, MediaFormat, Series
from bindarr.security import AUTH_METHOD_RC_KEY, ensure_session_secret

PW = "correct-horse-1"
LIB = "/srv/made-up-library"
DL = "/srv/made-up-downloads"


@pytest.fixture(autouse=True)
def _reset(tmp_path, monkeypatch):
    # The background loops start with the app; nothing here may reach a
    # metadata site or Prowlarr.
    from bindarr.services import discovery

    async def no_works(*_a, **_k):
        return []

    monkeypatch.setattr(discovery, "find_author_works", no_works)
    monkeypatch.setattr(settings, "data_dir", tmp_path / "made-up-data")
    (tmp_path / "made-up-data").mkdir()
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    runtime_config.set_("api_key", "")
    runtime_config.set_("library_dir", LIB)
    app.state.login_throttle = None
    app.state.name_throttle = None
    yield
    Base.metadata.drop_all(engine)


def _seed() -> dict:
    with db.SessionLocal() as s:
        users.add_user(s, users.SYSTEM, "Ada", PW, users.ADMIN)
        users.add_user(s, users.SYSTEM, "Bo", PW, users.USER)
        # A second library folder, so the folder list is checked too.
        s.add(LibraryFolder(id=1, name="Library", path=None))
        s.add(LibraryFolder(id=2, name="Archive", path=f"{LIB}-archive", read_only=True))
        a = Author(name="Ada Quill", monitored=False)
        s.add(a)
        s.flush()
        comic = Series(name="Salt Comics", author_id=a.id, monitored=False)
        manga = Series(name="Orchard Manga", author_id=a.id, monitored=True, kind="manga", monitor_new="all")
        mag = Series(name="Orchard Monthly", author_id=a.id, monitored=True, kind="magazine", monitor_new="all")
        s.add_all([comic, manga, mag])
        s.flush()
        books = []
        for fmt, flag, series, ext in [
            (MediaFormat.EBOOK, "want_ebook", None, "epub"),
            (MediaFormat.AUDIOBOOK, "want_audiobook", None, "m4b"),
            (MediaFormat.COMIC, "want_comic", comic, "cbz"),
            (MediaFormat.MANGA, "want_manga", manga, "cbz"),
            (MediaFormat.MAGAZINE, "want_magazine", mag, "pdf"),
        ]:
            b = Book(
                title=f"The Salt {fmt.value}", author_id=a.id, series_id=series.id if series else None,
                series_position=1, published_date=date.today(), want_ebook=False,
            )
            setattr(b, flag, True)
            s.add(b)
            s.flush()
            s.add(Edition(book_id=b.id, format=fmt, file_path=f"{LIB}/Ada Quill/{fmt.value}/The Salt.{ext}",
                          quality=ext, size_bytes=1000, downloaded_at=datetime(2026, 12, 1)))
            s.add(Grab(book_id=b.id, release_title=f"Salt {fmt.value}", format=fmt, status=GrabStatus.FAILED,
                       error=f"No {ext} file found under {DL}/Salt {fmt.value}", indexer="MadeUp"))
            s.add(Grab(book_id=b.id, release_title=f"Salt {fmt.value} v2", format=fmt, status=GrabStatus.IMPORTED,
                       imported_at=datetime(2026, 12, 2), indexer="MadeUp"))
            books.append(b)
        # A wanted book with nothing yet, for Wanted and Calendar.
        s.add(Book(title="Still Wanted", author_id=a.id, published_date=date.today()))
        s.commit()
        ids = {
            "book_id": books[0].id, "author_id": a.id, "series_id": comic.id, "title_id": mag.id,
            "manga_series_id": manga.id, "edition_id": 1,
        }
    ensure_session_secret()
    runtime_config.set_(AUTH_METHOD_RC_KEY, "forms")
    return ids


def _all_routes():
    """(path, methods) for every route, including those inside included
    routers (FastAPI 0.16x wraps them; effective_route_contexts unrolls)."""
    for r in app.routes:
        if hasattr(r, "effective_route_contexts"):
            for ctx in r.effective_route_contexts():
                yield ctx.path, set(ctx.methods or ())
        elif isinstance(r, APIRoute):
            yield r.path, set(r.methods or ())


def _user_get_routes(ids: dict) -> list[str]:
    out = []
    for raw, methods in _all_routes():
        if "GET" not in methods or not raw.startswith("/api/"):
            continue
        path = raw
        if path.startswith("/api/manga/series/{series_id}"):
            path = path.replace("{series_id}", str(ids["manga_series_id"]))
        unknown = []
        for name in re.findall(r"\{(\w+)\}", path):
            if name not in ids:
                unknown.append(name)
            path = path.replace("{%s}" % name, str(ids.get(name, "x")))
        if users.allowed(users.USER, "GET", path):
            # A route a User may read needs made-up data for each part.
            assert not unknown, f"test_user_no_paths: give {raw} a made-up {unknown}"
            out.append(path)
    return sorted(set(out))


def test_no_answer_to_a_user_holds_a_folder_path(tmp_path):
    ids = _seed()
    leaks = [LIB, DL, str(settings.data_dir), str(tmp_path), str(tmp_path).replace("\\", "/"),
             str(settings.library_dir)]
    with TestClient(app) as c:
        assert c.post("/api/auth/login", json={"username": "Bo", "password": PW}).status_code == 200
        routes = _user_get_routes(ids)
        # The sweep reaches every media type and the shared pages.
        for must in ("/api/ebooks", "/api/audiobooks", "/api/comics", "/api/manga", "/api/magazines",
                     "/api/authors", "/api/series", "/api/wanted", "/api/calendar", "/api/history",
                     f"/api/books/{ids['book_id']}/editions", f"/api/magazines/titles/{ids['title_id']}",
                     f"/api/manga/series/{ids['manga_series_id']}", "/api/library-folders"):
            assert must in routes, must
        problems = []
        for path in routes:
            r = c.get(path)
            if r.status_code >= 500:
                problems.append(f"{path}: {r.status_code}")
                continue
            body = r.content.decode("utf-8", "replace")
            for leak in leaks:
                if leak and leak in body:
                    problems.append(f"{path}: contains {leak}")
        assert not problems, "\n".join(problems)


def test_scrub_paths_hides_folders_but_keeps_the_sentence():
    s = users.scrub_paths
    assert s("No epub file found under /srv/dl/Salt.epub") == "No epub file found under …"
    assert s(r"Can't read D:\Media\Books\x.epub: denied") == "Can't read … denied"
    assert s("copy to C:/lib/a failed") == "copy to … failed"
    # Not folders: web addresses and ratios stay as they are.
    assert s("Prowlarr said 1/2 indexers failed") == "Prowlarr said 1/2 indexers failed"
    assert s("Can't reach http://prowlarr:9696/api") == "Can't reach http://prowlarr:9696/api"
    assert s(None) is None


def test_an_admin_still_sees_the_whole_error():
    _seed()
    with TestClient(app) as c:
        assert c.post("/api/auth/login", json={"username": "Ada", "password": PW}).status_code == 200
        assert DL in c.get("/api/history").text


def test_live_events_hide_folder_paths_from_users():
    """The WebSocket sends a User the event with folder paths scrubbed."""
    from bindarr.api.system import _scrubbed

    event = {"type": "import_failed", "book": "Dune",
             "error": "No ebook in /downloads/secret/Dune and C:\\Media\\Books",
             "nested": [{"path": "/library/Frank Herbert/Dune.epub"}], "n": 3}
    out = _scrubbed(event)
    text = repr(out)
    assert "/downloads/secret" not in text and "C:\\\\Media" not in text and "/library/Frank" not in text
    assert out["type"] == "import_failed" and out["book"] == "Dune" and out["n"] == 3
