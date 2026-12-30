"""Persisted connection-test outcomes.

The `/{integration}/test` endpoints used to return their result without
recording it. That made the Settings UI lose the "last tested" signal
on every re-render — the operator had to click Test again to see when
the integration was last verified.

`record_test` stores each test's outcome (ok / error message / version /
timestamp) in runtime_config under a dedicated key per integration, and
`get_all` reads them back for the Settings panel.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any

from .. import runtime_config
from ..words import english, tr

log = logging.getLogger(__name__)


def _key(name: str) -> str:
    return f"connection_test_{name}"


def record_test(name: str, result: dict[str, Any]) -> dict[str, Any]:
    """Persist `result` for integration `name`, stamping `tested_at`.

    Returns the same dict the caller would have returned anyway, with
    the `tested_at` field added — so the test endpoint can `return
    record_test(name, result)` in one line. Persistence failures are
    logged and swallowed (the test result itself is still correct).
    """
    enriched = {**result, "tested_at": datetime.now().replace(microsecond=0).isoformat()}
    # Stored in English (the reply keeps the page's language).
    stored = {k: english(v) if isinstance(v, str) else v for k, v in enriched.items()}
    try:
        runtime_config.set_(_key(name), json.dumps(stored))
    except Exception:
        log.exception("connection_tests: failed to persist %s result", name)
    return enriched


def get_all() -> dict[str, dict[str, Any]]:
    """Read back the most recent test result for each known integration.

    Missing entries are omitted rather than returning placeholders —
    "no test on file" is meaningfully different from "tested and ok"
    or "tested and failed."
    """
    out: dict[str, dict[str, Any]] = {}
    from ..download import CLIENTS
    from .key_health import SITES

    for name in ("prowlarr", *CLIENTS, *SITES):
        raw = runtime_config.get(_key(name))
        if not raw:
            continue
        try:
            out[name] = json.loads(raw)
        except json.JSONDecodeError:
            log.warning("connection_tests: corrupt entry for %s, ignoring", name)
            continue
        if isinstance(out[name], dict) and isinstance(out[name].get("error"), str):
            # Kept in English; fixed words come back in the page's language.
            out[name]["error"] = tr(out[name]["error"])
    return out
