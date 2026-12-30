"""Remote path mappings, author monitor options and the Cutoff Unmet list."""

from __future__ import annotations

import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from bindarr import runtime_config
from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.download.base import DownloadJob
from bindarr.main import app
from bindarr.metadata import BookCandidate
from bindarr.models import Author, Book, Edition, MediaFormat
from bindarr.services import author_monitor, discovery, path_mappings


@pytest.fixture(autouse=True)
def _reset(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    runtime_config.set_("auto_backup_enabled", "false")
    yield
    Base.metadata.drop_all(engine)


# --- remote path mappings -----------------------------------------------------

MAPS = [
    {"remote": "/downloads", "local": "/volume1/downloads"},
    {"remote": "/downloads/books", "local": "/mnt/books"},
    {"remote": "D:\\Torrents", "local": "/data/torrents"},
    {"remote": "/seedbox", "local": "C:\\Seed"},
]


@pytest.mark.parametrize(
    ("remote", "local"),
    [
        ("/downloads/Some Book", "/volume1/downloads/Some Book"),
        ("/downloads/books/Some Book/a.epub", "/mnt/books/Some Book/a.epub"),  # longest wins
        ("/downloads", "/volume1/downloads"),
        ("/downloadsX/a", "/downloadsX/a"),  # not a folder match
        ("d:\\torrents\\Book", "/data/torrents/Book"),  # Windows: any case
        ("/seedbox/Book/a.epub", "C:\\Seed\\Book\\a.epub"),
        ("/elsewhere/a", "/elsewhere/a"),
        (None, None),
    ],
)
def test_localize(remote, local):
    assert path_mappings.localize(remote, MAPS) == local


def test_no_mappings_change_nothing():
    job = DownloadJob(client_id="h", name="n", progress=1.0, state="seeding", content_path="/downloads/x", completed=True)
    assert path_mappings.localize_jobs([job]) == [job]


def test_jobs_are_mapped_from_the_setting():
    runtime_config.set_(path_mappings.KEY, json.dumps(MAPS))
    job = DownloadJob(client_id="h", name="n", progress=1.0, state="seeding", content_path="/downloads/x", completed=True)
    out = path_mappings.localize_jobs([job])
    assert out[0].content_path == "/volume1/downloads/x"
    assert job.content_path == "/downloads/x"  # copied, not changed


def test_bad_json_is_ignored():
    assert path_mappings.load("not json") == []
    assert path_mappings.load('[{"remote": "", "local": "/x"}, 3]') == []


def test_settings_api_round_trip():
    with TestClient(app) as c:
        r = c.put("/api/settings", json={"remote_path_mappings": [{"remote": "/dl", "local": "/data/dl"}]})
        assert r.status_code == 200
        assert r.json()["remote_path_mappings"] == [{"remote": "/dl", "local": "/data/dl"}]


async def test_the_watcher_imports_from_the_mapped_path(monkeypatch, tmp_path):
    from bindarr.services import queue_watcher

    runtime_config.set_(path_mappings.KEY, json.dumps([{"remote": "/client/dl", "local": str(tmp_path / "dl")}]))
    (tmp_path / "dl").mkdir()
    (tmp_path / "dl" / "book.epub").write_bytes(b"x" * 100)

    class Client:
        name = "qbittorrent"

        async def list(self, category=None):
            return [DownloadJob(client_id="a" * 40, name="book", progress=1.0, state="seeding", content_path="/client/dl/book.epub",
                                completed=True, size_bytes=100, category="bindarr")]

    seen = []
    monkeypatch.setattr(queue_watcher, "get_active_client", lambda: Client())
    monkeypatch.setattr(queue_watcher, "_landed", lambda job: seen.append(job.content_path) or False)

    async def no_care(*a, **kw):
        return {}

    monkeypatch.setattr(queue_watcher, "run_download_care", no_care, raising=False)
    await queue_watcher.poll_once()
    assert seen == [str(tmp_path / "dl" / "book.epub")]


# --- author monitor options ---------------------------------------------------

def _author_with_books(session):
    a = Author(name="A. Writer")
    session.add(a)
    session.flush()
    old = Book(title="Old", author_id=a.id, want_ebook=True, published_date=date(2000, 1, 1), monitored=True)
    soon = Book(title="Soon", author_id=a.id, want_ebook=True, published_date=date(2030, 1, 1), monitored=True)
    have = Book(title="Have", author_id=a.id, want_ebook=True, published_date=date(2010, 1, 1), monitored=True)
    session.add_all([old, soon, have])
    session.flush()
    session.add(Edition(book_id=have.id, format=MediaFormat.EBOOK, file_path="/lib/have.epub", quality="epub"))
    session.flush()
    return a, old, soon, have


@pytest.mark.parametrize(
    ("option", "expect", "author_on"),
    [
        ("all", (True, True, True), True),
        ("future", (False, True, False), True),
        ("missing", (True, True, False), True),
        ("none", (False, False, False), False),
    ],
)
def test_monitor_options_on_existing_books(option, expect, author_on):
    with SessionLocal() as s:
        a, old, soon, have = _author_with_books(s)
        author_monitor.apply(s, a, option, today=date(2026, 12, 27))
        s.commit()
        assert (old.monitored, soon.monitored, have.monitored) == expect
        assert a.monitored is author_on


async def test_discovery_follows_the_rule_for_new_books(monkeypatch):
    async def works(name):
        return [
            BookCandidate(title="Back Catalogue", authors=["A. Writer"], provider="test", foreign_id="1",
                          published_date="1999"),
            BookCandidate(title="Next Year", authors=["A. Writer"], provider="test", foreign_id="2",
                          published_date="2031-05-01"),
            BookCandidate(title="No Date", authors=["A. Writer"], provider="test", foreign_id="3"),
        ]

    monkeypatch.setattr(discovery, "find_author_works", works)
    monkeypatch.setattr(discovery.knobs, "library_languages", lambda: {"*"})
    with SessionLocal() as s:
        a = Author(name="A. Writer")
        s.add(a)
        s.flush()
        author_monitor.apply(s, a, "future", today=date(2026, 12, 27))
        s.commit()
        added = await discovery.refresh_author_books(s, a)
        got = {b.title: b.monitored for b in added}
    assert got == {"Back Catalogue": False, "Next Year": True, "No Date": False}


def test_monitor_api_and_add_book_with_an_option():
    with TestClient(app) as c:
        b = c.post("/api/ebooks", json={
            "title": "First", "authors": ["New Person"], "provider": "test", "foreign_id": "f1",
            "published_date": "2001", "author_monitor": "future",
        }).json()
        # The book asked for stays monitored even though it's old.
        assert b["monitored"] is True
        aid = b["author_id"]
        a = c.get(f"/api/authors/{aid}").json()
        assert a["monitored"] is True and a["monitor_option"] == "future"
        r = c.post(f"/api/authors/{aid}/monitor", json={"option": "none"})
        assert r.status_code == 200 and r.json()["monitor_option"] == "none"
        assert c.post(f"/api/authors/{aid}/monitor", json={"option": "bogus"}).status_code == 422


# --- Cutoff Unmet -------------------------------------------------------------

def test_cutoff_unmet_lists_files_below_the_cutoff():
    runtime_config.set_("quality_profile_ebook", json.dumps({
        "format_order": ["epub", "azw3", "mobi", "pdf"], "min_size_mb": 0, "max_size_mb": 100, "cutoff": "epub",
    }))
    with SessionLocal() as s:
        a = Author(name="Q")
        s.add(a)
        s.flush()
        low = Book(title="Low", author_id=a.id, want_ebook=True, monitored=True)
        good = Book(title="Good", author_id=a.id, want_ebook=True, monitored=True)
        off = Book(title="Off", author_id=a.id, want_ebook=True, monitored=False)
        s.add_all([low, good, off])
        s.flush()
        s.add_all([
            Edition(book_id=low.id, format=MediaFormat.EBOOK, file_path="/l/low.pdf", quality="pdf"),
            Edition(book_id=good.id, format=MediaFormat.EBOOK, file_path="/l/good.epub", quality="epub"),
            Edition(book_id=off.id, format=MediaFormat.EBOOK, file_path="/l/off.pdf", quality="pdf"),
        ])
        s.commit()
    with TestClient(app) as c:
        rows = c.get("/api/wanted/cutoff").json()
        assert [(r["book"]["title"], r["quality"], r["cutoff"]) for r in rows] == [("Low", "pdf", "epub")]
        assert c.get("/api/wanted/cutoff?formats=audiobook").json() == []
