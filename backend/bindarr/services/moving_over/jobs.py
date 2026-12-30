"""Background jobs for the four move-overs: read, preview, save, like the
Readarr import (state in memory, one import at a time across all of them)."""

from __future__ import annotations

import contextvars
import csv
import io
import logging
import threading
from dataclasses import asdict, dataclass
from pathlib import Path

from sqlalchemy.orm import Session

from ...csvsafe import spreadsheet_cell as _cell
from ...models import Author, Book
from ...words import tr
from .. import readarr_import as ri
from . import calibre, kapowarr, lazylibrarian, mylar
from .core import Options, Plan, Snapshot, run
from .safety import SourceError

log = logging.getLogger(__name__)

READERS = {"lazylibrarian": lazylibrarian, "mylar": mylar, "kapowarr": kapowarr, "calibre": calibre}
# Tests: run jobs straight away instead of on a thread.
SYNC = False


@dataclass
class State:
    phase: str = "idle"  # idle | reading | ready | saving | done | error
    progress: int = 0
    total: int = 0
    error: str | None = None
    version: str | None = None
    source: str | None = None
    found: dict | None = None
    plan: dict | None = None
    options: dict | None = None
    checked: str | None = None  # the version of the app the reader was checked against


@dataclass
class Job:
    state: State
    snapshot: Snapshot | None = None
    plan: Plan | None = None


_lock = threading.Lock()
_jobs: dict[str, Job] = {k: Job(State(checked=m.CHECKED)) for k, m in READERS.items()}


def _job(app: str) -> Job:
    if app not in _jobs:
        raise SourceError(tr("Bindarr can't move over from that app."))
    return _jobs[app]


def busy() -> bool:
    return ri.busy() or any(j.state.phase in ("reading", "saving") for j in _jobs.values())


def current(app: str) -> dict:
    return asdict(_job(app).state)


def _set(job: Job, **kw) -> None:
    for k, v in kw.items():
        setattr(job.state, k, v)


def _thread(job: Job, fn, name: str) -> None:
    def wrapped():
        try:
            fn()
        except SourceError as e:
            _set(job, phase="error", error=str(e))
        except Exception as e:  # noqa: BLE001
            log.exception("moving over failed")
            _set(job, phase="error", error=tr("Something went wrong: {reason}. The log has the details.",
                                              reason=e.__class__.__name__))

    if SYNC:
        wrapped()
    else:
        ctx = contextvars.copy_context()
        threading.Thread(target=ctx.run, args=(wrapped,), name=name, daemon=True).start()


def default_options(app: str) -> Options:
    if app == "calibre":
        return Options(follow_authors=False, read_only_folders=True)
    return Options()


def start_read(app: str, reader) -> None:
    """reader(progress) -> Snapshot, then a first preview with the defaults."""
    job = _job(app)
    with _lock:
        if busy():
            raise SourceError(tr("An import is already running."))
        job.snapshot, job.plan = None, None
        _set(job, phase="reading", progress=0, total=0, error=None, plan=None, found=None)

    def work():
        snap = reader(lambda n, t: _set(job, progress=n, total=t))
        job.snapshot = snap
        _set(job, version=snap.version, source=snap.source,
             found={"authors": len(snap.authors), "series": len(snap.series), "books": len(snap.books),
                    "files": sum(len(b.files) for b in snap.books), "folders": len(snap.roots)})
        o = default_options(app)
        if app == "calibre" and snap.roots:
            o.path_to = snap.roots[0]
        preview(app, o)
        _set(job, phase="ready")

    _thread(job, work, f"moving-over-{app}")


def preview(app: str, o: Options) -> dict:
    from ... import db

    job = _job(app)
    if job.snapshot is None:
        raise SourceError(tr("Read {app} first.", app=_name(app)))
    _fixed(app, job, o)
    with db.SessionLocal() as session:
        plan = run(session, job.snapshot, o, save=False)
        session.rollback()
    job.plan = plan
    _set(job, plan=plan.public(), options=asdict(o))
    return plan.public()


def _fixed(app: str, job: Job, o: Options) -> None:
    """What the person can't change: Calibre's folder is where its files are,
    and Bindarr never writes into it."""
    if app == "calibre" and job.snapshot and job.snapshot.roots:
        o.path_from, o.path_to, o.read_only_folders = "", job.snapshot.roots[0], True


def start_apply(app: str, o: Options) -> None:
    job = _job(app)
    with _lock:
        if busy():
            raise SourceError(tr("An import is already running."))
        if job.snapshot is None:
            raise SourceError(tr("Read {app} first.", app=_name(app)))
        _fixed(app, job, o)
        _set(job, phase="saving", error=None)

    def work():
        from ... import db
        from .. import backup

        backup.run_backup(f"before-{app}-import")
        with db.SessionLocal() as session:
            plan = run(session, job.snapshot, o, save=True)
            session.commit()
        job.plan = plan
        _set(job, phase="done", plan=plan.public(), options=asdict(o))

    _thread(job, work, f"moving-over-{app}")


def reset(app: str) -> None:
    job = _job(app)
    with _lock:
        if job.state.phase in ("reading", "saving"):
            raise SourceError(tr("An import is running."))
        job.snapshot, job.plan, job.state = None, None, State(checked=READERS[app].CHECKED)
    remove_uploads(app)


def _name(app: str) -> str:
    return READERS[app].APP


# ---- what didn't come across -------------------------------------------------------




def left_out_csv(app: str) -> str | None:
    job = _job(app)
    if job.plan is None:
        return None
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([tr("What"), tr("Name"), tr("Why")])
    rows = list(job.plan.left_out) + (job.snapshot.extra_csv if job.snapshot else [])
    for row in rows:
        w.writerow([_cell(row["what"]), _cell(row["name"]), _cell(row["why"])])
    return buf.getvalue()


# ---- the go-ahead ------------------------------------------------------------------


def hold_of(app: str) -> str:
    return READERS[app].HOLD


def release_hold(session: Session, app: str) -> int:
    return ri.release_hold(session, hold_of(app))


def held_count(session: Session, app: str) -> int:
    return session.query(Book).filter(Book.search_hold == hold_of(app)).count()


def held_authors(session: Session, app: str) -> int:
    return session.query(Author).filter(Author.search_hold == hold_of(app)).count()


# ---- uploaded database copies ------------------------------------------------------


def upload_path(app: str, token: str) -> Path:
    return ri.upload_dir() / f"{app}-{token}.db"


def remove_uploads(app: str | None = None) -> int:
    n = 0
    for a in [app] if app else list(READERS):
        try:
            for p in ri.upload_dir().glob(f"{a}-*"):
                try:
                    p.unlink()
                    n += 1
                except OSError:
                    log.warning("moving over: couldn't remove an uploaded copy")
        except OSError:
            pass
    return n
