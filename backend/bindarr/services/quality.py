"""Quality profiles.

Two global profiles in v1 — one for ebook, one for audiobook — stored as JSON
under runtime_config keys. A profile defines:

  - `format_order` — allowed formats in priority order (index 0 = preferred)
  - `min_size_mb`, `max_size_mb` — size guard rails

A release is **rejected** when its detected format isn't in `format_order`,
or when its size falls outside the bounds. A release with no detectable
format is allowed but ranks below all known formats (we don't punish
ambiguous titles entirely — a real EPUB without "epub" in the filename
shouldn't be invisible).

Cutoff / upgrade behavior is deferred to a later iteration.
"""

from __future__ import annotations

import json as _json
import logging as _logging
import re as _regex
from typing import TYPE_CHECKING as _TYPE_CHECKING

from pydantic import BaseModel, Field

from .. import runtime_config

if _TYPE_CHECKING:
    from ..models import Book

_log = _logging.getLogger(__name__)

ALL_EBOOK_FORMATS = ["epub", "kepub", "mobi", "azw3", "azw", "pdf"]
ALL_AUDIOBOOK_FORMATS = ["m4b", "flac", "mp3", "opus", "ogg", "aac", "m4a"]
ALL_COMIC_FORMATS = ["cbz", "cbr", "cb7", "pdf"]
ALL_MAGAZINE_FORMATS = ["pdf", "epub", "cbz", "cbr"]
ALL_MANGA_FORMATS = ["cbz", "cbr", "cb7", "epub", "pdf"]

ALL_FORMATS: dict[str, list[str]] = {
    "ebook": ALL_EBOOK_FORMATS,
    "audiobook": ALL_AUDIOBOOK_FORMATS,
    "comic": ALL_COMIC_FORMATS,
    "magazine": ALL_MAGAZINE_FORMATS,
    "manga": ALL_MANGA_FORMATS,
}


class QualityProfile(BaseModel):
    format_order: list[str] = Field(default_factory=list)
    min_size_mb: float = 0.0
    max_size_mb: float = 5000.0
    # Optional cutoff: editions whose quality is strictly worse than this
    # become upgrade-eligible (auto-grab will look for a better release).
    # None disables upgrades; this is the default (opt-in feature).
    cutoff: str | None = None
    # Optional regex lists tested against release titles. `reject_regex`
    # is a hard fail — any release whose title matches drops out of the
    # candidate set. `prefer_regex` is a score boost: each match adds a
    # large constant to the format-order score so preferred releases
    # rank above non-preferred ones at the same format priority.
    # Lists default empty; unmatched titles behave as before.
    reject_regex: list[str] = Field(default_factory=list)
    prefer_regex: list[str] = Field(default_factory=list)

    def allows_format(self, release_format: str | None) -> bool:
        if release_format is None:
            return True  # ambiguous — let through, score will demote it
        return release_format in self.format_order

    def allows_title(self, title: str | None) -> bool:
        """False when any reject_regex pattern matches the title.

        Used as a hard filter in pick_release. Bad regexes (invalid
        syntax) are treated as non-matching — operator typo'd a
        pattern shouldn't reject every release."""
        if not title or not self.reject_regex:
            return True
        for pat in self.reject_regex:
            try:
                if _regex.search(pat, title, _regex.IGNORECASE):
                    return False
            except _regex.error:
                continue
        return True

    def title_boost(self, title: str | None) -> int:
        """Number of prefer_regex patterns that match. Caller folds
        this into the release score so a preferred release beats a
        non-preferred one at the same format priority."""
        if not title or not self.prefer_regex:
            return 0
        hits = 0
        for pat in self.prefer_regex:
            try:
                if _regex.search(pat, title, _regex.IGNORECASE):
                    hits += 1
            except _regex.error:
                continue
        return hits

    def score_format(self, release_format: str | None) -> int:
        """Higher = preferred. Unknown / not-in-list returns -1."""
        if release_format is None or release_format not in self.format_order:
            return -1
        return len(self.format_order) - self.format_order.index(release_format)

    def size_ok(self, size_bytes: int) -> bool:
        if size_bytes <= 0:
            return False
        size_mb = size_bytes / (1024 * 1024)
        return self.min_size_mb <= size_mb <= self.max_size_mb

    def is_below_cutoff(self, release_format: str | None) -> bool:
        """True if `release_format` is strictly worse than the cutoff.

        Returns False when no cutoff is set (upgrades disabled).
        Unknown / not-in-list formats count as below cutoff — those existed
        before the user tightened their profile and should be upgraded too.
        """
        if self.cutoff is None or self.cutoff not in self.format_order:
            return False
        if release_format is None or release_format not in self.format_order:
            return True
        cutoff_idx = self.format_order.index(self.cutoff)
        fmt_idx = self.format_order.index(release_format)
        return fmt_idx > cutoff_idx


