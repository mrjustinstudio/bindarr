"""The routes the public Schemathesis run never calls (docs/openapi.json, the
published part of the API, leaves out sign-in, keys and users, and anything
there could end the scan's own access): odd input to each is refused with a
4xx or taken, never a 500.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from bindarr import runtime_config, security
from bindarr.config import settings
from bindarr.db import Base, engine
from bindarr.main import app

KEY = "test-key-" + "x" * 23
HEADERS = {"X-Api-Key": KEY, "X-Requested-With": "bindarr", "Content-Type": "application/json"}

# Raw bodies, sent as they are: not JSON, the wrong JSON type, nulls, wrong
# types inside, very long text, a broken character (a lone surrogate, written
# escaped as JSON allows), a number past 2^63 and deep nesting.
LONG = "a" * 20_000
ODD = [
    "",
    "not json",
    "null",
    "[]",
    '"text"',
    "12",
    "{}",
    '{"username": null, "password": null, "current_password": null, "new_password": null}',
    '{"username": 5, "password": [], "role": {}, "method": 7, "language": false}',
    f'{{"username": "{LONG}", "password": "{LONG}", "new_password": "{LONG}", "language": "{LONG}"}}',
    '{"username": "\\ud800", "password": "\\ud800\\ud800\\ud800\\ud800", "role": "\\ud800", "language": "\\ud800"}',
    '{"username": "a", "password": 99999999999999999999999, "role": "admin\\u0000", "method": "none\\u0000"}',
    '{"username": ' + "[" * 200 + "]" * 200 + "}",
]

ROUTES = [
    ("POST", "/api/auth/setup"),
    ("POST", "/api/auth/login"),
    ("POST", "/api/auth/logout"),
    ("POST", "/api/auth/password"),
    ("PUT", "/api/auth/language"),
    ("POST", "/api/auth/credentials"),
    ("PUT", "/api/auth/method"),
    ("POST", "/api/users"),
    ("PATCH", "/api/users/{id}"),
    ("POST", "/api/users/{id}/password"),
    ("POST", "/api/security/api-key/generate"),
]
IDS = ["1", "0", "-1", "99999999999999999999999", "abc", "%00"]


@pytest.fixture(autouse=True)
def _reset(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    runtime_config.set_("auto_backup_enabled", "false")
    runtime_config.set_("api_key", KEY)
    monkeypatch.setattr(security, "DEFAULT_AUTH_METHOD", "forms")
    runtime_config.set_("auth_method", "forms")
    yield
    Base.metadata.drop_all(engine)


def _send(c, method, path, body):
    r = c.request(method, path, content=body.encode("utf-8"), headers=HEADERS)
    # The key may have been replaced (api-key/generate takes no body): use the new one.
    if path.endswith("/api-key/generate") and r.status_code == 200:
        runtime_config.set_("api_key", KEY)
    return r


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_odd_bodies_never_500(method, path):
    paths = [path.replace("{id}", i) for i in IDS] if "{id}" in path else [path]
    with TestClient(app) as c:
        for p in paths:
            for body in ODD:
                r = _send(c, method, p, body)
                assert r.status_code < 500, (method, p, body[:60], r.status_code, r.text[:200])


@pytest.mark.parametrize("user_id", IDS)
def test_deleting_odd_user_ids_never_500(user_id):
    with TestClient(app) as c:
        r = c.delete(f"/api/users/{user_id}", headers=HEADERS)
        assert r.status_code < 500, (user_id, r.status_code, r.text[:200])


def test_the_requests_above_really_reach_the_routes():
    """Not all quiet 401s: the same headers list users and make one."""
    with TestClient(app) as c:
        assert c.get("/api/users", headers=HEADERS).status_code == 200
        r = c.post("/api/users", headers=HEADERS,
                   json={"username": "sam", "password": "made-up-pass-123", "role": "user"})
        assert r.status_code in (200, 201), r.text
        assert c.post("/api/users", headers=HEADERS, content=b"null").status_code == 422
