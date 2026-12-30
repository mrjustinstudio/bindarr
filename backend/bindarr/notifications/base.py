"""What every extra notification channel shares.

A channel module defines one class with:

- ``name`` (settings prefix and URL id), ``label`` (shown in Settings),
  ``note`` (one line under its Test button, may be empty);
- ``FIELDS``: its settings, as ``SettingField`` (the same shape the download
  clients use, so the settings API and the Settings page build the form);
- ``from_config()``: an instance, or ``None`` while its settings are empty;
- ``async send(msg)``: deliver one ``Message``; raise on failure.

``services.notifications._dispatch`` sends each event to every channel that
is set up, records each attempt in the notification log, and keeps one
broken channel from stopping the others. ``describe_error`` turns a failure
into words without the address, because several services put the token in
the URL (Telegram) or the query string.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import httpx

from ..download.base import SettingField, setting
from ..words import tr

__all__ = ["Message", "SettingField", "describe_error", "message_for", "setting", "PROBLEM_EVENTS"]

# Events that mean something went wrong; channels with a priority send these louder.
PROBLEM_EVENTS = frozenset(
    {"import_failed", "grab_failed", "grab_failed_digest", "indexer_paused", "library_audit_alert"}
)


@dataclass(frozen=True)
class Message:
    event: str
    title: str
    body: str
    image_url: str | None = None
    context: dict = field(default_factory=dict)

    @property
    def problem(self) -> bool:
        return self.event in PROBLEM_EVENTS

    @property
    def text(self) -> str:
        """Title and body on separate lines, for channels with one text field."""
        return f"{self.title}\n{self.body}".strip()


def message_for(event: str, ctx: dict) -> Message:
    """The same title and words the Discord embed carries, as plain text
    (the embed's fields become ``Name: value`` lines)."""
    from ..services.notifications import build_embed

    embed = build_embed(event, ctx)
    body = embed.get("description") or ""
    lines = [f"{f['name']}: {f['value']}" for f in embed.get("fields", [])]
    if lines:
        body = (body + "\n\n" + "\n".join(lines)).strip()
    return Message(
        event=event,
        title=embed.get("title") or "Bindarr",
        body=body,
        image_url=(embed.get("thumbnail") or {}).get("url"),
        context={k: v for k, v in ctx.items() if v is None or isinstance(v, (str, int, float, bool))},
    )


def describe_error(label: str, e: Exception) -> str:
    """A failure in words, with no URL, token or password in it."""
    if isinstance(e, httpx.HTTPStatusError):
        code = e.response.status_code
        if code in (401, 403):
            return tr("{channel} refused the key or password (HTTP {status}).", channel=label, status=code)
        if code == 404:
            return tr("{channel} answered 404: check the address, name or id.", channel=label)
        return tr("{channel} answered HTTP {status}.", channel=label, status=code)
    if isinstance(e, httpx.TimeoutException):
        return tr("{channel} did not answer in time.", channel=label)
    if isinstance(e, httpx.HTTPError):
        return tr("Could not reach {channel} ({reason}).", channel=label, reason=type(e).__name__)
    return str(e) or type(e).__name__


class Refused(Exception):
    """The service answered but said no (an error inside a 200 answer)."""


def as_int(raw: str | None, default: int, lo: int, hi: int) -> int:
    try:
        n = int(str(raw).strip())
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def is_on(raw: str | None, default: bool = False) -> bool:
    if raw is None or str(raw).strip() == "":
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}
