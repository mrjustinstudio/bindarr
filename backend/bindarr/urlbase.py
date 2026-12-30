"""URL base: serve Bindarr under a sub-path (e.g. /bindarr) behind a
reverse proxy.

Set in Settings > Host (runtime_config "url_base") or BINDARR_URL_BASE.
Read once at start, so a change applies after a restart. Empty (the
default) serves at the root, exactly as before.

UrlBaseMiddleware runs outermost: a request under the base has it stripped
from scope["path"] (root_path keeps it), so routes, auth and static files
see the same paths as without a base. Requests outside it pass through
unchanged, so a container health check on 127.0.0.1:8000/api/health and a
proxy that strips the prefix itself both keep working (no server redirect
there, which would loop behind such a proxy). index.html gets <base href>
and a meta tag the UI reads; a page opened outside the base (http://nas:8000/
after the base was set) moves itself under it in the browser (main.jsx).
"""

from __future__ import annotations

import logging
import re

log = logging.getLogger(__name__)

KEY = "url_base"
_ALLOWED = re.compile(r"^(/[A-Za-z0-9._~-]+)+$")

_current = ""


def normalize(value: str | None) -> str:
    """"bindarr/", "/bindarr" or " /bindarr/ " -> "/bindarr"; "" or "/" -> "".

    Raises ValueError for anything else (spaces, "..", query strings)."""
    v = (value or "").strip().strip("/")
    if not v:
        return ""
    v = "/" + v
    if not _ALLOWED.match(v) or any(part in (".", "..") for part in v.split("/")):
        raise ValueError(
            "URL base takes letters, digits, '-', '_', '.' and '~' in path parts, like /bindarr."
        )
    return v


def load() -> str:
    """Read the setting (UI value, else env); a bad value is ignored."""
    global _current
    from . import runtime_config

    try:
        raw = runtime_config.get_with_fallback(KEY)
    except Exception:  # no DB yet: env only
        from .config import settings

        raw = settings.url_base
    try:
        _current = normalize(raw)
    except ValueError as e:
        log.error("URL base %r ignored: %s", raw, e)
        _current = ""
    return _current


def current() -> str:
    return _current


def set_current(value: str) -> None:
    """For tests and load()."""
    global _current
    _current = normalize(value)


class UrlBaseMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        base = _current
        if not base or scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        path = scope.get("path", "")
        if path == base or path.startswith(base + "/"):
            rest = path[len(base):]
            if not rest and scope["type"] == "http":
                return await _redirect(scope, send, base + "/")
            scope = dict(scope)
            scope["path"] = rest or "/"
            if "raw_path" in scope and scope["raw_path"] is not None:
                raw = scope["raw_path"]
                b = base.encode()
                scope["raw_path"] = raw[len(b):] if raw.startswith(b) else raw
            scope["root_path"] = scope.get("root_path", "") + base
            return await self.app(scope, receive, send)
        return await self.app(scope, receive, send)


async def _redirect(scope, send, location: str) -> None:
    qs = scope.get("query_string") or b""
    if qs:
        location += "?" + qs.decode("latin-1")
    await send({
        "type": "http.response.start",
        "status": 307,
        "headers": [(b"location", location.encode("latin-1")), (b"content-length", b"0")],
    })
    await send({"type": "http.response.body", "body": b""})
