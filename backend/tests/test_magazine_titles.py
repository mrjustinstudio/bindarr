"""Magazines: titles with dated issues found in the indexers, "all new
issues", wanting one issue, grabbing the right issue, the Kavita folder.
Prowlarr and the download client are fakes; no request leaves the test."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.indexers import ProwlarrUnavailable, Release, categories_for
from bindarr.main import app
from bindarr.models import Book, Grab, GrabStatus, MediaFormat, Series
from bindarr.services import discovery, grab_sweep, magazines, notifications, seeding, serial_names
from bindarr.services.import_pipeline import import_grab


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.delenv("BINDARR_LIBRARY_DIR", raising=False)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    monkeypatch.setattr(notifications, "emit", lambda event, **kw: None)

    async def pmap(force=False):
        return {}

    async def apply(client, info_hash, private):
        return None

    monkeypatch.setattr(seeding, "privacy_map", pmap)
    monkeypatch.setattr(seeding, "apply", apply)
    yield
    Base.metadata.drop_all(engine)


def _month(offset: int) -> date:
    d = date.today().replace(day=1)
    y, m = d.year, d.month + offset
    while m < 1:
        y, m = y - 1, m + 12
    while m > 12:
        y, m = y + 1, m - 12
    return date(y, m, 1)


def _r(title, size_mb=40) -> Release:
    return Release(guid=title, title=title, indexer="MagSite", protocol="torrent",
                   size_bytes=size_mb * 1024 * 1024, seeders=5,
                   download_url=f"http://prowlarr.invalid/{title}")


NEXT = _month(1)
LAST = _month(-2)
RELEASES = [
    _r(f"Wired - {NEXT.strftime('%B %Y')} (True PDF)"),
    _r(f"Wired.{NEXT.year}.{NEXT.month:02d}.PDF"),  # the same issue again
    _r(f"Wired - {LAST.strftime('%B %Y')}"),
    _r(f"Wired UK - {NEXT.strftime('%B %Y')}"),  # another magazine
    _r("Wired Magazine Collection"),  # no date
]


@pytest.fixture
def indexer(monkeypatch):
    queries = []

    async def search(series):
        queries.append(series.name)
        return list(RELEASES)

    monkeypatch.setattr(magazines, "search", search)
    return queries


def test_issue_dates():
    k = lambda t, n="Wired": (serial_names.magazine_issue(t, n) or serial_names.IssueDate(date.min, "x")).key  # noqa: E731
    assert k("Wired - January 2027") == "2027-01"
    assert k("Wired.2027.01.True.PDF") == "2027-01"
    assert k("Wired 01.2027") == "2027-01"
    assert k("Wired - Winter 2026") == "2026-12"
    assert k("The Economist 2027-01-03", "The Economist") == "2027-01-03"
    assert k("The Economist - 3 January 2027", "The Economist") == "2027-01-03"
    assert serial_names.magazine_issue("Wired UK - January 2027", "Wired") is None
    assert serial_names.magazine_issue("Wired Issue 12", "Wired") is None
    assert serial_names.issue_date("Wired - January-February 2027").key == "2027-01"


def test_add_title_lists_issues_and_wants_new_ones(indexer):
    with TestClient(app) as c:
        out = c.post("/api/magazines/titles", json={"name": "Wired", "publisher": "Condé Nast"}).json()
        assert out["publisher"] == "Condé Nast"
        assert out["issues"] == 2 and out["wanted"] == 1
        assert out["latest_issue"] == NEXT.strftime("%Y-%m")
        one = c.get(f"/api/magazines/titles/{out['id']}").json()
        titles = [(i["title"], i["monitored"]) for i in one["items"]]
        assert titles == [
            (f"Wired - {NEXT:%Y-%m}", True),
            (f"Wired - {LAST:%Y-%m}", False),
        ]
        assert all(i["want_magazine"] for i in one["items"])
        # The same name again is the same title.
        assert c.post("/api/magazines/titles", json={"name": "wired"}).json()["id"] == out["id"]
        # Want an older issue by its date; and one not found yet.
        got = c.post(f"/api/magazines/titles/{out['id']}/issues", json={"date": f"{LAST:%Y-%m}"}).json()
        assert got["monitored"] is True and got["title"] == f"Wired - {LAST:%Y-%m}"
        c.post(f"/api/magazines/titles/{out['id']}/issues", json={"date": "2020-05"})
        assert c.get(f"/api/magazines/titles/{out['id']}").json()["wanted"] == 3
        assert c.post(f"/api/magazines/titles/{out['id']}/issues", json={"date": "May 2020"}).status_code == 422
        assert c.get("/api/magazines").json()[0]["want_magazine"] is True
    assert indexer == ["Wired"]


def test_none_lists_issues_unwanted(indexer):
    with TestClient(app) as c:
        out = c.post("/api/magazines/titles", json={"name": "Wired", "monitor_new": "none"}).json()
        assert out["issues"] == 2 and out["wanted"] == 0


async def test_discovery_finds_new_issues(indexer):
    with SessionLocal() as s:
        series = magazines.add_title(s, "Wired")
        series.monitor_since = _month(-1)
        s.commit()
        result = await discovery.refresh_series_books(s, series)
        assert len(result["added"]) == 2
        again = await discovery.refresh_series_books(s, series)
        assert again["added"] == []


async def test_without_prowlarr_nothing_is_found(monkeypatch):
    async def search(series):
        raise ProwlarrUnavailable("Prowlarr URL and API key are required.")

    monkeypatch.setattr(magazines, "search", search)
    with TestClient(app) as c:
        out = c.post("/api/magazines/titles", json={"name": "Wired"}).json()
        assert out["issues"] == 0
        r = c.post(f"/api/magazines/titles/{out['id']}/refresh")
        assert r.status_code == 400 and "Prowlarr" in r.json()["detail"]


class FakeIndexer:
    def __init__(self):
        self.queries = []

    async def search(self, query, categories=None):
        self.queries.append((query, categories))
        return list(RELEASES)


class FakeClient:
    name = "qbittorrent"
    label = "qBittorrent"
    protocol = "torrent"

    async def add(self, url, category=None):
        return "b" * 40


async def test_grab_takes_the_issue_of_that_date(indexer):
    with SessionLocal() as s:
        series = magazines.add_title(s, "Wired")
        book, _ = magazines.add_issue(s, series, serial_names.IssueDate(LAST, "month"), True)
        s.commit()
        book_id = book.id
    ix = FakeIndexer()
    assert await grab_sweep._grab_one(book_id, MediaFormat.MAGAZINE, None, ix, FakeClient()) is True
    assert ix.queries == [("Wired", categories_for("magazine"))]
    with SessionLocal() as s:
        assert s.query(Grab).one().release_title == f"Wired - {LAST.strftime('%B %Y')}"


def test_issue_imports_into_the_magazine_folder(tmp_path):
    with SessionLocal() as s:
        series = magazines.add_title(s, "Wired")
        book, _ = magazines.add_issue(s, series, serial_names.IssueDate(date(2027, 1, 1), "month"), True)
        grab = Grab(book_id=book.id, release_title="Wired - January 2027", format=MediaFormat.MAGAZINE,
                    status=GrabStatus.GRABBED)
        s.add(grab)
        s.commit()
        dl = tmp_path / "dl" / "Wired - January 2027"
        dl.mkdir(parents=True)
        (dl / "wired_jan27.pdf").write_bytes(b"%PDF-1.7")
        assert import_grab(s, grab, dl) is True
    assert (settings.library_dir / "Magazines" / "Wired" / "Wired - 2027-01.pdf").is_file()


def test_delete_title_keeps_issues_with_files(indexer):
    with TestClient(app) as c:
        out = c.post("/api/magazines/titles", json={"name": "Wired"}).json()
        assert c.delete(f"/api/magazines/titles/{out['id']}").status_code == 204
        assert c.get("/api/magazines/titles").json() == []
    with SessionLocal() as s:
        assert s.query(Book).count() == 0
        assert s.query(Series).count() == 0


def test_is_new_by_month():
    s = Series(name="Wired", author_id=1, kind="magazine", monitor_since=date(2027, 1, 15))
    assert magazines.is_new(s, serial_names.IssueDate(date(2027, 1, 1), "month"))
    assert not magazines.is_new(s, serial_names.IssueDate(date(2027, 1, 8), "day"))
    assert not magazines.is_new(s, serial_names.IssueDate(date(2026, 12, 1), "month"))
    assert magazines.is_new(s, serial_names.IssueDate(date(2027, 1, 1) + timedelta(days=20), "day"))
