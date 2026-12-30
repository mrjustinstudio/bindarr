"""What every move-over reader shares, so each gets the safe way by default.

1. Web: one GET at a time to the address the person typed. The key goes in a
   header when the app accepts one; when it must go in the address, it is
   hidden from every log line while the call runs, redirects to another
   host are refused (they would carry the key), and error texts never quote
   the address or the library's own error.
2. Paths: the other app's database is someone else's text. A path with ..,
   a NUL, or outside the folder the person chose is left out, never opened.
3. A database another program may have open (Calibre's metadata.db) is
   copied with SQLite's own backup from a read-only connection, refused while
   a rollback journal says a write is half done, and integrity-checked.
4. ReadOnlyDb opens a copy read only and lets a query read only the tables
   and columns its reader lists (SQLite's authorizer); anything else is an
   error, so a login table can't be read by mistake.
"""

from __future__ import annotations

import logging
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx

from ...words import tr
from ..readarr_import import clean_address

TIMEOUT = httpx.Timeout(120, connect=15)
MAX_REDIRECTS = 3


class SourceError(RuntimeError):
    """The other app couldn't be read; the message says why, in plain words."""


# ---- keys out of logs -------------------------------------------------------------


class _Hide(logging.Filter):
    """Replaces the given secrets in every record it sees."""

    def __init__(self, secrets: list[str]) -> None:
        super().__init__()
        self.secrets = [s for s in secrets if s and len(s) >= 4]

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            text = record.getMessage()
        except Exception:  # noqa: BLE001
            return True
        if any(s in text for s in self.secrets):
            for s in self.secrets:
                text = text.replace(s, "***")
            record.msg, record.args = text, ()
        return True


@contextmanager
def hidden(*secrets: str):
    """While the block runs, the secrets are replaced in every log record that
    reaches a handler (httpx logs each request's address at INFO)."""
    f = _Hide(list(secrets))
    targets: list = [logging.getLogger(n) for n in ("httpx", "httpcore")]
    targets += list(logging.getLogger().handlers)
    for t in targets:
        t.addFilter(f)
    try:
        yield
    finally:
        for t in targets:
            t.removeFilter(f)


# ---- web --------------------------------------------------------------------------


class Web:
    """GETs to one app. key_header puts the key in a header; key_param puts it
    in the address (only for apps that accept nothing else)."""

    def __init__(self, app: str, address: str, key: str, *, key_header: str | None = None,
                 key_param: str | None = None, transport: httpx.BaseTransport | None = None) -> None:
        self.app = app
        self.base = clean_address(address)
        self.key = (key or "").strip()
        self.key_header = key_header
        self.key_param = key_param
        self.transport = transport
        parts = urlsplit(self.base)
        self.origin = (parts.scheme, parts.hostname, parts.port)

    def get(self, path: str, **params):
        if self.key_param:
            params[self.key_param] = self.key
        headers = {"Accept": "application/json"}
        if self.key_header:
            headers[self.key_header] = self.key
        url = self.base + path
        with hidden(self.key), httpx.Client(timeout=TIMEOUT, follow_redirects=False,
                                             transport=self.transport) as c:
            try:
                for _ in range(MAX_REDIRECTS + 1):
                    r = c.get(url, params=params or None, headers=headers)
                    if not r.is_redirect:
                        break
                    nxt = urljoin(str(r.url), r.headers.get("location", ""))
                    p = urlsplit(nxt)
                    if (p.scheme, p.hostname, p.port) != self.origin:
                        raise SourceError(tr(
                            "{app} sent Bindarr on to another address ({host}). Bindarr doesn't follow it, "
                            "because the API key would go with it. Use the address {app} itself answers on.",
                            app=self.app, host=p.hostname or "?"))
                    url, params = nxt, None  # the address it gave keeps its own query
                else:
                    raise SourceError(tr("{app} kept sending Bindarr somewhere else. Check the address.",
                                         app=self.app))
            except httpx.HTTPError as e:
                raise SourceError(tr(
                    "Couldn't reach {app} at {address} ({reason}). Check the address and that Bindarr can reach it.",
                    app=self.app, address=self.base, reason=e.__class__.__name__)) from None
        if r.status_code in (401, 403):
            raise SourceError(tr("{app} refused the API key. Copy it again from {app}'s settings.", app=self.app))
        if r.status_code == 404:
            raise SourceError(tr("{app} didn't know that address. Check it (and its URL base, if it has one).",
                                 app=self.app))
        if r.status_code >= 400:
            raise SourceError(tr("{app} answered with an error ({status}).", app=self.app, status=r.status_code))
        try:
            return r.json()
        except ValueError:
            raise SourceError(tr("That address answered, but not like {app} does.", app=self.app)) from None


# ---- paths ------------------------------------------------------------------------


