"""Roles (DESIGN-RULES A8): Admin and User, the permission table, the last
admin guard, sign-out on reset or role change, sign-in limits, events, and
the upgrade that turns today's one account into user 1."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from bindarr import db, runtime_config, users
from bindarr.config import settings
from bindarr.db import Base, engine
from bindarr.main import app
from bindarr.security import AUTH_METHOD_RC_KEY, ensure_session_secret, hash_password

PW = "correct-horse-1"


@pytest.fixture(autouse=True)
def _reset(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    runtime_config.set_("api_key", "")
    app.state.login_throttle = None
    app.state.name_throttle = None
    yield
    Base.metadata.drop_all(engine)


def _people():
    with db.SessionLocal() as s:
        admin = users.add_user(s, users.SYSTEM, "Ada", PW, users.ADMIN)
        user = users.add_user(s, users.SYSTEM, "Bo", PW, users.USER)
        ids = admin.id, user.id
    ensure_session_secret()
    runtime_config.set_(AUTH_METHOD_RC_KEY, "forms")
    return ids


def _signed_in(c: TestClient, name: str, password: str = PW):
    r = c.post("/api/auth/login", json={"username": name, "password": password})
    assert r.status_code == 200, r.text
    return r


# ---- the permission table --------------------------------------------------

USER_MAY_READ = ["/api/authors", "/api/ebooks", "/api/series", "/api/wanted", "/api/history", "/api/system/status"]
ADMIN_ONLY_READ = ["/api/settings", "/api/security/api-key", "/api/users",
                   "/api/system/events", "/api/system/logs", "/api/system/updates"]


def test_allowed_table_is_safe_by_default():
    assert users.allowed("admin", "DELETE", "/api/anything")
    assert users.allowed("user", "GET", "/api/authors/3")
    assert not users.allowed("user", "GET", "/api/brand-new-route")
    assert not users.allowed("user", "POST", "/api/authors/3/refresh")
    assert not users.allowed("user", "PATCH", "/api/books/1")
    assert users.allowed("user", "POST", "/api/auth/password")
    # Reads that search indexers or list files stay admin-only.
    assert not users.allowed("user", "GET", "/api/ebooks/4/releases")
    assert not users.allowed("user", "GET", "/api/manga/lookup")
    assert not users.allowed("user", "GET", "/api/books/4/files")
    # A prefix only matches at a path boundary.
    assert not users.allowed("user", "GET", "/api/authorsx")


def test_a_user_reads_the_library_but_nothing_else():
    _people()
    with TestClient(app) as c:
        _signed_in(c, "Bo")
        for path in USER_MAY_READ:
            assert c.get(path).status_code == 200, path
        for path in ADMIN_ONLY_READ:
            r = c.get(path)
            assert r.status_code == 403, path
            assert r.json()["detail"] == "Only admins can do that."
        assert c.post("/api/system/loops/grab/run").status_code == 403
        assert c.put("/api/settings", json={}).status_code == 403
        status = c.get("/api/auth/status").json()
        assert status["role"] == "user" and status["username"] == "Bo"


def test_an_admin_can_do_everything():
    _people()
    with TestClient(app) as c:
        _signed_in(c, "Ada")
        for path in ADMIN_ONLY_READ:
            assert c.get(path).status_code == 200, path


def test_the_api_key_counts_as_admin():
    _people()
    runtime_config.set_("api_key", "k" * 32)
    with TestClient(app) as c:
        assert c.get("/api/users", headers={"X-Api-Key": "k" * 32}).status_code == 200


# ---- managing users ----------------------------------------------------------


def test_admin_adds_changes_and_deletes_users_and_events_record_it():
    admin_id, _ = _people()
    with TestClient(app) as c:
        _signed_in(c, "Ada")
        r = c.post("/api/users", json={"username": "Cy", "password": PW, "role": "user"})
        assert r.status_code == 201
        cy = r.json()["id"]
        assert c.post("/api/users", json={"username": "cy", "password": PW}).status_code == 422  # name taken, any case
        assert c.post("/api/users", json={"username": "Di", "password": "short"}).status_code == 422
        assert c.patch(f"/api/users/{cy}", json={"role": "admin"}).json()["role"] == "admin"
        assert c.post(f"/api/users/{cy}/password", json={"password": "another-pass-2"}).status_code == 200
        assert c.delete(f"/api/users/{cy}").status_code == 200
        names = {u["username"] for u in c.get("/api/users").json()["users"]}
        assert names == {"Ada", "Bo"}
        acts = [(e["actor"], e["action"], e["target"]) for e in c.get("/api/system/events").json()["events"]]
        for action in ("user added", "role changed", "password reset", "user deleted"):
            assert ("Ada", action, "Cy") in acts
        # Events never hold a password.
        assert "another-pass-2" not in str(acts) and PW not in str(acts)


def test_the_last_admin_cannot_be_deleted_or_made_a_user():
    admin_id, _ = _people()
    with TestClient(app) as c:
        _signed_in(c, "Ada")
        r = c.patch(f"/api/users/{admin_id}", json={"role": "user"})
        assert r.status_code == 422 and "at least one admin" in r.json()["detail"]
        assert c.delete(f"/api/users/{admin_id}").status_code == 422


def test_a_role_change_or_password_reset_signs_that_user_out_everywhere():
    _, bo = _people()
    with TestClient(app) as bo_browser, TestClient(app) as admin:
        _signed_in(bo_browser, "Bo")
        assert bo_browser.get("/api/authors").status_code == 200
        _signed_in(admin, "Ada")
        admin.patch(f"/api/users/{bo}", json={"role": "admin"})
        assert bo_browser.get("/api/authors").status_code == 401
        _signed_in(bo_browser, "Bo")
        admin.post(f"/api/users/{bo}/password", json={"password": "brand-new-pass"})
        assert bo_browser.get("/api/authors").status_code == 401


def test_changing_your_own_password_keeps_this_browser_signed_in():
    _people()
    with TestClient(app) as c:
        _signed_in(c, "Bo")
        assert c.post("/api/auth/password", json={"current": "nope-nope", "new": "brand-new-pass"}).status_code == 422
        assert c.post("/api/auth/password", json={"current": PW, "new": "brand-new-pass"}).status_code == 200
        assert c.get("/api/authors").status_code == 200
    with TestClient(app) as c:
        _signed_in(c, "Bo", "brand-new-pass")


def test_passwords_allow_at_least_64_characters():
    assert users.MAX_PASSWORD >= 64
    users.check_password("x" * 64)
    with pytest.raises(users.UserError):
        users.check_password("x" * (users.MIN_PASSWORD - 1))


# ---- signing in ----------------------------------------------------------------


def test_wrong_name_and_wrong_password_get_the_same_answer():
    _people()
    with TestClient(app) as c:
        a = c.post("/api/auth/login", json={"username": "Nobody", "password": PW})
        b = c.post("/api/auth/login", json={"username": "Bo", "password": "wrong-pass"})
        assert a.status_code == b.status_code == 401
        assert a.json()["detail"] == b.json()["detail"] == "Wrong name or password."


def test_sign_in_is_limited_per_name_from_any_address():
    _people()
    with TestClient(app) as c:
        for _ in range(10):
            c.post("/api/auth/login", json={"username": "Bo", "password": "wrong-pass"})
            app.state.login_throttle = None  # as if each try came from a new address
        r = c.post("/api/auth/login", json={"username": "bo", "password": PW})
        assert r.status_code == 429
        assert int(r.headers["Retry-After"]) <= 60  # a wait of at most a minute, never a lock-out
        # Another name is not slowed.
        _signed_in(c, "Ada")


# ---- the upgrade --------------------------------------------------------------


def test_migration_turns_the_one_account_into_admin_user_1():
    from bindarr.migrations import _users

    runtime_config.set_("auth_username", "Owner")
    runtime_config.set_("auth_password_hash", hash_password(PW))
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM users"))
        _users(conn)
        _users(conn)  # running twice changes nothing
    with db.SessionLocal() as s:
        everyone = users.list_users(s)
        assert [(u.username, u.role) for u in everyone] == [("Owner", "admin")]
        assert users.authenticate(s, "owner", PW) is not None
    # The old keys stay, so an older Bindarr still signs in.
    assert runtime_config.get("auth_username") == "Owner"


def test_a_cookie_from_before_roles_still_works_until_a_reset():
    """The account migrated from the old settings keeps session version 1,
    so its owner's bare-name cookie from before roles still signs in."""
    from bindarr.migrations import _users
    from bindarr.security import get_session_secret, make_session_token

    runtime_config.set_("auth_username", "Owner")
    runtime_config.set_("auth_password_hash", hash_password(PW))
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM users"))
        _users(conn)
    ensure_session_secret()
    runtime_config.set_(AUTH_METHOD_RC_KEY, "forms")
    with db.SessionLocal() as s:
        assert users.from_subject(s, "Owner").username == "Owner"
    old = make_session_token("Owner", get_session_secret())
    with TestClient(app) as c:
        c.cookies.set("bindarr_session", old)
        assert c.get("/api/settings").status_code == 200


