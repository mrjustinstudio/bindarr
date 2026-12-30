"""No number makes a 500 (Schemathesis found this in The Vault's first run):
an id past what SQLite holds is the asker's mistake, answered 422. Every
route with a number in its path is asked with 2^63 and -(2^100)."""

from __future__ import annotations

import re

import httpx
import pytest
from fastapi.testclient import TestClient

from bindarr import runtime_config
from bindarr.config import settings
from bindarr.db import Base, engine
from bindarr.main import app

TOO_BIG = (2**63, -(2**100))


@pytest.fixture(autouse=True)
def _reset(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    runtime_config.set_("auth_method", "none")

    def refuse(*_a, **_k):
        raise httpx.ConnectError("no outside requests in tests")

    async def arefuse(*_a, **_k):
        raise httpx.ConnectError("no outside requests in tests")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", arefuse)
    yield
    Base.metadata.drop_all(engine)


def _number_routes():
    spec = app.openapi()
    for path, ops in spec["paths"].items():
        for method, op in ops.items():
            names = [p["name"] for p in op.get("parameters", [])
                     if p.get("in") == "path" and p.get("schema", {}).get("type") == "integer"]
            if names:
                yield method.upper(), path, names


ROUTES = sorted(_number_routes())
# Never asked here: they stop the app or end the session.
SKIP = re.compile(r"/restart|/shutdown|/logout")


def test_there_are_number_routes_to_check():
    assert len(ROUTES) > 40


@pytest.mark.parametrize("n", TOO_BIG)
def test_no_number_in_a_path_makes_a_500(n):
    c = TestClient(app, raise_server_exceptions=False)
    bad = []
    for method, path, names in ROUTES:
        if SKIP.search(path):
            continue
        url = path
        for name in names:
            url = url.replace("{" + name + "}", str(n))
        url = re.sub(r"\{[^}]+\}", "x", url)  # any other path part
        r = c.request(method, url, json={})
        if r.status_code >= 500:
            bad.append(f"{method} {path} -> {r.status_code}")
    assert not bad, bad


def test_too_big_offsets_and_ids_in_the_query_are_422():
    c = TestClient(app, raise_server_exceptions=False)
    for url in ("/api/ebooks?limit=5&offset=9223372036854775808",
                "/api/wanted?limit=5&offset=9223372036854775808"):
        assert c.get(url).status_code == 422, url
    r = c.get("/api/ebooks/9223372036854775808")
    assert r.status_code == 422 and r.json()["detail"] == "That number is too big."
