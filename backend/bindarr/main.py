import asyncio
import mimetypes
import re
import logging
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import IntegrityError
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import __version__, urlbase, words
from .api import router as api_router
from .config import settings
from .db import init_db
from .textcheck import BrokenTextMiddleware
from .security import (
    ApiKeyMiddleware,
    SecurityHeadersMiddleware,
    get_api_key,
    get_auth_method,
)
from .services import logbuffer
from .services.library_folders import FolderError
from .services.grab_sweep import grab_sweep_loop
from .services.import_lists import import_list_loop
from .services.queue_watcher import watcher_loop
from .services.rescan import rescan_loop
from .services.sweep import discovery_loop

log = logging.getLogger(__name__)

# Filename written by /api/system/db/restore. Has to match the constant
# in api/system.py — keeping it duplicated here avoids a circular import
# (api -> main).
_RESTORE_PENDING = "bindarr.db.restore-pending"


def _apply_pending_restore() -> None:
    """If a restore was staged, swap it in before init_db opens the engine.

    Runs before any SQLAlchemy engine touches the file so we never have
    to coordinate file replacement against an open connection. The
    previous DB rotates to `bindarr.db.bak-<timestamp>` so an operator
    who restored the wrong file can roll back manually.
    """
    pending = settings.data_dir / _RESTORE_PENDING
    if not pending.exists():
        return
    live = settings.db_path
    try:
        if live.exists():
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            backup = live.with_name(f"{live.name}.bak-{stamp}")
            live.replace(backup)
            log.info("restore: rotated existing DB to %s", backup)
        pending.replace(live)
        log.info("restore: applied %s -> %s", pending, live)
    except OSError:
        log.exception("restore: failed to apply pending DB swap")


def _repair_library() -> None:
    """Fix audiobooks an older build filed as a bare
    file instead of a folder (services.import_pipeline). Never stops startup."""
    try:
        from .db import SessionLocal
        from .services.import_pipeline import repair_single_file_audiobooks

        with SessionLocal() as session:
            fixed = repair_single_file_audiobooks(session)
            session.commit()
        if fixed:
            log.warning("startup: moved %d single-file audiobook(s) into folders", fixed)
        from .services.import_pipeline import write_missing_opfs

        with SessionLocal() as session:
            written = write_missing_opfs(session)
        if written:
            log.warning("startup: wrote metadata.opf for %d book folder(s)", written)
    except Exception:
        log.exception("startup: library repair failed")


@asynccontextmanager
async def lifespan(app: FastAPI):
    logbuffer.install(settings.data_dir)  # first, so startup messages reach the Logs page
    _apply_pending_restore()
    from . import db as _db
    from .security import apply_auth_default

    existing_install = _db.has_tables()
    init_db()
    apply_auth_default(existing_install)
    from .api.system import remove_probe_rows

    remove_probe_rows()  # rows an older build's health check left behind
    from .services.old_errors import redact_stored_errors

    redact_stored_errors()  # passkeys in failure text older builds stored
    base = urlbase.load()
    if base:
        log.info("Serving under URL base %s", base)
    settings.library_dir.mkdir(parents=True, exist_ok=True)
    # A readarr.db copy left over if Bindarr stopped between upload and reading.
    from .services import readarr_import
    from .services.moving_over import jobs as moving_over_jobs

    readarr_import.remove_uploads()
    moving_over_jobs.remove_uploads()
    await asyncio.to_thread(_repair_library)
    tasks = [
        asyncio.create_task(watcher_loop()),
        asyncio.create_task(discovery_loop()),
        asyncio.create_task(grab_sweep_loop()),
        asyncio.create_task(rescan_loop()),
        asyncio.create_task(import_list_loop()),
    ]
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


# No request body is read past this, signed in or not: without a limit,
# anyone who can reach Bindarr could send one of any size (to the sign-in
# routes too) and it would be kept in memory. Bigger ones get 413. Everything
# but the uploads is a few KB; those set their own, just above the route's
# own check so its words answer first: a cover (api/books.py), a reading-list
# CSV (api/import_lists.py), a database to move over from (api/moving_over*.py)
# and a database to restore (api/system.py).
MAX_BODY = 1024 * 1024

app = FastAPI(title="Bindarr", version=__version__, lifespan=lifespan, max_body_size=MAX_BODY)


@app.exception_handler(FolderError)
async def _folder_error(_request, exc: FolderError):
    """A library-folder choice or change that can't be made: 400 with the
    plain reason (services/library_folders.FolderError)."""
    from fastapi.responses import JSONResponse

    return JSONResponse(status_code=400, content=words.error_body(str(exc)))


