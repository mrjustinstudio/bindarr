"""Magazines: a title with dated issues, found in the indexers.

There is no catalog of magazine issues to ask, so issues are found the way
LazyLibrarian does it: search Prowlarr for the title and read the issue date
out of each release name ("Wired - January 2027", "The Economist
2027-01-03"). A title is a Series with kind "magazine"; each issue is a Book
that wants the "magazine" format, titled "<Title> - 2027-01" (or
"- 2027-01-03" for a weekly), its foreign_id "<series id>:<date>".

"All new issues" (monitor_new "all") wants every issue dated from the day the
title was added. Older issues found are listed unwanted, so one can be
wanted by itself. Issues are imported as PDF by default (the magazine
quality profile) into Magazines/<Title>/, the folder layout Kavita reads.
"""

from __future__ import annotations

import logging
from datetime import date, datetime

from sqlalchemy.orm import Session

from ..models import Author, Book, BookStatus, Series
from . import book_status, serial_names
from ..words import tr

log = logging.getLogger(__name__)

PROVIDER = "magazine"
KIND = "magazine"
MONITOR_OPTIONS = ("all", "none")


def is_magazine(series: Series | None) -> bool:
    return series is not None and series.kind == KIND


def issue_title(name: str, issue: serial_names.IssueDate) -> str:
    return f"{name} - {issue.key}"


def issue_of(book: Book) -> serial_names.IssueDate | None:
    fid = book.foreign_id or ""
    if ":" in fid:
        found = serial_names.parse_issue_key(fid.rsplit(":", 1)[1])
        if found:
            return found
    return serial_names.issue_date(book.title)


def is_new(series: Series, issue: serial_names.IssueDate) -> bool:
    """Dated on or after the day the title was added (a monthly: that month)."""
    since = series.monitor_since
    if since is None:
        return True
    if issue.precision == "day":
        return issue.day >= since
    return (issue.day.year, issue.day.month) >= (since.year, since.month)


def find_title(session: Session, name: str) -> Series | None:
    key = serial_names.tokens(name)
    for s in session.query(Series).filter(Series.kind == KIND).all():
        if serial_names.tokens(s.name) == key:
            return s
    return None


def add_title(
    session: Session,
    name: str,
    publisher: str | None = None,
    monitor_new: str = "all",
    cover_url: str | None = None,
    description: str | None = None,
) -> Series:
    """Add a magazine title (or return the one already there)."""
    name = (name or "").strip()
    if not serial_names.tokens(name):
        raise ValueError(tr("a magazine needs a name"))
    if monitor_new not in MONITOR_OPTIONS:
        raise ValueError(tr("monitor_new must be one of {options}", options=", ".join(MONITOR_OPTIONS)))
    existing = find_title(session, name)
    if existing is not None:
        return existing
    author_name = (publisher or "").strip() or name
    author = session.query(Author).filter(Author.name == author_name).first()
    if author is None:
        author = Author(name=author_name)
        session.add(author)
        session.flush()
    series = Series(
        name=name,
        author_id=author.id,
        kind=KIND,
        monitored=True,
        monitor_new=monitor_new,
        monitor_since=date.today(),
        cover_url=cover_url,
        description=description,
    )
    session.add(series)
    session.flush()
    return series


def _issues(session: Session, series: Series) -> list[tuple[serial_names.IssueDate, Book]]:
    out = []
    for b in session.query(Book).filter(Book.series_id == series.id).all():
        it = issue_of(b)
        if it is not None:
            out.append((it, b))
    return out


def add_issue(
    session: Session, series: Series, issue: serial_names.IssueDate, monitored: bool
) -> tuple[Book, bool]:
    """The issue's Book, made if missing. Returns (book, made)."""
    for have, book in _issues(session, series):
        if have.same_issue(issue):
            return book, False
    book = Book(
        title=issue_title(series.name, issue),
        author_id=series.author_id,
        series_id=series.id,
        foreign_id=f"{series.id}:{issue.key}",
        metadata_provider=PROVIDER,
        published_date=issue.day,
        cover_url=series.cover_url,
        monitored=monitored,
        status=BookStatus.WANTED,
        want_ebook=False,
        want_magazine=True,
    )
    session.add(book)
    session.flush()
    book_status.recompute(session, book)
    return book, True


def issues_in(releases: list, name: str) -> list[serial_names.IssueDate]:
    """The issues of this magazine a list of releases holds, newest first.
    A month also held day by day (a weekly) isn't listed again as a month."""
    found: dict[str, serial_names.IssueDate] = {}
    for r in releases:
        it = serial_names.magazine_issue(getattr(r, "title", "") or "", name)
        if it is not None:
            found.setdefault(it.key, it)
    days = {(i.day.year, i.day.month) for i in found.values() if i.precision == "day"}
    out = [
        i for i in found.values()
        if i.precision == "day" or (i.day.year, i.day.month) not in days
    ]
    return sorted(out, key=lambda i: i.day, reverse=True)


async def search(series: Series) -> list:
    from ..indexers import ProwlarrIndexer, categories_for

    indexer = ProwlarrIndexer.from_config()
    return await indexer.search(series.name, categories=categories_for("magazine"))


async def refresh(session: Session, series: Series) -> dict:
    """Search the indexers for the title and list the issues found. New
    issues are wanted when the title wants all new issues; older ones are
    listed unwanted. Without Prowlarr nothing is found ("skipped")."""
    from ..indexers import ProwlarrUnavailable

    try:
        releases = await search(series)
    except ProwlarrUnavailable as e:
        return {"added": [], "linked": [], "skipped": str(e)}
    added: list[Book] = []
    for issue in issues_in(releases, series.name):
        monitored = series.monitor_new == "all" and is_new(series, issue)
        book, made = add_issue(session, series, issue, monitored)
        if made:
            added.append(book)
    series.last_refreshed_at = datetime.now()
    series.last_refresh_added = len(added)
    series.last_refresh_linked = 0
    session.commit()
    if added:
        log.info("magazine %r: found %d new issue(s)", series.name, len(added))
    return {"added": added, "linked": []}


def filter_releases(book: Book, releases: list) -> list:
    """Releases that are this issue of this magazine."""
    issue = issue_of(book)
    if issue is None or book.series is None:
        return []
    out = []
    for r in releases:
        it = serial_names.magazine_issue(r.title or "", book.series.name)
        if it is not None and it.same_issue(issue):
            out.append(r)
    return out
