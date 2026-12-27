"""Notifications service + Discord test endpoint."""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from bindarr import runtime_config
from bindarr.config import settings
from bindarr.db import Base, engine
from bindarr.main import app
from bindarr.services import notifications


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


# ---- emit() is a no-op without a running loop ----------------------------

def test_emit_silently_skips_when_no_loop():
    """Plain sync test code has no running loop. emit must not raise."""
    notifications.emit("imported", book_title="Hyperion")


# ---- _is_event_enabled ---------------------------------------------------

def test_event_default_enabled():
    assert notifications._is_event_enabled("imported") is True


def test_event_disabled_via_runtime_config():
    runtime_config.set_("notify_on_imported", "false")
    assert notifications._is_event_enabled("imported") is False


def test_event_enabled_strings():
    for raw, expected in [
        ("true", True), ("True", True), ("1", True), ("yes", True), ("on", True),
        ("false", False), ("0", False), ("no", False), ("", False), (" maybe ", False),
    ]:
        runtime_config.set_("notify_on_imported", raw)
        assert notifications._is_event_enabled("imported") is expected, raw


def test_test_event_always_enabled():
    """`test` shouldn't be suppressible — it's the verify-webhook path."""
    runtime_config.set_("notify_on_test", "false")
    assert notifications._is_event_enabled("test") is True


# ---- build_embed ---------------------------------------------------------

def test_imported_embed_shape():
    embed = notifications.build_embed(
        "imported",
        {
            "book_title": "Hyperion",
            "book_author": "Dan Simmons",
            "cover_url": "https://example.com/cover.jpg",
            "format": "ebook",
            "indexer": "prowlarr-test",
            "quality": "epub",
        },
    )
    assert "Imported: Hyperion" in embed["title"]
    assert "Dan Simmons" in embed["description"]
    assert "ebook" in embed["description"]
    assert embed["color"] == notifications.COLOR_OK
    assert embed["thumbnail"] == {"url": "https://example.com/cover.jpg"}
    fields = {f["name"]: f["value"] for f in embed["fields"]}
    assert fields == {"Indexer": "prowlarr-test", "Quality": "epub"}


def test_import_failed_embed_shape():
    embed = notifications.build_embed(
        "import_failed",
        {"book_title": "Bad Book", "error": "boom", "cover_url": None},
    )
    assert "Import failed" in embed["title"]
    assert embed["description"] == "boom"
    assert embed["color"] == notifications.COLOR_FAIL
    assert "thumbnail" not in embed


def test_imported_embed_omits_empty_fields():
    embed = notifications.build_embed(
        "imported",
        {"book_title": "X", "book_author": None, "format": "ebook"},
    )
    # With no indexer/quality the fields list is empty.
    assert embed["fields"] == []


def test_test_embed_shape():
    embed = notifications.build_embed("test", {})
    assert "test" in embed["title"].lower()


def test_grab_failed_embed_shape():
    embed = notifications.build_embed(
        "grab_failed",
        {
            "book_title": "Hyperion",
            "book_author": "Dan Simmons",
            "format": "ebook",
            "release_title": "Hyperion v1.epub",
            "reason": "qBittorrent rejected the release: 503",
            "cover_url": "https://example.com/cover.jpg",
        },
    )
    assert "Grab failed: Hyperion" in embed["title"]
    assert "503" in embed["description"]
    assert embed["color"] == notifications.COLOR_GRAB_FAILED
    assert embed["thumbnail"] == {"url": "https://example.com/cover.jpg"}
    fields = {f["name"]: f["value"] for f in embed["fields"]}
    assert fields == {"Format": "ebook", "Release": "Hyperion v1.epub"}


def test_discovered_embed_with_few_titles_shows_them_all():
    embed = notifications.build_embed(
        "discovered",
        {
            "added": 2,
            "source_label": "author: Dan Simmons",
            "sample_titles": ["Hyperion", "Endymion"],
        },
    )
    assert "Discovered 2 new books" in embed["title"]
    assert "• Hyperion" in embed["description"]
    assert "• Endymion" in embed["description"]
    assert "more" not in embed["description"]
    assert embed["color"] == notifications.COLOR_DISCOVERED


