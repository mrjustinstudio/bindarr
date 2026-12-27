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
from ..security import (
    API_KEY_RC_KEY,
    AUTH_METHOD_RC_KEY,
    AUTH_PASSWORD_HASH_RC_KEY,
    AUTH_USERNAME_RC_KEY,
    SESSION_COOKIE,
    ensure_session_secret,
    generate_api_key,
    get_auth_method,
    credentials_configured,
    get_session_secret,
    rotate_session_secret,
    hash_password,
    make_session_token,
    verify_password,
    verify_session_token,
)
from ..login_throttle import LoginThrottle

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


class LoginPayload(BaseModel):
    username: str
    password: str


class CredentialsPayload(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=8, max_length=256)


class AuthMethodPayload(BaseModel):
    method: Literal["none", "forms"]


def _auth_state(request: Request | None = None) -> dict:
    """Snapshot of the auth surface — what mode + whether logged in."""
    method = get_auth_method()
    username = runtime_config.get(AUTH_USERNAME_RC_KEY) or ""
    password_hash = runtime_config.get(AUTH_PASSWORD_HASH_RC_KEY) or ""
    configured = bool(username and password_hash)

    logged_in = False
    session_user: str | None = None
    if request is not None and method == "forms":
        cookie = request.cookies.get(SESSION_COOKIE) or ""
        if cookie:
            secret = get_session_secret()
            session_user = verify_session_token(cookie, secret) if secret else None
            logged_in = bool(session_user)
    elif method == "none":
        # No session concept — treat all callers as "logged in" for the
        # purpose of the UI's gate. The middleware still enforces the
        # API-key check separately.
        logged_in = True

    return {
        "method": method,
        "configured": configured,
        # Sign-in is on but there's no account yet: the UI shows the
        # first-run "create your admin account" screen.
        "setup_required": method == "forms" and not configured,
        # Signed-out visitors don't learn the account's name.
        "username": username if configured and logged_in else None,
        "logged_in": logged_in,
        "session_user": session_user,
    }


def _set_session_cookie(response: Response, username: str, request: Request) -> None:
    secret = ensure_session_secret()
    token = make_session_token(username, secret)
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


def _client(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.get("/auth/status")
async def auth_status(request: Request) -> dict:
    """UI bootstrap — what mode are we in, are we logged in?

    Always reachable; the middleware lists this in `_ALWAYS_OPEN_PREFIXES`.
    """
    return _auth_state(request)


@router.post("/auth/setup")
async def setup(payload: CredentialsPayload, request: Request, response: Response) -> dict:
    """First run: create the admin account and sign in.

    Always reachable, but only while sign-in is on and no account exists;
    after that it refuses, so it can't be used to replace the account.
    """
    if get_auth_method() != "forms" or credentials_configured():
        raise HTTPException(status_code=409, detail="The account already exists. Sign in instead.")
    if not payload.username.strip():
        raise HTTPException(status_code=422, detail="Choose a username.")
    runtime_config.set_(AUTH_USERNAME_RC_KEY, payload.username.strip())
    runtime_config.set_(AUTH_PASSWORD_HASH_RC_KEY, hash_password(payload.password))
    runtime_config.set_(AUTH_METHOD_RC_KEY, "forms")
    _set_session_cookie(response, payload.username.strip(), request)
    return {"configured": True, "username": payload.username.strip(), "logged_in": True}


@router.post("/auth/login")
async def login(payload: LoginPayload, request: Request, response: Response) -> dict:
    """Submit username + password; on success, set the session cookie.

    Always reachable. Forms auth must be configured (credentials saved
    via /auth/credentials and method set to forms) for login to succeed.
    """
    if get_auth_method() != "forms":
        raise HTTPException(status_code=400, detail="Forms auth is not enabled")

    stored_username = runtime_config.get(AUTH_USERNAME_RC_KEY) or ""
    stored_hash = runtime_config.get(AUTH_PASSWORD_HASH_RC_KEY) or ""
    if not stored_username or not stored_hash:
        raise HTTPException(status_code=400, detail="No credentials configured")

    wait = _throttle(request).retry_after(_client(request))
    if wait:
        minutes = max(1, (wait + 59) // 60)
        raise HTTPException(
            status_code=429,
            detail=f"Too many wrong passwords. Try again in {minutes} minute{'s' if minutes != 1 else ''}.",
            headers={"Retry-After": str(wait)},
        )

    # Constant-time username compare so timing doesn't leak
    # whether the username matched. Same on password.
    import hmac as _hmac
    name_ok = _hmac.compare_digest(payload.username.encode(), stored_username.encode())
    pass_ok = verify_password(payload.password, stored_hash) if name_ok else False
    # Run verify_password on a fake hash when name_ok is False so the
    # timing of failed attempts is roughly comparable. The fake hash
    # uses a single iteration to keep it fast — we don't care about
    # the result.
    if not name_ok:
        verify_password("dummy", "pbkdf2_sha256$1$00$00")
    if not (name_ok and pass_ok):
        _throttle(request).failed(_client(request))
        raise HTTPException(status_code=401, detail="Invalid credentials")

    _throttle(request).succeeded(_client(request))
    _set_session_cookie(response, stored_username, request)
    return {"logged_in": True, "username": stored_username}


@router.post("/auth/logout")
async def logout(response: Response) -> dict:
    """Clear the session cookie. Goes through the auth gate so an
    unauth request can't be used to clobber the cookie."""
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"logged_in": False}


@router.post("/auth/credentials")
async def set_credentials(payload: CredentialsPayload, request: Request, response: Response) -> dict:
    """Set or change the username + password.

    First-time setup is allowed when forms auth is currently disabled
    (the middleware lets the request through under method=none + no
    API key). Once forms is enabled, the existing session cookie or
    API key is required to change credentials.

    Every session signed in before ends here (the session secret is
    replaced), so a cookie copied from another browser stops working.
    The caller gets a fresh cookie, so their own page stays signed in.
    """
    runtime_config.set_(AUTH_USERNAME_RC_KEY, payload.username)
    runtime_config.set_(AUTH_PASSWORD_HASH_RC_KEY, hash_password(payload.password))
    rotate_session_secret()
    # Mint a session cookie only if forms is the chosen mode — when
    # method=none the cookie is meaningless.
    if get_auth_method() == "forms":
        _set_session_cookie(response, payload.username, request)
    return {"configured": True, "username": payload.username}


@router.put("/auth/method")
async def set_auth_method(payload: AuthMethodPayload, request: Request, response: Response) -> dict:
    """Switch between auth modes.

    Enabling forms requires credentials to already be configured —
    the UI flow is "save credentials, then enable" and the endpoint
    refuses out-of-order requests.
    """
    if payload.method == "forms":
        username = runtime_config.get(AUTH_USERNAME_RC_KEY) or ""
        pw_hash = runtime_config.get(AUTH_PASSWORD_HASH_RC_KEY) or ""
        if not username or not pw_hash:
            raise HTTPException(
                status_code=400,
                detail="Configure a username + password before enabling forms auth.",
            )
        ensure_session_secret()
        # Keep the operator logged in across the mode flip — they're
        # the one who pressed the button.
        _set_session_cookie(response, username, request)
    runtime_config.set_(AUTH_METHOD_RC_KEY, payload.method)
    return {"method": payload.method}
