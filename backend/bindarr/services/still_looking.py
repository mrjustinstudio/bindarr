"""What the automatic search is still looking for, for request apps
(Requestarr): per wanted format without a file, when it was last searched
for and how many searches in a row found nothing. Only reads; it never says
where was searched or what was found."""

from __future__ import annotations

from datetime import UTC

from sqlalchemy.orm import Session

from ..download import DownloadClientUnavailable, get_active_client
from ..indexers import ProwlarrIndexer, ProwlarrUnavailable
from ..models import Book, BookStatus, SearchState
from . import book_status, loop_status

# The book statuses the sweep searches (grab_sweep._eligible_targets).
SEARCHED = (BookStatus.WANTED, BookStatus.DOWNLOADING, BookStatus.DOWNLOADED)


def searches_on() -> bool:
    """Whether the sweep is able to search by itself: not paused, and with an
    indexer and a download client set up."""
    if loop_status.is_paused("grab"):
        return False
    try:
        ProwlarrIndexer.from_config()
        get_active_client()
    except (ProwlarrUnavailable, DownloadClientUnavailable):
        return False
    return True


def searches(session: Session, book: Book) -> list[dict]:
    """``looking`` is true only when the sweep really will search for that
    format again: the book is monitored, nothing is downloading for it, and
    automatic searching works."""
    missing = book_status.desired_formats(book) - book_status.acquired_formats(book)
    if not missing:
        return []
    states = {s.format: s for s in session.query(SearchState).filter(SearchState.book_id == book.id)}
    on = book.monitored and book.status in SEARCHED and searches_on()
    out = []
    for fmt in sorted(missing):
        state = states.get(fmt)
        last = state.last_searched_at if state else None
        out.append(
            {
                "format": fmt.value,
                "looking": on and not book_status.has_active_grab_for_format(session, book.id, fmt),
                # Kept in this server's own time; sent in UTC.
                "last_searched_at": last.astimezone(UTC) if last else None,
                "misses": (state.misses or 0) if state else 0,
            }
        )
    return out
