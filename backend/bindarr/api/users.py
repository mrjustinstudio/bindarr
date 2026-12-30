"""Settings > Users (admin only; the middleware refuses a User) and the
events list behind System > Events. The rules live in bindarr/users.py."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .. import db, users
from ..words import keep, tr
from ..security import who

router = APIRouter()


class NewUser(BaseModel):
    username: str = Field(min_length=1, max_length=users.MAX_NAME)
    password: str = Field(min_length=users.MIN_PASSWORD, max_length=users.MAX_PASSWORD)
    role: Literal["admin", "user"] = "user"


class RoleChange(BaseModel):
    role: Literal["admin", "user"]


class PasswordReset(BaseModel):
    password: str = Field(min_length=users.MIN_PASSWORD, max_length=users.MAX_PASSWORD)


def _fail(e: Exception) -> HTTPException:
    if isinstance(e, LookupError):
        return HTTPException(status_code=404, detail=str(e))
    return HTTPException(status_code=422, detail=str(e))


@router.get("/users")
def list_all(request: Request) -> dict:
    me = who(request)
    with db.SessionLocal() as session:
        return {"users": [users.as_dict(u) for u in users.list_users(session)], "me": me.id}


@router.post("/users", status_code=201)
def add(payload: NewUser, request: Request) -> dict:
    with db.SessionLocal() as session:
        try:
            u = users.add_user(session, who(request), payload.username, payload.password, payload.role)
        except users.UserError as e:
            raise _fail(e) from e
        return users.as_dict(u)


def _keep_me_signed_in(u, request: Request, response: Response) -> None:
    """A change to your own account ends your sessions; this browser gets a
    fresh cookie so the page you pressed the button on stays signed in."""
    if who(request).id == u.id:
        from .security import _set_session_cookie

        _set_session_cookie(response, u, request)


@router.patch("/users/{user_id}")
def change_role(user_id: int, payload: RoleChange, request: Request, response: Response) -> dict:
    with db.SessionLocal() as session:
        try:
            u = users.set_role(session, who(request), user_id, payload.role)
        except (users.UserError, LookupError) as e:
            raise _fail(e) from e
        _keep_me_signed_in(u, request, response)
        return users.as_dict(u)


@router.post("/users/{user_id}/password")
def reset(user_id: int, payload: PasswordReset, request: Request, response: Response) -> dict:
    with db.SessionLocal() as session:
        try:
            u = users.reset_password(session, who(request), user_id, payload.password)
        except (users.UserError, LookupError) as e:
            raise _fail(e) from e
        _keep_me_signed_in(u, request, response)
        return users.as_dict(u)


@router.delete("/users/{user_id}")
def remove(user_id: int, request: Request) -> dict:
    with db.SessionLocal() as session:
        try:
            users.delete_user(session, who(request), user_id)
        except (users.UserError, LookupError) as e:
            raise _fail(e) from e
        return {"deleted": user_id}


# Every action users.record() is given. They're stored in English (the log
# and older rows read the same); System > Events shows them in the reader's
# language, and a detail that is one of these words too. Other targets and
# details are names and values, shown as they are.
EVENT_ACTIONS = frozenset({
    keep("user added"), keep("role changed"), keep("password reset"), keep("user renamed"),
    keep("user deleted"), keep("sign-in reset"), keep("added the library folder"),
    keep("changed the library folder"), keep("removed the library folder"),
    keep("changed where new books go"), keep("scanned the library folder"),
    keep("confirmed scanned books in"), keep("moved books over from"),
    keep("let Bindarr search for the books from"), keep("monitored"), keep("not monitored"),
    keep("searches allowed"), keep("searches on hold"), keep("read-only"),
})


@router.get("/system/events")
def events(limit: int = 200) -> dict:
    """What admins did (users added, roles changed, ...), newest first."""
    with db.SessionLocal() as session:
        rows = users.events(session, limit=max(1, min(limit, 1000)))
    for row in rows:
        for field in ("action", "detail"):
            if row[field] in EVENT_ACTIONS:
                row[field] = tr(row[field])
    return {"events": rows}
