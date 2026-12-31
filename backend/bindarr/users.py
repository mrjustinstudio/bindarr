"""People who sign in, and what each role may do (DESIGN-RULES A8).

Written to be copied: Arcadarr takes the same Admin/User model. Nothing here
knows about books; the app-specific part is `USER_READ_PREFIXES` (what a User
may read) and `USER_WRITE_PATHS` (the few things a User may change).

- **admin** can do everything.
- **user** can browse read-only: GET on the library routes listed below,
  plus signing out and changing their own password. Everything else is
  refused on the server, whatever the page shows.

The API key counts as an admin (Requestarr and scripts), and so does
everyone when sign-in is off (`auth_method = none`), as before roles.

A session cookie names a user and their `session_version`. A password reset
or role change bumps the number, which ends that person's sessions
everywhere. Passwords use the same PBKDF2 hashing as before
(`security.hash_password`).
"""

from __future__ import annotations

import logging
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .models import AuditEvent, SignIn, User

log = logging.getLogger(__name__)

ADMIN = "admin"
USER = "user"
ROLES = (ADMIN, USER)

MIN_PASSWORD = 8
MAX_PASSWORD = 256  # never below 64
MAX_NAME = 64

# What a User may read (GET/HEAD). Anything not listed is admin-only, so a
# new route is safe by default.
USER_READ_PREFIXES = (
    "/api/auth/",
    "/api/ebooks", "/api/audiobooks", "/api/comics", "/api/magazines", "/api/manga",
    "/api/books", "/api/authors", "/api/series", "/api/covers",
    "/api/wanted", "/api/calendar", "/api/history",
    "/api/system/status", "/api/system/stats",
    "/api/library-folders",
)
# Reads under those prefixes that are still admin-only: they search the
# indexers or metadata sites, list files on disk, or show admin settings.
USER_DENY_SEGMENTS = frozenset({
    "releases", "lookup", "files", "rename-preview", "quality-overrides", "scan",
})
# What a User may change: only their own sign-in.
USER_WRITE_PATHS = frozenset({
    "/api/auth/logout",
    "/api/auth/password",
    "/api/auth/language",
})


class UserError(ValueError):
    """A request the rules refuse; the message is shown as is."""


@dataclass(frozen=True)
class Who:
    """The caller of one request."""

    id: int | None
    name: str
    role: str

    @property
    def is_admin(self) -> bool:
        return self.role == ADMIN


SYSTEM = Who(None, "system", ADMIN)  # API key, sign-in off, the host shell


def _under(path: str, prefix: str) -> bool:
    """`path` is `prefix` or below it (at a "/" boundary)."""
    base = prefix.rstrip("/")
    return path == base or path.startswith(base + "/")


def allowed(role: str, method: str, path: str) -> bool:
    """May someone with `role` make this request?"""
    if role == ADMIN:
        return True
    if method in ("GET", "HEAD"):
        if USER_DENY_SEGMENTS.intersection(path.split("/")):
            return False
        return any(_under(path, p) for p in USER_READ_PREFIXES)
    return path in USER_WRITE_PATHS


# ---- what a User may see -------------------------------------------------------

# An absolute path: /something or C:\something (or C:/something), up to the
# next space or quote. Good enough to keep folders out of error messages.
_PATH = re.compile(r"(?:\b[A-Za-z]:[\\/]|(?<![\w.:/])/)[^\s'\"<>]+")


def scrub_paths(text: str | None) -> str | None:
    """`text` with every folder path replaced by "…", for a User's eyes
    (error messages often name download and library folders)."""
    if not text:
        return text
    return _PATH.sub("…", text)


# ---- passwords and names ----------------------------------------------------


def check_password(password: str) -> None:
    if len(password or "") < MIN_PASSWORD:
        raise UserError(f"Use at least {MIN_PASSWORD} characters for the password.")
    if len(password) > MAX_PASSWORD:
        raise UserError(f"Use at most {MAX_PASSWORD} characters for the password.")


