"""Partial-date parsing.

Metadata providers return publish dates in inconsistent shapes:
  - GoogleBooks: "1989", "1989-04", or "1989-04-12"
  - OpenLibrary: integer year ("1989")
  - ComicVine: "1989-04-12" (cover_date)

We normalize to a real `date` by anchoring missing fields to the start of
the period — year-only → Jan 1; year-month → 1st of month. This loses
precision but lets us range-query in SQL without per-row format gymnastics.
"""

from __future__ import annotations

from datetime import date, datetime

_FORMATS = ("%Y-%m-%d", "%Y-%m", "%Y")


def parse_partial_date(value: str | int | None) -> date | None:
    if value is None:
        return None
    if isinstance(value, int):
        value = str(value)
    raw = value.strip()
    if not raw:
        return None
    for fmt in _FORMATS:
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None
