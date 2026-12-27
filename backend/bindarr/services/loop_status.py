"""Per-loop run tracking.

Every background loop writes (last_run_at, last_result) to runtime_config
after each iteration. The Settings Schedules UI reads this back to surface
"last ran X ago — N items processed" and "next run in Y" alongside each
loop's tunable interval. Persisting to runtime_config means the panel
shows real values right after a restart instead of empty cells.

`next_run_at` is derived at read time from `last_run_at + current_interval`,
so changing an interval immediately shifts the projected next run without
touching the stored timestamp.

A short ringbuffer of the last `HISTORY_MAX` runs is kept alongside the
single `last_result`, so the Schedules panel can expand a loop and show
"the last 10 results" — useful for spotting flapping integrations
(error / ok / error / ok…) that a single last_result line would hide.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta

from .. import runtime_config
from . import intervals

log = logging.getLogger(__name__)

# How many past runs to retain per loop. 10 fits a watcher day's worth
# of half-minute pulls in compressed form, and is plenty to spot a
# flapping integration on the slower loops. Storage is one JSON list
# per loop in runtime_config — small and cheap.
HISTORY_MAX = 10


def _key(loop_name: str, suffix: str) -> str:
    return f"loop_{loop_name}_{suffix}"


def is_paused(loop_name: str) -> bool:
    """True when the operator has paused this loop via Settings → Schedules.

    Each loop wrapper calls this at the top of every iteration; when
    True it skips running the loop body but still honors the interval
    sleep, so resume picks up on the next tick. Manual "Run now"
    bypasses this — the operator's intent there is "regardless of
    pause, do one cycle now."
    """
    raw = runtime_config.get(_key(loop_name, "paused"))
    return raw == "true"


def set_paused(loop_name: str, paused: bool) -> None:
    runtime_config.set_(_key(loop_name, "paused"), "true" if paused else "false")


def record_run(loop_name: str, result: dict | None = None) -> None:
    """Stamp `now` and persist the iteration result for a loop.

    Also pushes the run onto a ringbuffer of the last HISTORY_MAX
    entries so the Schedules panel can show recent runs without us
    needing a separate event log.

    Errors here must never escape — observability is a nice-to-have and
    can't be allowed to crash the loop it's tracking.
    """
    try:
        now = datetime.now().replace(microsecond=0).isoformat()
        runtime_config.set_(_key(loop_name, "last_run_at"), now)
        runtime_config.set_(_key(loop_name, "last_result"), json.dumps(result or {}))
        history = _load_history(loop_name)
        history.insert(0, {"at": now, "result": result or {}})
        history = history[:HISTORY_MAX]
        runtime_config.set_(_key(loop_name, "history"), json.dumps(history))
    except Exception:
        log.exception("loop_status: failed to record run for %s", loop_name)


def _load_history(loop_name: str) -> list[dict]:
    raw = runtime_config.get(_key(loop_name, "history"))
    if not raw:
        return []
    try:
        out = json.loads(raw)
    except json.JSONDecodeError:
        return []
    return out if isinstance(out, list) else []


def get_status(loop_name: str) -> dict:
    last_at_raw = runtime_config.get(_key(loop_name, "last_run_at"))
    last_result_raw = runtime_config.get(_key(loop_name, "last_result"))

    last_at: datetime | None = None
    if last_at_raw:
        try:
            last_at = datetime.fromisoformat(last_at_raw)
        except ValueError:
            last_at = None

    last_result: dict | None = None
    if last_result_raw:
        try:
            last_result = json.loads(last_result_raw)
        except json.JSONDecodeError:
            last_result = None

    interval = intervals.get_interval(loop_name)
    next_at = last_at + timedelta(seconds=interval) if last_at is not None else None

    return {
        "last_run_at": last_at.isoformat() if last_at else None,
        "last_result": last_result,
        "next_run_at": next_at.isoformat() if next_at else None,
        "interval_seconds": interval,
        "paused": is_paused(loop_name),
        "history": _load_history(loop_name),
    }


def all_status() -> dict[str, dict]:
    return {name: get_status(name) for name in intervals.INTERVALS}