def check_name(name: str) -> str:
    name = (name or "").strip()
    if not name:
        raise UserError("Choose a name.")
    if len(name) > MAX_NAME:
        raise UserError(f"Use at most {MAX_NAME} characters for the name.")
    return name


def _hash(password: str) -> str:
    from .security import hash_password

    return hash_password(password)


# ---- reading ------------------------------------------------------------------


def count_admins(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(User).where(User.role == ADMIN)) or 0


def any_admin(session: Session) -> bool:
    return count_admins(session) > 0


def by_name(session: Session, name: str) -> User | None:
    return session.scalar(select(User).where(User.username_key == (name or "").strip().lower()))


def list_users(session: Session) -> list[User]:
    return list(session.scalars(select(User).order_by(User.username_key)))


def _iso(dt: datetime | None) -> str | None:
    """Times are stored as UTC without a zone (SQLite CURRENT_TIMESTAMP);
    send them with the zone so pages show local time."""
    return dt.replace(tzinfo=UTC).isoformat() if dt else None


def as_dict(u: User) -> dict:
    return {
        "id": u.id,
        "username": u.username,
        "role": u.role,
        "created_at": _iso(u.created_at),
        "last_login_at": _iso(u.last_login_at),
    }


# ---- sessions -----------------------------------------------------------------


def subject(u: User, sid: str | None = None) -> str:
    """What a session cookie carries: user id, session version and, since
    sign-ins have their own rows, this sign-in's id."""
    base = f"u{u.id}.{u.session_version}"
    return f"{base}.{sid}" if sid else base


SIGN_IN_DAYS = 30  # as long as the cookie lasts


def start_sign_in(session: Session, user_id: int) -> str:
    """A new row for one signed-in browser; returns its id for the cookie.
    Rows older than a cookie can live are cleared on the way."""
    from datetime import timedelta

    cutoff = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=SIGN_IN_DAYS + 1)
    session.query(SignIn).filter(SignIn.created_at < cutoff).delete(synchronize_session=False)
    sid = secrets.token_urlsafe(24)
    session.add(SignIn(sid=sid, user_id=user_id))
    session.commit()
    return sid


def end_sign_in(session: Session, subj: str | None) -> bool:
    """Sign-out: delete the row this cookie names. Other browsers stay
    signed in. False for a cookie from before sign-ins had rows."""
    sid = _parts(subj)[2] if subj else None
    if not sid:
        return False
    n = session.query(SignIn).filter(SignIn.sid == sid).delete(synchronize_session=False)
    session.commit()
    return bool(n)


def _parts(subj: str) -> tuple[int | None, int | None, str | None]:
    if subj.startswith("u") and "." in subj:
        head, _, rest = subj[1:].partition(".")
        ver, _, sid = rest.partition(".")
        if head.isdigit() and ver.isdigit():
            return int(head), int(ver), (sid or None)
    return None, None, None


def from_subject(session: Session, subj: str | None) -> User | None:
    """The user a cookie names, or None when it's ended (signed out, version
    bumped) or the user is gone. A cookie with a sign-in id needs its row.
    One from before sign-ins had rows (no id) still works until it expires,
    so nobody is signed out by the upgrade. One from before roles carries
    the bare name; it still works until that user's first reset or role
    change."""
    if not subj:
        return None
    uid, ver, sid = _parts(subj)
    if uid is not None:
        u = session.get(User, uid)
        if not u or u.session_version != ver:
            return None
        if sid is not None:
            row = session.scalar(select(SignIn).where(SignIn.sid == sid))
            if row is None or row.user_id != u.id:
                return None
        return u
    u = by_name(session, subj)
    return u if u and u.session_version == 1 else None


def authenticate(session: Session, name: str, password: str) -> User | None:
    """The user for this name and password, or None. Takes about as long
    either way, so the timing doesn't say whether the name exists."""
    from .security import verify_password

    u = by_name(session, name)
    if u is None:
        verify_password(password or "", "pbkdf2_sha256$600000$00$00")
        return None
    if not verify_password(password or "", u.password_hash):
        return None
    u.last_login_at = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
    session.commit()
    return u


# ---- changing (each records an event) ----------------------------------------