def test_discovered_embed_truncates_with_more_count():
    embed = notifications.build_embed(
        "discovered",
        {
            "added": 12,
            "source_label": "author: Dan Simmons",
            "sample_titles": ["A", "B", "C", "D", "E"],
        },
    )
    assert "Discovered 12 new books" in embed["title"]
    assert "…and 7 more" in embed["description"]


def test_discovered_singular_label():
    embed = notifications.build_embed(
        "discovered",
        {"added": 1, "source_label": "series: Saga", "sample_titles": ["Saga #71"]},
    )
    assert embed["title"] == "✨ Discovered 1 new book"


# ---- /api/notifications/discord/test ------------------------------------

def test_discord_test_unconfigured():
    with TestClient(app) as c:
        r = c.post("/api/notifications/discord/test")
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is False
        assert "not configured" in body["error"].lower()


def test_discord_test_with_bad_url():
    runtime_config.set_("discord_webhook_url", "http://127.0.0.1:9/no-webhook-here")
    with TestClient(app) as c:
        r = c.post("/api/notifications/discord/test")
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is False
        assert "connection failed" in body["error"].lower() or "returned" in body["error"].lower()


# ---- emit + dispatch via running loop -----------------------------------

@pytest.mark.asyncio
async def test_emit_inside_loop_creates_task(monkeypatch):
    """emit schedules _dispatch as a task we can await indirectly."""
    sent = []

    async def fake_send(url, event, ctx):
        sent.append((url, event, ctx))

    runtime_config.set_("discord_webhook_url", "https://example.com/webhook")
    monkeypatch.setattr(notifications, "_send_discord", fake_send)

    notifications.emit("imported", book_title="Hyperion")
    # Yield once so the scheduled task can run.
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert len(sent) == 1
    assert sent[0][0] == "https://example.com/webhook"
    assert sent[0][1] == "imported"
    assert sent[0][2]["book_title"] == "Hyperion"


def test_webhook_payload_shape():
    payload = notifications.build_webhook_payload(
        "imported",
        {
            "book_title": "Hyperion",
            "book_author": "Dan Simmons",
            "format": "ebook",
            "indexer": "prowlarr-test",
            "quality": "epub",
            "cover_url": "https://example.com/cover.jpg",
        },
    )
    assert payload["event"] == "imported"
    assert "Hyperion" in payload["title"]
    assert "Dan Simmons" in payload["summary"]
    assert payload["color"] == notifications.COLOR_IMPORTED
    assert payload["color_hex"] == f"#{notifications.COLOR_IMPORTED:06X}"
    assert payload["image_url"] == "https://example.com/cover.jpg"
    assert payload["fields"] == {"Indexer": "prowlarr-test", "Quality": "epub"}
    # Context echoes back the raw input so receivers can pick fields not
    # surfaced in the flattened shape.
    assert payload["context"]["book_title"] == "Hyperion"


def test_webhook_payload_handles_missing_fields():
    payload = notifications.build_webhook_payload(
        "import_failed", {"book_title": "X", "error": "boom"}
    )
    assert payload["event"] == "import_failed"
    assert payload["color"] == notifications.COLOR_IMPORT_FAILED
    assert payload["image_url"] is None  # no cover_url
    assert payload["fields"] == {}


def test_grab_failed_digest_embed_lists_items():
    """Digest embed concatenates per-failure title + first-line error
    into a Markdown bullet list, with an "and N more" suffix when the
    cap was hit."""
    embed = notifications.build_embed(
        "grab_failed_digest",
        {
            "count": 7,
            "items": [
                {"title": "Book A", "error": "401 unauthorized"},
                {"title": "Book B", "error": "timeout after 30s\nstack trace"},
            ],
            "more": 5,
        },
    )
    assert embed["title"] == "⚠️ 7 grabs failed in last 24h"
    assert "Book A" in embed["description"]
    assert "401 unauthorized" in embed["description"]
    assert "Book B" in embed["description"]
    # Multi-line errors get truncated to first line.
    assert "stack trace" not in embed["description"]
    assert "5 more" in embed["description"]