DEFAULT_EBOOK_PROFILE = QualityProfile(
    format_order=list(ALL_EBOOK_FORMATS),
    min_size_mb=0.0,
    max_size_mb=200.0,
)
DEFAULT_AUDIOBOOK_PROFILE = QualityProfile(
    format_order=list(ALL_AUDIOBOOK_FORMATS),
    min_size_mb=5.0,
    max_size_mb=4000.0,
)
DEFAULT_COMIC_PROFILE = QualityProfile(
    format_order=list(ALL_COMIC_FORMATS),
    min_size_mb=0.5,
    max_size_mb=3000.0,
)
DEFAULT_MAGAZINE_PROFILE = QualityProfile(
    format_order=list(ALL_MAGAZINE_FORMATS),
    min_size_mb=1.0,
    max_size_mb=500.0,
)
# Manga packs ("v01-v100") run to tens of gigabytes.
DEFAULT_MANGA_PROFILE = QualityProfile(
    format_order=list(ALL_MANGA_FORMATS),
    min_size_mb=1.0,
    max_size_mb=100000.0,
)
DEFAULTS: dict[str, QualityProfile] = {
    "ebook": DEFAULT_EBOOK_PROFILE,
    "audiobook": DEFAULT_AUDIOBOOK_PROFILE,
    "comic": DEFAULT_COMIC_PROFILE,
    "magazine": DEFAULT_MAGAZINE_PROFILE,
    "manga": DEFAULT_MANGA_PROFILE,
}


def _key(format_kind: str) -> str:
    return f"quality_profile_{format_kind}"


def get_profile(format_kind: str) -> QualityProfile:
    raw = runtime_config.get(_key(format_kind))
    if raw:
        try:
            return QualityProfile.model_validate_json(raw)
        except Exception:
            pass
    return DEFAULTS[format_kind].model_copy()


def set_profile(format_kind: str, profile: QualityProfile) -> None:
    runtime_config.set_(_key(format_kind), profile.model_dump_json())


# ---- Per-author / per-series overrides ------------------------------------
#
# Resolution order: series override → author override → global profile.
# Storage: Author.quality_overrides and Series.quality_overrides are
# JSON-encoded dicts keyed by format_kind. Overrides are partial — a
# series can override "comic" while inheriting the global profile for
# everything else.


def _decode_overrides(raw: str | None) -> dict[str, dict]:
    if not raw:
        return {}
    try:
        out = _json.loads(raw)
    except _json.JSONDecodeError:
        _log.warning("quality_overrides: malformed JSON, ignoring: %r", raw)
        return {}
    return out if isinstance(out, dict) else {}


def get_profile_for(book: "Book", format_kind: str) -> QualityProfile:
    """Resolve the effective quality profile for a (book, format).

    Walks series → author → global. Returns a fresh QualityProfile
    object so callers mutating it don't poison the cached default.
    """
    if book.series:
        overrides = _decode_overrides(book.series.quality_overrides)
        if format_kind in overrides:
            try:
                return QualityProfile.model_validate(overrides[format_kind])
            except Exception:
                _log.warning(
                    "series %s: quality override for %s is invalid, ignoring",
                    book.series_id,
                    format_kind,
                )
    if book.author:
        overrides = _decode_overrides(book.author.quality_overrides)
        if format_kind in overrides:
            try:
                return QualityProfile.model_validate(overrides[format_kind])
            except Exception:
                _log.warning(
                    "author %s: quality override for %s is invalid, ignoring",
                    book.author_id,
                    format_kind,
                )
    return get_profile(format_kind)


def set_override(
    target_overrides_json: str | None,
    format_kind: str,
    profile: QualityProfile | None,
) -> str | None:
    """Pure helper: produce the new overrides-JSON for a target row.

    Pass profile=None to remove an override. Returns None when the
    resulting dict is empty (caller should null out the column for
    cleanliness)."""
    overrides = _decode_overrides(target_overrides_json)
    if profile is None:
        overrides.pop(format_kind, None)
    else:
        overrides[format_kind] = profile.model_dump()
    if not overrides:
        return None
    return _json.dumps(overrides)