def _norm(p: str) -> str:
    n = os.path.normpath(p)
    return os.path.normcase(n)


def swap(path: str | None, path_from: str, path_to: str) -> str | None:
    """The other app's path as Bindarr sees it (its folder → this folder)."""
    if not path:
        return path
    if path_from and path_to:
        a = path_from.replace("\\", "/").rstrip("/")
        norm = path.replace("\\", "/")
        if norm == a or norm.startswith(a + "/"):
            rest = norm[len(a):].lstrip("/")
            return str(Path(path_to) / rest) if rest else path_to
    return path


def inside(path: str | None, roots: list[str]) -> str | None:
    """path if it is plainly inside one of roots (after following links on
    the disk); None when it has .., a NUL, isn't absolute, or leaves them."""
    if not path or "\x00" in path or not roots:
        return None
    if any(part == ".." for part in path.replace("\\", "/").split("/")):
        return None
    if not os.path.isabs(path):
        return None
    real = _norm(os.path.realpath(path))
    for root in roots:
        if not root:
            continue
        r = _norm(os.path.realpath(root))
        try:
            if os.path.commonpath([real, r]) == r:
                return path
        except ValueError:  # another drive
            continue
    return None


# ---- databases --------------------------------------------------------------------


def consistent_copy(src: Path, dest: Path, app: str) -> None:
    """A consistent copy of a database that app may have open, checked.
    Never leaves a half copy behind."""
    src = Path(src)
    journal = src.with_name(src.name + "-journal")
    try:
        if journal.exists() and journal.stat().st_size > 0:
            raise SourceError(tr("{app} is writing to its library right now. Close {app} and try again.", app=app))
    except OSError:
        pass
    if not src.is_file():
        raise SourceError(tr("There's no {name} there. Check the folder.", name=src.name))
    try:
        source = sqlite3.connect(src.resolve().as_uri() + "?mode=ro", uri=True, timeout=3)
    except sqlite3.Error:
        raise SourceError(tr("Bindarr couldn't open {name}.", name=src.name)) from None
    out = sqlite3.connect(dest)
    try:
        source.backup(out)
        out.commit()
    except sqlite3.OperationalError:
        out.close()
        source.close()
        Path(dest).unlink(missing_ok=True)
        raise SourceError(tr("{app} is busy with its library. Close {app} and try again.", app=app)) from None
    except sqlite3.DatabaseError:
        out.close()
        source.close()
        Path(dest).unlink(missing_ok=True)
        raise SourceError(tr("That file isn't a database Bindarr can read.")) from None
    source.close()
    out.close()
    check(dest, app)


def check(path: Path, app: str) -> None:
    """quick_check on a copy; a damaged one is deleted and refused."""
    conn = None
    try:
        conn = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
        ok = conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    except sqlite3.DatabaseError:
        ok = False
    finally:
        # Closed before the delete below: Windows can't remove an open file.
        if conn is not None:
            conn.close()
    if not ok:
        Path(path).unlink(missing_ok=True)
        raise SourceError(tr("{app}'s database copy is damaged or half copied. Close {app}, copy it again and retry.",
                             app=app))


class ReadOnlyDb:
    """A read-only connection to a copy that may read only `allowed`:
    {table: {columns} or None for every column}. Every table read is kept in
    `.read` (the tests look at it)."""

    def __init__(self, path: Path, allowed: dict[str, set[str] | None], app: str) -> None:
        self.allowed = {t.lower(): ({c.lower() for c in cols} if cols is not None else None)
                        for t, cols in allowed.items()}
        self.read: set[tuple[str, str]] = set()
        self.app = app
        try:
            self.conn = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        except sqlite3.Error:
            raise SourceError(tr("That file isn't a database Bindarr can read.")) from None
        self.conn.row_factory = sqlite3.Row
        self.conn.set_authorizer(self._authorize)

    def _authorize(self, action, arg1, arg2, _db, _trigger):
        if action == sqlite3.SQLITE_READ:
            table, column = (arg1 or "").lower(), (arg2 or "").lower()
            if table.startswith("sqlite_"):
                return sqlite3.SQLITE_OK
            cols = self.allowed.get(table, set())
            if table not in self.allowed or (cols is not None and column not in cols):
                return sqlite3.SQLITE_DENY
            self.read.add((table, column))
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_PRAGMA:
            return sqlite3.SQLITE_OK if (arg1 or "").lower() in ("table_info", "user_version") else sqlite3.SQLITE_DENY
        if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_FUNCTION):
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    def columns(self, table: str) -> set[str]:
        if table.lower() not in self.allowed:
            return set()
        try:
            return {r[1] for r in self.conn.execute(f'PRAGMA table_info("{table}")')}
        except sqlite3.DatabaseError:
            return set()

    def rows(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        return self.conn.execute(sql, params).fetchall()

    def close(self) -> None:
        self.conn.close()
