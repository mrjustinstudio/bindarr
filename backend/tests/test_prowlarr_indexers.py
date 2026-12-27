"""Choosing which Prowlarr indexers Bindarr searches, and the search timeout.

Prowlarr is a fake (httpx.MockTransport); nothing real is contacted.
"""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from bindarr import runtime_config
from bindarr.config import settings
from bindarr.db import Base, engine
from bindarr.indexers import prowlarr
from bindarr.indexers.prowlarr import ProwlarrIndexer
from bindarr.main import app

KEY = "prowlarr-test-key"
INDEXERS = [
    {"id": 3, "name": "SlowPublic", "protocol": "torrent", "privacy": "public", "enable": True},
    {"id": 1, "name": "privatebooks", "protocol": "torrent", "privacy": "private", "enable": True},
    {"id": 7, "name": "OffSite", "protocol": "usenet", "privacy": "private", "enable": False},
    {"name": "no id, skipped"},
]


@pytest.fixture(autouse=True)
def _db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


class FakeProwlarr:
    def __init__(self):
        self.searches: list[httpx.QueryParams] = []
        self.timeouts: list[object] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.timeouts.append(request.extensions.get("timeout"))
        if request.headers.get("x-api-key") != KEY:
            return httpx.Response(401)
        if request.url.path == "/api/v1/indexer":
            return httpx.Response(200, json=INDEXERS)
        if request.url.path == "/api/v1/search":
            self.searches.append(request.url.params)
            return httpx.Response(200, json=[{"guid": "g1", "title": "Dune [EPUB]", "indexer": "privatebooks"}])
        return httpx.Response(404)


@pytest.fixture
def fake(monkeypatch):
    f = FakeProwlarr()
    real = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(f)
        return real(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)
    return f


def _configure(**extra):
    runtime_config.set_("prowlarr_url", "http://prowlarr.test")
    runtime_config.set_("prowlarr_api_key", KEY)
    for k, v in extra.items():
        runtime_config.set_(k, v)


def test_parse_indexer_ids_ignores_junk_and_repeats():
    assert prowlarr.parse_indexer_ids("3, 1,x,,3, 12") == [3, 1, 12]
    assert prowlarr.parse_indexer_ids(None) == []
    assert prowlarr.parse_indexer_ids("") == []


def test_timeout_defaults_to_60_and_is_clamped():
    assert prowlarr.configured_timeout() == 60
    runtime_config.set_(prowlarr.TIMEOUT_KEY, "5")
    assert prowlarr.configured_timeout() == 10
    runtime_config.set_(prowlarr.TIMEOUT_KEY, "9999")
    assert prowlarr.configured_timeout() == 300
    runtime_config.set_(prowlarr.TIMEOUT_KEY, "abc")
    assert prowlarr.configured_timeout() == 60


async def test_search_asks_every_indexer_when_none_chosen(fake):
    _configure()
    releases = await ProwlarrIndexer.from_config().search("Dune", categories=[7020])
    assert [r.title for r in releases] == ["Dune [EPUB]"]
    params = fake.searches[0]
    assert params.get_list("indexerIds") == []
    assert params.get_list("categories") == ["7020"]
    # The default timeout (60 s) reaches the request.
    assert fake.timeouts[0]["read"] == 60


async def test_search_asks_only_the_chosen_indexers(fake):
    _configure(prowlarr_indexer_ids="1,7", prowlarr_timeout_seconds="90")
    await ProwlarrIndexer.from_config().search("Dune")
    assert fake.searches[0].get_list("indexerIds") == ["1", "7"]
    assert fake.timeouts[0]["read"] == 90


def test_settings_round_trip_the_choice_and_timeout():
    c = TestClient(app)
    view = c.get("/api/settings").json()
    assert view["prowlarr_indexer_ids"] == []
    assert view["prowlarr_timeout_seconds"] == 60

    r = c.put("/api/settings", json={"prowlarr_indexer_ids": [1, 7, 1], "prowlarr_timeout_seconds": 45})
    assert r.status_code == 200
    assert r.json()["prowlarr_indexer_ids"] == [1, 7]
    assert r.json()["prowlarr_timeout_seconds"] == 45
    assert runtime_config.get("prowlarr_indexer_ids") == "1,7"

    # An empty list goes back to "all indexers".
    r = c.put("/api/settings", json={"prowlarr_indexer_ids": []})
    assert r.json()["prowlarr_indexer_ids"] == []
    assert not runtime_config.get("prowlarr_indexer_ids")


def test_settings_refuse_a_timeout_out_of_bounds():
    c = TestClient(app)
    assert c.put("/api/settings", json={"prowlarr_timeout_seconds": 5}).status_code == 422
    assert c.put("/api/settings", json={"prowlarr_timeout_seconds": 301}).status_code == 422


def test_indexer_list_names_each_one_and_shows_the_choice(fake):
    _configure(prowlarr_indexer_ids="1")
    body = TestClient(app).get("/api/indexers/prowlarr/indexers").json()
    assert body["error"] is None
    assert body["selected"] == [1]
    assert [i["name"] for i in body["indexers"]] == ["OffSite", "privatebooks", "SlowPublic"]
    off = next(i for i in body["indexers"] if i["id"] == 7)
    assert off["enabled"] is False and off["protocol"] == "usenet"
    assert KEY not in str(body)


def test_indexer_list_says_why_when_prowlarr_cant_be_asked(fake):
    c = TestClient(app)
    body = c.get("/api/indexers/prowlarr/indexers").json()
    assert body["indexers"] == [] and "required" in body["error"]

    _configure(prowlarr_api_key="wrong")
    body = c.get("/api/indexers/prowlarr/indexers").json()
    assert body["error"] == "Authentication failed — check API key"
