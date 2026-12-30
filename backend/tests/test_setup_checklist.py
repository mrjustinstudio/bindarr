"""First-run setup checklist: steps turn done when Bindarr sees them set up
(nothing contacts an outside service), Skip and the strip's Dismiss are
remembered, and only admins reach it."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from bindarr import runtime_config, users
from bindarr.config import settings
from bindarr.db import Base, engine
from bindarr.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    lib = tmp_path / "library"
    lib.mkdir()
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings.__class__, "library_dir", property(lambda self: lib))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with TestClient(app) as c:
        yield c
    Base.metadata.drop_all(engine)


def steps(c):
    return {s["key"]: s for s in c.get("/api/setup").json()["steps"]}


def test_a_new_install_has_steps_left_and_shows_the_strip(client):
    body = client.get("/api/setup").json()
    assert [s["key"] for s in body["steps"]] == ["library", "indexer", "download", "metadata", "notifications", "books"]
    s = {x["key"]: x for x in body["steps"]}
    assert s["library"]["done"] is True  # the library folder exists and is writable
    assert s["indexer"]["done"] is False and s["indexer"]["to"] == "/settings/indexers"
    assert body["left"] == 5 and body["show_strip"] is True


def test_a_step_turns_done_once_set_up(client):
    runtime_config.set_("prowlarr_url", "http://prowlarr.example.test:9696")
    runtime_config.set_("prowlarr_api_key", "made-up")
    runtime_config.set_("qbittorrent_url", "http://qbit.example.test:8080")
    s = steps(client)
    assert s["indexer"]["done"] and s["download"]["done"]


def test_skip_undo_and_dismiss_are_remembered(client):
    body = client.post("/api/setup/skip", json={"key": "metadata"}).json()
    assert {x["key"]: x for x in body["steps"]}["metadata"]["skipped"] is True and body["left"] == 4
    assert client.post("/api/setup/skip", json={"key": "nope"}).status_code == 404
    body = client.post("/api/setup/unskip", json={"key": "metadata"}).json()
    assert body["left"] == 5
    body = client.post("/api/setup/dismiss").json()
    assert body["dismissed"] is True and body["show_strip"] is False
    assert client.get("/api/setup").json()["show_strip"] is False


def test_only_admins():
    assert not users.allowed("user", "GET", "/api/setup")
    assert not users.allowed("user", "POST", "/api/setup/skip")
