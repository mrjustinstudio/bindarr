"""No request body over 1 MB is read, signed in or not (main.MAX_BODY),
except the uploads, which have their own limits just above their routes'
own checks: a cover, a reading-list CSV, a database to move over from and a
database to restore."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from bindarr import db, main, runtime_config, security
from bindarr.api import books as books_api
from bindarr.api import import_lists as lists_api
from bindarr.api import system as system_api
from bindarr.config import settings
from bindarr.db import Base, engine
from bindarr.main import app
from bindarr.models import Author, Book
from bindarr.security import AUTH_DEFAULT_RC_KEY, AUTH_METHOD_RC_KEY
from bindarr.services import readarr_import as ri

MB = 1024 * 1024
SQLITE = b"SQLite format 3\x00"


@pytest.fixture(autouse=True)
def _reset(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    runtime_config.set_("api_key", "")
    app.state.login_throttle = None
    app.state.name_throttle = None
    yield
    Base.metadata.drop_all(engine)


def _fresh_install(monkeypatch):
    """A new install: sign-in on, no account yet (conftest opens tests)."""
    monkeypatch.setattr(security, "DEFAULT_AUTH_METHOD", "forms")
    runtime_config.set_(AUTH_METHOD_RC_KEY, "")
    runtime_config.set_(AUTH_DEFAULT_RC_KEY, "1")


def _big(n: int) -> bytes:
    return b'{"username": "nobody", "password": "' + b"x" * n + b'"}'


def _pieces(total: int):
    """Sent in pieces, with no length given beforehand (chunked)."""
    sent = 0
    while sent < total:
        yield b"x" * 65536
        sent += 65536


def test_the_whole_app_reads_at_most_a_megabyte():
    assert main.MAX_BODY == MB


@pytest.mark.parametrize("path", ["/api/auth/login", "/api/auth/setup"])
def test_before_sign_in_a_big_body_is_refused_unread(monkeypatch, path):
    _fresh_install(monkeypatch)
    with TestClient(app) as c:
        r = c.post(path, content=_big(MB + 10), headers={"content-type": "application/json"})
        assert r.status_code == 413, r.text
        r = c.post(path, content=_pieces(3 * MB), headers={"content-type": "application/json"})
        assert r.status_code == 413, r.text
        # An everyday request still goes through as before.
        assert c.post(path, json={"username": "x", "password": "short"}).status_code in (400, 401, 422)


def test_signed_in_routes_have_the_same_limit():
    with TestClient(app) as c:
        r = c.put("/api/settings", content=b'{"prowlarr_url": "' + b"x" * (2 * MB) + b'"}',
                  headers={"content-type": "application/json"})
        assert r.status_code == 413
        r = c.post("/api/wanted/bulk/monitor", content=_pieces(2 * MB), headers={"content-type": "application/json"})
        assert r.status_code == 413


def _book() -> int:
    with db.SessionLocal() as s:
        a = Author(name="Frank Herbert")
        s.add(a)
        s.flush()
        b = Book(title="Dune", author_id=a.id)
        s.add(b)
        s.commit()
        return b.id


def test_a_cover_of_a_few_megabytes_still_uploads_and_a_huge_one_is_said():
    book_id = _book()
    with TestClient(app) as c:
        png = b"\x89PNG\r\n\x1a\n" + b"x" * (3 * MB)
        r = c.post(f"/api/books/{book_id}/cover", files={"file": ("c.png", png, "image/png")})
        assert r.status_code == 200, r.text
        big = b"x" * (books_api.MAX_COVER_UPLOAD + 1)
        r = c.post(f"/api/books/{book_id}/cover", files={"file": ("c.png", big, "image/png")})
        assert r.status_code == 413
        assert r.json()["detail"] == "The image is larger than 20 MB."


def test_a_csv_of_a_few_megabytes_still_uploads_and_a_huge_one_is_said():
    row = b"Some Book,Some Author,to-read\n"
    body = b"Title,Author,Exclusive Shelf\n" + row * (3 * MB // len(row))
    with TestClient(app) as c:
        r = c.post("/api/import-lists/csv", data={"name": "mine"}, files={"file": ("l.csv", body, "text/csv")})
        assert r.status_code != 413, r.text
        big = b"x" * (lists_api.MAX_CSV_BYTES + 1)
        r = c.post("/api/import-lists/csv", data={"name": "big"}, files={"file": ("l.csv", big, "text/csv")})
        assert r.status_code == 413
        assert r.json()["detail"] == "file is larger than 20 MB"


@pytest.mark.parametrize("path", ["/api/moving-over/readarr/file", "/api/moving-over/mylar/file",
                                  "/api/system/db/restore"])
def test_the_database_uploads_take_more_than_a_megabyte(path):
    db_file = SQLITE + b"x" * (3 * MB)
    with TestClient(app) as c:
        r = c.post(path, files={"file": ("x.db", db_file, "application/octet-stream")})
        # Past the general limit and still read by the route itself (which
        # may not like a fake database, but answers in its own words).
        assert r.status_code != 413, r.text


def test_each_upload_route_allows_just_over_its_own_check():
    from bindarr import api
    from bindarr.api import moving_over, moving_over_more

    def limit(module, path):
        return next(r.max_body_size for r in module.router.routes if r.path == path)

    assert limit(books_api, "/{book_id}/cover") == books_api.MAX_COVER_UPLOAD + MB
    assert limit(lists_api, "/csv") == lists_api.MAX_CSV_BYTES + MB
    assert limit(moving_over, "/moving-over/readarr/file") == ri.MAX_UPLOAD + MB
    assert limit(moving_over_more, "/moving-over/{app}/file") == ri.MAX_UPLOAD + MB
    assert limit(system_api, "/system/db/restore") == system_api.MAX_RESTORE + MB
    # No other route has a limit of its own: they all have the app's 1 MB.
    others = [
        (getattr(m, "__name__", "?"), r.path)
        for m in vars(api).values() if hasattr(m, "router")
        for r in getattr(m.router, "routes", []) if getattr(r, "max_body_size", None) is not None
    ]
    assert sorted(others) == sorted([
        ("bindarr.api.books", "/{book_id}/cover"), ("bindarr.api.import_lists", "/csv"),
        ("bindarr.api.moving_over", "/moving-over/readarr/file"),
        ("bindarr.api.moving_over_more", "/moving-over/{app}/file"),
        ("bindarr.api.system", "/system/db/restore"),
    ])
