from datetime import datetime

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import notifications as extra
from .. import runtime_config
from ..db import get_session
from ..models import NotificationLog
from ..services.logbuffer import error_text
from ..services.notifications import BUILTIN_CHANNELS, _builtin_senders, _send_discord, _send_webhook, test_channel
from ..words import tr
from .download_clients import shown_field

router = APIRouter()


class NotificationLogRow(BaseModel):
    id: int
    event: str
    channel: str
    ok: bool
    error: str | None
    title: str | None
    summary: str | None
    sent_at: datetime


@router.get("/log", response_model=list[NotificationLogRow])
def list_notification_log(
    limit: int = Query(default=50, ge=1, le=500),
    session: Session = Depends(get_session),
) -> list[NotificationLogRow]:
    """Recent dispatch attempts, newest first. Capped at the
    LOG_RETENTION ceiling enforced by the dispatcher (older rows
    get pruned each time we record). Diagnostic view, not an audit
    log — the table is bounded so old failures eventually drop off."""
    rows = (
        session.query(NotificationLog)
        .order_by(NotificationLog.id.desc())
        .limit(limit)
        .all()
    )
    return [
        NotificationLogRow(
            id=r.id, event=r.event, channel=r.channel, ok=r.ok,
            error=r.error, title=r.title, summary=r.summary, sent_at=r.sent_at,
        )
        for r in rows
    ]


def _result(send_coro, label: str):
    """Shared error-mapping for both test endpoints."""
    async def run():
        try:
            await send_coro
        except httpx.HTTPStatusError as e:
            return {
                "ok": False,
                "error": tr("{client} returned {status}", client=label, status=e.response.status_code),
            }
        except httpx.HTTPError as e:
            return {"ok": False, "error": tr("Connection failed: {reason}", reason=error_text(e))}
        return {"ok": True}
    return run()


@router.post("/discord/test")
async def test_discord() -> dict:
    """Send a test embed to the configured Discord webhook."""
    url = runtime_config.get_with_fallback("discord_webhook_url")
    if not url:
        return {"ok": False, "error": tr("Discord webhook URL not configured")}
    return await _result(_send_discord(url, "test", {}), "Discord")


@router.post("/webhook/test")
async def test_webhook() -> dict:
    """Send a test payload to the configured generic webhook URL.

    Posts the same flat-JSON shape as production notifications so receivers
    can wire up handlers against a known event ("test") before going live.
    """
    url = runtime_config.get_with_fallback("notify_webhook_url")
    if not url:
        return {"ok": False, "error": tr("Webhook URL not configured")}
    return await _result(_send_webhook(url, "test", {}), "Webhook")


@router.get("/channels")
def list_channels() -> list[dict]:
    """Every channel, built-in first: name, label, whether it is set up, and
    for the newer ones their settings fields and a one-line note (the
    Settings page draws those sections from this)."""
    builtin = _builtin_senders("test", {})
    out = [
        {"name": name, "label": label, "configured": name in builtin, "fields": [], "note": ""}
        for name, label in BUILTIN_CHANNELS.items()
    ]
    set_up = {ch.name for ch in extra.configured()}
    out += [
        {
            "name": cls.name,
            "label": cls.label,
            "configured": cls.name in set_up,
            "fields": [shown_field(f) for f in cls.FIELDS],
            "note": tr(cls.note) if cls.note else "",
        }
        for cls in extra.CHANNEL_CLASSES
    ]
    return out


@router.post("/{name}/test")
async def test_any_channel(name: str) -> dict:
    """Send a test notification through one channel (any of /channels)."""
    if name not in BUILTIN_CHANNELS and name not in extra.CHANNELS:
        raise HTTPException(404, tr("Unknown notification channel: {name}", name=name))
    return await test_channel(name)