def test_grab_failed_digest_singular():
    embed = notifications.build_embed(
        "grab_failed_digest",
        {"count": 1, "items": [{"title": "Solo", "error": "x"}]},
    )
    assert "1 grab failed" in embed["title"]


@pytest.mark.asyncio
async def test_emit_grab_failed_no_op_when_digest_enabled(monkeypatch):
    """When digest mode is on, emit suppresses per-fail dispatch — the
    digest tick will roll failures up next time grab_sweep runs."""
    runtime_config.set_("notify_grab_failed_digest_enabled", "true")
    dispatched = []

    async def fake_dispatch(event, ctx):
        dispatched.append((event, ctx))

    monkeypatch.setattr(notifications, "_dispatch", fake_dispatch)
    notifications.emit("grab_failed", book_title="X")
    await asyncio.sleep(0)
    assert dispatched == []


@pytest.mark.asyncio
async def test_maybe_send_failure_digest_only_runs_when_enabled(monkeypatch):
    """No-op when the toggle is off, regardless of failure count."""
    sent = []

    async def fake_dispatch(event, ctx):
        sent.append(event)

    monkeypatch.setattr(notifications, "_dispatch", fake_dispatch)
    await notifications.maybe_send_failure_digest()
    assert sent == []


@pytest.mark.asyncio
async def test_maybe_send_failure_digest_rate_limits_to_24h(monkeypatch):
    """Two calls within 24h: only the first sends. Stamps last_at on
    success so the second call early-returns without re-querying."""
    from datetime import datetime
    from bindarr.db import SessionLocal
    from bindarr.models import Author, Book, Grab, GrabStatus, MediaFormat

    runtime_config.set_("notify_grab_failed_digest_enabled", "true")
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        book = Book(title="X", author_id=author.id)
        session.add(book)
        session.flush()
        session.add(Grab(
            book_id=book.id, release_title="r", info_hash="a" * 40,
            indexer="t", format=MediaFormat.EBOOK,
            status=GrabStatus.FAILED, error="boom",
            created_at=datetime.now(),
        ))
        session.commit()

    sends = []

    async def fake_dispatch(event, ctx):
        sends.append(event)

    monkeypatch.setattr(notifications, "_dispatch", fake_dispatch)
    await notifications.maybe_send_failure_digest()
    await notifications.maybe_send_failure_digest()
    assert sends == ["grab_failed_digest"]


def test_distinct_event_colors():
    """Each event type has a distinct accent color."""
    colors = {
        notifications.build_embed("imported", {"book_title": "X"})["color"],
        notifications.build_embed("import_failed", {"book_title": "X"})["color"],
        notifications.build_embed("grab_failed", {"book_title": "X"})["color"],
        notifications.build_embed("discovered", {"added": 1})["color"],
    }
    assert len(colors) == 4


@pytest.mark.asyncio
async def test_dispatch_fans_out_to_both_channels(monkeypatch):
    discord_calls = []
    webhook_calls = []

    async def fake_discord(url, event, ctx):
        discord_calls.append((url, event))

    async def fake_webhook(url, event, ctx):
        webhook_calls.append((url, event))

    runtime_config.set_("discord_webhook_url", "https://discord.example/x")
    runtime_config.set_("notify_webhook_url", "https://webhook.example/y")
    monkeypatch.setattr(notifications, "_send_discord", fake_discord)
    monkeypatch.setattr(notifications, "_send_webhook", fake_webhook)

    notifications.emit("imported", book_title="Hyperion")
    await asyncio.sleep(0)
    await asyncio.sleep(0)

    assert discord_calls == [("https://discord.example/x", "imported")]
    assert webhook_calls == [("https://webhook.example/y", "imported")]


