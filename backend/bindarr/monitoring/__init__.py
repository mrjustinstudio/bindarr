"""Monitoring semantics.

Three flags, two concerns:

- `book.monitored` — should Bindarr actively try to acquire this title?
  This is the canonical "do we care about this book" check.
- `author.monitored` — should the discovery sweep auto-add new books from
  this author when it finds them?
- `series.monitored` — same, for series.

The author/series flags drive *discovery* (what gets added to the library),
not search/grab decisions for existing books. Once a book is in the DB,
its own `monitored` flag is what counts.
"""

from ..models import Book


def is_monitored(book: Book) -> bool:
    return book.monitored
