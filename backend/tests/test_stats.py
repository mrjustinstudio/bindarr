"""GET /api/system/stats shape + correctness."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.main import app
from bindarr.models import (
    Author,
    Book,
    BookStatus,
    Edition,
    Grab,
    GrabStatus,
    MediaFormat,
    Series,
)


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def test_stats_empty_library():
    with TestClient(app) as c:
        r = c.get("/api/system/stats")
        assert r.status_code == 200
        body = r.json()
        assert body["totals"] == {
            "books": 0,
            "monitored_books": 0,
            "monitored_authors": 0,
            "monitored_series": 0,
        }
        assert all(v == 0 for v in body["status"].values())
        for kind in ["ebook", "audiobook", "comic", "magazine"]:
            assert body["formats"][kind] == {"wanted": 0, "have": 0, "size_bytes": 0}
        assert body["grabs"] == {"active": 0, "failed": 0, "imported_last_7d": 0}


def test_stats_counts_books_by_status_and_format():
    with SessionLocal() as session:
        author = Author(name="Dan Simmons", monitored=True)
        session.add(author)
        session.flush()

        # Book 1: ebook + audiobook wanted, ebook downloaded
        b1 = Book(
            title="Hyperion",
            author_id=author.id,
            monitored=True,
            status=BookStatus.WANTED,  # still wants audiobook
            want_ebook=True,
            want_audiobook=True,
        )
        session.add(b1)
        session.flush()
        session.add(
            Edition(book_id=b1.id, format=MediaFormat.EBOOK, file_path="/lib/h.epub")
        )

        # Book 2: comic, fully downloaded
        b2 = Book(
            title="Saga V1",
            author_id=author.id,
            monitored=True,
            status=BookStatus.DOWNLOADED,
            want_ebook=False,
            want_comic=True,
        )
        session.add(b2)
        session.flush()
        session.add(
            Edition(book_id=b2.id, format=MediaFormat.COMIC, file_path="/lib/saga.cbz")
        )

        # Book 3: unmonitored magazine wanted
        b3 = Book(
            title="NatGeo",
            author_id=author.id,
            monitored=False,
            status=BookStatus.WANTED,
            want_ebook=False,
            want_magazine=True,
        )
        session.add(b3)

        # A monitored series
        series = Series(name="Saga", author_id=author.id, monitored=True)
        session.add(series)

        # Grabs: one active, one failed, one imported recently
        session.flush()
        now = datetime.now()
        session.add(Grab(book_id=b1.id, release_title="x", info_hash="a" * 40, format=MediaFormat.AUDIOBOOK, status=GrabStatus.GRABBED))
        session.add(Grab(book_id=b1.id, release_title="y", info_hash="b" * 40, format=MediaFormat.EBOOK, status=GrabStatus.FAILED, error="boom"))
        session.add(Grab(
            book_id=b2.id,
            release_title="z",
            info_hash="c" * 40,
            format=MediaFormat.COMIC,
            status=GrabStatus.IMPORTED,
            imported_at=now - timedelta(days=2),
        ))
        session.add(Grab(
            book_id=b2.id,
            release_title="old",
            info_hash="d" * 40,
            format=MediaFormat.COMIC,
            status=GrabStatus.IMPORTED,
            imported_at=now - timedelta(days=30),  # outside the 7-day window
        ))
        session.commit()

    with TestClient(app) as c:
        r = c.get("/api/system/stats")
        body = r.json()

        assert body["totals"]["books"] == 3
        assert body["totals"]["monitored_books"] == 2
        assert body["totals"]["monitored_authors"] == 1
        assert body["totals"]["monitored_series"] == 1

        assert body["status"]["wanted"] == 2
        assert body["status"]["downloaded"] == 1
        assert body["status"]["downloading"] == 0

        assert body["formats"]["ebook"] == {"wanted": 1, "have": 1, "size_bytes": 0}
        assert body["formats"]["audiobook"] == {"wanted": 1, "have": 0, "size_bytes": 0}
        assert body["formats"]["comic"] == {"wanted": 1, "have": 1, "size_bytes": 0}
        assert body["formats"]["magazine"] == {"wanted": 1, "have": 0, "size_bytes": 0}

        assert body["grabs"]["active"] == 1
        assert body["grabs"]["failed"] == 1
        # Only the 2-day-old import counts; 30-day-old is outside the window.
        assert body["grabs"]["imported_last_7d"] == 1
