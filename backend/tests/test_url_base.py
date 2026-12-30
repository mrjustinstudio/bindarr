"""URL base: the whole app under a sub-path (urlbase.py)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from bindarr import runtime_config, urlbase
from bindarr.config import settings
from bindarr.db import Base, engine
from bindarr.main import _render_index_html, _static_dir, app


@pytest.fixture(autouse=True)
def _reset(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    runtime_config.set_("auto_backup_enabled", "false")
    runtime_config.set_("auth_method", "none")
    yield
    urlbase.set_current("")
    Base.metadata.drop_all(engine)


@pytest.fixture
def under_prefix(monkeypatch):
    monkeypatch.setattr(settings, "url_base", "/bindarr")
    with TestClient(app) as c:
        assert urlbase.current() == "/bindarr"
        yield c


@pytest.mark.parametrize(
    ("raw", "want"),
    [("", ""), ("/", ""), ("bindarr", "/bindarr"), (" /bindarr/ ", "/bindarr"), ("/a/b-c", "/a/b-c")],
)
def test_normalize(raw, want):
    assert urlbase.normalize(raw) == want


@pytest.mark.parametrize("bad", ["/a b", "/../x", "/x?y=1", "/x#y", "http://x"])
def test_normalize_refuses(bad):
    with pytest.raises(ValueError):
        urlbase.normalize(bad)


def test_default_is_root_and_unchanged():
    with TestClient(app) as c:
        assert urlbase.current() == ""
        assert c.get("/api/health").json()["status"] in ("ok", "fail")
        html = c.get("/").text
    assert '<base href="/" />' in html
    assert '<meta name="bindarr-url-base" content="" />' in html


def test_api_pages_and_assets_under_the_prefix(under_prefix):
    c = under_prefix
    assert c.get("/bindarr/api/system/status").status_code == 200
    assert c.get("/bindarr/api/health").json()["version"]
    page = c.get("/bindarr/settings/host")
    assert page.status_code == 200
    assert '<base href="/bindarr/" />' in page.text
    assert '<meta name="bindarr-url-base" content="/bindarr" />' in page.text
    assert c.get("/bindarr/favicon.svg").status_code == 200
    assert c.get("/bindarr/manifest.webmanifest").status_code == 200


def test_the_bare_prefix_redirects_to_its_folder(under_prefix):
    r = under_prefix.get("/bindarr?x=1", follow_redirects=False)
    assert r.status_code == 307
    assert r.headers["location"] == "/bindarr/?x=1"


def test_paths_outside_the_prefix_still_answer(under_prefix):
    # Container health checks call 127.0.0.1:8000/api/... directly, and a
    # proxy that strips the prefix sends plain paths: neither may break.
    assert under_prefix.get("/api/health").status_code in (200, 503)
    assert under_prefix.get("/", follow_redirects=False).status_code == 200


def test_ical_feed_under_the_prefix(under_prefix):
    r = under_prefix.get("/bindarr/api/calendar/feed.ics")
    assert r.status_code == 200
    assert r.text.startswith("BEGIN:VCALENDAR")


def test_websocket_events_under_the_prefix(under_prefix):
    with under_prefix.websocket_connect("/bindarr/api/ws/events") as ws:
        assert ws.receive_json()["type"] == "hello"


def test_auth_still_guards_the_api_under_the_prefix(under_prefix):
    runtime_config.set_("api_key", "k" * 32)
    runtime_config.set_("auth_method", "forms")
    assert under_prefix.get("/bindarr/api/system/checks").status_code == 401
    assert under_prefix.get("/bindarr/api/system/checks", headers={"X-Api-Key": "k" * 32}).status_code == 200
    assert under_prefix.get("/bindarr/api/health").status_code in (200, 503)


def test_settings_save_validates_and_reports_pending():
    with TestClient(app) as c:
        assert c.put("/api/settings", json={"url_base": "/a b"}).status_code == 422
        body = c.put("/api/settings", json={"url_base": "bindarr/"}).json()
        assert body["url_base"] == "/bindarr"
        assert body["url_base_active"] == ""  # until a restart
        assert c.put("/api/settings", json={"url_base": ""}).json()["url_base"] == ""


def test_clearing_beats_the_env_value(monkeypatch):
    monkeypatch.setattr(settings, "url_base", "/fromenv")
    with TestClient(app) as c:
        assert c.get("/api/settings").json()["url_base"] == "/fromenv"
        assert c.put("/api/settings", json={"url_base": ""}).json()["url_base"] == ""
    assert urlbase.load() == ""


def test_index_without_a_base_tag_gets_one(tmp_path):
    (tmp_path / "index.html").write_text("<html><head><title>x</title></head><body></body></html>")
    urlbase.set_current("/b")
    html = _render_index_html(tmp_path)
    assert '<base href="/b/" />' in html and 'content="/b"' in html
    assert _static_dir.is_dir()


def test_api_docs_under_the_prefix(under_prefix):
    page = under_prefix.get("/bindarr/docs")
    assert page.status_code == 200
    assert "'/bindarr/openapi.json'" in page.text or '"/bindarr/openapi.json"' in page.text
    assert under_prefix.get("/bindarr/openapi.json").json()["info"]["title"] == "Bindarr"


@pytest.mark.parametrize("path", [
    "/bindarr/bindarr/api/settings",
    "/bindarr/bindarr/api/security/api-key",
    "/bindarr/bindarr/bindarr/api/settings",
])
def test_a_doubled_prefix_never_skips_sign_in(under_prefix, path):
    """The router strips the base a second time (root_path); the sign-in
    check must read that same path, or /base/base/api/... gets in signed out."""
    runtime_config.set_("api_key", "k" * 32)
    runtime_config.set_("auth_method", "forms")
    r = under_prefix.get(path)
    # Refused, or not an API route at all (the page's index.html): never
    # the settings themselves.
    is_page = r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    assert r.status_code in (401, 404) or is_page, (path, r.status_code)
    assert "application/json" not in r.headers.get("content-type", "") or r.status_code != 200
    assert under_prefix.post(path.replace("settings", "security/api-key/generate")).status_code in (401, 404, 405)


def test_route_path_matches_starlette():
    from starlette._utils import get_route_path

    from bindarr.security import route_path

    for scope in ({"path": "/a/b", "root_path": ""}, {"path": "/x/api/s", "root_path": "/x"},
                  {"path": "/x", "root_path": "/x"}, {"path": "/xy/api", "root_path": "/x"},
                  {"path": "/x/x/api/s", "root_path": "/x"}):
        assert route_path(scope) == get_route_path(scope)