@pytest.mark.asyncio
async def test_dispatch_one_channel_failure_doesnt_block_other(monkeypatch):
    webhook_calls = []

    async def boom(url, event, ctx):
        raise RuntimeError("discord down")

    async def ok(url, event, ctx):
        webhook_calls.append(event)

    runtime_config.set_("discord_webhook_url", "https://discord.example/x")
    runtime_config.set_("notify_webhook_url", "https://webhook.example/y")
    monkeypatch.setattr(notifications, "_send_discord", boom)
    monkeypatch.setattr(notifications, "_send_webhook", ok)

    notifications.emit("imported", book_title="Hyperion")
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert webhook_calls == ["imported"]


def test_webhook_test_endpoint_unconfigured():
    with TestClient(app) as c:
        r = c.post("/api/notifications/webhook/test")
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is False
        assert "not configured" in body["error"].lower()


@pytest.mark.asyncio
async def test_emit_skips_when_event_disabled(monkeypatch):
    sent = []

    async def fake_send(url, event, ctx):
        sent.append((url, event, ctx))

    runtime_config.set_("discord_webhook_url", "https://example.com/webhook")
    runtime_config.set_("notify_on_import_failed", "false")
    monkeypatch.setattr(notifications, "_send_discord", fake_send)

    notifications.emit("import_failed", book_title="X", error="y")
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert sent == []


# ---- notification log ---------------------------------------------------

@pytest.mark.asyncio
async def test_dispatch_records_log_for_success_and_failure(monkeypatch):
    """Each channel send appends one row with the right ok/error.
    Discord boom + webhook OK should produce two rows from one emit."""
    from bindarr.db import SessionLocal
    from bindarr.models import NotificationLog

    async def discord_boom(url, event, ctx):
        raise RuntimeError("discord 500")

    async def webhook_ok(url, event, ctx):
        return None

    runtime_config.set_("discord_webhook_url", "https://discord.example/x")
    runtime_config.set_("notify_webhook_url", "https://webhook.example/y")
    monkeypatch.setattr(notifications, "_send_discord", discord_boom)
    monkeypatch.setattr(notifications, "_send_webhook", webhook_ok)

    notifications.emit("imported", book_title="Hyperion", book_author="Dan Simmons")
    await asyncio.sleep(0)
    await asyncio.sleep(0)

    with SessionLocal() as session:
        rows = session.query(NotificationLog).order_by(NotificationLog.id).all()
        assert len(rows) == 2
        by_channel = {r.channel: r for r in rows}
        assert by_channel["discord"].ok is False
        assert by_channel["discord"].error == "discord 500"
        assert "Hyperion" in (by_channel["discord"].title or "")
        assert by_channel["webhook"].ok is True
        assert by_channel["webhook"].error is None


def test_notification_log_endpoint_returns_recent_rows():
    from bindarr.db import SessionLocal
    from bindarr.models import NotificationLog

    with SessionLocal() as session:
        for i in range(3):
            session.add(NotificationLog(
                event="imported", channel="discord", ok=(i != 1),
                error="x" if i == 1 else None,
                title=f"row {i}", summary=None,
            ))
        session.commit()

    with TestClient(app) as c:
        rows = c.get("/api/notifications/log").json()
        # Newest first.
        assert [r["title"] for r in rows] == ["row 2", "row 1", "row 0"]
        assert rows[1]["ok"] is False
        assert rows[1]["error"] == "x"


def test_notification_log_pruning_caps_at_retention(monkeypatch):
    """Beyond LOG_RETENTION rows, older entries get pruned each write."""
    from bindarr.db import SessionLocal
    from bindarr.models import NotificationLog

    monkeypatch.setattr(notifications, "LOG_RETENTION", 5)

    for i in range(10):
        notifications._record_log("imported", "discord", True, None, f"r{i}", None)

    with SessionLocal() as session:
        rows = session.query(NotificationLog).order_by(NotificationLog.id.desc()).all()
        # Cap is enforced after each insert; final state has the most recent 5.
        assert len(rows) == 5
        assert [r.title for r in rows] == ["r9", "r8", "r7", "r6", "r5"]
