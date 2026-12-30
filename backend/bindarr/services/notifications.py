"""Notification dispatch.

`emit(event, **ctx)` is the single entry point. Fire-and-forget — schedules
the actual send via `asyncio.get_running_loop().create_task` and returns
immediately. Callers (the import pipeline, the test endpoint) don't await
it; the import path can't slow down on a network call.

When there's no running event loop (plain pytest sync code, ad-hoc scripts),
the call is a silent no-op. That keeps tests of the import pipeline simple
and prevents production code from caring about whether it's in async
context — `emit` is safe to call from anywhere.

`ctx` should be primitive data (strings, ints, bools, None). Eagerly extract
fields from SQLAlchemy objects before calling — the dispatch task may run
after the originating session is closed.

Channels: six built in here (Discord embeds, generic JSON webhook, ntfy,
Pushover, Slack, email) plus the ones in the `bindarr.notifications` package
(Telegram, Gotify, Apprise, ... Custom Script). Each fires independently per
event and every attempt lands in the notification log; any number of them
can be set up. `test_channel(name)` powers each channel's Test button.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta

import httpx

from .. import db, runtime_config
from ..models import Grab, GrabStatus, NotificationLog
from ..notifications.base import PROBLEM_EVENTS  # louder on ntfy and Pushover
from . import events as _events
from ..words import english, tr

log = logging.getLogger(__name__)

# How many rows of NotificationLog to retain by default. Operator can
# override via runtime_config["notification_log_retention"]. Older rows
# get pruned each time we record so the table stays bounded — the log
# is a recent-history diagnostic, not an audit log.
LOG_RETENTION_DEFAULT = 200


def _log_retention() -> int:
    raw = runtime_config.get("notification_log_retention")
    if not raw:
        # Module-level LOG_RETENTION stays writeable for tests that
        # monkeypatch it (test_notifications.py predates this feature).
        return LOG_RETENTION
    try:
        n = int(raw)
    except (TypeError, ValueError):
        return LOG_RETENTION
    return max(10, min(n, 10000))


# Back-compat: tests reference LOG_RETENTION by name.
LOG_RETENTION = LOG_RETENTION_DEFAULT

# Per-event accent colors. Distinct hues let users glance-recognize the
# event without reading the title — green-teal good, dim-teal informational,
# amber warning, red error.
COLOR_IMPORTED = 0x14B8A6     # teal-500
COLOR_DISCOVERED = 0x5EEAD4   # teal-300
COLOR_GRAB_FAILED = 0xF59E0B  # amber-500
COLOR_IMPORT_FAILED = 0xDC2626  # red-600
COLOR_TEST = 0x14B8A6

# Backwards-compat exports — older tests reference these by name.
COLOR_OK = COLOR_IMPORTED
COLOR_FAIL = COLOR_IMPORT_FAILED


def emit(event: str, **context) -> None:
    """Schedule a notification. Fire-and-forget, never raises.

    Also broadcasts a stripped-down version of the event to in-process
    WebSocket subscribers via services.events.publish so the
    frontend's real-time hook can prompt a refetch on the relevant
    page. The digest-suppression check still applies to the
    notification fan-out, but real-time clients see every event —
    they're not subject to "you opted into a daily digest" because
    they're already filtering visually.
    """
    # Strip non-primitive context fields before publishing — events.publish
    # serializes via FastAPI's JSON encoder, which doesn't handle
    # SQLAlchemy / arbitrary objects.
    safe_ctx = {
        k: v
        for k, v in context.items()
        if v is None or isinstance(v, (str, int, float, bool, list, dict))
    }
    _events.publish(event, **safe_ctx)

    if event == "grab_failed" and _digest_enabled():
        # Suppress per-fail spam — the digest path will roll these up
        # next time grab_sweep ticks 24h after the last digest.
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    loop.create_task(_dispatch(event, context))


# ---- Failure digest -------------------------------------------------------
#
# When `notify_grab_failed_digest_enabled` is on, we suppress per-fail
# `grab_failed` events and instead send one rolled-up digest at most once
# every 24h. Operators with frequent failures appreciate the lower noise;
# the digest still surfaces the same titles/errors that the per-fail
# notifications would have.

DIGEST_INTERVAL = timedelta(hours=24)
DIGEST_MAX_ITEMS = 25


def _digest_enabled() -> bool:
    raw = runtime_config.get("notify_grab_failed_digest_enabled")
    if raw is None:
        return False
    return raw.strip().lower() in ("1", "true", "yes", "on")


async def maybe_send_failure_digest() -> None:
    """Send a 24h digest of failed grabs if one is due.

    Idempotent / cheap: returns immediately when digest mode is off, or
    when the last digest was sent less than DIGEST_INTERVAL ago. Safe to
    call from any loop tail; grab_sweep is the obvious host since it's
    where most failures originate.
    """
    if not _digest_enabled():
        return

    last_at = runtime_config.get("notify_grab_failed_digest_last_at")
    now = datetime.now()
    if last_at:
        try:
            last = datetime.fromisoformat(last_at)
            if now - last < DIGEST_INTERVAL:
                return
        except ValueError:
            pass  # corrupt timestamp — fall through and send

    cutoff = now - DIGEST_INTERVAL
    with db.SessionLocal() as session:
        rows = (
            session.query(Grab)
            .filter(Grab.status == GrabStatus.FAILED)
            .filter(Grab.created_at >= cutoff)
            .order_by(Grab.created_at.desc())
            .limit(DIGEST_MAX_ITEMS + 1)
            .all()
        )
        # Eagerly extract — the dispatch task may run after the session
        # closes and SQLAlchemy refuses lazy-loads off detached objects.
        items = [
            {
                "title": (r.book.title if r.book else None) or r.release_title,
                "error": r.error or "Unknown error",
            }
            for r in rows[:DIGEST_MAX_ITEMS]
        ]
        more = max(0, len(rows) - DIGEST_MAX_ITEMS)
        total = (
            session.query(Grab)
            .filter(Grab.status == GrabStatus.FAILED)
            .filter(Grab.created_at >= cutoff)
            .count()
        )

    runtime_config.set_("notify_grab_failed_digest_last_at", now.replace(microsecond=0).isoformat())

    if not items:
        return

    await _dispatch(
        "grab_failed_digest",
        {"count": total, "items": items, "more": more},
    )


BUILTIN_CHANNELS: dict[str, str] = {
    "discord": "Discord",
    "webhook": "Webhook",
    "ntfy": "ntfy",
    "pushover": "Pushover",
    "slack": "Slack",
    "smtp": "Email",
}


def _builtin_senders(event: str, ctx: dict) -> dict:
    """The built-in channels that are set up, as name -> no-arg coroutine factory."""
    discord_url = runtime_config.get_with_fallback("discord_webhook_url")
    webhook_url = runtime_config.get_with_fallback("notify_webhook_url")
    ntfy_url = runtime_config.get_with_fallback("ntfy_url")
    ntfy_token = runtime_config.get_with_fallback("ntfy_token")
    pushover_user = runtime_config.get_with_fallback("pushover_user_key")
    pushover_token = runtime_config.get_with_fallback("pushover_app_token")
    slack_url = runtime_config.get_with_fallback("slack_webhook_url")
    smtp_cfg = _smtp_config()

    out: dict = {}
    if discord_url:
        out["discord"] = lambda: _send_discord(discord_url, event, ctx)
    if webhook_url:
        out["webhook"] = lambda: _send_webhook(webhook_url, event, ctx)
    if ntfy_url:
        out["ntfy"] = lambda: _send_ntfy(ntfy_url, ntfy_token, event, ctx)
    if pushover_user and pushover_token:
        out["pushover"] = lambda: _send_pushover(pushover_user, pushover_token, event, ctx)
    if slack_url:
        out["slack"] = lambda: _send_slack(slack_url, event, ctx)
    if smtp_cfg is not None:
        out["smtp"] = lambda: _send_smtp(smtp_cfg, event, ctx)
    return out


def _extra_senders(event: str, ctx: dict) -> dict:
    """The `bindarr.notifications` channels that are set up."""
    from .. import notifications as extra

    msg = extra.message_for(event, ctx)
    return {ch.name: (lambda ch=ch: ch.send(msg)) for ch in extra.configured()}


def _label(name: str) -> str:
    from .. import notifications as extra

    cls = extra.CHANNELS.get(name)
    return cls.label if cls else BUILTIN_CHANNELS.get(name, name)


async def _dispatch(event: str, ctx: dict) -> None:
    if not _is_event_enabled(event):
        return

    # Each channel handles its own errors so a failure in one doesn't
    # silently suppress the others. We log every attempt (success or
    # failure) so the operator can audit what fired.
    embed = build_embed(event, ctx)
    title = embed.get("title")
    summary = embed.get("description")

    async def _try(channel: str, send):
        ok = True
        err = None
        try:
            await send()
        except Exception as e:  # noqa: BLE001
            log.warning("%s notification failed: %s", channel, type(e).__name__)
            ok = False
            # The log keeps English (the reason may come in the page's language).
            err = english(_describe(channel, e))
        _record_log(event, channel, ok, err, title, summary)

    senders = _builtin_senders(event, ctx)
    try:
        senders.update(_extra_senders(event, ctx))
    except Exception:  # noqa: BLE001 - never let the extra channels stop the built-in ones
        log.exception("notification channels could not be loaded")
    for name, send in senders.items():
        await _try(name, send)


def _describe(channel: str, e: Exception) -> str:
    from ..notifications import describe_error

    return describe_error(_label(channel), e)


async def test_channel(name: str) -> dict:
    """Send the test notification through one channel: {"ok": True} or
    {"ok": False, "error": ...} (words without the address or token)."""
    senders = _builtin_senders("test", {})
    senders.update(_extra_senders("test", {}))
    send = senders.get(name)
    if send is None:
        return {
            "ok": False,
            "error": tr(
                "{channel} is not set up. Fill in its settings and save first.", channel=_label(name)
            ),
        }
    try:
        await send()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": _describe(name, e)}
    return {"ok": True}


def _record_log(
    event: str,
    channel: str,
    ok: bool,
    error: str | None,
    title: str | None,
    summary: str | None,
) -> None:
    """Append one row and prune the oldest if we're over LOG_RETENTION.

    Synchronous — runs inside the async dispatch task but the SQLAlchemy
    session is fast and the dispatch already deferred from the calling
    path via emit/create_task. Failures here log but don't propagate
    (the notification itself already happened or already failed; losing
    the log row shouldn't surface as a second error)."""
    try:
        with db.SessionLocal() as session:
            session.add(NotificationLog(
                event=event,
                channel=channel,
                ok=ok,
                error=error,
                title=title,
                summary=summary,
            ))
            session.commit()
            # Prune: keep only the latest N rows (operator-tunable).
            retention = _log_retention()
            count = session.query(NotificationLog).count()
            if count > retention:
                cutoff = (
                    session.query(NotificationLog.id)
                    .order_by(NotificationLog.id.desc())
                    .offset(retention)
                    .limit(1)
                    .scalar()
                )
                if cutoff is not None:
                    session.query(NotificationLog).filter(
                        NotificationLog.id <= cutoff
                    ).delete(synchronize_session=False)
                    session.commit()
    except Exception:
        log.exception("notification log write failed")


def _is_event_enabled(event: str) -> bool:
    """Per-event opt-in toggle. Defaults to enabled on first install.

    `test` always sends regardless — it's the explicit "verify webhook"
    path, suppressing it would defeat the purpose.
    """
    if event == "test":
        return True
    # A paused indexer is a grab failure too; it follows that toggle.
    if event == "indexer_paused":
        event = "grab_failed"
    raw = runtime_config.get(f"notify_on_{event}")
    if raw is None:
        return True
    return raw.strip().lower() in ("1", "true", "yes", "on")


async def _send_discord(url: str, event: str, ctx: dict) -> None:
    embed = build_embed(event, ctx)
    async with httpx.AsyncClient(timeout=10.0) as client:
        r = await client.post(url, json={"embeds": [embed]})
        r.raise_for_status()


def _when(iso_utc: str | None) -> str:
    """'14:05 UTC' today, or the date too when it isn't today."""
    if not iso_utc:
        return "later"
    try:
        dt = datetime.fromisoformat(iso_utc).astimezone(UTC)
    except ValueError:
        return iso_utc
    if dt.date() == datetime.now(UTC).date():
        return dt.strftime("%H:%M UTC")
    return dt.strftime("%Y-%m-%d %H:%M UTC")


def build_embed(event: str, ctx: dict) -> dict:
    """Map an event + context to a Discord embed dict. Pure for testability."""
    book_title = ctx.get("book_title", "Unknown")
    book_author = ctx.get("book_author") or "Unknown"
    cover_url = ctx.get("cover_url")
    fmt = ctx.get("format", "")

    if event == "imported":
        embed = {
            "title": f"📥 Imported: {book_title}",
            "description": f"by {book_author} · {fmt}".strip(" ·"),
            "color": COLOR_IMPORTED,
            "fields": _fields(
                ("Indexer", ctx.get("indexer")),
                ("Quality", ctx.get("quality")),
            ),
        }
    elif event == "import_failed":
        embed = {
            "title": f"❌ Import failed: {book_title}",
            "description": ctx.get("error") or "Unknown error",
            "color": COLOR_IMPORT_FAILED,
        }
    elif event == "grab_failed":
        embed = {
            "title": f"⚠️ Grab failed: {book_title}",
            "description": ctx.get("reason") or "Unknown error",
            "color": COLOR_GRAB_FAILED,
            "fields": _fields(
                ("Format", fmt),
                ("Release", ctx.get("release_title")),
            ),
        }
    elif event == "indexer_paused":
        failures = ctx.get("failures") or 1
        embed = {
            "title": f"⏸️ Indexer paused: {ctx.get('indexer') or 'unknown'}",
            "description": (
                f"It refused a download ({ctx.get('reason') or 'no details'}). Bindarr leaves it "
                f"alone until {_when(ctx.get('paused_until'))}, then tries again"
                + (f"; refusal {failures} in a row, so the pause grows each time." if failures > 1 else ".")
            ),
            "color": COLOR_GRAB_FAILED,
            "fields": _fields(
                ("Book", ctx.get("book_title")),
                ("Release", ctx.get("release_title")),
            ),
        }
    elif event == "grab_failed_digest":
        count = ctx.get("count", 0)
        items = ctx.get("items") or []
        more = ctx.get("more", 0)
        lines = []
        for it in items:
            err = (it.get("error") or "").splitlines()[0]
            err = err[:80] + "…" if len(err) > 80 else err
            lines.append(f"• **{it.get('title') or 'Unknown'}** — {err}")
        if more:
            lines.append(f"…and {more} more")
        embed = {
            "title": f"⚠️ {count} grab{'s' if count != 1 else ''} failed in last 24h",
            "description": "\n".join(lines) or "Failures within the last day.",
            "color": COLOR_GRAB_FAILED,
        }
    elif event == "discovered":
        added = ctx.get("added", 0)
        sources_label = ctx.get("source_label") or "discovery"
        sample = ctx.get("sample_titles") or []
        more = max(0, added - len(sample))
        sample_lines = "\n".join(f"• {t}" for t in sample)
        if more:
            sample_lines += f"\n• …and {more} more"
        embed = {
            "title": f"✨ Discovered {added} new book{'s' if added != 1 else ''}",
            "description": sample_lines or f"From {sources_label}.",
            "color": COLOR_DISCOVERED,
            "fields": _fields(("Source", sources_label)),
        }
    elif event == "library_audit_alert":
        new_missing = ctx.get("new_missing", 0)
        new_duplicates = ctx.get("new_duplicates", 0)
        missing = ctx.get("missing", 0)
        duplicates = ctx.get("duplicates", 0)
        # Lead with what's *new* — the operator already knew about old
        # rows. The full counts in the field block give context so they
        # can decide if it's worth opening Settings → Maintenance.
        new_parts = []
        if new_missing:
            new_parts.append(f"{new_missing} newly missing")
        if new_duplicates:
            new_parts.append(f"{new_duplicates} new duplicate path{'s' if new_duplicates != 1 else ''}")
        embed = {
            "title": "🔍 Library audit found new issues",
            "description": " · ".join(new_parts) or "Library audit detected new issues.",
            "color": COLOR_GRAB_FAILED,
            "fields": _fields(
                ("Missing files (total)", missing),
                ("Duplicate paths (total)", duplicates),
            ),
        }
    elif event == "test":
        embed = {
            "title": "✓ Bindarr test notification",
            "description": "Your webhook is wired up.",
            "color": COLOR_TEST,
        }
    else:
        embed = {"title": event, "description": str(ctx)}

    if cover_url:
        embed["thumbnail"] = {"url": cover_url}
    return embed


def _fields(*pairs: tuple[str, object]) -> list[dict]:
    return [
        {"name": name, "value": str(value), "inline": True}
        for name, value in pairs
        if value
    ]


# ---- Generic webhook ------------------------------------------------------

async def _send_webhook(url: str, event: str, ctx: dict) -> None:
    payload = build_webhook_payload(event, ctx)
    async with httpx.AsyncClient(timeout=10.0) as client:
        r = await client.post(url, json=payload)
        r.raise_for_status()


def build_webhook_payload(event: str, ctx: dict) -> dict:
    """Flat JSON shape for generic webhook receivers (ntfy/IFTTT/Slack-in/custom).

    Pure for testability. Receivers map fields they care about; `event` is
    the stable identifier for routing. Mirrors the embed contents in a
    less Discord-specific shape so the same dispatch can fan out to both
    channels without losing fidelity.
    """
    embed = build_embed(event, ctx)
    color = embed.get("color")
    return {
        "event": event,
        "title": embed.get("title", ""),
        "summary": embed.get("description", ""),
        "color": color,
        "color_hex": f"#{color:06X}" if color is not None else None,
        "image_url": (embed.get("thumbnail") or {}).get("url"),
        "fields": {f["name"]: f["value"] for f in embed.get("fields", [])},
        "context": dict(ctx),
    }


# ---- ntfy -----------------------------------------------------------------
#
# ntfy.sh / self-hosted ntfy server: a POST to <url> with the body as
# the message. Title goes into `Title` header, tag/priority can be
# layered later. Token (if provided) is sent as Bearer auth.

async def _send_ntfy(url: str, token: str | None, event: str, ctx: dict) -> None:
    embed = build_embed(event, ctx)
    title = embed.get("title", "Bindarr")
    body = embed.get("description") or ""
    headers = {"Title": _header_safe(title), "Tags": "books"}
    if event in PROBLEM_EVENTS:
        headers["Priority"] = "high"
        headers["Tags"] = "warning,books"
    if ctx.get("cover_url"):
        headers["Attach"] = ctx["cover_url"]
    if token:
        headers["Authorization"] = f"Bearer {token}"
    async with httpx.AsyncClient(timeout=10.0) as client:
        r = await client.post(url, content=body.encode("utf-8"), headers=headers)
        r.raise_for_status()


def _header_safe(text: str) -> str:
    """HTTP headers carry Latin-1 only; ntfy reads RFC 2047 for the rest."""
    try:
        text.encode("latin-1")
        return text
    except UnicodeEncodeError:
        import base64

        return "=?UTF-8?B?" + base64.b64encode(text.encode("utf-8")).decode("ascii") + "?="


# ---- Pushover -------------------------------------------------------------
#
# Pushover takes an app token + user key; message + title in form fields.

async def _send_pushover(user_key: str, app_token: str, event: str, ctx: dict) -> None:
    embed = build_embed(event, ctx)
    data = {
        "token": app_token,
        "user": user_key,
        "title": embed.get("title", "Bindarr"),
        "message": embed.get("description") or " ",
        "priority": "1" if event in PROBLEM_EVENTS else "0",
    }
    async with httpx.AsyncClient(timeout=10.0) as client:
        r = await client.post("https://api.pushover.net/1/messages.json", data=data)
        r.raise_for_status()


# ---- SMTP / email ---------------------------------------------------------
#
# Plain-text email per event. We require host + port + from + to at
# minimum; username/password are optional (some self-hosted relays
# don't authenticate). use_tls toggles STARTTLS; ports 465 vs 587 are
# the common values.

def _smtp_config() -> dict | None:
    """Return a dict of the SMTP settings if all required fields are
    present, else None (channel skipped)."""
    host = runtime_config.get_with_fallback("smtp_host")
    port = runtime_config.get("smtp_port")
    from_addr = runtime_config.get_with_fallback("smtp_from")
    to_addr = runtime_config.get_with_fallback("smtp_to")
    if not (host and port and from_addr and to_addr):
        return None
    try:
        port_int = int(port)
    except (TypeError, ValueError):
        return None
    use_tls = (runtime_config.get("smtp_use_tls") or "true").strip().lower() in (
        "1", "true", "yes", "on",
    )
    return {
        "host": host,
        "port": port_int,
        "username": runtime_config.get_with_fallback("smtp_username"),
        "password": runtime_config.get_with_fallback("smtp_password"),
        "from": from_addr,
        "to": to_addr,
        "use_tls": use_tls,
    }


async def _send_smtp(cfg: dict, event: str, ctx: dict) -> None:
    """Send a plain-text email. Runs the blocking smtplib call in a
    threadpool — smtplib has no native asyncio path and the volume's
    too low to justify aiosmtplib as a dep."""
    embed = build_embed(event, ctx)
    subject = embed.get("title", "Bindarr notification")
    body = embed.get("description") or ""
    if "fields" in embed:
        body = body + "\n\n" + "\n".join(
            f"{f['name']}: {f['value']}" for f in embed["fields"]
        )
    await asyncio.to_thread(_smtp_send_blocking, cfg, subject, body)


def _smtp_send_blocking(cfg: dict, subject: str, body: str) -> None:
    import smtplib
    from email.message import EmailMessage

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = cfg["from"]
    msg["To"] = cfg["to"]
    msg.set_content(body)

    use_ssl = cfg["port"] == 465
    if use_ssl:
        smtp = smtplib.SMTP_SSL(cfg["host"], cfg["port"], timeout=10)
    else:
        smtp = smtplib.SMTP(cfg["host"], cfg["port"], timeout=10)
    try:
        if cfg["use_tls"] and not use_ssl:
            smtp.starttls()
        if cfg["username"]:
            smtp.login(cfg["username"], cfg["password"] or "")
        smtp.send_message(msg)
    finally:
        try:
            smtp.quit()
        except smtplib.SMTPException:
            pass


# ---- Slack incoming-webhook ----------------------------------------------
#
# Slack incoming webhooks accept a JSON body with `text` and optional
# `blocks`. We send a simple block layout so titles render bold.

async def _send_slack(url: str, event: str, ctx: dict) -> None:
    embed = build_embed(event, ctx)
    title = embed.get("title", "Bindarr")
    summary = embed.get("description") or ""
    payload = {
        "text": title,
        "blocks": [
            {"type": "section", "text": {"type": "mrkdwn", "text": f"*{title}*"}},
        ],
    }
    if summary:
        payload["blocks"].append(
            {"type": "section", "text": {"type": "mrkdwn", "text": summary}}
        )
    async with httpx.AsyncClient(timeout=10.0) as client:
        r = await client.post(url, json=payload)
        r.raise_for_status()
