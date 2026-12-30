"""API-key middleware + management endpoints."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from bindarr import runtime_config
from bindarr.config import settings
from bindarr.db import Base, engine
from bindarr.main import app
from bindarr.security import API_KEY_RC_KEY


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    # Default starting state: auth disabled.
    runtime_config.set_(API_KEY_RC_KEY, "")
    # The wrong-password limit lives on the shared app: start each test clean.
    app.state.login_throttle = None
    app.state.name_throttle = None
    yield
    Base.metadata.drop_all(engine)


# ---- middleware --------------------------------------------------------


def test_middleware_allows_when_no_key_configured():
    """Disabled-mode is the default install experience: every /api/*
    request goes through. Operators who never touch Security never
    notice the middleware exists."""
    runtime_config.set_(API_KEY_RC_KEY, "")
    with TestClient(app) as c:
        r = c.get("/api/system/status")
        assert r.status_code == 200


def test_middleware_blocks_unauth_when_key_configured():
    runtime_config.set_(API_KEY_RC_KEY, "secret123")
    with TestClient(app) as c:
        r = c.get("/api/authors")
        assert r.status_code == 401
        assert "API key" in r.json()["detail"]


def test_middleware_accepts_correct_header():
    runtime_config.set_(API_KEY_RC_KEY, "secret123")
    with TestClient(app) as c:
        r = c.get("/api/authors", headers={"X-Api-Key": "secret123"})
        assert r.status_code == 200


def test_middleware_rejects_wrong_header():
    runtime_config.set_(API_KEY_RC_KEY, "secret123")
    with TestClient(app) as c:
        r = c.get("/api/authors", headers={"X-Api-Key": "wrong"})
        assert r.status_code == 401


def test_middleware_accepts_query_param():
    """Some clients (link-share, RSS readers) can't set headers — the
    fallback `?api_key=` matches the *arr surface."""
    runtime_config.set_(API_KEY_RC_KEY, "secret123")
    with TestClient(app) as c:
        r = c.get("/api/authors?api_key=secret123")
        assert r.status_code == 200


def test_middleware_status_endpoint_always_open():
    """Health probe target. Docker HEALTHCHECK + k8s readiness must
    work even with auth on; an unhealthy container can't serve a
    bootstrap key anyway."""
    runtime_config.set_(API_KEY_RC_KEY, "secret123")
    with TestClient(app) as c:
        r = c.get("/api/system/status")
        assert r.status_code == 200


def test_middleware_skips_options_preflight():
    """CORS preflights have no auth context; blocking them would break
    legitimate browser calls before they ever reach a handler."""
    runtime_config.set_(API_KEY_RC_KEY, "secret123")
    with TestClient(app) as c:
        r = c.options(
            "/api/authors",
            headers={
                "Origin": "http://example.com",
                "Access-Control-Request-Method": "GET",
            },
        )
        # OPTIONS pass-through; CORS layer answers (or 405 from the
        # handler), but never 401.
        assert r.status_code != 401


def test_middleware_allows_vite_dev_origin(monkeypatch):
    """`npm run dev` proxies /api requests; the dev frontend doesn't
    have the meta-tag injection, so in dev mode the backend recognizes
    the dev origin explicitly."""
    monkeypatch.setattr(settings, "dev_mode", True)
    runtime_config.set_(API_KEY_RC_KEY, "secret123")
    with TestClient(app) as c:
        r = c.get(
            "/api/authors",
            headers={"Origin": "http://localhost:5173"},
        )
        assert r.status_code == 200


def test_middleware_does_not_gate_static_paths():
    """The middleware fires only on /api/*. Anything else (the served
    frontend) is open — same-origin browser policy already protects
    cross-origin reads of the bundled UI."""
    runtime_config.set_(API_KEY_RC_KEY, "secret123")
    with TestClient(app) as c:
        # Even with auth on, a request to / or /favicon doesn't 401.
        # Static files aren't shipped in tests — we just want NOT-401.
        r = c.get("/")
        assert r.status_code != 401


# ---- management endpoints ---------------------------------------------


def test_generate_creates_a_key_and_persists_it():
    with TestClient(app) as c:
        r = c.post("/api/security/api-key/generate")
        assert r.status_code == 200
        body = r.json()
        assert body["configured"] is True
        assert len(body["api_key"]) >= 20
        # Persisted in runtime_config.
        assert runtime_config.get(API_KEY_RC_KEY) == body["api_key"]


def test_generate_rotates_existing_key():
    runtime_config.set_(API_KEY_RC_KEY, "old-key")
    with TestClient(app) as c:
        # Rotation requires presenting the *current* key — the gate is
        # active because a key is set.
        r = c.post(
            "/api/security/api-key/generate",
            headers={"X-Api-Key": "old-key"},
        )
        assert r.status_code == 200
        new_key = r.json()["api_key"]
        assert new_key != "old-key"
        # Old key no longer works after rotation.
        r2 = c.get("/api/authors", headers={"X-Api-Key": "old-key"})
        assert r2.status_code == 401
        # New one does.
        r3 = c.get("/api/authors", headers={"X-Api-Key": new_key})
        assert r3.status_code == 200


def test_get_returns_current_key():
    runtime_config.set_(API_KEY_RC_KEY, "explicit-key")
    with TestClient(app) as c:
        r = c.get("/api/security/api-key", headers={"X-Api-Key": "explicit-key"})
        assert r.status_code == 200
        assert r.json() == {"api_key": "explicit-key", "configured": True}


def test_revoke_clears_the_key_and_reopens_access():
    runtime_config.set_(API_KEY_RC_KEY, "to-be-revoked")
    with TestClient(app) as c:
        r = c.delete(
            "/api/security/api-key",
            headers={"X-Api-Key": "to-be-revoked"},
        )
        assert r.status_code == 200
        assert r.json() == {"api_key": "", "configured": False}
        # Subsequent requests no longer require a key.
        r2 = c.get("/api/authors")
        assert r2.status_code == 200


# ---- Forms auth --------------------------------------------------------


def _setup_forms_auth(username="admin", password="hunter22!"):
    """Helper: configure forms auth + valid credentials in one call."""
    from bindarr import db, users
    from bindarr.security import AUTH_METHOD_RC_KEY, ensure_session_secret

    with db.SessionLocal() as session:
        if users.by_name(session, username) is None:
            users.add_user(session, users.SYSTEM, username, password, users.ADMIN)
    ensure_session_secret()
    runtime_config.set_(AUTH_METHOD_RC_KEY, "forms")


def test_forms_auth_blocks_unauthenticated_requests():
    _setup_forms_auth()
    with TestClient(app) as c:
        r = c.get("/api/authors")
        assert r.status_code == 401
        body = r.json()
        assert body["auth_method"] == "forms"


def test_forms_auth_login_sets_cookie_and_unblocks():
    _setup_forms_auth()
    with TestClient(app) as c:
        r = c.post("/api/auth/login", json={"username": "admin", "password": "hunter22!"})
        assert r.status_code == 200
        # TestClient persists cookies across requests.
        r2 = c.get("/api/authors")
        assert r2.status_code == 200


def test_forms_auth_rejects_wrong_password():
    _setup_forms_auth()
    with TestClient(app) as c:
        r = c.post("/api/auth/login", json={"username": "admin", "password": "wrong"})
        assert r.status_code == 401


def test_forms_auth_rejects_wrong_username():
    """Wrong username is treated identically to wrong password — no
    enumeration of who exists. The endpoint times out roughly the same."""
    _setup_forms_auth()
    with TestClient(app) as c:
        r = c.post("/api/auth/login", json={"username": "ghost", "password": "hunter22!"})
        assert r.status_code == 401


def test_forms_auth_logout_clears_cookie():
    _setup_forms_auth()
    with TestClient(app) as c:
        c.post("/api/auth/login", json={"username": "admin", "password": "hunter22!"})
        # Logout requires the auth gate, so the cookie must be present —
        # which it is via TestClient persistence.
        r = c.post("/api/auth/logout")
        assert r.status_code == 200
        # After logout, a follow-up call is rejected (cookie deleted).
        r2 = c.get("/api/authors")
        assert r2.status_code == 401


def test_forms_auth_x_api_key_still_works_for_external_clients():
    """Forms mode coexists with the API key — non-browser clients (Plex
    requesters, custom scripts) keep using X-Api-Key."""
    runtime_config.set_(API_KEY_RC_KEY, "external-client-key")
    _setup_forms_auth()
    with TestClient(app) as c:
        r = c.get("/api/authors", headers={"X-Api-Key": "external-client-key"})
        assert r.status_code == 200


def test_auth_status_reports_disabled_mode():
    """When method=none the UI sees logged_in=true (auth gate is
    handled by the API-key check separately)."""
    runtime_config.set_("auth_method", "none")
    with TestClient(app) as c:
        body = c.get("/api/auth/status").json()
        assert body["method"] == "none"
        assert body["logged_in"] is True
        assert body["configured"] is False


def test_auth_status_reports_forms_mode_unauthenticated():
    _setup_forms_auth()
    with TestClient(app) as c:
        body = c.get("/api/auth/status").json()
        assert body["method"] == "forms"
        assert body["configured"] is True
        assert body["logged_in"] is False


def test_auth_status_reports_forms_mode_authenticated():
    _setup_forms_auth()
    with TestClient(app) as c:
        c.post("/api/auth/login", json={"username": "admin", "password": "hunter22!"})
        body = c.get("/api/auth/status").json()
        assert body["logged_in"] is True
        assert body["session_user"] == "admin"


def test_credentials_endpoint_accepts_first_setup():
    """First-time credential setup happens while auth is still 'none' —
    the operator hasn't yet flipped to forms. The endpoint must accept
    the request and persist."""
    runtime_config.set_("auth_method", "none")
    with TestClient(app) as c:
        r = c.post(
            "/api/auth/credentials",
            json={"username": "admin", "password": "hunter22!"},
        )
        assert r.status_code == 200
        # Persisted as the first admin.
        from bindarr import db, users
        from bindarr.security import verify_password

        with db.SessionLocal() as session:
            u = users.by_name(session, "admin")
            assert u is not None and u.role == users.ADMIN
            assert verify_password("hunter22!", u.password_hash)


def test_credentials_endpoint_rejects_short_passwords():
    """Pydantic validates min_length=8 — surface as a clear 422 not
    a stored-but-easy-to-guess credential."""
    runtime_config.set_("auth_method", "none")
    with TestClient(app) as c:
        r = c.post(
            "/api/auth/credentials",
            json={"username": "admin", "password": "short"},
        )
        assert r.status_code == 422


def test_method_endpoint_refuses_forms_without_credentials():
    """Enabling forms before saving a username/password would lock the
    operator out — the endpoint guards against that out-of-order call."""
    runtime_config.set_("auth_method", "none")
    with TestClient(app) as c:
        r = c.put("/api/auth/method", json={"method": "forms"})
        assert r.status_code == 400
        assert "admin account" in r.json()["detail"].lower()


def test_method_endpoint_enables_forms_when_credentials_exist():
    runtime_config.set_("auth_method", "none")
    # Set credentials first (allowed under method=none).
    with TestClient(app) as c:
        c.post(
            "/api/auth/credentials",
            json={"username": "admin", "password": "hunter22!"},
        )
        # Now enable forms.
        r = c.put("/api/auth/method", json={"method": "forms"})
        assert r.status_code == 200
        assert r.json()["method"] == "forms"


def test_login_path_always_open_even_under_forms():
    """The middleware lists /api/auth/login in always-open paths so
    the operator can submit credentials without already being logged in."""
    _setup_forms_auth()
    with TestClient(app) as c:
        # No cookie; should still reach the handler (which then validates).
        r = c.post("/api/auth/login", json={"username": "admin", "password": "hunter22!"})
        assert r.status_code == 200
        r2 = c.post("/api/auth/login", json={"username": "admin", "password": "wrong"})
        assert r2.status_code == 401


# ---- password hashing primitive ----------------------------------------


def test_hash_then_verify_round_trip():
    from bindarr.security import hash_password, verify_password
    h = hash_password("hunter22!")
    assert verify_password("hunter22!", h) is True
    assert verify_password("wrong", h) is False


def test_hash_includes_random_salt():
    """Same password hashed twice produces different output (salt is
    fresh each call). Constant-time verify still matches both."""
    from bindarr.security import hash_password, verify_password
    a = hash_password("hunter22!")
    b = hash_password("hunter22!")
    assert a != b
    assert verify_password("hunter22!", a)
    assert verify_password("hunter22!", b)


def test_session_token_round_trip():
    from bindarr.security import make_session_token, verify_session_token
    token = make_session_token("admin", "secret123")
    assert verify_session_token(token, "secret123") == "admin"
    # Wrong secret rejects.
    assert verify_session_token(token, "other-secret") is None


def test_session_token_expiry():
    """Tampered max_age (or genuinely old token) returns None."""
    from bindarr.security import make_session_token, verify_session_token
    # max_age=0 means already expired.
    token = make_session_token("admin", "secret", max_age=0)
    import time as _t
    _t.sleep(1.1)
    assert verify_session_token(token, "secret") is None


# ---- WebSocket auth ----------------------------------------------------


def test_ws_open_mode_lets_anonymous_in():
    """No api_key, method=none — ws/events accepts and sends hello."""
    runtime_config.set_(API_KEY_RC_KEY, "")
    runtime_config.set_("auth_method", "none")
    with TestClient(app) as c:
        with c.websocket_connect("/api/ws/events") as ws:
            msg = ws.receive_json()
            assert msg == {"type": "hello"}


def test_ws_rejects_no_credentials_when_api_key_set():
    runtime_config.set_(API_KEY_RC_KEY, "secret")
    runtime_config.set_("auth_method", "none")
    with TestClient(app) as c:
        from starlette.websockets import WebSocketDisconnect
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect("/api/ws/events"):
                pass


def test_ws_accepts_x_api_key_header():
    runtime_config.set_(API_KEY_RC_KEY, "secret")
    runtime_config.set_("auth_method", "none")
    with TestClient(app) as c:
        with c.websocket_connect(
            "/api/ws/events",
            headers={"X-Api-Key": "secret"},
        ) as ws:
            msg = ws.receive_json()
            assert msg == {"type": "hello"}


def test_ws_accepts_api_key_query_param():
    """For clients that can't set ws-handshake headers, ?api_key=
    is the same fallback as HTTP."""
    runtime_config.set_(API_KEY_RC_KEY, "secret")
    runtime_config.set_("auth_method", "none")
    with TestClient(app) as c:
        with c.websocket_connect("/api/ws/events?api_key=secret") as ws:
            msg = ws.receive_json()
            assert msg == {"type": "hello"}


def test_ws_forms_mode_rejects_without_cookie():
    _setup_forms_auth()
    with TestClient(app) as c:
        from starlette.websockets import WebSocketDisconnect
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect("/api/ws/events"):
                pass


def test_ws_forms_mode_accepts_with_session_cookie():
    """Browser clients ride on the session cookie set by /auth/login."""
    _setup_forms_auth()
    with TestClient(app) as c:
        # Log in to get a cookie set on the TestClient session.
        c.post("/api/auth/login", json={"username": "admin", "password": "hunter22!"})
        with c.websocket_connect("/api/ws/events") as ws:
            msg = ws.receive_json()
            assert msg == {"type": "hello"}


# ---- wrong-password limit and HTTPS cookie -----------------------------


def test_login_slows_after_five_wrong_passwords():
    _setup_forms_auth()
    with TestClient(app) as c:
        for _ in range(5):
            r = c.post("/api/auth/login", json={"username": "admin", "password": "wrong"})
            assert r.status_code == 401
        # A wait now: even the right password waits until it ends.
        r = c.post("/api/auth/login", json={"username": "admin", "password": "hunter22!"})
        assert r.status_code == 429
        assert int(r.headers["Retry-After"]) > 0
        assert "Try again in 1 second" in r.json()["detail"]


def test_the_wait_doubles_for_that_address_only():
    from bindarr.login_throttle import LoginThrottle

    now = [0.0]
    t = LoginThrottle(clock=lambda: now[0])
    for _ in range(5):
        t.failed("1.2.3.4")
    waits = []
    for _ in range(5):
        waits.append(t.retry_after("1.2.3.4"))
        now[0] += waits[-1]
        t.failed("1.2.3.4")
    assert waits == [1, 2, 4, 8, 16]
    assert t.retry_after("5.6.7.8") == 0  # another address isn't slowed
    for _ in range(40):
        t.failed("1.2.3.4")
    assert t.retry_after("1.2.3.4") <= 15 * 60  # capped


def test_wrong_passwords_from_many_addresses_never_lock_everyone_out():
    """No limit for everybody at once: a stranger can't keep the owner out."""
    from bindarr.login_throttle import LoginThrottle

    t = LoginThrottle()
    for i in range(500):
        t.failed(f"10.0.{i // 250}.{i % 250}")
    assert t.retry_after("192.168.1.20") == 0


def test_a_browser_that_signed_in_before_skips_the_wait_for_its_name(monkeypatch):
    """Someone who knows the name and keeps guessing from many addresses holds
    that name's wait. The owner's browser, which signed in before, still gets
    in; the wait per address still applies to it, and the trust ends with a
    new password or on another account."""
    from bindarr import db, users
    from bindarr.api import security as security_api

    from bindarr.login_throttle import LoginThrottle

    monkeypatch.setattr(security_api, "_client", lambda request: request.headers.get("X-Test-Addr", "owner"))
    # Time stands still, so a wait holds for the whole test.
    app.state.login_throttle = LoginThrottle(clock=lambda: 1000.0)
    app.state.name_throttle = LoginThrottle(free=10, cap=60, clock=lambda: 1000.0)
    _setup_forms_auth()
    _setup_forms_auth("kid", "kid-pass-1")
    right = {"username": "admin", "password": "hunter22!"}
    with TestClient(app) as owner, TestClient(app) as stranger:
        assert owner.post("/api/auth/login", json=right).status_code == 200
        assert owner.cookies.get("bindarr_device")
        assert owner.post("/api/auth/logout").status_code == 200
        for i in range(15):
            r = stranger.post("/api/auth/login", json={"username": "admin", "password": "guess"},
                              headers={"X-Test-Addr": f"10.0.0.{i}"})
            assert r.status_code in (401, 429)
        # A new browser elsewhere waits, even with the right password...
        r = stranger.post("/api/auth/login", json=right, headers={"X-Test-Addr": "10.9.9.9"})
        assert r.status_code == 429
        # ...the owner's browser doesn't, and its own typo doesn't add to the wait.
        assert owner.post("/api/auth/login", json={**right, "password": "typo"}).status_code == 401
        assert owner.post("/api/auth/login", json=right).status_code == 200
        # Its device cookie doesn't help on another account that is waiting.
        for i in range(15):
            stranger.post("/api/auth/login", json={"username": "kid", "password": "guess"},
                          headers={"X-Test-Addr": f"10.1.0.{i}"})
        assert owner.post("/api/auth/login", json={"username": "kid", "password": "kid-pass-1"}).status_code == 429
        # A made-up or copied-and-changed device cookie doesn't either.
        forged = TestClient(app)
        forged.cookies.set("bindarr_device", owner.cookies.get("bindarr_device")[:-2] + "xx")
        with forged:
            assert forged.post("/api/auth/login", json=right, headers={"X-Test-Addr": "10.9.9.8"}).status_code == 429
        # A new password ends the trust.
        with db.SessionLocal() as s:
            u = users.by_name(s, "admin")
            u.session_version += 1
            s.commit()
        assert owner.post("/api/auth/login", json=right).status_code == 429
    # The wait per address still applies to a known browser.
    app.state.login_throttle = None
    app.state.name_throttle = None
    with TestClient(app) as owner:
        assert owner.post("/api/auth/login", json=right).status_code == 200
        for _ in range(5):
            assert owner.post("/api/auth/login", json={**right, "password": "typo"}).status_code == 401
        assert owner.post("/api/auth/login", json=right).status_code == 429


def test_the_device_cookie_is_never_a_sign_in():
    from bindarr.api import security as security_api

    _setup_forms_auth()
    with TestClient(app) as c:
        assert c.post("/api/auth/login", json={"username": "admin", "password": "hunter22!"}).status_code == 200
        device = c.cookies.get("bindarr_device")
    assert security_api.DEVICE_COOKIE == "bindarr_device"
    with TestClient(app) as c:
        c.cookies.set("bindarr_session", device)
        assert c.get("/api/settings").status_code == 401
        c.cookies.clear()
        c.cookies.set("bindarr_device", device)
        assert c.get("/api/settings").status_code == 401

def test_correct_password_resets_the_count():
    _setup_forms_auth()
    with TestClient(app) as c:
        for _ in range(4):
            c.post("/api/auth/login", json={"username": "admin", "password": "wrong"})
        assert c.post("/api/auth/login", json={"username": "admin", "password": "hunter22!"}).status_code == 200
        for _ in range(4):
            r = c.post("/api/auth/login", json={"username": "ghost", "password": "wrong"})
            assert r.status_code == 401
        assert c.post("/api/auth/login", json={"username": "admin", "password": "hunter22!"}).status_code == 200


def test_session_cookie_secure_only_over_https():
    _setup_forms_auth()
    with TestClient(app, base_url="http://testserver") as c:
        r = c.post("/api/auth/login", json={"username": "admin", "password": "hunter22!"})
        assert "secure" not in r.headers["set-cookie"].lower()
    with TestClient(app, base_url="https://testserver") as c:
        r = c.post("/api/auth/login", json={"username": "admin", "password": "hunter22!"})
        assert "secure" in r.headers["set-cookie"].lower()


# ---- the Origin header and the API key in the page ---------------------

DEV = {"Origin": "http://localhost:5173"}


def test_dev_mode_is_off_by_default():
    assert settings.dev_mode is False


def test_spoofed_dev_origin_is_refused_with_an_api_key():
    """Outside dev mode the Origin header proves nothing: anyone can send it."""
    runtime_config.set_(API_KEY_RC_KEY, "secret123")
    with TestClient(app) as c:
        assert c.get("/api/settings", headers=DEV).status_code == 401
        assert c.get("/api/system/db/backup", headers=DEV).status_code == 401


def test_spoofed_dev_origin_is_refused_under_forms():
    _setup_forms_auth()
    with TestClient(app) as c:
        assert c.get("/api/settings", headers=DEV).status_code == 401


def test_spoofed_dev_origin_is_refused_on_the_websocket():
    _setup_forms_auth()
    with TestClient(app) as c:
        from starlette.websockets import WebSocketDisconnect
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect("/api/ws/events", headers=DEV):
                pass


def test_dev_origin_opens_the_websocket_in_dev_mode(monkeypatch):
    monkeypatch.setattr(settings, "dev_mode", True)
    _setup_forms_auth()
    with TestClient(app) as c:
        with c.websocket_connect("/api/ws/events", headers=DEV) as ws:
            assert ws.receive_json() == {"type": "hello"}


def _static(tmp_path):
    d = tmp_path / "static"
    d.mkdir()
    (d / "index.html").write_text("<html><head></head><body></body></html>", encoding="utf-8")
    return d


def _page_client(tmp_path):
    """The real SpaStaticFiles behind the real middleware, on a scratch build."""
    from fastapi import FastAPI

    from bindarr.main import SpaStaticFiles
    from bindarr.security import ApiKeyMiddleware

    mini = FastAPI()
    mini.add_middleware(ApiKeyMiddleware)
    mini.mount("/", SpaStaticFiles(directory=_static(tmp_path), html=True), name="static")
    return TestClient(mini)


def test_page_carries_the_key_when_there_is_no_sign_in(tmp_path):
    """No password: the UI needs the key, as before."""
    from bindarr.security import AUTH_METHOD_RC_KEY

    runtime_config.set_(AUTH_METHOD_RC_KEY, "none")
    runtime_config.set_(API_KEY_RC_KEY, "secret123")
    r = _page_client(tmp_path).get("/")
    assert r.text.count("bindarr-api-key") == 1 and 'content="secret123"' in r.text
    assert r.headers["cache-control"] == "no-store"


def test_page_never_carries_the_key_under_forms(tmp_path):
    """The page is served to signed-out visitors; the key would get past the sign-in."""
    runtime_config.set_(API_KEY_RC_KEY, "secret123")
    _setup_forms_auth()
    c = _page_client(tmp_path)
    for path in ("/", "/settings/security", "/index.html"):
        r = c.get(path)
        assert r.status_code == 200, path
        assert "secret123" not in r.text, path
        assert r.text.count("bindarr-api-key") == 1 and 'content=""' in r.text, path
        assert r.headers["cache-control"] == "no-store", path


def test_signed_in_ui_works_on_the_cookie_alone():
    """With Forms on and a key set, the UI (no key in its page) still gets in."""
    runtime_config.set_(API_KEY_RC_KEY, "secret123")
    _setup_forms_auth()
    with TestClient(app) as c:
        assert c.get("/api/settings").status_code == 401
        c.post("/api/auth/login", json={"username": "admin", "password": "hunter22!"})
        assert c.get("/api/settings").status_code == 200
        with c.websocket_connect("/api/ws/events") as ws:
            assert ws.receive_json() == {"type": "hello"}


# ---- sign-in on by default: first-run account --------------------------


def _default_forms():
    """The real default (conftest.py makes tests open by default)."""
    from bindarr import security

    security.DEFAULT_AUTH_METHOD = "forms"  # conftest's monkeypatch restores it


def _fresh_install():
    """What a brand-new database looks like after startup."""
    from bindarr.security import AUTH_DEFAULT_RC_KEY, AUTH_METHOD_RC_KEY

    _default_forms()

    runtime_config.set_(AUTH_METHOD_RC_KEY, "")
    runtime_config.set_(AUTH_DEFAULT_RC_KEY, "1")


def test_auth_default_new_database_keeps_sign_in_on():
    from bindarr.security import AUTH_METHOD_RC_KEY, apply_auth_default, get_auth_method

    _default_forms()
    runtime_config.set_(AUTH_METHOD_RC_KEY, "")
    apply_auth_default(existing_install=False)
    assert get_auth_method() == "forms"


def test_auth_default_existing_open_install_stays_open():
    """Upgrading an install that never chose a mode changes nothing for it."""
    from bindarr.security import AUTH_METHOD_RC_KEY, apply_auth_default, get_auth_method

    _default_forms()
    runtime_config.set_(AUTH_METHOD_RC_KEY, "")
    apply_auth_default(existing_install=True)
    assert get_auth_method() == "none"


def test_auth_default_existing_forms_install_unchanged():
    from bindarr.security import apply_auth_default, get_auth_method

    _setup_forms_auth()
    apply_auth_default(existing_install=True)
    assert get_auth_method() == "forms"


def test_auth_default_runs_once_so_reset_auth_brings_back_setup():
    from bindarr.security import (
        AUTH_METHOD_RC_KEY,
        apply_auth_default,
        get_auth_method,
        setup_required,
    )

    _default_forms()
    apply_auth_default(existing_install=True)  # first start after upgrade
    runtime_config.set_(AUTH_METHOD_RC_KEY, "")  # what reset-auth leaves
    apply_auth_default(existing_install=True)  # a later start
    assert get_auth_method() == "forms" and setup_required()


def test_reset_auth_leads_to_setup():
    from bindarr.main import _cmd_reset_auth
    from bindarr.security import apply_auth_default, setup_required

    _default_forms()
    _setup_forms_auth()
    assert _cmd_reset_auth(None) == 0
    apply_auth_default(existing_install=True)
    assert setup_required()


def test_fresh_install_refuses_everything_until_setup():
    _fresh_install()
    with TestClient(app) as c:
        r = c.get("/api/settings")
        assert r.status_code == 401
        assert r.json()["setup_required"] is True
        assert c.get("/api/authors").status_code == 401
        assert c.get("/api/system/status").status_code == 200
        st = c.get("/api/auth/status").json()
        assert st["method"] == "forms" and st["setup_required"] is True
        assert st["logged_in"] is False
        # The old open-mode bootstrap paths are closed too.
        assert c.post("/api/auth/credentials", json={"username": "x", "password": "longenough1"}).status_code == 401
        assert c.put("/api/auth/method", json={"method": "none"}).status_code == 401
        assert c.post("/api/security/api-key/generate").status_code == 401


def test_fresh_install_websocket_refused_until_setup():
    _fresh_install()
    with TestClient(app) as c:
        from starlette.websockets import WebSocketDisconnect
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect("/api/ws/events"):
                pass


def test_setup_creates_the_account_and_signs_in():
    _fresh_install()
    with TestClient(app) as c:
        r = c.post("/api/auth/setup", json={"username": " admin ", "password": "correct-horse-1"})
        assert r.status_code == 200
        assert c.get("/api/settings").status_code == 200  # cookie set by setup
        st = c.get("/api/auth/status").json()
        assert st["setup_required"] is False and st["logged_in"] is True
        assert st["username"] == "admin"
        c.post("/api/auth/logout")
        assert c.get("/api/settings").status_code == 401
        ok = c.post("/api/auth/login", json={"username": "admin", "password": "correct-horse-1"})
        assert ok.status_code == 200


def test_setup_refuses_once_an_account_exists():
    _setup_forms_auth()
    with TestClient(app) as c:
        r = c.post("/api/auth/setup", json={"username": "intruder", "password": "another-pass-1"})
        assert r.status_code == 409
        ok = c.post("/api/auth/login", json={"username": "admin", "password": "hunter22!"})
        assert ok.status_code == 200


def test_setup_refuses_when_sign_in_was_turned_off():
    from bindarr.security import AUTH_METHOD_RC_KEY

    runtime_config.set_(AUTH_METHOD_RC_KEY, "none")
    with TestClient(app) as c:
        r = c.post("/api/auth/setup", json={"username": "x", "password": "longenough1"})
        assert r.status_code == 409


def test_setup_checks_the_password_and_username():
    _fresh_install()
    with TestClient(app) as c:
        assert c.post("/api/auth/setup", json={"username": "admin", "password": "short"}).status_code == 422
        assert c.post("/api/auth/setup", json={"username": "   ", "password": "longenough1"}).status_code == 422
        assert c.get("/api/auth/status").json()["setup_required"] is True


def test_unreadable_auth_setting_fails_closed(monkeypatch):
    from bindarr import security

    def boom(_key):
        raise RuntimeError("no table")

    monkeypatch.setattr(security.runtime_config, "get", boom)
    assert security.get_auth_method() == "forms"


# ---- API docs and security headers ----------------------------------------


def test_api_docs_need_sign_in_under_forms():
    _setup_forms_auth()
    with TestClient(app) as c:
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert c.get(path).status_code == 401, path
        c.post("/api/auth/login", json={"username": "admin", "password": "hunter22!"})
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert c.get(path).status_code == 200, path


def test_api_docs_need_sign_in_on_a_fresh_install():
    _fresh_install()
    with TestClient(app) as c:
        assert c.get("/openapi.json").status_code == 401


def test_api_docs_take_the_api_key_under_forms():
    _setup_forms_auth()
    runtime_config.set_(API_KEY_RC_KEY, "secret123")
    with TestClient(app) as c:
        assert c.get("/openapi.json", headers={"X-Api-Key": "secret123"}).status_code == 200


def test_api_docs_open_without_sign_in():
    from bindarr.security import AUTH_METHOD_RC_KEY

    runtime_config.set_(AUTH_METHOD_RC_KEY, "none")
    with TestClient(app) as c:
        assert c.get("/openapi.json").status_code == 200


def test_security_headers_on_api_errors_and_pages():
    _setup_forms_auth()
    with TestClient(app) as c:
        for r in (c.get("/api/settings"), c.get("/api/system/status")):
            assert r.headers["x-content-type-options"] == "nosniff"
            assert r.headers["referrer-policy"] == "same-origin"
            assert r.headers["x-frame-options"] == "SAMEORIGIN"
            csp = r.headers["content-security-policy"]
            assert "frame-ancestors 'self'" in csp
            # Bindarr's own scripts only: no inline script, no eval.
            assert "script-src 'self'" in csp and "unsafe-inline" not in csp.split("script-src")[1].split(";")[0]
            assert "unsafe-eval" not in csp and "object-src 'none'" in csp and "base-uri 'self'" in csp
            # No inline styles either (ZAP's CSP check): React's style={} goes through the DOM.
            assert "unsafe-inline" not in csp
            # Kept apart from other sites (ZAP's Spectre check), and no camera, location...
            assert r.headers["cross-origin-opener-policy"] == "same-origin"
            assert r.headers["cross-origin-embedder-policy"] == "credentialless"
            assert r.headers["cross-origin-resource-policy"] == "same-origin"
            assert "camera=()" in r.headers["permissions-policy"]
            assert "geolocation=()" in r.headers["permissions-policy"]


def test_page_scripts_are_compressed_and_kept_but_secrets_never_are():
    """The page's scripts go compressed and are cached for a year (their
    names change each build); /api/ answers and index.html, which carry keys,
    are never compressed (BREACH-style guessing) or kept."""
    from pathlib import Path

    import bindarr

    assets = Path(bindarr.__file__).parent / "static" / "assets"
    big = max((p for p in assets.glob("*.js")), key=lambda p: p.stat().st_size, default=None)
    if big is None:
        pytest.skip("no built pages here (npm run build writes them)")
    from bindarr.security import AUTH_METHOD_RC_KEY

    runtime_config.set_(AUTH_METHOD_RC_KEY, "none")
    with TestClient(app) as c:
        r = c.get(f"/assets/{big.name}", headers={"Accept-Encoding": "gzip"})
        assert r.status_code == 200
        assert r.headers["content-encoding"] == "gzip"
        assert r.headers["cache-control"] == "public, max-age=31536000, immutable"
        page = c.get("/", headers={"Accept-Encoding": "gzip"})
        assert "content-encoding" not in page.headers and page.headers["cache-control"] == "no-store"
        api = c.get("/api/system/status", headers={"Accept-Encoding": "gzip"})
        assert "content-encoding" not in api.headers


def test_frame_ancestors_can_be_widened(monkeypatch):
    from bindarr import config

    monkeypatch.setattr(config.settings, "frame_ancestors", "'self' https://home.example")
    with TestClient(app) as c:
        r = c.get("/api/system/status")
        assert r.headers["content-security-policy"].endswith("frame-ancestors 'self' https://home.example")
        assert "x-frame-options" not in r.headers


def test_system_status_lists_all_five_media_types():
    with TestClient(app) as c:
        body = c.get("/api/system/status").json()
    assert body["media_types"] == ["ebook", "audiobook", "comic", "magazine", "manga"]
    assert "v1_scope" not in body


def test_shipped_default_is_sign_in_on():
    """conftest.py opens the suite; the code itself must ship sign-in on."""
    import inspect

    from bindarr import security

    assert 'DEFAULT_AUTH_METHOD = "forms"' in inspect.getsource(security)


def test_page_has_exactly_one_key_tag_and_it_carries_the_key(tmp_path):
    """index.html ships an empty placeholder tag; it must be filled in, not
    followed by a second tag (the UI reads the first one)."""
    from bindarr.main import _render_index_html
    from bindarr.security import AUTH_METHOD_RC_KEY

    (tmp_path / "index.html").write_text(
        '<html><head><meta name="bindarr-api-key" content="" /></head><body></body></html>',
        encoding="utf-8",
    )
    runtime_config.set_(AUTH_METHOD_RC_KEY, "none")
    runtime_config.set_(API_KEY_RC_KEY, "secret123")
    html = _render_index_html(tmp_path)
    assert html.count("bindarr-api-key") == 1
    assert 'content="secret123"' in html
    runtime_config.set_(AUTH_METHOD_RC_KEY, "forms")
    html = _render_index_html(tmp_path)
    assert html.count("bindarr-api-key") == 1
    assert "secret123" not in html


def test_changing_the_password_ends_every_other_session():
    """A cookie from before the change (another browser, or a stolen copy) stops
    working; the browser that made the change gets a fresh one and stays in."""
    _setup_forms_auth()
    with TestClient(app) as other, TestClient(app) as mine:
        assert other.post("/api/auth/login", json={"username": "admin", "password": "hunter22!"}).status_code == 200
        assert mine.post("/api/auth/login", json={"username": "admin", "password": "hunter22!"}).status_code == 200
        old_cookie = other.cookies.get("bindarr_session")
        assert other.get("/api/settings").status_code == 200

        r = mine.post("/api/auth/credentials", json={"username": "admin", "password": "brand-new-pass1"})
        assert r.status_code == 200
        assert mine.get("/api/settings").status_code == 200  # fresh cookie, still in
        assert other.get("/api/settings").status_code == 401  # old session over
        other.cookies.clear()
        other.cookies.set("bindarr_session", old_cookie)
        assert other.get("/api/settings").status_code == 401
        assert other.post("/api/auth/login", json={"username": "admin", "password": "hunter22!"}).status_code == 401
        assert other.post("/api/auth/login", json={"username": "admin", "password": "brand-new-pass1"}).status_code == 200


def test_auth_status_keeps_the_username_from_signed_out_visitors():
    _setup_forms_auth()
    with TestClient(app) as c:
        out = c.get("/api/auth/status").json()
        assert out["configured"] is True and out["username"] is None
        c.post("/api/auth/login", json={"username": "admin", "password": "hunter22!"})
        assert c.get("/api/auth/status").json()["username"] == "admin"


def test_the_api_pages_keep_their_own_scripts():
    """/docs loads Swagger with inline scripts; it gets frame-ancestors only."""
    from starlette.requests import Request

    from bindarr.security import csp

    def req(path):
        return Request({"type": "http", "path": path, "root_path": "", "headers": [(b"host", b"nas:8787")],
                        "query_string": b""})

    assert csp(req("/docs"), "'self'") == "frame-ancestors 'self'"
    page = csp(req("/books/1"), "'self'")
    assert "script-src 'self'" in page and "ws://nas:8787" in page
    bad = Request({"type": "http", "path": "/", "root_path": "", "query_string": b"",
                   "headers": [(b"host", b"x; script-src *")]})
    assert "script-src *" not in csp(bad, "'self'")


def test_a_new_install_still_asks_for_sign_in_after_restarts():
    """Through real starts (the lifespan runs each time): an empty database,
    restart before setup, set up, restart again. Signed out, every start
    answers 401; sign-in never turns itself off (the rule from the security
    pass, after a new install elsewhere switched it off at its first restart)."""
    _default_forms()
    Base.metadata.drop_all(engine)  # nothing at all: a brand-new data folder
    for _ in range(2):  # first start, then a restart before setup
        with TestClient(app) as c:
            r = c.get("/api/settings")
            assert r.status_code == 401 and r.json().get("setup_required") is True
    with TestClient(app) as c:
        assert c.post("/api/auth/setup", json={"username": "owner", "password": "a-long-pass-1"}).status_code == 200
    for _ in range(2):
        with TestClient(app) as c:
            assert c.get("/api/settings").status_code == 401
            assert c.get("/api/authors").status_code == 401
            assert c.post("/api/auth/login", json={"username": "owner", "password": "a-long-pass-1"}).status_code == 200
            assert c.get("/api/settings").status_code == 200