@app.exception_handler(OverflowError)
async def _too_big(_request, _exc: OverflowError):
    """A number too big for the database (an id past 2^63, say): the
    asker's mistake, so 422, never a 500."""
    from fastapi.responses import JSONResponse

    return JSONResponse(status_code=422, content=words.error_body(words.keep("That number is too big.")))


@app.exception_handler(IntegrityError)
async def _saved_twice(request, exc: IntegrityError):
    """A unique key written twice at once, past every insert-or-update (a
    safety net: none is known to reach here). 409 with words, never a 500,
    and still logged as an error so it can be found and fixed."""
    from fastapi.responses import JSONResponse

    # Only the database's own words and the route: never the whole error,
    # whose text can hold the values being saved.
    log.error("conflicting save on %s %s: %s", request.method, request.url.path,
              getattr(exc, "orig", None) or type(exc).__name__)
    return JSONResponse(status_code=409, content=words.error_body(words.keep(
        "That was saved twice at the same moment. Reload the page and try again.")))


def _validation_errors(exc: RequestValidationError) -> list[dict]:
    """Where, what and which kind of mistake: never `input` or `ctx`. FastAPI's
    own 422 repeats the input it turned down, so NaN or 1e999 (which JSON
    can't hold) and a body nested thousands deep (past Python's recursion
    limit when written) answered 500, and a typed password came back in the
    answer. Plain values only, so writing it can't fail."""
    out = []
    for e in exc.errors():
        loc = [p if isinstance(p, (str, int)) and not isinstance(p, bool) else str(p) for p in e.get("loc", ())]
        out.append({"loc": loc, "msg": str(e.get("msg", "")), "type": str(e.get("type", ""))})
    return out


@app.exception_handler(RequestValidationError)
async def _odd_input(_request, exc: RequestValidationError):
    """FastAPI's 422, with only loc, msg and type (_validation_errors)."""
    from fastapi.responses import JSONResponse

    return JSONResponse(status_code=422, content={"detail": _validation_errors(exc)})


@app.exception_handler(StarletteHTTPException)
async def _http_error(_request, exc: StarletteHTTPException):
    """Errors in the language the page asked for, plus `kind`: "not_set_up"
    when the English says a connection still needs setting up, so the page
    can tell in any language (words.error_body)."""
    from fastapi.responses import JSONResponse

    body = words.error_body(exc.detail) if isinstance(exc.detail, str) else {"detail": exc.detail}
    return JSONResponse(status_code=exc.status_code, content=body, headers=getattr(exc, "headers", None))


def _is_asset(path: str) -> bool:
    p = path.replace("\\", "/").strip("/")
    return p.startswith("assets/") or "/assets/" in p


class AssetGZip:
    """Compress the page's own scripts and styles (the main script is about
    400 KB, 120 KB compressed). Only /assets/: never /api/ answers or
    index.html, which carry keys and other secrets (BREACH-style guessing)."""

    def __init__(self, app):
        from starlette.middleware.gzip import GZipMiddleware

        self.app = app
        self.gzip = GZipMiddleware(app, minimum_size=1024)

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and _is_asset(scope.get("path", "")):
            await self.gzip(scope, receive, send)
        else:
            await self.app(scope, receive, send)


# Order: CORS added first means it ends up innermost in Starlette's
# request chain (the last add wins outermost). We want auth innermost
# so it can't see OPTIONS preflights — the middleware also bypasses
# OPTIONS as a belt-and-suspenders.
# CORS is only for the Vite dev server, so only in dev mode.
if settings.dev_mode:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173"],
        allow_methods=["*"],
        allow_headers=["*"],
        allow_credentials=False,
        expose_headers=[],
    )
app.add_middleware(AssetGZip)
# Inside the sign-in check: a signed-out request gets 401 before its text is read.
app.add_middleware(BrokenTextMiddleware)
app.add_middleware(ApiKeyMiddleware)
# Outside the sign-in check, so its refusals come in the page's language too.
app.add_middleware(words.RequestLanguage)
# Added last, so it runs outermost and also marks the 401s.
app.add_middleware(SecurityHeadersMiddleware)
# Outermost of all: strips the URL base so everything inside sees plain paths.
app.add_middleware(urlbase.UrlBaseMiddleware)

app.include_router(api_router, prefix="/api")


_KEY_META = re.compile(r'<meta\s+name="bindarr-api-key"[^>]*>')


