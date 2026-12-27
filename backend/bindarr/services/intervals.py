"""Tunable loop intervals.

Each background loop reads its interval per-tick via `get_interval(name)`,
which consults `runtime_config` (the same store as Settings) and falls back
to a hardcoded default. Values are clamped to a per-name `[min, max]` range
so a user can't accidentally set the watcher loop to fire every 0.1s.

A change applied via the API takes effect on the next tick — i.e., after
the current `asyncio.sleep` completes. With the rescan loop's 24h default
that means a change can take up to 24h to surface; the Settings UI
explains this.
"""

from __future__ import annotations

from dataclasses import dataclass

from .. import runtime_config


@dataclass(frozen=True)
class IntervalSpec:
    default: int
    min: int
    max: int


INTERVALS: dict[str, IntervalSpec] = {
    "watcher": IntervalSpec(default=30, min=5, max=300),
    "grab": IntervalSpec(default=30 * 60, min=60, max=24 * 60 * 60),
    "discovery": IntervalSpec(default=6 * 60 * 60, min=5 * 60, max=7 * 24 * 60 * 60),
    "rescan": IntervalSpec(default=24 * 60 * 60, min=60 * 60, max=7 * 24 * 60 * 60),
    "lists": IntervalSpec(default=12 * 60 * 60, min=60 * 60, max=7 * 24 * 60 * 60),
}


def _key(name: str) -> str:
    return f"{name}_interval_seconds"


def get_interval(name: str) -> int:
    """Resolve a loop interval (in seconds) honoring runtime_config + bounds."""
    spec = INTERVALS[name]
    raw = runtime_config.get(_key(name))
    if raw is None or raw == "":
        return spec.default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return spec.default
    if value < spec.min:
        return spec.min
    if value > spec.max:
        return spec.max
    return value


def set_interval(name: str, value: int) -> None:
    """Persist a user-supplied interval. Caller is responsible for bounds."""
    if name not in INTERVALS:
        raise KeyError(name)
    runtime_config.set_(_key(name), str(value))


def all_intervals() -> dict[str, int]:
    """Snapshot of current effective intervals — convenient for the API view."""
    return {name: get_interval(name) for name in INTERVALS}
