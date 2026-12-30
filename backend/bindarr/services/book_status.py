"""Book.status derivation.

Status is derived from desired-vs-acquired formats plus active grabs:

- DOWNLOADING — at least one Grab is in flight (GRABBED or IMPORTING).
- DOWNLOADED — every desired format has an Edition with a file_path.
- WANTED — anything else (including the partial-fulfilment case where
  one of two desired formats has been imported).
- MISSING — never auto-set; reserved for files that disappeared from disk.

Call `recompute(book)` after every event that mutates Grabs, Editions, or
the want flags.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from ..models import Book, BookStatus, Edition, Grab, GrabStatus, MediaFormat


def desired_formats(book: Book) -> set[MediaFormat]:
    out: set[MediaFormat] = set()
    if book.want_ebook:
        out.add(MediaFormat.EBOOK)
    if book.want_audiobook:
        out.add(MediaFormat.AUDIOBOOK)
    if book.want_comic:
        out.add(MediaFormat.COMIC)
    if book.want_magazine:
        out.add(MediaFormat.MAGAZINE)
    if book.want_manga:
        out.add(MediaFormat.MANGA)
    return out


def acquired_formats(book: Book) -> set[MediaFormat]:
    return {e.format for e in book.editions if e.file_path}


def recompute(session: Session, book: Book) -> BookStatus:
    # Flush pending changes so the queries below see in-progress status
    # transitions (e.g., a Grab that was just set to FAILED in memory).
    # SessionLocal has autoflush=False so we need to be explicit.
    session.flush()

    has_active_grab = (
        session.query(Grab.id)
        .filter(
            Grab.book_id == book.id,
            Grab.status.in_([GrabStatus.GRABBED, GrabStatus.IMPORTING]),
        )
        .first()
        is not None
    )
    if has_active_grab:
        book.status = BookStatus.DOWNLOADING
        return book.status

    desired = desired_formats(book)
    if desired and desired.issubset(acquired_formats(book)):
        book.status = BookStatus.DOWNLOADED
    else:
        book.status = BookStatus.WANTED
    return book.status


def has_acquired(session: Session, book_id: int, fmt: MediaFormat) -> bool:
    """True if the book already has a downloaded edition for this format."""
    return (
        session.query(Edition.id)
        .filter(
            Edition.book_id == book_id,
            Edition.format == fmt,
            Edition.file_path.isnot(None),
        )
        .first()
        is not None
    )


def active_grab_keys(session: Session) -> set[tuple[int, MediaFormat]]:
    """Every (book, format) with a grab in flight, in one query, for a sweep
    that would otherwise ask has_active_grab_for_format once per book."""
    return set(
        session.query(Grab.book_id, Grab.format)
        .filter(Grab.status.in_([GrabStatus.GRABBED, GrabStatus.IMPORTING]))
        .all()
    )


def has_active_grab_for_format(session: Session, book_id: int, fmt: MediaFormat) -> bool:
    return (
        session.query(Grab.id)
        .filter(
            Grab.book_id == book_id,
            Grab.format == fmt,
            Grab.status.in_([GrabStatus.GRABBED, GrabStatus.IMPORTING]),
        )
        .first()
        is not None
    )
