"""After an import, tell the readers that show the library to rescan:
Kavita (comics, manga and magazines) and Audiobookshelf (audiobooks and ebooks).
Both are optional and skip themselves when not set up; a failure in one is
logged and never stops the other or the import."""

from __future__ import annotations

import logging

from . import audiobookshelf, kavita

log = logging.getLogger(__name__)


async def after_import(paths: list[str]) -> dict:
    out: dict = {}
    if not paths:
        return out
    for name, mod in (("kavita", kavita), ("audiobookshelf", audiobookshelf)):
        try:
            n = await mod.scan_after_import(list(paths))
        except Exception:  # noqa: BLE001
            log.exception("%s rescan failed", name)
            continue
        if n:
            out[name] = n
    return out
