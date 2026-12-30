"""Every PATCH and PUT that takes a JSON body: a sent null, text that is too
long, and text with a broken character (a lone surrogate, which SQLite can't
store) are refused with a 4xx or taken as "not sent", never a 500."""

from __future__ import annotations

import typing

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from pydantic import BaseModel

from bindarr import api, db, runtime_config
from bindarr.config import settings
from bindarr.db import Base, engine
from bindarr.main import app
from bindarr.models import Author, Book, Series


def _routes():
    """(method, full path, body model) for every PATCH/PUT with a JSON body."""
    out = []
    for name in dir(api):
        mod = getattr(api, name)
        router = getattr(mod, "router", None)
        if router is None or mod is api:
            continue
        prefix = {"ebooks": "/ebooks", "audiobooks": "/audiobooks", "comics": "/comics", "magazines": "/magazines",
                  "manga": "/manga", "authors": "/authors", "books": "/books", "series": "/series",
                  "settings": "/settings", "quality": "/quality", "indexers": "/indexers", "queue": "/queue",
                  "import_files": "/import", "wanted": "/wanted", "import_lists": "/import-lists",
                  "calendar": "/calendar", "notifications": "/notifications", "history": "/history",
                  "blocklist": "/blocklist", "comicvine": "/comicvine", "search": "/search"}.get(name, "")
        for r in router.routes:
            if not isinstance(r, APIRoute):
                continue
            for m in r.methods & {"PATCH", "PUT"}:
                body = r.body_field
                model = getattr(body, "type_", None) if body else None
                ann = getattr(getattr(body, "field_info", None), "annotation", None)
                model = model or ann
                if isinstance(model, type) and issubclass(model, BaseModel):
                    out.append((m, "/api" + prefix + r.path, model))
    return sorted(set(out), key=lambda x: (x[1], x[0]))


ROUTES = _routes()


def _fill(path: str) -> str:
    import re

    return re.sub(r"\{[^}]+\}", "1", path)


def _text_fields(model: type[BaseModel]) -> list[str]:
    out = []
    for name, f in model.model_fields.items():
        args = typing.get_args(f.annotation) or (f.annotation,)
        if str in args:
            out.append(name)
    return out


@pytest.fixture(autouse=True)
def _world(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    runtime_config.set_("auth_method", "none")
    with db.SessionLocal() as s:
        a = Author(name="A")
        s.add(a)
        s.flush()
        s.add(Series(name="S", author_id=a.id))
        for k in ("want_ebook", "want_audiobook", "want_comic", "want_magazine", "want_manga"):
            s.add(Book(title="T", author_id=a.id, **{k: True}))
        s.commit()
    yield
    Base.metadata.drop_all(engine)


def test_there_are_routes_to_check():
    paths = {p for _m, p, _model in ROUTES}
    assert "/api/ebooks/{book_id}" in paths and "/api/manga/{book_id}" in paths
    assert len(ROUTES) >= 10


@pytest.mark.parametrize(("method", "path", "model"), ROUTES, ids=[f"{m} {p}" for m, p, _ in ROUTES])
def test_null_long_and_broken_text_never_500(method, path, model):
    url = _fill(path)
    bad = []
    with TestClient(app, raise_server_exceptions=False) as c:
        for name in model.model_fields:
            r = c.request(method, url, json={name: None})
            if r.status_code >= 500:
                bad.append(f"{name}=null")
        for name in _text_fields(model):
            if c.request(method, url, json={name: "a" * 100_000}).status_code >= 500:
                bad.append(f"{name}=long")
            r = c.request(method, url, content=f'{{"{name}": "a\\ud800b"}}', headers={"content-type": "application/json"})
            if r.status_code >= 500:
                bad.append(f"{name}=broken")
            elif r.status_code == 422 and "broken character" in r.text:
                pass
    assert not bad, " ".join(bad)


@pytest.mark.parametrize(("kind", "body"), [
    ("ebooks", {"clear_series": False, "want_manga": None}),
    ("magazines", {"clear_series": False, "want_manga": None}),
    ("manga", {"status": None}),
    ("audiobooks", {"title": "a" * 501}),
    ("comics", {"title": "a" * 501}),
])
def test_the_public_runs_cases_are_refused(kind, body):
    with TestClient(app) as c:
        book_id = c.get(f"/api/{kind}").json()[0]["id"]
        r = c.patch(f"/api/{kind}/{book_id}", json=body)
        assert r.status_code == 422
        assert c.get(f"/api/books/{book_id}").json()["title"] == "T"


def test_a_field_not_sent_is_left_alone_and_a_value_still_saves():
    with TestClient(app) as c:
        book_id = c.get("/api/ebooks").json()[0]["id"]
        r = c.patch(f"/api/ebooks/{book_id}", json={"want_audiobook": True})
        assert r.status_code == 200
        b = c.get(f"/api/books/{book_id}").json()
        assert b["want_audiobook"] is True and b["want_ebook"] is True and b["monitored"] is True


def test_a_broken_character_is_refused_and_a_real_one_kept():
    with TestClient(app) as c:
        book_id = c.get("/api/ebooks").json()[0]["id"]
        hdr = {"content-type": "application/json"}
        r = c.patch(f"/api/ebooks/{book_id}", content='{"title": "a\\ud800"}', headers=hdr)
        assert r.status_code == 422 and "broken character" in r.json()["detail"]
        r = c.patch(f"/api/ebooks/{book_id}", content='{"title": "Smile \\ud83d\\ude00"}', headers=hdr)
        assert r.status_code == 200 and r.json()["title"] == "Smile \U0001f600"


@pytest.mark.parametrize(("body", "bad"), [
    (b'{"a": "plain"}', False),
    (b'{"a": "\\ud83d\\ude00"}', False),
    (b'{"a": "\\uD83D\\uDE00"}', False),
    (b'{"a": "\\\\ud800"}', False),  # a backslash, then the letters
    (b'{"a": "\\ud800"}', True),
    (b'{"a": "\\udc00"}', True),
    (b'{"a": "\\ud800x\\udc00"}', True),
    (b'{"a": "\\ud800\\ud800\\udc00"}', True),
])
def test_broken_character_detector(body, bad):
    from bindarr.textcheck import broken

    assert broken(body) is bad
