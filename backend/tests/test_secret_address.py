"""A saved key never follows a new address (the rule from the security pass):
save a connection's key, change only its address, and both Save and Test
refuse; the new address is never called, with or without the key. Every
request is recorded by a fake transport; nothing leaves this PC."""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from bindarr import runtime_config
from bindarr.config import settings
from bindarr.db import Base, engine
from bindarr.main import app
from bindarr.services import secret_address

SECRET = "saved-secret-123"


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


@pytest.fixture
def calls(monkeypatch):
    """Every outgoing request, answered 401 by a fake."""
    seen: list[httpx.Request] = []

    async def fake_async(self, request):
        seen.append(request)
        return httpx.Response(401, request=request)

    def fake_sync(self, request):
        seen.append(request)
        return httpx.Response(401, request=request)

    # The network transports only: the test client has its own.
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", fake_async)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", fake_sync)
    return seen


def _old_and_new(key: str) -> tuple[str, list[str]]:
    """A saved value for an address field and new values that move it."""
    if key.endswith("_url"):
        return "http://10.0.0.5:9696/app", [
            "http://evil.example:9696/app",   # host
            "https://10.0.0.5:9696/app",      # scheme
            "http://10.0.0.5:9697/app",       # port
            "http://10.0.0.5:9696/other",     # path
            "http://someone@10.0.0.5:9696/app",  # login name in the address
        ]
    if key.endswith("_port"):
        return "587", ["2525"]
    if key.endswith(("_username", "_user")):
        return "owner", ["someone-else"]
    return "mail.example", ["evil.example"]


GROUPS = secret_address.groups()


@pytest.mark.parametrize("group", GROUPS, ids=[g.name for g in GROUPS])
def test_a_new_address_needs_the_key_again(group, calls):
    c = TestClient(app)
    for addr in group.addresses:
        old, _ = _old_and_new(addr)
        runtime_config.set_(addr, old)
    for s in group.secrets:
        runtime_config.set_(s, SECRET)
    for addr in group.addresses:
        old, news = _old_and_new(addr)
        for new in news:
            r = c.put("/api/settings", json={addr: new})
            assert r.status_code == 422, (group.name, addr, new)
            assert group.name in r.json()["detail"]
            assert runtime_config.get(addr) == old  # nothing saved
            # An empty key field or the page's mask is "the saved one": still refused.
            for s in group.secrets:
                assert c.put("/api/settings", json={addr: new, s: "********"}).status_code == 422
    assert calls == []  # Save never called anyone


def test_the_same_address_written_differently_keeps_the_key():
    c = TestClient(app)
    runtime_config.set_("prowlarr_url", "http://10.0.0.5:80/app/")
    runtime_config.set_("prowlarr_api_key", SECRET)
    for same in ("http://10.0.0.5/app", "HTTP://10.0.0.5:80/app", " http://10.0.0.5/app/ "):
        assert c.put("/api/settings", json={"prowlarr_url": same}).status_code == 200, same
    assert runtime_config.get("prowlarr_api_key") == SECRET


def test_a_new_address_with_its_key_or_with_the_key_cleared_saves():
    c = TestClient(app)
    runtime_config.set_("kavita_url", "http://10.0.0.5:5000")
    runtime_config.set_("kavita_api_key", SECRET)
    r = c.put("/api/settings", json={"kavita_url": "http://10.0.0.9:5000", "kavita_api_key": "new-key"})
    assert r.status_code == 200
    assert runtime_config.get("kavita_url") == "http://10.0.0.9:5000"
    r = c.put("/api/settings", json={"kavita_url": "http://10.0.0.7:5000", "kavita_api_key": ""})
    assert r.status_code == 200
    assert not runtime_config.get("kavita_api_key")


def test_no_saved_key_means_no_question():
    c = TestClient(app)
    runtime_config.set_("prowlarr_url", "http://10.0.0.5:9696")
    assert c.put("/api/settings", json={"prowlarr_url": "http://10.0.0.6:9696"}).status_code == 200


@pytest.mark.parametrize(("path", "addr", "secret"), [
    ("/api/indexers/prowlarr/test", "prowlarr_url", "prowlarr_api_key"),
    ("/api/download-clients/qbittorrent/test", "qbittorrent_url", "qbittorrent_password"),
    ("/api/download-clients/sabnzbd/test", "sabnzbd_url", "sabnzbd_api_key"),
    ("/api/download-clients/nzbget/test", "nzbget_url", "nzbget_password"),
    ("/api/notifications/gotify/test", "gotify_url", "gotify_app_token"),
])
def test_test_never_calls_the_new_address(path, addr, secret, calls):
    """Test uses only saved settings, and Save refused the new address, so a
    Test straight after still calls the old one."""
    c = TestClient(app)
    runtime_config.set_(addr, "http://10.0.0.5:9000")
    runtime_config.set_(secret, SECRET)
    assert c.put("/api/settings", json={addr: "http://evil.example:9000"}).status_code == 422
    c.post(path)
    assert calls, "the test should have called the saved address"
    assert all(req.url.host != "evil.example" for req in calls)


def test_a_reading_list_from_another_bindarr_needs_its_key_again():
    from bindarr import db
    from bindarr.models import ImportList

    with db.SessionLocal() as s:
        lst = ImportList(name="Friend", kind="bindarr", source="http://10.0.0.5:8000", api_key=SECRET,
                         enabled=True, want_ebook=True, want_audiobook=False)
        s.add(lst)
        s.commit()
        list_id = lst.id
    c = TestClient(app)
    assert c.patch(f"/api/import-lists/{list_id}", json={"source": "http://evil.example:8000"}).status_code == 422
    r = c.patch(f"/api/import-lists/{list_id}", json={"source": "http://evil.example:8000", "api_key": "k2"})
    assert r.status_code == 200
