"""Comic pages for request apps (Requestarr), from ComicVine.

A series run (ComicVine calls it a volume) with every issue, an issue with
who worked on it, a story arc, and a person with the runs they worked on.
Each issue says what the library has: on the shelf, wanted or downloading,
or nothing. ``POST /want`` asks for a run (followed from then on, so new
issues come too), a story arc or one issue; ``POST /progress`` says how far
along that is.

Needs the ComicVine API key (Settings > Connections). Its answers are kept
for a day; what the library has is read fresh every time.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_session
from ..metadata.comicvine import (
    ISSUE,
    STORY_ARC,
    VOLUME,
    ComicVineLimited,
    ComicVineNotFound,
    ComicVineProvider,
    ComicVineUnavailable,
    candidate_from_brief,
)
from ..models import Author, Book, BookStatus, MediaFormat, Series
from ..services import book_status
from ..services.discovery import refresh_series_books
from . import _library
from ._library import CandidateIn

log = logging.getLogger(__name__)

router = APIRouter()

PROVIDER = "comicvine"
CHUNK = 500


def _provider() -> ComicVineProvider:
    try:
        return ComicVineProvider.from_config()
    except ComicVineUnavailable as e:
        raise HTTPException(
            status_code=503, detail="Add a ComicVine API key in Settings > Connections first."
        ) from e


async def _ask(coro):
    try:
        return await coro
    except ComicVineNotFound as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ComicVineLimited as e:
        raise HTTPException(status_code=429, detail=str(e)) from e
    except ComicVineUnavailable as e:
        raise HTTPException(status_code=502, detail=str(e)) from e


# --- what the library has ----------------------------------------------------------


def comic_info(book: Book) -> dict:
    acquired = {e.format for e in book.editions if e.file_path}
    return {
        "book_id": book.id,
        "monitored": book.monitored,
        "status": str(getattr(book.status, "value", book.status)),
        "want_comic": book.want_comic,
        "has_comic": MediaFormat.COMIC in acquired,
    }


def issue_library(session: Session, ids: Iterable[int]) -> dict[int, dict]:
    keys = list(dict.fromkeys(str(i) for i in ids))
    out: dict[int, dict] = {}
    for i in range(0, len(keys), CHUNK):
        rows = (
            session.query(Book)
            .filter(Book.metadata_provider == PROVIDER, Book.foreign_id.in_(keys[i : i + CHUNK]))
            .all()
        )
        for book in rows:
            try:
                out[int(book.foreign_id)] = comic_info(book)
            except (TypeError, ValueError):
                continue
    return out


def run_library(session: Session, volume_ids: Iterable[int]) -> dict[int, dict]:
    """Runs the library follows: {volume id: {series_id, monitored, have}}."""
    keys = list(dict.fromkeys(str(i) for i in volume_ids))
    out: dict[int, dict] = {}
    for i in range(0, len(keys), CHUNK):
        rows = (
            session.query(Series)
            .filter(
                Series.metadata_provider == PROVIDER, Series.foreign_id.in_(keys[i : i + CHUNK])
            )
            .all()
        )
        for series in rows:
            have = sum(
                1
                for b in series.books
                if any(e.format == MediaFormat.COMIC and e.file_path for e in b.editions)
            )
            try:
                out[int(series.foreign_id)] = {
                    "series_id": series.id,
                    "monitored": series.monitored,
                    "have": have,
                }
            except (TypeError, ValueError):
                continue
    return out


def _mark_issues(session: Session, issues: list[dict]) -> list[dict]:
    lib = issue_library(session, [i["id"] for i in issues])
    return [i | {"library": lib.get(i["id"])} for i in issues]


# --- pages -----------------------------------------------------------------------------


@router.get("/search")
async def search_runs(
    q: str = Query(min_length=2, max_length=200), session: Session = Depends(get_session)
) -> dict:
    results = await _ask(_provider().search_volumes(" ".join(q.split())))
    lib = run_library(session, [r["id"] for r in results])
    return {"results": [r | {"library": lib.get(r["id"])} for r in results]}


@router.get("/volume/{volume_id}")
async def volume_page(volume_id: int, session: Session = Depends(get_session)) -> dict:
    data = await _ask(_provider().volume(volume_id))
    data["issues"] = _mark_issues(session, data["issues"])
    data["library"] = run_library(session, [volume_id]).get(volume_id)
    return data


@router.get("/issue/{issue_id}")
async def issue_page(issue_id: int, session: Session = Depends(get_session)) -> dict:
    data = await _ask(_provider().issue(issue_id))
    data["library"] = issue_library(session, [issue_id]).get(issue_id)
    vol = data.get("volume") or {}
    data["run_library"] = (
        run_library(session, [vol["id"]]).get(vol["id"]) if vol.get("id") else None
    )
    return data


@router.get("/arc/{arc_id}")
async def arc_page(arc_id: int, session: Session = Depends(get_session)) -> dict:
    data = await _ask(_provider().story_arc(arc_id))
    data["issues"] = _mark_issues(session, data["issues"])
    return data


@router.get("/person/{person_id}")
async def person_page(person_id: int, session: Session = Depends(get_session)) -> dict:
    data = await _ask(_provider().person(person_id))
    lib = run_library(session, [r["id"] for r in data["runs"]])
    data["runs"] = [r | {"library": lib.get(r["id"])} for r in data["runs"]]
    return data


# --- asking for comics -----------------------------------------------------------------


class WantBody(BaseModel):
    # ComicVine's own ids: 4050-… a run, 4045-… a story arc, 4000-… an issue.
    target: str = Field(pattern=r"^(4050|4045|4000)-\d{1,10}$")


def _want_issue(session: Session, issue: dict) -> Book:
    cand = candidate_from_brief(issue)
    book = _library.add_book(session, "comic", CandidateIn(**cand.model_dump()))
    if not book.monitored:
        book.monitored = True
        book_status.recompute(session, book)
        session.commit()
    return book


async def _want_run(session: Session, provider: ComicVineProvider, volume_id: int) -> dict:
    run = await provider.volume(volume_id)
    series = (
        session.query(Series)
        .filter(Series.metadata_provider == PROVIDER, Series.foreign_id == str(volume_id))
        .first()
    )
    if series is None:
        name = (run["name"] or "Unknown Series").strip()[:255]
        author = session.query(Author).filter(Author.name == name).first()
        if author is None:
            author = Author(name=name)
            session.add(author)
            session.flush()
        series = (
            session.query(Series).filter(Series.author_id == author.id, Series.name == name).first()
        )
        if series is None:
            series = Series(name=name, author_id=author.id)
            session.add(series)
        series.metadata_provider = PROVIDER
        series.foreign_id = str(volume_id)
    series.monitored = True
    session.commit()
    await refresh_series_books(session, series)
    books = session.query(Book).filter(Book.series_id == series.id).all()
    for book in books:
        if not (book.want_comic and book.monitored):
            book.want_comic = True
            book.monitored = True
            book_status.recompute(session, book)
    session.commit()
    return {"series_id": series.id, "book_ids": [b.id for b in books]}


@router.post("/want")
async def want(body: WantBody, session: Session = Depends(get_session)) -> dict:
    """Want a run (and follow it), a story arc's issues, or one issue, as
    comics. Answers the series (for a run) and the library's book ids;
    searching for them is up to the caller (``/wanted/bulk/search``)."""
    kind, _, raw_id = body.target.partition("-")
    cid = int(raw_id)
    provider = _provider()
    if kind == VOLUME:
        return await _ask(_want_run(session, provider, cid))
    if kind == STORY_ARC:
        arc = await _ask(provider.story_arc(cid))
        books = [_want_issue(session, i) for i in arc["issues"] if i.get("volume")]
        return {"series_id": None, "book_ids": [b.id for b in books]}
    assert kind == ISSUE
    issue = await _ask(provider.issue(cid))
    if not issue.get("volume"):
        raise HTTPException(
            status_code=422, detail="ComicVine doesn't say which run that issue is in."
        )
    return {"series_id": None, "book_ids": [_want_issue(session, issue).id]}


class ProgressBody(BaseModel):
    series_id: int | None = None
    book_ids: list[int] = Field(default_factory=list, max_length=2000)


@router.post("/progress")
def progress(body: ProgressBody, session: Session = Depends(get_session)) -> dict:
    """How far along a run, an arc or an issue is: books in it, how many
    are on the shelf and how many are downloading."""
    if body.series_id is not None:
        series = session.get(Series, body.series_id)
        books = list(series.books) if series is not None else []
        followed = bool(series and series.monitored)
    else:
        books = []
        for i in range(0, len(body.book_ids), CHUNK):
            books.extend(
                session.query(Book).filter(Book.id.in_(body.book_ids[i : i + CHUNK])).all()
            )
        followed = None
    have = sum(
        1 for b in books if any(e.format == MediaFormat.COMIC and e.file_path for e in b.editions)
    )
    downloading = sum(1 for b in books if b.status == BookStatus.DOWNLOADING)
    return {"total": len(books), "have": have, "downloading": downloading, "followed": followed}
