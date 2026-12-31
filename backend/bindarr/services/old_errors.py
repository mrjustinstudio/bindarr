"""Blank keys in failure text stored by older builds.

Up to 0.7.1 the grab sweep stored the download client's error as it was, in
Grab.error (History) and BlocklistEntry.reason, and up to 0.8.0-beta.1 a
refused manual grab kept it in IndexerStatus.last_error; it can hold a
tracker's download address with its passkey. Run at every startup: only rows the
redactor changes are written, so a second run writes nothing.
"""

from __future__ import annotations

import logging

from .logbuffer import redact

log = logging.getLogger(__name__)


def redact_stored_errors() -> int:
    """Rows rewritten. Never raises: a failure is logged and startup goes on."""
    from .. import db as _dbm
    from ..models import BlocklistEntry, Grab, IndexerStatus

    changed = 0
    try:
        with _dbm.SessionLocal() as session:
            for model, column in ((Grab, "error"), (BlocklistEntry, "reason"), (IndexerStatus, "last_error")):
                field = getattr(model, column)
                for row in session.query(model).filter(field.isnot(None)).yield_per(500):
                    old = getattr(row, column)
                    new = redact(old)
                    if new != old:
                        setattr(row, column, new)
                        changed += 1
            session.commit()
        if changed:
            log.info("startup: blanked keys in %d stored failure messages", changed)
    except Exception:  # noqa: BLE001
        log.warning("startup: couldn't check stored failure messages for keys", exc_info=True)
    return changed
