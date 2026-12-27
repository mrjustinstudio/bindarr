"""Audiobookshelf rescan after an import (and the shared library_refresh
helper that also asks Kavita). Audiobookshelf is a fake (MockTransport)."""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from bindarr import runtime_config
from bindarr.config import settings
from bindarr.db import Base, engine
from bindarr.main import app
from bindarr.services import audiobookshelf, kavita, library_refresh

KEY = "abs-key-secret"
LIBRARIES = {
    "libraries": [
        {"id": "lib-audio", "name": "Audiobooks", "folders": [{"fullPath": "/audiobooks"}]},
        {"id": "lib-ebooks", "name": "Ebooks", "folders": [{"fullPath": "/books/"}]},
        {"id": "lib-pod", "name": "Podcasts", "folders": [{"fullPath": "/podcasts"}]},
    ]
}


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


class FakeABS:
    def __init__(self, key=KEY):
        self.key = key
        self.calls: list[tuple[str, str]] = []

    def __call__(self, request):
        self.calls.append((request.method, request.url.path))
        if request.headers.get("authorization") != f"Bearer {self.key}":
            return httpx.Response(401)
        if request.url.path == "/api/libraries":
            return httpx.Response(200, json=LIBRARIES)
        if request.url.path.endswith("/scan"):
            return httpx.Response(200, text="OK")
        return httpx.Response(404)


def _serve(monkeypatch, handler):
    real = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)


def test_libraries_for_picks_only_libraries_holding_the_files():
    libs = LIBRARIES["libraries"]
    assert audiobookshelf.libraries_for(["/audiobooks/Herbert/Dune/01.mp3", "/books/x.epub"], libs) == [
        "lib-audio", "lib-ebooks",
    ]
    assert audiobookshelf.libraries_for(["/audiobooks-old/x.mp3"], libs) == []


async def test_nothing_happens_until_set_up(monkeypatch):
    fake = FakeABS()
    _serve(monkeypatch, fake)
    assert await audiobookshelf.scan_after_import(["/audiobooks/a.mp3"]) == 0
    assert fake.calls == []


async def test_scan_after_import_maps_paths_and_scans_matching_libraries(monkeypatch):
    fake = FakeABS()
    _serve(monkeypatch, fake)
    runtime_config.set_("audiobookshelf_url", "http://abs.test/")
    runtime_config.set_("audiobookshelf_api_key", KEY)
    runtime_config.set_("audiobookshelf_path_map", "/library/Audiobooks=/audiobooks")
    n = await audiobookshelf.scan_after_import(["/library/Audiobooks/Herbert/Dune", "/library/Comics/x.cbz"])
    assert n == 1
    assert fake.calls == [("GET", "/api/libraries"), ("POST", "/api/libraries/lib-audio/scan")]


async def test_without_a_map_paths_are_used_as_they_are(monkeypatch):
    fake = FakeABS()
    _serve(monkeypatch, fake)
    runtime_config.set_("audiobookshelf_url", "http://abs.test")
    runtime_config.set_("audiobookshelf_api_key", KEY)
    assert await audiobookshelf.scan_after_import(["/books/Herbert/Dune.epub"]) == 1
    assert ("POST", "/api/libraries/lib-ebooks/scan") in fake.calls


async def test_a_refused_key_never_raises(monkeypatch):
    _serve(monkeypatch, FakeABS(key="other"))
    runtime_config.set_("audiobookshelf_url", "http://abs.test")
    runtime_config.set_("audiobookshelf_api_key", KEY)
    assert await audiobookshelf.scan_after_import(["/books/a.epub"]) == 0


async def test_library_refresh_asks_both_and_survives_one_failing(monkeypatch):
    async def boom(paths):
        raise RuntimeError("kavita down")

    async def fine(paths):
        return len(paths)

    monkeypatch.setattr(kavita, "scan_after_import", boom)
    monkeypatch.setattr(audiobookshelf, "scan_after_import", fine)
    assert await library_refresh.after_import(["/a", "/b"]) == {"audiobookshelf": 2}
    assert await library_refresh.after_import([]) == {}


def test_test_button_and_write_only_key(monkeypatch):
    _serve(monkeypatch, FakeABS())
    with TestClient(app) as http:
        r = http.post("/api/blocklist/audiobookshelf-test").json()
        assert r["ok"] is False and "needed" in r["error"]

        body = http.put("/api/settings", json={
            "audiobookshelf_url": "http://abs.test",
            "audiobookshelf_api_key": KEY,
        }).json()
        assert body["audiobookshelf_api_key_set"] is True
        assert KEY not in http.get("/api/settings").text

        r = http.post("/api/blocklist/audiobookshelf-test").json()
        assert r["ok"] is True and "3 libraries" in r["detail"]

        runtime_config.set_("audiobookshelf_api_key", "wrong")
        r = http.post("/api/blocklist/audiobookshelf-test").json()
        assert r == {"ok": False, "error": "Audiobookshelf refused the API key (401)"}
