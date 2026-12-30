"""API-key + login/auth endpoints.

API key (existing surface):

- All four key endpoints live under the auth gate. So how does the
  operator generate the *first* key? When `api_key` isn't set yet,
  the gate is in "disabled" mode and lets everything through. Once
  generated, future calls require the new key (the UI reads it from
  the meta tag injected into index.html). DELETE flips back to
  disabled mode.
- Bypassing the gate to "always allow GET /security/api-key" would
  let anyone on the network read the key, defeating the point. We
  rely on the disabled-by-default mode + the same-origin UI delivery
  to bootstrap.

Forms auth (`/auth/*`):

- `/auth/status` and `/auth/login` are in the always-open list so the
  UI can bootstrap and submit credentials without already being
  authenticated. So is `/auth/setup`, which creates the first account
  on a new install and refuses once one exists. `/auth/logout`, `/auth/credentials`, and
  `/auth/method` go through the normal gate — the operator must
  prove they're allowed to make the change.
- `/auth/credentials` always issues a fresh session cookie as a side
  effect, so enabling forms auth from the Settings UI doesn't lock
  the operator out of their own session.
- The first time forms auth is enabled, `/auth/method` auto-mints a
  `session_secret` so subsequent cookies validate.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .. import runtime_config
from .. import db, users
from ..languages import CODES
from ..models import User
from ..security import (
    API_KEY_RC_KEY,
    AUTH_METHOD_RC_KEY,
    SESSION_COOKIE,
    credentials_configured,
    ensure_session_secret,
    generate_api_key,
    get_auth_method,
    get_session_secret,
    make_session_token,
    session_who,
    verify_session_token,
    who,
)
from ..login_throttle import LoginThrottle
from ..words import keep, tr, tr_n

router = APIRouter()


# ---- API key ----------------------------------------------------------


def _key_state(key: str) -> dict:
    return {"api_key": key, "configured": bool(key)}


@router.get("/security/api-key")
def get_key() -> dict:
    """Return the current key. Empty string means key auth is disabled."""
    return _key_state(runtime_config.get(API_KEY_RC_KEY) or "")


@router.post("/security/api-key/generate")
def regenerate() -> dict:
    """Generate a fresh key, replacing any existing one.

    Existing external clients break until they're updated with the
    new value — that's the point of regenerate.
    """
    key = generate_api_key()
    runtime_config.set_(API_KEY_RC_KEY, key)
    return _key_state(key)


@router.delete("/security/api-key")
def revoke() -> dict:
    """Clear the key. External integrations break until a new key is generated."""
    runtime_config.set_(API_KEY_RC_KEY, "")
    return _key_state("")


# ---- Forms auth -------------------------------------------------------
#
# Accounts live in the users table (bindarr/users.py, DESIGN-RULES A8).
# Wrong name and wrong password get the same answer, and sign-in is limited
# per address and per name.

WRONG = keep("Wrong name or password.")


class LoginPayload(BaseModel):
    username: str = Field(max_length=256)
    password: str = Field(max_length=1024)


class CredentialsPayload(BaseModel):
    username: str = Field(min_length=1, max_length=users.MAX_NAME)
    password: str = Field(min_length=users.MIN_PASSWORD, max_length=users.MAX_PASSWORD)


class LanguagePayload(BaseModel):
    # None or "" follows the browser.
    language: str | None = Field(default=None, max_length=16)


class PasswordPayload(BaseModel):
    current: str = Field(max_length=1024)
    new: str = Field(min_length=users.MIN_PASSWORD, max_length=users.MAX_PASSWORD)


class AuthMethodPayload(BaseModel):
    method: Literal["none", "forms"]


def _auth_state(request: Request | None = None) -> dict:
    """Snapshot of the auth surface: mode, whether signed in, and as whom."""
    method = get_auth_method()
    configured = credentials_configured()
    person = None
    if request is not None and method == "forms":
        person = session_who(request.cookies.get(SESSION_COOKIE) or "")
    logged_in = method == "none" or person is not None
    return {
        "method": method,
        "configured": configured,
        # Sign-in is on but there's no account yet: the UI shows the
        # first-run "create your admin account" screen.
        "setup_required": method == "forms" and not configured,
        # Signed-out visitors don't learn anyone's name.
        "username": person.name if person else None,
        "role": person.role if person else (users.ADMIN if method == "none" else None),
        "user_id": person.id if person else None,
        # The language saved on this account; None follows the browser.
        "language": _language_of(person.id) if person and person.id else None,
        "logged_in": logged_in,
        "session_user": person.name if person else None,
    }


def _language_of(user_id: int) -> str | None:
    with db.SessionLocal() as session:
        u = session.get(User, user_id)
        return u.language if u else None


DEVICE_COOKIE = "bindarr_device"
DEVICE_MAX_AGE = 365 * 86400


def _device_key(secret: str) -> str:
    # Its own key, so a device cookie can never pass as a sign-in cookie.
    return secret + ":device"


def _device_subject(user: User) -> str:
    # The session version ends the trust with a new password or a new role,
    # and a new account reusing a deleted one's id starts at another one.
    return f"d{user.id}.{user.session_version}"


def _set_device_cookie(response: Response, user: User, request: Request) -> None:
    """This browser has signed in to this account: a later sign-in from it
    skips the wait per account name (never the wait per address), so someone
    guessing at the name can't keep the owner out."""
    token = make_session_token(_device_subject(user), _device_key(ensure_session_secret()),
                               max_age=DEVICE_MAX_AGE)
    response.set_cookie(DEVICE_COOKIE, token, httponly=True, samesite="lax", max_age=DEVICE_MAX_AGE,
                        secure=request.url.scheme == "https", path="/")