def test_new_accounts_never_start_at_version_1():
    """Version 1 is only the migrated account's; a bare-name cookie can't
    name an account made later (it may reuse a removed name)."""
    _people()
    with db.SessionLocal() as s:
        assert all(u.session_version >= 2 for u in users.list_users(s))
        assert users.from_subject(s, "Bo") is None


def test_resetting_your_own_password_keeps_you_signed_in_here():
    admin_id, _ = _people()
    with TestClient(app) as c:
        _signed_in(c, "Ada")
        assert c.post(f"/api/users/{admin_id}/password", json={"password": "brand-new-pass"}).status_code == 200
        assert c.get("/api/users").status_code == 200


def test_you_cannot_delete_yourself():
    admin_id, _ = _people()
    with db.SessionLocal() as s:
        users.add_user(s, users.SYSTEM, "Cy", PW, users.ADMIN)
    with TestClient(app) as c:
        _signed_in(c, "Ada")
        r = c.delete(f"/api/users/{admin_id}")
        assert r.status_code == 422 and "your own account" in r.json()["detail"]


def test_times_are_sent_with_their_zone():
    _people()
    with TestClient(app) as c:
        _signed_in(c, "Ada")
        ada = next(u for u in c.get("/api/users").json()["users"] if u["username"] == "Ada")
        assert ada["created_at"].endswith("+00:00") and ada["last_login_at"].endswith("+00:00")
        assert c.get("/api/system/events").json()["events"][0]["at"].endswith("+00:00")


