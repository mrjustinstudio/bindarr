"""Authentication for the API surface.

Three modes, configured via runtime_config and selected on the
Settings → Security tab:

- **forms with no account yet** (the default for a new install) — every
  request except the always-open paths and `/api/auth/setup` is refused
  until the first visitor creates the admin account on the first-run
  screen. Installs from before this default existed keep the mode they
  had (see `apply_auth_default`).
- **none** — no sign-in, chosen explicitly. The bundled UI is trusted and
  external clients are gated only by the API key (when one is generated).
- **api_key only** — `auth_method=none` but with `api_key` set.
  Browser UI rides via meta-tag injection; external clients send
  `X-Api-Key` (or `?api_key=`). This is the v0.4.1 starting state.
- **forms** — single-operator login. Browser session cookie
  (HMAC-signed, HttpOnly, SameSite=Lax) plus the same `X-Api-Key`
  fallback for external integrations that can't render an HTML
  login form.

Always-open paths regardless of mode:
- `/api/system/status` (Docker / k8s health probes)
- `/api/auth/login`     (must be reachable to log in)
- `/api/auth/status`    (UI bootstrap — discovers what mode we're in)

Vite dev origin (`http://localhost:5173`) bypasses auth only when the
server runs with BINDARR_DEV_MODE=1, so `npm run dev` works. Off by
default: the Origin header is set by the client, so outside dev mode it
proves nothing.

Password storage: PBKDF2-SHA256 with a per-operator random 16-byte
salt and 600,000 iterations (OWASP 2023 baseline). Stored format
`pbkdf2_sha256$<iterations>$<salt_hex>$<hash_hex>`.

Session token: HMAC-SHA256 over `username:issued:max_age`, base64-
url-encoded. The HMAC secret lives in `runtime_config.session_secret`
and is auto-generated on first enable. Rotating it logs everyone out.

Recovery: if the operator forgets the password, run `bindarr
reset-auth` from the host. Clears the runtime_config keys involved
(method, username, password_hash, session_secret), which brings back the
first-run screen to create a new account.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from . import runtime_config
from .words import tr

# ---- runtime_config keys ----------------------------------------------

API_KEY_RC_KEY = "api_key"
AUTH_METHOD_RC_KEY = "auth_method"
AUTH_USERNAME_RC_KEY = "auth_username"
AUTH_PASSWORD_HASH_RC_KEY = "auth_password_hash"
SESSION_SECRET_RC_KEY = "session_secret"
# Set once at startup; see apply_auth_default.
AUTH_DEFAULT_RC_KEY = "auth_default_applied"

HEADER_NAME = "X-Api-Key"
SESSION_COOKIE = "bindarr_session"

# ---- middleware bypasses ----------------------------------------------

_ALWAYS_OPEN_PREFIXES = (
    "/api/system/status",
    "/api/auth/login",
    "/api/auth/status",
    # Creates the first account; refuses once one exists.
    "/api/auth/setup",
)
# Exact paths open without sign-in: /api/health says only ok/fail and the version.
_ALWAYS_OPEN_EXACT = frozenset({"/api/health"})
_DEV_ORIGINS = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
)

# ---- knobs ------------------------------------------------------------

_PBKDF2_ITERATIONS = 600_000
_SESSION_MAX_AGE = 30 * 86400  # 30 days


# ---- API key helpers --------------------------------------------------


def get_api_key() -> str:
    # Defensive: pure-function tests + early-startup paths may hit this
    # before init_db has created the settings table.
    try:
        return runtime_config.get(API_KEY_RC_KEY) or ""
    except Exception:
        return ""


def generate_api_key() -> str:
    # 40 hex chars matches Sonarr/Radarr's surface and is comfortable
    # to copy/paste. token_hex(20) → 20 bytes of entropy.
    return secrets.token_hex(20)


# ---- auth method ------------------------------------------------------


# What an unset auth method means: sign-in on. (The test suite sets this to
# "none" in conftest.py; the first-run tests set it back.)
DEFAULT_AUTH_METHOD = "forms"


def get_auth_method() -> str:
    """Returns 'none' or 'forms'. Unset means DEFAULT_AUTH_METHOD (sign-in
    on); a read error means 'forms', so it fails closed."""
    try:
        return (runtime_config.get(AUTH_METHOD_RC_KEY) or DEFAULT_AUTH_METHOD).lower()
    except Exception:
        return "forms"


def credentials_configured() -> bool:
    """An admin account exists (users table, DESIGN-RULES A8)."""
    try:
        from . import db
        from .users import any_admin

        with db.SessionLocal() as session:
            return any_admin(session)
    except Exception:
        return False


def session_who(cookie: str):
    """The signed-in person a session cookie names (users.Who), or None when
    the cookie is bad, expired, or ended by a password reset or role change."""
    if not cookie:
        return None
    secret = get_session_secret()
    subj = verify_session_token(cookie, secret) if secret else None
    if not subj:
        return None
    from . import db
    from .users import Who, from_subject

    with db.SessionLocal() as session:
        u = from_subject(session, subj)
        return Who(u.id, u.username, u.role) if u else None


def setup_required() -> bool:
    """Sign-in is on but nobody has created the account yet."""
    return get_auth_method() == "forms" and not credentials_configured()


def apply_auth_default(existing_install: bool) -> None:
    """Once per database: decide what an unset auth method means.

    A new database keeps it unset, so sign-in is on and the first-run
    screen asks for an account. A database from before sign-in became the
    default, with no method saved, was open: it gets "none" written so it
    keeps working with no change. Runs once (marker key), so a later
    `bindarr reset-auth` still leads to the first-run screen.
    """
    if runtime_config.get(AUTH_DEFAULT_RC_KEY):
        return
    if existing_install and not (runtime_config.get(AUTH_METHOD_RC_KEY) or ""):
        runtime_config.set_(AUTH_METHOD_RC_KEY, "none")
    runtime_config.set_(AUTH_DEFAULT_RC_KEY, "1")


# ---- password hashing -------------------------------------------------


def hash_password(password: str) -> str:
    """Hash a plaintext password using PBKDF2-SHA256 with random salt."""
    salt = secrets.token_bytes(16)
    derived = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS
    )
    return f"pbkdf2_sha256${_PBKDF2_ITERATIONS}${salt.hex()}${derived.hex()}"


def verify_password(password: str, stored: str) -> bool:
    """Constant-time verify against a stored `pbkdf2_sha256$...` hash."""
    try:
        scheme, iters_s, salt_hex, hash_hex = stored.split("$")
        if scheme != "pbkdf2_sha256":
            return False
        iterations = int(iters_s)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
    except (ValueError, AttributeError):
        return False
    derived = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(derived, expected)


# ---- session tokens ---------------------------------------------------


def ensure_session_secret() -> str:
    """Return the current session secret, generating one if missing."""
    secret = runtime_config.get(SESSION_SECRET_RC_KEY) or ""
    if not secret:
        secret = secrets.token_hex(32)
        runtime_config.set_(SESSION_SECRET_RC_KEY, secret)
    return secret


def rotate_session_secret() -> str:
    """Replace the session secret, so every cookie signed with the old one stops working."""
    secret = secrets.token_hex(32)
    runtime_config.set_(SESSION_SECRET_RC_KEY, secret)
    return secret


def get_session_secret() -> str:
    try:
        return runtime_config.get(SESSION_SECRET_RC_KEY) or ""
    except Exception:
        return ""


def make_session_token(username: str, secret: str, *, max_age: int = _SESSION_MAX_AGE) -> str:
    """Returns a base64url-encoded HMAC-signed session token."""
    issued = int(time.time())
    payload = f"{username}|{issued}|{max_age}"
    sig = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return base64.urlsafe_b64encode(f"{payload}|{sig}".encode()).decode().rstrip("=")


def verify_session_token(token: str, secret: str) -> str | None:
    """Verify a token and return the username if valid + not expired."""
    if not token or not secret:
        return None
    try:
        # Restore base64 padding the encoder stripped.
        padded = token + "=" * (-len(token) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode()).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return None
    try:
        username, issued_s, max_age_s, sig = decoded.rsplit("|", 3)
        issued = int(issued_s)
        max_age = int(max_age_s)
    except ValueError:
        return None
    if time.time() > issued + max_age:
        return None
    payload = f"{username}|{issued_s}|{max_age_s}"
    expected = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    return username


# ---- middleware -------------------------------------------------------


def dev_mode() -> bool:
    """BINDARR_DEV_MODE: read per request so tests can flip it."""
    from . import config

    return bool(getattr(config.settings, "dev_mode", False))


def _is_dev_origin(request: Request) -> bool:
    if not dev_mode():
        return False
    origin = request.headers.get("origin", "")
    return any(origin == o for o in _DEV_ORIGINS)


def _present_api_key(request: Request) -> str:
    return request.headers.get(HEADER_NAME) or request.query_params.get("api_key") or ""


def websocket_auth_ok(websocket) -> bool:
    """Pre-accept auth for /ws/events.

    Mirrors `ApiKeyMiddleware.dispatch` for HTTP — cookie OR API key
    OR open mode, with the same dev-origin and OPTIONS bypass posture.
    Called BEFORE accept() so unauthorized clients get a clean
    handshake-time close, not an accepted-then-dropped flicker.

    Starlette's `WebSocket` exposes `cookies`, `headers`, and
    `query_params` on the upgrade request — same shape as Request.
    """
    # Dev origin: same logic as HTTP middleware (dev mode only).
    origin = websocket.headers.get("origin", "")
    if dev_mode() and any(origin == o for o in _DEV_ORIGINS):
        return True

    method = get_auth_method()
    api_key = get_api_key()

    # API key always wins when present + matches.
    if api_key:
        presented = (
            websocket.headers.get(HEADER_NAME)
            or websocket.query_params.get("api_key")
            or ""
        )
        if presented and secrets.compare_digest(presented, api_key):
            return True

    if method == "none":
        # No api_key configured → open. Configured but missing on the
        # request → reject (same as HTTP path).
        return not api_key

    if method == "forms":
        return session_who(websocket.cookies.get(SESSION_COOKIE) or "") is not None

    # Unknown method — fail closed.
    return False


# FastAPI's generated API docs. They hold no secrets, but they map the
# whole API, so with sign-in on they need it too.
_DOCS_PATHS = ("/docs", "/redoc", "/openapi.json")


def _is_docs_path(path: str) -> bool:
    return any(path == p or path.startswith(p + "/") for p in _DOCS_PATHS)


def route_path(scope) -> str:
    """The path the router matches (Starlette's get_route_path): the
    request's path with root_path taken off. With a URL base set,
    UrlBaseMiddleware strips the base once and puts it in root_path, and the
    router strips root_path again; every check here must read this same
    path, or /base/base/api/... would reach /api/... unchecked."""
    path = scope["path"]
    root = scope.get("root_path", "") or ""
    if not root or not path.startswith(root):
        return path
    if path == root:
        return ""
    if path[len(root)] == "/":
        return path[len(root):]
    return path


def _open_path(path: str) -> bool:
    """Open without sign-in: an exact path, or at or below a prefix (at a
    "/" boundary, so a later /api/auth/setup-x isn't open by accident)."""
    if path in _ALWAYS_OPEN_EXACT:
        return True
    return any(path == p or path.startswith(p.rstrip("/") + "/") for p in _ALWAYS_OPEN_PREFIXES)


def _cross_site_write(request: Request) -> bool:
    """A signed-in change a browser says came from somewhere else: CSRF.

    Browsers mark every request with Sec-Fetch-Site. A change (not GET or
    HEAD) from another origin, including another app on the same NAS
    ("same-site"), must carry X-Requested-With, which Bindarr's pages always
    send and another site can't add without a CORS preflight Bindarr never
    allows. Clients that aren't browsers send no Sec-Fetch-Site and use the
    API key anyway."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return False
    site = (request.headers.get("sec-fetch-site") or "").lower()
    if site in ("", "same-origin", "none"):
        return False
    return not request.headers.get("x-requested-with")


class ApiKeyMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        path = route_path(request.scope)
        if _is_docs_path(path):
            if get_auth_method() != "forms":
                return await call_next(request)
        elif not path.startswith("/api/"):
            return await call_next(request)
        if request.method == "OPTIONS":
            return await call_next(request)
        if _open_path(path):
            return await call_next(request)
        if _is_dev_origin(request):
            return await call_next(request)

        method = get_auth_method()

        # API key always wins when present + matches. External clients
        # use it regardless of the operator's UI auth method.
        api_key = get_api_key()
        if api_key:
            presented = _present_api_key(request)
            if presented and secrets.compare_digest(presented, api_key):
                return await call_next(request)

        if method == "none":
            # When auth_method=none and no API key is configured at all,
            # the request goes through (open mode). When a key IS
            # configured but the request didn't carry it, reject.
            if not api_key:
                return await call_next(request)
            return JSONResponse(
                {"detail": tr("Invalid or missing API key")},
                status_code=401,
            )

        if method == "forms":
            if not credentials_configured():
                return JSONResponse(
                    {
                        "detail": tr("Create the admin account first"),
                        "auth_method": "forms",
                        "setup_required": True,
                    },
                    status_code=401,
                )
            who = session_who(request.cookies.get(SESSION_COOKIE) or "")
            if who is None:
                return JSONResponse(
                    {"detail": tr("Authentication required"), "auth_method": "forms"},
                    status_code=401,
                )
            if _cross_site_write(request):
                return JSONResponse(
                    {"detail": tr("That change came from another site, so Bindarr refused it.")},
                    status_code=403,
                )
            from .users import allowed

            if not allowed(who.role, request.method, path):
                return JSONResponse(
                    {"detail": tr("Only admins can do that."), "role": who.role},
                    status_code=403,
                )
            request.state.who = who
            return await call_next(request)

        # Unknown method — fail closed.
        return JSONResponse(
            {"detail": tr("Unknown auth method: {method}", method=method)},
            status_code=500,
        )


# ---- security headers ---------------------------------------------------


# FastAPI's API pages (/docs, /redoc) load Swagger from a CDN with inline
# scripts; they keep only frame-ancestors. Everything else may run
# Bindarr's own scripts only (no inline script, no eval).
_API_PAGES = ("/docs", "/redoc")


def csp(request: Request, ancestors: str) -> str:
    path = route_path(request.scope)
    if any(path == p or path.startswith(p + "/") for p in _API_PAGES):
        return f"frame-ancestors {ancestors}"
    host = request.headers.get("host", "")
    # 'self' covers the live-updates WebSocket in current browsers; the
    # host is named as well for older Safari.
    sockets = f" ws://{host} wss://{host}" if host and all(c not in host for c in " ;,'\"") else ""
    return "; ".join([
        "default-src 'self'",
        "script-src 'self'",
        # Styles: Bindarr's own file. React's style={} goes through the DOM,
        # which CSP allows; there is no <style> block or style="" in the pages.
        "style-src 'self'",
        # Covers come from the metadata providers' own servers.
        "img-src 'self' data: blob: https: http:",
        "font-src 'self' data:",
        "connect-src 'self'" + sockets,
        "media-src 'self'",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "manifest-src 'self'",
        f"frame-ancestors {ancestors}",
    ])


# Nothing in Bindarr uses the camera, microphone, location, payments or the
# like, so no page (or anything framed in one) may ask for them.
PERMISSIONS = ", ".join([
    "accelerometer=()", "autoplay=()", "bluetooth=()", "camera=()", "display-capture=()",
    "encrypted-media=()", "geolocation=()", "gyroscope=()", "hid=()", "magnetometer=()",
    "microphone=()", "midi=()", "payment=()", "publickey-credentials-get=()", "serial=()",
    "usb=()", "xr-spatial-tracking=()", "clipboard-write=(self)", "fullscreen=(self)",
])


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Headers every response gets: no MIME sniffing, no referrer sent to
    other sites, and no framing by other sites. BINDARR_FRAME_ANCESTORS
    widens the last one for dashboards that embed Bindarr (Organizr,
    Homarr): a CSP frame-ancestors value such as "'self' https://home.example"."""

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        from . import config

        ancestors = (getattr(config.settings, "frame_ancestors", "") or "'self'").strip()
        h = response.headers
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("Referrer-Policy", "same-origin")
        h.setdefault("Content-Security-Policy", csp(request, ancestors))
        h.setdefault("Permissions-Policy", PERMISSIONS)
        # Kept apart from other sites' windows (Spectre). Covers come from
        # the metadata providers' servers, which send no CORP header, so
        # embedding is "credentialless" (no cookies sent), not "require-corp".
        h.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        h.setdefault("Cross-Origin-Embedder-Policy", "credentialless")
        # Pictures may be shown by other apps' pages; everything else only here.
        kind = h.get("content-type", "")
        h.setdefault("Cross-Origin-Resource-Policy", "cross-origin" if kind.startswith("image/") else "same-origin")
        if ancestors == "'self'":
            h.setdefault("X-Frame-Options", "SAMEORIGIN")
        return response


def who(request: Request):
    """Who is making this request (users.Who). The middleware sets it for a
    signed-in person; the API key, sign-in off and the dev origin count as
    an admin (users.SYSTEM)."""
    from .users import SYSTEM

    return getattr(request.state, "who", None) or SYSTEM