def _render_index_html(static_dir: Path) -> str:
    """Inject the current API key into index.html as a meta tag.

    The bundled UI reads `<meta name="bindarr-api-key">` at startup and
    forwards the value as `X-Api-Key` on every fetch — that's how the
    UI keeps working when an API key is set but there is no sign-in.

    With sign-in (Forms) on, the key is never written: this page is served
    to signed-out visitors too, and the key would get past the sign-in.
    The UI then rides on the session cookie, which the middleware accepts.
    """
    index = static_dir / "index.html"
    try:
        html = index.read_text(encoding="utf-8")
    except OSError:
        return "<!doctype html><html><body>Bindarr UI not built.</body></html>"
    key = "" if get_auth_method() == "forms" else get_api_key()
    tag = f'<meta name="bindarr-api-key" content="{key}" />'
    # Fill in index.html's own (empty) tag. Adding a second one left the UI
    # reading the first, empty one, so with sign-in off and a key set every
    # API call failed.
    filled, n = _KEY_META.subn(tag, html, count=1)
    html = filled if n else html.replace("</head>", tag + "</head>", 1)
    return _apply_url_base(html)


_BASE_TAG = re.compile(r'<base\s+href="[^"]*"\s*/?>')
_URL_BASE_META = re.compile(r'<meta\s+name="bindarr-url-base"[^>]*>')


def _apply_url_base(html: str) -> str:
    """Point the page at the URL base: <base href> for the relative asset
    links, and a meta tag the UI reads for its router, API and websocket."""
    base = urlbase.current()
    href = f'<base href="{base}/" />'
    html = _BASE_TAG.sub(href, html, count=1) if _BASE_TAG.search(html) else html.replace(
        "<head>", "<head>" + href, 1
    )
    meta = f'<meta name="bindarr-url-base" content="{base}" />'
    if _URL_BASE_META.search(html):
        return _URL_BASE_META.sub(meta, html, count=1)
    return html.replace("</head>", meta + "</head>", 1)


# index.html can carry the API key; browsers and proxies must not keep a copy.
_NO_STORE = {"Cache-Control": "no-store"}


def _is_page_route(path: str) -> bool:
    """True for a client-side page such as
    "settings/schedules" or "books/12"; False for API paths and file requests
    ("assets/x.js", "favicon.ico")."""
    p = path.replace("\\", "/").strip("/")  # StaticFiles normpaths it (backslashes on Windows)
    if p == "api" or p.startswith("api/"):
        return False
    last = p.rsplit("/", 1)[-1]
    return "." not in last


class SpaStaticFiles(StaticFiles):
    """StaticFiles that re-renders index.html with the live API key.

    Vite's build output mostly lives under `assets/`. The hashed bundles
    cache fine off disk; only `index.html` needs templating, and the
    SPA fallback (html=True) routes unmatched paths back to it.
    """

    async def get_response(self, path: str, scope) -> Response:
        # StaticFiles(html=True) does NOT fall back to
        # index.html for unknown paths (it only serves 404.html), so reloading
        # or opening a link like /settings/schedules gave {"detail":"Not Found"}.
        # Page routes now get index.html and the React router takes over; API
        # paths and missing files (anything with an extension) still 404.
        try:
            response = await super().get_response(path, scope)
        except StarletteHTTPException as e:
            if e.status_code == 404 and _is_page_route(path):
                return HTMLResponse(_render_index_html(Path(self.directory)), headers=_NO_STORE)
            raise
        served_index = (
            isinstance(response, FileResponse)
            and Path(response.path).name == "index.html"
        )
        if served_index:
            return HTMLResponse(_render_index_html(Path(self.directory)), headers=_NO_STORE)
        if _is_asset(path) and response.status_code == 200:
            # Hashed names change with every build, so a copy never goes stale.
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


# The web app manifest; Python's table doesn't know the extension.
mimetypes.add_type("application/manifest+json", ".webmanifest")

# Serve the built frontend when present (Docker / prod builds drop it here).
# In dev, the Vite server serves the UI on :5173 and proxies /api back here.
_static_dir = Path(__file__).parent / "static"
if _static_dir.is_dir():
    app.mount(
        "/",
        SpaStaticFiles(directory=_static_dir, html=True),
        name="static",
    )


def _configure_logging() -> None:
    level = getattr(logging, settings.log_level.upper(), logging.INFO)
    # Don't clobber configuration that uvicorn or a test runner may
    # have already installed; only set when the root logger has no
    # handlers yet.
    root = logging.getLogger()
    if not root.handlers:
        logging.basicConfig(
            level=level,
            format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        )
    else:
        root.setLevel(level)


def _serve() -> None:
    _configure_logging()
    uvicorn.run(
        "bindarr.main:app",
        host=settings.host,
        port=settings.port,
        reload=False,
        log_level=settings.log_level.lower(),
        proxy_headers=True,
        forwarded_allow_ips=settings.trusted_proxies,
    )


