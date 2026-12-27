"""In-process event bus for real-time UI updates.

Loop tails (watcher import, grab failures, audit alerts) publish small
event dicts; the WebSocket endpoint multicasts to connected clients.

Why an in-process bus rather than redis/postgres pub-sub: Bindarr is
single-process by design (one operator, one container). A queue
between coroutines is enough; bringing in another service would
trade complexity for capabilities we don't need.

Event shape:
    {
        "type": "imported" | "grab_failed" | "discovered" |
                "audit_alert" | ... ,
        "ts":    iso timestamp,
        ...event-specific fields
    }

Subscribers receive every event; client-side filters by type. We
don't try to enforce per-event subscriptions on the server — the
volume's tiny (a few events a day at typical operator scale) and the
filtering is one line on the client.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Any

log = logging.getLogger(__name__)

# Bounded fan-out queue. If a client falls behind beyond MAX_QUEUE
# events we drop the connection rather than balloon memory.
MAX_QUEUE = 200

_subscribers: set[asyncio.Queue] = set()


def subscribe() -> asyncio.Queue:
    """Register a new subscriber. Caller must call unsubscribe() when
    done — typically via a try/finally around the WebSocket loop."""
    queue: asyncio.Queue = asyncio.Queue(maxsize=MAX_QUEUE)
    _subscribers.add(queue)
    return queue


def unsubscribe(queue: asyncio.Queue) -> None:
    _subscribers.discard(queue)


def publish(event_type: str, **fields: Any) -> None:
    """Multicast an event to every subscriber.

    Fire-and-forget — never raises. Subscribers whose queue is full
    drop the event for that subscriber rather than block the
    publisher; the WebSocket loop will see a Full exception elsewhere
    and disconnect the slow client. ts is stamped here so all
    subscribers see the same event timestamp."""
    if not _subscribers:
        return
    payload = {
        "type": event_type,
        "ts": datetime.now().replace(microsecond=0).isoformat(),
        **fields,
    }
    for queue in list(_subscribers):
        try:
            queue.put_nowait(payload)
        except asyncio.QueueFull:
            log.warning("events: subscriber queue full, dropping event %s", event_type)
        except Exception:
            log.exception("events: publish to subscriber failed")


def subscriber_count() -> int:
    """Diagnostic — surfaced via /api/system/health if needed."""
    return len(_subscribers)
