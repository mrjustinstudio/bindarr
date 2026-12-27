from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, Query
from fastapi.responses import PlainTextResponse
from sqlalchemy.orm import Session
from sqlalchemy.orm import joinedload

from ..db import get_session
from ..models import Book
from . import _library
from ._library import BookOut

router = APIRouter()


@router.get("", response_model=list[BookOut])
def calendar(
    from_date: date | None = Query(default=None, alias="from"),
    to_date: date | None = Query(default=None, alias="to"),
    monitored_only: bool = False,
    session: Session = Depends(get_session),
) -> list[BookOut]:
    """Books with a known publish date in the requested range.

    Date precision varies — providers return year/month/day in any
    combination. We anchor partial dates at the start of the period
    (year-only → Jan 1) so range queries work in SQL. The frontend
    surfaces the underlying date to the user; UX should make precision
    tolerable rather than try to hide it.
    """
    q = session.query(Book).filter(Book.published_date.isnot(None))
    if from_date is not None:
        q = q.filter(Book.published_date >= from_date)
    if to_date is not None:
        q = q.filter(Book.published_date <= to_date)
    if monitored_only:
        q = q.filter(Book.monitored.is_(True))
    q = q.order_by(Book.published_date.asc(), Book.title.asc())
    return [_library.to_out(b) for b in q.all()]


# ---- iCalendar feed -------------------------------------------------------
#
# Operators who want their book release dates in their normal calendar
# app subscribe to /api/calendar/feed.ics. Standard iCalendar VEVENTs
# with all-day DTSTART, one VEVENT per dated book. No auth here —
# Bindarr in v1 is single-operator self-hosted, so anyone with the URL
# is already trusted. Operators exposing Bindarr externally should
# proxy/auth in front.

_ICS_LINE_LIMIT = 75


def _ics_escape(text: str) -> str:
    # iCalendar TEXT fields must escape backslash, semicolon, comma, and
    # newlines. See RFC 5545 §3.3.11.
    return (
        text.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
    )


def _fold_ics_line(line: str) -> str:
    # RFC 5545 §3.1: lines longer than 75 octets must be folded with a
    # CRLF + single-space continuation. Folding by character length is
    # close enough for ASCII — Bindarr's titles/descriptions are usually
    # well under a kilobyte and this keeps the feed cleanly parseable
    # by mainstream clients.
    if len(line) <= _ICS_LINE_LIMIT:
        return line
    out = [line[:_ICS_LINE_LIMIT]]
    rest = line[_ICS_LINE_LIMIT:]
    while rest:
        chunk = rest[: _ICS_LINE_LIMIT - 1]
        rest = rest[_ICS_LINE_LIMIT - 1:]
        out.append(" " + chunk)
    return "\r\n".join(out)


@router.get("/feed.ics", response_class=PlainTextResponse)
def calendar_ics(
    monitored_only: bool = True,
    session: Session = Depends(get_session),
) -> PlainTextResponse:
    """iCalendar feed of book release dates for subscription.

    Defaults to monitored_only=true since the typical use case is "the
    operator wants reminders for releases they're tracking." Subscribers
    can override per-URL by passing ?monitored_only=false. Each VEVENT
    is an all-day event anchored at the stored published_date. Year-only
    or year-month dates Bindarr already collapses to first-of-period at
    rescan time — the operator gets a pin, even if the precision is rough.
    """
    q = (
        session.query(Book)
        .options(joinedload(Book.author))
        .filter(Book.published_date.isnot(None))
    )
    if monitored_only:
        q = q.filter(Book.monitored.is_(True))
    rows = q.order_by(Book.published_date.asc(), Book.title.asc()).all()

    now_stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    lines: list[str] = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Bindarr//Calendar//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "X-WR-CALNAME:Bindarr",
    ]
    for book in rows:
        author_name = book.author.name if book.author else "Unknown"
        summary = _ics_escape(f"{book.title} — {author_name}")
        dtstart = book.published_date.strftime("%Y%m%d")
        # all-day events span one day; SUMMARY is what most calendar
        # apps render in month view. Skip DESCRIPTION for now —
        # Bindarr stores arbitrary HTML/Markdown blurbs and the
        # escaping cost vs reading benefit doesn't favor adding it
        # to a glance-view feed.
        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:bindarr-book-{book.id}@bindarr",
                f"DTSTAMP:{now_stamp}",
                f"DTSTART;VALUE=DATE:{dtstart}",
                f"SUMMARY:{summary}",
                "TRANSP:TRANSPARENT",
                "END:VEVENT",
            ]
        )
    lines.append("END:VCALENDAR")

    body = "\r\n".join(_fold_ics_line(line) for line in lines) + "\r\n"
    return PlainTextResponse(
        content=body,
        media_type="text/calendar; charset=utf-8",
    )