def _cmd_backup(args) -> int:
    """Snapshot the live SQLite DB to a path or stdout.

    Uses sqlite3.Connection.backup() so it's safe to run while the
    daemon is serving — the API stays available throughout. The
    library files on disk are NOT included; they're already content-
    addressed by the indexer + your filesystem backups.
    """
    import sqlite3
    import sys

    src = settings.db_path
    if not src.exists():
        print(f"backup: source DB not found at {src}", file=sys.stderr)
        return 1

    out: Path | None = Path(args.out) if args.out else None
    if out is None:
        # Default: data_dir/backups/bindarr-YYYYMMDD-HHMMSS.db
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        out = settings.data_dir / "backups" / f"bindarr-{stamp}.db"

    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists() and not args.overwrite:
        print(f"backup: {out} exists (pass --overwrite to replace)", file=sys.stderr)
        return 2

    _configure_logging()
    log.info("backup: %s -> %s", src, out)
    src_conn = sqlite3.connect(str(src))
    dst_conn = sqlite3.connect(str(out))
    try:
        with dst_conn:
            src_conn.backup(dst_conn)
    finally:
        src_conn.close()
        dst_conn.close()
    log.info("backup: wrote %d bytes", out.stat().st_size)
    print(out)
    return 0


def _cmd_restore(args) -> int:
    """Stage a SQLite file as the next-start restore target.

    Mirrors the HTTP /api/system/db/restore endpoint: writes the
    bytes to data_dir/bindarr.db.restore-pending; the next time
    bindarr starts, lifespan() rotates the live DB out of the way and
    swaps the staged file in. We do not hot-swap a running daemon —
    SQLAlchemy's engine holds the file open.
    """
    import shutil
    import sys

    source = Path(args.path).expanduser().resolve()
    if not source.exists() or not source.is_file():
        print(f"restore: {source} is not a file", file=sys.stderr)
        return 1

    settings.data_dir.mkdir(parents=True, exist_ok=True)
    target = settings.data_dir / _RESTORE_PENDING

    _configure_logging()
    shutil.copyfile(source, target)
    log.info("restore: staged %s -> %s", source, target)
    print(
        f"Staged {source} as the next-start restore.\n"
        f"Restart bindarr to apply (the running DB will rotate to a .bak-<timestamp>).",
        file=sys.stderr,
    )
    return 0


def _cmd_reset_auth(_args) -> int:
    """Recovery hatch — clear forms-auth state via the host shell.

    For the operator who set a password and then forgot it. Wipes
    method/username/password_hash/session_secret in runtime_config and
    deletes every account (users table), which brings back the first-run screen to create a new account. The
    API key (if set) stays in place — that's a separate axis the operator
    may still want.
    """
    from . import runtime_config
    from .security import (
        AUTH_DEFAULT_RC_KEY,
        AUTH_METHOD_RC_KEY,
        AUTH_PASSWORD_HASH_RC_KEY,
        AUTH_USERNAME_RC_KEY,
        SESSION_SECRET_RC_KEY,
    )

    init_db()  # ensure the settings table exists before writing.
    for key in (
        AUTH_METHOD_RC_KEY,
        AUTH_USERNAME_RC_KEY,
        AUTH_PASSWORD_HASH_RC_KEY,
        SESSION_SECRET_RC_KEY,
    ):
        runtime_config.set_(key, "")
    runtime_config.set_(AUTH_DEFAULT_RC_KEY, "1")  # unset method = sign-in on
    # Every account goes, so the first-run screen makes a new admin.
    from . import db as _db
    from .users import SYSTEM, record
    from .models import User

    with _db.SessionLocal() as session:
        session.query(User).delete()
        record(session, SYSTEM, "sign-in reset", None, "from the host (bindarr reset-auth)")
        session.commit()
    print("Sign-in cleared. Open Bindarr to create a new account "
          "(restart it first if it's running).")
    return 0


def run() -> None:
    """CLI entry point.

    Default invocation (`bindarr`) starts the server. Subcommands
    exit after running so they can be used from cron, Helm hooks, or
    `brew services pre`-scripts.
    """
    import argparse

    parser = argparse.ArgumentParser(prog="bindarr")
    sub = parser.add_subparsers(dest="cmd")

    p_backup = sub.add_parser("backup", help="Snapshot the SQLite DB.")
    p_backup.add_argument("--out", help="Output path (default: data_dir/backups/<ts>.db)")
    p_backup.add_argument(
        "--overwrite",
        action="store_true",
        help="Overwrite an existing file at --out.",
    )

    p_restore = sub.add_parser("restore", help="Stage a SQLite DB to load on next start.")
    p_restore.add_argument("path", help="Path to a backup .db file.")

    sub.add_parser(
        "reset-auth",
        help="Disable forms auth (recovery for forgotten password).",
    )

    args = parser.parse_args()
    if args.cmd == "backup":
        raise SystemExit(_cmd_backup(args))
    if args.cmd == "restore":
        raise SystemExit(_cmd_restore(args))
    if args.cmd == "reset-auth":
        raise SystemExit(_cmd_reset_auth(args))
    _serve()


if __name__ == "__main__":
    run()
