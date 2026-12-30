"""First-run setup checklist (DESIGN-RULES A6.2): after the admin account,
one step per connection, each with Skip, and a "Setup not finished" strip
for admins until every step is done or skipped, or the strip is dismissed.

A step is done when Bindarr can see it set up (nothing here contacts an
outside service); skips and the dismissal are kept in runtime_config.
Admins only (not in users.USER_READ_PREFIXES)."""

from __future__ import annotations

import json
import os

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .. import db, runtime_config
from ..words import keep, tr

router = APIRouter(prefix="/setup", tags=["setup"])

SKIPPED_KEY = "setup_skipped"
DISMISSED_KEY = "setup_dismissed"


def _library_ok() -> bool:
    from ..services import library_folders as lf

    with db.SessionLocal() as s:
        main = lf.ensure_main(s)
        s.commit()
        path = lf.path_of(main)
    return path.is_dir() and os.access(path, os.W_OK)


def _indexer_ok() -> bool:
    return bool(runtime_config.get_with_fallback("prowlarr_url")) and bool(
        runtime_config.get_with_fallback("prowlarr_api_key"))


def _client_ok() -> bool:
    from .. import download

    return bool(download.configured_names())


def _metadata_ok() -> bool:
    return any(runtime_config.get_with_fallback(k) for k in
               ("google_books_api_key", "hardcover_api_key", "comicvine_api_key"))


def _notify_ok() -> bool:
    from .notifications import list_channels

    return any(c["configured"] for c in list_channels())


def _books_ok() -> bool:
    from ..models import Book

    with db.SessionLocal() as s:
        return s.query(Book.id).first() is not None


# key, title, what it's for, where to set it up, how Bindarr knows it's done
STEPS = [
    ("library", keep("Library folder"),
     keep("Where Bindarr keeps your books. It needs to be able to write there."),
     "/settings/folders", _library_ok),
    ("indexer", keep("Indexers (Prowlarr)"),
     keep("Where Bindarr searches for books. Add Prowlarr's address and API key."),
     "/settings/indexers", _indexer_ok),
    ("download", keep("Download client"), keep("What downloads them: qBittorrent, SABnzbd and others."),
     "/settings/download-clients", _client_ok),
    ("metadata", keep("Metadata keys"), keep("Optional. Google Books and Open Library work without keys; "
     "ComicVine finds comics and Hardcover adds more books."), "/settings/metadata", _metadata_ok),
    ("notifications", keep("Notifications"), keep("Optional. Hear when a book arrives or a download fails."),
     "/settings/notifications", _notify_ok),
    ("books", keep("Your books"), keep("Add a book, scan a folder you already have, or move over from Readarr."),
     "/settings/moving-over", _books_ok),
]
KEYS = [k for k, *_ in STEPS]


def _skipped() -> set[str]:
    try:
        return set(json.loads(runtime_config.get(SKIPPED_KEY) or "[]"))
    except ValueError:
        return set()


def checklist() -> dict:
    skipped = _skipped()
    steps = []
    for key, title, summary, to, check in STEPS:
        try:
            done = bool(check())
        except Exception:  # noqa: BLE001 — a step that can't be read counts as not done
            done = False
        steps.append({"key": key, "title": tr(title), "summary": tr(summary), "to": to,
                      "done": done, "skipped": key in skipped and not done})
    left = sum(1 for s in steps if not s["done"] and not s["skipped"])
    dismissed = (runtime_config.get(DISMISSED_KEY) or "") == "1"
    return {"steps": steps, "left": left, "dismissed": dismissed, "show_strip": left > 0 and not dismissed}


@router.get("")
def get_checklist() -> dict:
    return checklist()


class StepIn(BaseModel):
    key: str


@router.post("/skip")
def skip(payload: StepIn) -> dict:
    if payload.key not in KEYS:
        raise HTTPException(status_code=404, detail="No such step.")
    runtime_config.set_(SKIPPED_KEY, json.dumps(sorted(_skipped() | {payload.key})))
    return checklist()


@router.post("/unskip")
def unskip(payload: StepIn) -> dict:
    runtime_config.set_(SKIPPED_KEY, json.dumps(sorted(_skipped() - {payload.key})))
    return checklist()


@router.post("/dismiss")
def dismiss() -> dict:
    runtime_config.set_(DISMISSED_KEY, "1")
    return checklist()