def record(session: Session, actor: Who | str, action: str, target: str | None = None,
           detail: str | None = None) -> None:
    """One line in System > Events (and the log). Never holds a secret."""
    name = actor.name if isinstance(actor, Who) else actor
    session.add(AuditEvent(actor=name, action=action, target=target, detail=detail))
    log.info("event: %s %s %s", name, action, target or "")


def add_user(session: Session, actor: Who, name: str, password: str, role: str = USER) -> User:
    name = check_name(name)
    check_password(password)
    if role not in ROLES:
        raise UserError("Pick Admin or User.")
    if by_name(session, name):
        raise UserError("Someone already has that name.")
    u = User(username=name, username_key=name.lower(), password_hash=_hash(password), role=role,
             session_version=new_session_version())
    session.add(u)
    try:
        session.flush()
    except IntegrityError as e:  # the same name added twice at once
        session.rollback()
        raise UserError("Someone already has that name.") from e
    record(session, actor, "user added", name, f"role {role}")
    session.commit()
    return u


def _get(session: Session, user_id: int) -> User:
    u = session.get(User, user_id)
    if u is None:
        raise LookupError("That user isn't there any more.")
    return u


def set_role(session: Session, actor: Who, user_id: int, role: str) -> User:
    if role not in ROLES:
        raise UserError("Pick Admin or User.")
    u = _get(session, user_id)
    if u.role == role:
        return u
    if u.role == ADMIN and count_admins(session) <= 1:
        raise UserError("Bindarr needs at least one admin. Make someone else an admin first.")
    u.role = role
    u.session_version += 1  # signs them out everywhere
    record(session, actor, "role changed", u.username, f"now {role}")
    session.commit()
    return u


def reset_password(session: Session, actor: Who, user_id: int, password: str) -> User:
    check_password(password)
    u = _get(session, user_id)
    u.password_hash = _hash(password)
    u.session_version += 1
    record(session, actor, "password reset", u.username)
    session.commit()
    return u


def change_own_password(session: Session, user_id: int, current: str, new: str) -> User:
    from .security import verify_password

    u = _get(session, user_id)
    if not verify_password(current or "", u.password_hash):
        raise UserError("Your current password isn't right.")
    check_password(new)
    u.password_hash = _hash(new)
    u.session_version += 1
    record(session, Who(u.id, u.username, u.role), "password changed", u.username)
    session.commit()
    return u


def rename(session: Session, actor: Who, user_id: int, name: str) -> User:
    name = check_name(name)
    u = _get(session, user_id)
    other = by_name(session, name)
    if other and other.id != u.id:
        raise UserError("Someone already has that name.")
    old = u.username
    u.username, u.username_key = name, name.lower()
    if old != name:
        record(session, actor, "user renamed", name, f"was {old}")
    session.commit()
    return u


def new_session_version() -> int:
    """Where a new account's sessions start: a random number, never 1.
    SQLite hands a deleted user's id to the next account made, and a cookie
    names an id and a session version, so an old cookie must never match the
    new person. 1 is kept for the account migrated from the settings (before
    roles), whose bare-name cookie still works at version 1."""
    return secrets.randbelow(2**30) + 2


def delete_user(session: Session, actor: Who, user_id: int) -> None:
    u = _get(session, user_id)
    if actor.id is not None and actor.id == u.id:
        raise UserError("You can't delete your own account. Ask another admin.")
    if u.role == ADMIN and count_admins(session) <= 1:
        raise UserError("Bindarr needs at least one admin, so the last one can't be deleted.")
    name = u.username
    session.query(SignIn).filter(SignIn.user_id == u.id).delete(synchronize_session=False)
    session.delete(u)
    record(session, actor, "user deleted", name)
    session.commit()


def events(session: Session, limit: int = 200) -> list[dict]:
    rows = session.scalars(select(AuditEvent).order_by(AuditEvent.id.desc()).limit(limit))
    return [
        {"id": e.id, "at": _iso(e.at), "actor": e.actor,
         "action": e.action, "target": e.target, "detail": e.detail}
        for e in rows
    ]
