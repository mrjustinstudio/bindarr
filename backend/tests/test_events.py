"""In-process event bus."""

from __future__ import annotations

import asyncio

import pytest

from bindarr.services import events


@pytest.fixture(autouse=True)
def _drop_subs():
    # Ensure we never carry subscribers between tests.
    events._subscribers.clear()
    yield
    events._subscribers.clear()


@pytest.mark.asyncio
async def test_publish_with_no_subscribers_is_noop():
    """Loop-tail publishers fire when nobody's listening; we don't
    want that to raise or grow memory."""
    events.publish("imported", book_title="Hyperion")
    assert events.subscriber_count() == 0


@pytest.mark.asyncio
async def test_subscriber_receives_published_events():
    queue = events.subscribe()
    try:
        events.publish("imported", book_title="Hyperion")
        events.publish("grab_failed", book_title="Olympos")

        first = await asyncio.wait_for(queue.get(), 1.0)
        second = await asyncio.wait_for(queue.get(), 1.0)

        assert first["type"] == "imported"
        assert first["book_title"] == "Hyperion"
        assert "ts" in first
        assert second["type"] == "grab_failed"
    finally:
        events.unsubscribe(queue)


@pytest.mark.asyncio
async def test_unsubscribe_removes_from_set():
    queue = events.subscribe()
    assert events.subscriber_count() == 1
    events.unsubscribe(queue)
    assert events.subscriber_count() == 0


@pytest.mark.asyncio
async def test_full_subscriber_drops_event_not_blocks_publisher():
    """A slow client whose queue fills up doesn't block other
    subscribers — events.publish drops the event for that client and
    moves on. Caller of subscribe() is responsible for draining."""
    slow = events.subscribe()
    fast = events.subscribe()
    try:
        # Saturate slow's queue.
        for _ in range(events.MAX_QUEUE):
            slow.put_nowait({"filler": True})

        events.publish("imported", book_title="Test")

        # fast still got it; slow drops the new event silently.
        item = await asyncio.wait_for(fast.get(), 1.0)
        assert item["book_title"] == "Test"
    finally:
        events.unsubscribe(slow)
        events.unsubscribe(fast)


@pytest.mark.asyncio
async def test_published_event_carries_iso_timestamp():
    queue = events.subscribe()
    try:
        events.publish("imported", book_title="Hyperion")
        item = await asyncio.wait_for(queue.get(), 1.0)
        assert item["ts"]
        # Should parse as ISO 8601.
        from datetime import datetime
        datetime.fromisoformat(item["ts"])
    finally:
        events.unsubscribe(queue)
