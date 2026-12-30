"""Daily update check: mocked GitHub only, never the real one."""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import httpx
import pytest

from bindarr import runtime_config
from bindarr.config import settings
from bindarr.db import Base, engine
from bindarr.services import update_check
from bindarr.services.update_check import check as real_check  # before conftest stubs it


@pytest.fixture(autouse=True)
def _reset(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def _github(monkeypatch, status=200, body=None, exc=None):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if exc:
            raise exc
        return httpx.Response(status, json=body if body is not None else [])

    real = httpx.AsyncClient

    def client(*a, **kw):
        kw["transport"] = httpx.MockTransport(handler)
        return real(*a, **kw)

    monkeypatch.setattr(update_check.httpx, "AsyncClient", client)
    return calls


def test_version_rules():
    assert update_check.newer("0.8.0", "0.7.0")
    assert update_check.newer("v1.0.0", "0.9.9")
    assert not update_check.newer("0.7.0", "0.7.0")
    assert not update_check.newer("0.6.9", "0.7.0")
    assert not update_check.newer("0.8.0-rc.1", "0.7.0")  # pre-releases never offered
    assert not update_check.newer("garbage", "0.7.0")
    assert update_check.newer("0.8.0", "0.7.0+abc123")
    # A beta is offered its own full release, and nothing older.
    assert update_check.newer("0.8.0", "0.8.0-beta.1")
    assert not update_check.newer("0.7.1", "0.8.0-beta.1")
    assert not update_check.newer("0.8.0-beta.2", "0.8.0-beta.1")


def test_the_version_reads_as_its_tag():
    from bindarr import _tag_form

    assert _tag_form("0.8.0b1") == "0.8.0-beta.1"
    assert _tag_form("1.0.0rc2") == "1.0.0-rc.2"
    assert _tag_form("1.1.0a3") == "1.1.0-alpha.3"
    assert _tag_form("0.7.1") == "0.7.1"
    assert _tag_form("0.0.0+unknown") == "0.0.0+unknown"


async def test_a_beta_sees_its_full_release_as_newer(monkeypatch):
    _github(monkeypatch, body=[
        {"tag_name": "v0.8.0", "body": "- Manga", "published_at": "2027-01-10T00:00:00Z"},
        {"tag_name": "v0.7.1", "body": "- Fixes", "published_at": "2026-12-30T00:00:00Z"},
    ])
    await real_check(force=True)
    out = update_check.releases(current="0.8.0-beta.1")
    assert out["update_available"] is True
    new, old = out["releases"]
    assert new["is_newer"] and not new["is_current"]
    assert not old["is_newer"] and not old["is_current"]


async def test_a_newer_release_is_offered(monkeypatch):
    calls = _github(monkeypatch, body=[{
        "tag_name": "v0.8.0", "html_url": "https://github.com/mrjustinstudio/bindarr/releases/tag/v0.8.0",
        "published_at": "2027-01-10T00:00:00Z", "prerelease": False, "draft": False,
    }])
    st = await real_check(force=True)
    assert len(calls) == 1
    assert calls[0].url == update_check.RELEASES_URL
    assert "authorization" not in {k.lower() for k in calls[0].headers}
    assert st["latest"] == "0.8.0"
    assert st["update_available"] is update_check.newer("0.8.0", st["current"])
    assert st["url"].endswith("v0.8.0")


async def test_checks_once_a_day(monkeypatch):
    calls = _github(monkeypatch, body=[{"tag_name": "v0.8.0"}])
    now = datetime(2027, 1, 1, 12, 0)
    await real_check(now=now)
    assert await real_check(now=now + timedelta(hours=23)) is None
    await real_check(now=now + timedelta(hours=25))
    assert len(calls) == 2


async def test_a_prerelease_keeps_the_last_full_release(monkeypatch):
    runtime_config.set_(update_check.STATE_KEY, json.dumps({"latest": "0.7.0"}))
    _github(monkeypatch, body=[{"tag_name": "v0.8.0-rc.1", "prerelease": True}])
    st = await real_check(force=True)
    assert st["latest"] == "0.7.0"


async def test_offline_fails_quietly(monkeypatch):
    _github(monkeypatch, exc=httpx.ConnectError("offline"))
    st = await real_check(force=True)
    assert st["error"].startswith("Couldn't reach GitHub")
    assert st["update_available"] is False


async def test_turned_off_asks_nothing(monkeypatch):
    calls = _github(monkeypatch, body=[{"tag_name": "v9.0.0"}])
    runtime_config.set_(update_check.ENABLED_KEY, "false")
    assert await real_check() is None
    assert calls == []
    runtime_config.set_(update_check.STATE_KEY, json.dumps({"latest": "9.0.0"}))
    assert update_check.status()["update_available"] is False


async def test_keeps_every_full_release_with_notes_newest_first(monkeypatch):
    _github(monkeypatch, body=[
        {"tag_name": "v0.7.0", "name": "Bindarr 0.7.0", "body": "- Light mode", "published_at": "2026-12-01T00:00:00Z",
         "html_url": "https://github.com/mrjustinstudio/bindarr/releases/tag/v0.7.0"},
        {"tag_name": "v0.9.0-rc.1", "prerelease": True, "body": "not listed"},
        {"tag_name": "v0.8.0", "body": "## New\n- Manga", "published_at": "2027-01-10T00:00:00Z",
         "html_url": "https://github.com/mrjustinstudio/bindarr/releases/tag/v0.8.0"},
        {"tag_name": "v0.8.1", "draft": True},
        {"tag_name": "nightly"},
    ])
    await real_check(force=True)
    out = update_check.releases(current="0.7.0")
    assert [r["version"] for r in out["releases"]] == ["0.8.0", "0.7.0"]
    assert out["latest"] == "0.8.0"
    assert out["update_available"] is True
    new, cur = out["releases"]
    assert new["notes"] == "## New\n- Manga" and new["is_newer"] and not new["is_current"]
    assert cur["is_current"] and not cur["is_newer"] and cur["name"] == "Bindarr 0.7.0"
    assert "docker compose pull" in out["install"]["compose"]
    assert out["install"]["guide_url"].startswith("https://")


async def test_long_notes_are_cut(monkeypatch):
    _github(monkeypatch, body=[{"tag_name": "v0.8.0", "body": "x" * (update_check.NOTES_MAX + 50)}])
    await real_check(force=True)
    notes = update_check.releases(current="0.7.0")["releases"][0]["notes"]
    assert len(notes) <= update_check.NOTES_MAX + 3 and notes.endswith("…")


async def test_no_releases_yet(monkeypatch):
    _github(monkeypatch, status=404)
    await real_check(force=True)
    out = update_check.releases(current="0.7.0")
    assert out["releases"] == [] and out["latest"] is None and out["update_available"] is False


def test_updates_endpoint():
    from bindarr.api.system import update_history

    runtime_config.set_(update_check.STATE_KEY, json.dumps({
        "latest": "0.8.0", "releases": [{"version": "0.8.0", "notes": "- Manga", "url": None, "published_at": None, "name": None}],
    }))
    body = update_history()
    assert body["releases"][0]["version"] == "0.8.0"
    assert "install" in body and body["releases_page"].startswith("https://github.com/")