def test_a_user_gets_file_names_but_never_paths():
    from bindarr.models import Author, Book, Edition, MediaFormat

    _people()
    with db.SessionLocal() as s:
        a = Author(name="Made-up Author")
        s.add(a)
        s.flush()
        b = Book(title="Made-up Book", author_id=a.id)
        s.add(b)
        s.flush()
        s.add(Edition(book_id=b.id, format=MediaFormat.EBOOK, file_path="/library/Made-up Author/Made-up Book.epub"))
        s.commit()
        book_id = b.id
    with TestClient(app) as c:
        _signed_in(c, "Bo")
        r = c.get(f"/api/books/{book_id}/editions")
        assert r.status_code == 200
        [ed] = r.json()
        assert ed["file_path"] is None
        assert ed["has_file"] is True and ed["file_name"] == "Made-up Book.epub"
        assert "/library" not in r.text
    with TestClient(app) as c:
        _signed_in(c, "Ada")
        [ed] = c.get(f"/api/books/{book_id}/editions").json()
        assert ed["file_path"] == "/library/Made-up Author/Made-up Book.epub"


def test_a_deleted_users_cookie_never_signs_in_as_the_next_account():
    """SQLite gives the next account the deleted one's id; the old cookie
    must not sign in as them (it would be an admin here)."""
    _admin_id, bo_id = _people()
    with TestClient(app) as old:
        _signed_in(old, "Bo")
        assert old.get("/api/auth/status").json().get("username") == "Bo"
        with db.SessionLocal() as s:
            users.delete_user(s, users.SYSTEM, bo_id)
            cy = users.add_user(s, users.SYSTEM, "Cy", PW, users.ADMIN)
            assert cy.id == bo_id  # the id really is reused
        assert old.get("/api/settings").status_code == 401
        assert old.get("/api/auth/status").json().get("username") != "Cy"


def test_a_change_from_another_site_is_refused():
    """CSRF: a browser marks the request cross-site (another app on the same
    NAS counts); without X-Requested-With, Bindarr's pages' header, no change."""
    _people()
    with TestClient(app) as c:
        _signed_in(c, "Ada")
        for site in ("same-site", "cross-site"):
            r = c.post("/api/security/api-key/generate", headers={"Sec-Fetch-Site": site})
            assert r.status_code == 403, site
        assert c.get("/api/settings", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 200
        ok = c.post("/api/security/api-key/generate",
                    headers={"Sec-Fetch-Site": "same-origin"})
        assert ok.status_code == 200
        ok = c.post("/api/security/api-key/generate",
                    headers={"Sec-Fetch-Site": "same-site", "X-Requested-With": "bindarr"})
        assert ok.status_code == 200


def test_signing_out_ends_that_sign_in_only():
    """Each sign-in has its own row. Signing out deletes it, so a copy of
    that cookie stops working at once, while another browser stays in."""
    _people()
    with TestClient(app) as phone, TestClient(app) as laptop:
        _signed_in(phone, "Ada")
        _signed_in(laptop, "Ada")
        copied = phone.cookies.get("bindarr_session")
        assert phone.post("/api/auth/logout").status_code == 200
        assert laptop.get("/api/settings").status_code == 200
        with TestClient(app) as thief:
            thief.cookies.set("bindarr_session", copied)
            assert thief.get("/api/settings").status_code == 401


def test_a_cookie_from_before_sign_in_rows_still_works():
    """An upgrade signs nobody out: a cookie without a sign-in id (made by
    0.7.x after roles) keeps working until it expires."""
    from bindarr.security import get_session_secret, make_session_token

    admin_id, _ = _people()
    with db.SessionLocal() as s:
        old = make_session_token(users.subject(s.get(users.User, admin_id)), get_session_secret())
    with TestClient(app) as c:
        c.cookies.set("bindarr_session", old)
        assert c.get("/api/settings").status_code == 200


def test_a_made_up_sign_in_id_never_signs_in():
    from bindarr.security import get_session_secret, make_session_token

    admin_id, _ = _people()
    with db.SessionLocal() as s:
        subj = users.subject(s.get(users.User, admin_id), "not-a-real-sign-in")
    with TestClient(app) as c:
        c.cookies.set("bindarr_session", make_session_token(subj, get_session_secret()))
        assert c.get("/api/settings").status_code == 401
