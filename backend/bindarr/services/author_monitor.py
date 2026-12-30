"""Monitor options for an author (as in Readarr): which of the author's books
Bindarr looks for, now and when discovery finds new ones.

- all:     every book, and every new one discovery finds.
- future:  only books published from the day the option was set; new ones
           discovery finds only when their date is on or after that day
           (a book with no date is left unmonitored).
- missing: books not in the library yet; books already in it aren't
           searched again for upgrades. New books are monitored.
- none:    no books, and the author isn't followed for new ones.

Author.monitor_new keeps the option as chosen (empty means "all", the
behaviour before this existed; "missing" monitors new books like "all") and
Author.monitor_since the "future" day.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy.orm import Session

from ..models import Author, Book, Edition
from . import book_status
from ..words import tr

OPTIONS = ("all", "future", "missing", "none")


def _has_file(session: Session, book: Book) -> bool:
    return (
        session.query(Edition.id)
        .filter(Edition.book_id == book.id, Edition.file_path.isnot(None))
        .first()
        is not None
    )


def apply(session: Session, author: Author, option: str, today: date | None = None) -> int:
    """Set the option on the author and its existing books. Returns how many
    books changed. Flushes; the caller commits."""
    if option not in OPTIONS:
        raise ValueError(tr("monitor option must be one of {options}", options=", ".join(OPTIONS)))
    today = today or date.today()
    author.monitored = option != "none"
    author.monitor_new = option
    author.monitor_since = today if option == "future" else None
    changed = 0
    for book in session.query(Book).filter(Book.author_id == author.id).all():
        if option == "all":
            want = True
        elif option == "none":
            want = False
        elif option == "future":
            want = book.published_date is not None and book.published_date >= today
        else:  # missing
            want = not _has_file(session, book)
        if book.monitored != want:
            book.monitored = want
            book_status.recompute(session, book)
            changed += 1
    session.flush()
    return changed


def monitor_new_book(author: Author, published: date | None) -> bool:
    """Whether a book discovery just found for this author is monitored."""
    rule = author.monitor_new or "all"
    if rule == "none":
        return False
    if rule == "future":
        since = author.monitor_since or date.today()
        return published is not None and published >= since
    return True


def option_of(author: Author) -> str | None:
    """The option as last set, for the UI."""
    if not author.monitored:
        return "none"
    return author.monitor_new or "all"
