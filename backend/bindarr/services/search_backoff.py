"""Search less often for books that keep coming up empty.

Sonarr and Radarr don't search every missing title on a timer; they watch new
uploads and only search on demand. Bindarr's sweep searched the same oldest
books every 30 minutes forever, which both starved newer books and spent the
indexers' daily search limits (some private trackers allow about 100 a day).

Now each (book, format) remembers when it was last searched and how many
searches in a row found nothing. The wait before the next automatic search
grows with each miss: 0, 1, 3, 6, 12, then 24 hours (capped by the
`search_backoff_max_hours` setting; 0 turns the back-off off). The sweep
searches never-searched targets first, then the ones searched longest ago.
Searches the operator starts by hand ignore the wait.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from ..models import MediaFormat, SearchState
from . import knobs

STEPS_HOURS = (0, 1, 3, 6, 12, 24)
MAX_HOURS_DEFAULT = 24

Target = tuple[int, MediaFormat, "str | None"]


def max_hours() -> int:
    return knobs.get_int("search_backoff_max_hours", MAX_HOURS_DEFAULT, lo=0, hi=720)


def wait_hours(misses: int, cap: int | None = None) -> int:
    cap = max_hours() if cap is None else cap
    if cap <= 0 or misses <= 0:
        return 0
    step = STEPS_HOURS[min(misses, len(STEPS_HOURS) - 1)]
    if misses >= len(STEPS_HOURS):
        step = max(step, cap)
    return min(step, cap)


def _states(session: Session, keys: list[tuple[int, MediaFormat]]) -> dict:
    if not keys:
        return {}
    book_ids = {k[0] for k in keys}
    rows = session.query(SearchState).filter(SearchState.book_id.in_(book_ids)).all()
    return {(r.book_id, r.format): r for r in rows}


def is_due(state: SearchState | None, now: datetime, cap: int | None = None) -> bool:
    if state is None or state.last_searched_at is None:
        return True
    return now - state.last_searched_at >= timedelta(hours=wait_hours(state.misses or 0, cap))


def pick_due(session: Session, targets: list[Target], limit: int, now: datetime | None = None) -> list[Target]:
    """Keep the targets whose wait is over, never-searched first, then oldest search
    first; ties keep the incoming order (oldest book first). At most `limit`."""
    now = now or datetime.now()
    cap = max_hours()
    states = _states(session, [(t[0], t[1]) for t in targets])
    due = []
    for order, t in enumerate(targets):
        st = states.get((t[0], t[1]))
        if not is_due(st, now, cap):
            continue
        last = st.last_searched_at if st is not None else None
        due.append(((0 if last is None else 1, last or datetime.min, order), t))
    due.sort(key=lambda x: x[0])
    return [t for _, t in due[:limit]]


def record(session: Session, book_id: int, fmt: MediaFormat, found: bool | None, now: datetime | None = None) -> None:
    """Note a search. found=True resets the misses, False adds one, None (the search
    itself failed, e.g. Prowlarr down) only stamps the time. Caller commits."""
    now = now or datetime.now()
    # Insert-or-keep in one statement: the sweep and a Wanted search can
    # note the same book at once.
    session.flush()
    session.execute(
        sqlite_insert(SearchState).values(book_id=book_id, format=fmt, misses=0)
        .on_conflict_do_nothing(index_elements=[SearchState.book_id, SearchState.format])
    )
    st = (
        session.query(SearchState)
        .filter(SearchState.book_id == book_id, SearchState.format == fmt)
        .populate_existing()
        .one()
    )
    st.last_searched_at = now
    if found is True:
        st.misses = 0
    elif found is False:
        st.misses = (st.misses or 0) + 1


def reset(session: Session, book_id: int, fmt: MediaFormat) -> None:
    """Make the (book, format) due again right away (e.g. its download failed).
    Caller commits."""
    st = (
        session.query(SearchState)
        .filter(SearchState.book_id == book_id, SearchState.format == fmt)
        .first()
    )
    if st is not None:
        st.last_searched_at = None
        st.misses = 0