def _known_device(request: Request, session, name: str) -> bool:
    """True when this browser carries a device cookie for the account `name`."""
    secret = get_session_secret()
    token = request.cookies.get(DEVICE_COOKIE) or ""
    if not secret or not token:
        return False
    subj = verify_session_token(token, _device_key(secret))
    u = users.by_name(session, name)
    return bool(subj and u is not None and subj == _device_subject(u))


def _set_session_cookie(response: Response, user: User, request: Request) -> None:
    _set_device_cookie(response, user, request)
    secret = ensure_session_secret()
    with db.SessionLocal() as session:
        sid = users.start_sign_in(session, user.id)
    token = make_session_token(users.subject(user, sid), secret)
    response.set_cookie(
        SESSION_COOKIE,
        token,
        httponly=True,
        samesite="lax",
        max_age=30 * 86400,
        # Secure only when this request came in over HTTPS (directly or,
        # with BINDARR_TRUSTED_PROXIES, through a reverse proxy): a Secure
        # cookie would never come back over plain http on the LAN.
        secure=request.url.scheme == "https",
        path="/",
    )


def _throttle(request: Request) -> LoginThrottle:
    throttle = getattr(request.app.state, "login_throttle", None)
    if throttle is None:
        throttle = request.app.state.login_throttle = LoginThrottle()
    return throttle


def _name_throttle(request: Request) -> LoginThrottle:
    """Wrong passwords per account name, wherever they come from."""
    throttle = getattr(request.app.state, "name_throttle", None)
    if throttle is None:
        # Guesses spread over many addresses at one account: ten free, then a
        # wait that doubles to at most a minute (never a lock-out).
        throttle = request.app.state.name_throttle = LoginThrottle(free=10, cap=60)
    return throttle


