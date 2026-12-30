"""Refuse JSON with a broken character before any route reads it.

JSON can carry half of a character pair on its own (an escape such as
"\\ud800" with no partner). Python keeps it, but it can't be written as
UTF-8, so the database refuses it and the request ended in a 500. Raw bytes
can't carry one (they aren't valid UTF-8, and the JSON reader already
refuses those), so only the escapes need checking.

Only JSON bodies are looked at, and only up to main.MAX_BODY: the routes
refuse a bigger one themselves (413), so anything longer is passed on
unread.
"""

from __future__ import annotations

import json
import re

from .words import tr

LIMIT = 1024 * 1024 + 1
# A \uXXXX escape for one half of a pair, with the backslashes before it
# (an even number of them means the escape is real, not "\\" then text).
_HALF = re.compile(rb"(\\+)u([dD][89aAbB][0-9a-fA-F]{2}|[dD][c-fC-F][0-9a-fA-F]{2})")


def broken(body: bytes) -> bool:
    """True when `body` holds a half of a character pair on its own."""
    if b"\\u" not in body:
        return False
    pending_high = -1  # end offset of a high half waiting for its low half
    for m in _HALF.finditer(body):
        if len(m.group(1)) % 2 == 0:
            continue  # "\\" followed by the letters u, d, 8...: plain text
        high = m.group(2)[1:2].lower() in b"89ab"
        if pending_high >= 0:
            if high or m.start() != pending_high:
                return True  # the high half had no low half right after it
            pending_high = -1
            continue
        if not high:
            return True  # a low half with no high half before it
        pending_high = m.end()
    return pending_high >= 0


class BrokenTextMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in ("POST", "PUT", "PATCH"):
            return await self.app(scope, receive, send)
        ctype = dict(scope.get("headers") or []).get(b"content-type", b"").lower()
        if b"json" not in ctype:
            return await self.app(scope, receive, send)

        held: list[dict] = []
        body = b""
        more = True
        while more and len(body) < LIMIT:
            message = await receive()
            held.append(message)
            if message["type"] != "http.request":
                break
            body += message.get("body", b"")
            more = message.get("more_body", False)

        if not more and broken(body):
            payload = json.dumps(
                {"detail": tr("The text has a broken character in it. Nothing was saved.")}
            ).encode()
            await send({
                "type": "http.response.start",
                "status": 422,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(payload)).encode())],
            })
            await send({"type": "http.response.body", "body": payload})
            return

        async def replay():
            if held:
                return held.pop(0)
            return await receive()

        await self.app(scope, replay, send)