def _client(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _too_many(wait: int) -> HTTPException:
    if wait < 60:
        detail = tr_n(
            max(1, wait),
            "Too many wrong tries. Try again in {n} second.",
            "Too many wrong tries. Try again in {n} seconds.",
        )
    else:
        detail = tr_n(
            max(1, (wait + 59) // 60),
            "Too many wrong tries. Try again in {n} minute.",
            "Too many wrong tries. Try again in {n} minutes.",
        )
    return HTTPException(status_code=429, detail=detail, headers={"Retry-After": str(wait)})


def _user_error(e: Exception) -> HTTPException:
    if isinstance(e, LookupError):
        return HTTPException(status_code=404, detail=str(e))
    return HTTPException(status_code=422, detail=str(e))


@router.get("/auth/status")
async def auth_status(request: Request) -> dict:
    """UI bootstrap: what mode are we in, are we signed in, and as whom.

    Always reachable; the middleware lists this in `_ALWAYS_OPEN_PREFIXES`.
    """
    return _auth_state(request)


@router.post("/auth/setup")
async def setup(payload: CredentialsPayload, request: Request, response: Response) -> dict:
    """First run: create the admin account and sign in.

    Always reachable, but only while sign-in is on and no admin exists;
    after that it refuses, so it can't be used to take over.
    """
    if get_auth_method() != "forms" or credentials_configured():
        raise HTTPException(status_code=409, detail="The account already exists. Sign in instead.")
    with db.SessionLocal() as session:
        try:
            u = users.add_user(session, users.Who(None, payload.username.strip(), users.ADMIN),
                               payload.username, payload.password, users.ADMIN)
        except users.UserError as e:
            raise _user_error(e) from e
        runtime_config.set_(AUTH_METHOD_RC_KEY, "forms")
        _set_session_cookie(response, u, request)
        return {"configured": True, "username": u.username, "role": u.role, "logged_in": True}


@router.post("/auth/login")
async def login(payload: LoginPayload, request: Request, response: Response) -> dict:
    """Submit name + password; on success, set the session cookie.

    Always reachable. Wrong name and wrong password get the same answer.
    Limited per address and per name; a browser that signed in to the account
    before (its device cookie) skips the wait per name.
    """
    if get_auth_method() != "forms":
        raise HTTPException(status_code=400, detail="Sign-in is turned off.")
    if not credentials_configured():
        raise HTTPException(status_code=400, detail="Create the admin account first.")

    client = _client(request)
    name_key = "name:" + payload.username.strip().lower()
    with db.SessionLocal() as session:
        # A browser that signed in to this account before skips the name's
        # wait and doesn't add to it; the wait per address always applies.
        known = _known_device(request, session, payload.username)
    wait = _throttle(request).retry_after(client)
    if not known:
        wait = max(wait, _name_throttle(request).retry_after(name_key))
    if wait:
        raise _too_many(wait)

    with db.SessionLocal() as session:
        u = users.authenticate(session, payload.username, payload.password)
        if u is None:
            _throttle(request).failed(client)
            if not known:
                _name_throttle(request).failed(name_key)
            raise HTTPException(status_code=401, detail=tr(WRONG))
        _throttle(request).succeeded(client)
        if not known:
            # From a known browser the name's count stays: whoever was
            # guessing at it elsewhere doesn't get a fresh start.
            _name_throttle(request).succeeded(name_key)
        _set_session_cookie(response, u, request)
        return {"logged_in": True, "username": u.username, "role": u.role}


@router.post("/auth/logout")
async def logout(request: Request, response: Response) -> dict:
    """Sign out this browser: its sign-in ends on the server (a copy of the
    cookie stops working too) and the cookie is cleared. Other browsers stay
    signed in. Goes through the auth gate so an unauth request can't be used
    to clobber the cookie."""
    secret = get_session_secret()
    subj = verify_session_token(request.cookies.get(SESSION_COOKIE) or "", secret) if secret else None
    if subj:
        with db.SessionLocal() as session:
            users.end_sign_in(session, subj)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"logged_in": False}


@router.post("/auth/password")
async def change_password(payload: PasswordPayload, request: Request, response: Response) -> dict:
    """My account: change your own password. Ends your other sessions; this
    browser gets a fresh cookie and stays signed in."""
    me = who(request)
    if me.id is None:
        raise HTTPException(status_code=400, detail="Sign in to change your password.")
    with db.SessionLocal() as session:
        try:
            u = users.change_own_password(session, me.id, payload.current, payload.new)
        except (users.UserError, LookupError) as e:
            raise _user_error(e) from e
        _set_session_cookie(response, u, request)
        return {"ok": True}


@router.put("/auth/language")
async def set_language(payload: LanguagePayload, request: Request) -> dict:
    """My account: the language your pages come in, kept on your account.
    Empty follows the browser. With sign-in off there's no account, and the
    page keeps the choice on that device instead."""
    code = (payload.language or "").strip() or None
    if code is not None and code not in CODES:
        raise HTTPException(status_code=422, detail="Bindarr doesn't come in that language.")
    me = who(request)
    if me.id is None:
        raise HTTPException(status_code=400, detail="Sign in to save a language on your account.")
    with db.SessionLocal() as session:
        u = session.get(User, me.id)
        if u is None:
            raise HTTPException(status_code=404, detail="No such user.")
        u.language = code
        session.commit()
        return {"language": u.language}


@router.post("/auth/credentials")
async def set_credentials(payload: CredentialsPayload, request: Request, response: Response) -> dict:
    """Settings > Security: set the signed-in admin's name and password, or
    make the first admin while sign-in is still off.

    That account's other sessions end (its session version goes up); the
    caller gets a fresh cookie, so their own page stays signed in.
    """
    me = who(request)
    with db.SessionLocal() as session:
        try:
            target = session.get(User, me.id) if me.id is not None else None
            if target is None:
                admins = [u for u in users.list_users(session) if u.role == users.ADMIN]
                target = admins[0] if admins else None
            if target is None:
                u = users.add_user(session, me, payload.username, payload.password, users.ADMIN)
            else:
                users.rename(session, me, target.id, payload.username)
                u = users.reset_password(session, me, target.id, payload.password)
        except (users.UserError, LookupError) as e:
            raise _user_error(e) from e
        if get_auth_method() == "forms":
            _set_session_cookie(response, u, request)
        return {"configured": True, "username": u.username}


@router.put("/auth/method")
async def set_auth_method(payload: AuthMethodPayload, request: Request, response: Response) -> dict:
    """Switch between sign-in on (forms) and off.

    Turning it on needs an admin account first. The person who pressed the
    button stays signed in.
    """
    if payload.method == "forms":
        with db.SessionLocal() as session:
            me = who(request)
            u = session.get(User, me.id) if me.id is not None else None
            if u is None:
                u = next((x for x in users.list_users(session) if x.role == users.ADMIN), None)
            if u is None:
                raise HTTPException(
                    status_code=400,
                    detail="Make an admin account (name and password) before turning sign-in on.",
                )
            _set_session_cookie(response, u, request)
    runtime_config.set_(AUTH_METHOD_RC_KEY, payload.method)
    return {"method": payload.method}
