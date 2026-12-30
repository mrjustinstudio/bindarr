"""Edition.size_bytes stamping + library_size_bytes aggregation."""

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
from bindarr.services.import_pipeline import import_grab, measure_path
from bindarr.services.rescan import backfill_edition_sizes


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def test_measure_path_file(tmp_path):
    f = tmp_path / "x.epub"
    f.write_bytes(b"x" * 1234)
    assert measure_path(f) == 1234


def test_measure_path_directory_sums_recursively(tmp_path):
    d = tmp_path / "ab"
    d.mkdir()
    (d / "ch01.mp3").write_bytes(b"a" * 100)
    sub = d / "disc2"
    sub.mkdir()
    (sub / "ch02.mp3").write_bytes(b"b" * 50)
    assert measure_path(d) == 150


def test_measure_path_missing_returns_zero(tmp_path):
    assert measure_path(tmp_path / "nope") == 0


def test_ebook_import_stamps_size_bytes(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    download = tmp_path / "download"
    download.mkdir()
    src = download / "Hyperion.epub"
    src.write_bytes(b"x" * 4096)

    with SessionLocal() as session:
        author = Author(name="Dan Simmons")
        session.add(author)
        session.flush()
        book = Book(title="Hyperion", author_id=author.id)
        session.add(book)
        session.flush()
        grab = Grab(
            book_id=book.id,
            release_title="Hyperion",
            info_hash="ab" * 20,
            indexer="test",
            format=MediaFormat.EBOOK,
            status=GrabStatus.GRABBED,
        )
        session.add(grab)
        session.commit()
        gid, bid = grab.id, book.id

    with SessionLocal() as session:
        grab = session.get(Grab, gid)
        assert import_grab(session, grab, download) is True

    with SessionLocal() as session:
        edition = session.query(Edition).filter(Edition.book_id == bid).one()
        assert edition.size_bytes == 4096


def test_audiobook_import_stamps_total_tree_size(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    download = tmp_path / "Audiobook"
    download.mkdir()
    (download / "ch01.mp3").write_bytes(b"a" * 100)
    (download / "ch02.mp3").write_bytes(b"b" * 200)
    (download / "cover.jpg").write_bytes(b"c" * 50)

    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        book = Book(title="X", author_id=author.id, want_audiobook=True)
        session.add(book)
        session.flush()
        grab = Grab(
            book_id=book.id,
            release_title="X audiobook",
            info_hash="cd" * 20,
            indexer="test",
            format=MediaFormat.AUDIOBOOK,
            status=GrabStatus.GRABBED,
        )
        session.add(grab)
        session.commit()
        gid, bid = grab.id, book.id

    with SessionLocal() as session:
        grab = session.get(Grab, gid)
        assert import_grab(session, grab, download) is True

    with SessionLocal() as session:
        edition = session.query(Edition).filter(Edition.book_id == bid).one()
        assert edition.size_bytes == 350  # 100 + 200 + 50


def test_library_size_bytes_aggregates(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        book = Book(title="X", author_id=author.id)
        session.add(book)
        session.flush()
        # Two editions with file_path → counted; one with no file_path → excluded.
        session.add(
            Edition(book_id=book.id, format=MediaFormat.EBOOK, file_path="/a.epub", size_bytes=1000)
        )
        session.add(
            Edition(
                book_id=book.id,
                format=MediaFormat.AUDIOBOOK,
                file_path="/b/",
                size_bytes=2_000_000,
            )
        )
        # Pre-import edition row (file_path null) — excluded from sum.
        session.add(Edition(book_id=book.id, format=MediaFormat.COMIC, size_bytes=999))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        assert body["library_size_bytes"] == 1000 + 2_000_000
        # Per-format size: ebook (1000) and audiobook (2_000_000) were imported;
        # comic edition has null file_path so excluded; magazine has nothing.
        assert body["formats"]["ebook"]["size_bytes"] == 1000
        assert body["formats"]["audiobook"]["size_bytes"] == 2_000_000
        assert body["formats"]["comic"]["size_bytes"] == 0
        assert body["formats"]["magazine"]["size_bytes"] == 0


def test_ebook_import_stamps_download_client_from_grab(tmp_path, monkeypatch):
    """Edition.download_client gets copied from Grab.download_client at import."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    download = tmp_path / "download"
    download.mkdir()
    src = download / "Foo.epub"
    src.write_bytes(b"x" * 100)

    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        book = Book(title="X", author_id=author.id)
        session.add(book)
        session.flush()
        grab = Grab(
            book_id=book.id,
            release_title="X",
            info_hash="ef" * 20,
            indexer="test-indexer",
            download_client="qbittorrent",
            format=MediaFormat.EBOOK,
            status=GrabStatus.GRABBED,
        )
        session.add(grab)
        session.commit()
        gid, bid = grab.id, book.id

    with SessionLocal() as session:
        grab = session.get(Grab, gid)
        assert import_grab(session, grab, download) is True

    with SessionLocal() as session:
        edition = session.query(Edition).filter(Edition.book_id == bid).one()
        assert edition.download_client == "qbittorrent"


def test_download_clients_breakdown_groups_and_buckets_manual(tmp_path, monkeypatch):
    """Per-client row aggregates imported editions; null client → "manual"."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        b = Book(title="X", author_id=author.id)
        session.add(b)
        session.flush()
        # Two qbittorrent editions across formats — should fold to one row.
        session.add(Edition(book_id=b.id, format=MediaFormat.EBOOK, file_path="/a.epub", download_client="qbittorrent", size_bytes=1000))
        session.add(Edition(book_id=b.id, format=MediaFormat.AUDIOBOOK, file_path="/a/", download_client="qbittorrent", size_bytes=5_000_000))
        # One deluge edition (future client) — distinct row.
        b2 = Book(title="Y", author_id=author.id)
        session.add(b2)
        session.flush()
        session.add(Edition(book_id=b2.id, format=MediaFormat.EBOOK, file_path="/b.epub", download_client="deluge", size_bytes=2000))
        # Manual import (null client).
        b3 = Book(title="Z", author_id=author.id)
        session.add(b3)
        session.flush()
        session.add(Edition(book_id=b3.id, format=MediaFormat.COMIC, file_path="/c.cbz", download_client=None, size_bytes=500))
        # Pre-import row with file_path null but a client — must not appear.
        session.add(Edition(book_id=b.id, format=MediaFormat.MAGAZINE, download_client="ghost", size_bytes=999))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["download_clients"]
        assert len(rows) == 3
        assert [r["client"] for r in rows] == ["qbittorrent", "deluge", "manual"]
        by_client = {r["client"]: r for r in rows}
        assert by_client["qbittorrent"] == {"client": "qbittorrent", "count": 2, "size_bytes": 5_001_000}
        assert by_client["deluge"] == {"client": "deluge", "count": 1, "size_bytes": 2000}
        assert by_client["manual"] == {"client": "manual", "count": 1, "size_bytes": 500}


def test_quality_profiles_split_by_cutoff(tmp_path, monkeypatch):
    """Per-profile breakdown buckets editions into at-or-above-cutoff and
    below-cutoff via QualityProfile.is_below_cutoff. With no cutoff set,
    every edition lands in at-or-above. With an explicit cutoff, qualities
    strictly worse than the cutoff move to below."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    from bindarr.services.quality import QualityProfile, set_profile

    # Set an ebook profile with cutoff at "epub" — anything worse (mobi/azw3/pdf)
    # should fall into below_cutoff.
    set_profile("ebook", QualityProfile(
        format_order=["epub", "kepub", "mobi", "azw3", "azw", "pdf"],
        min_size_mb=0.0,
        max_size_mb=200.0,
        cutoff="epub",
    ))
    # Audiobook profile with no cutoff — every edition stays at-or-above.
    set_profile("audiobook", QualityProfile(
        format_order=["m4b", "flac", "mp3", "opus", "ogg", "aac", "m4a"],
        min_size_mb=5.0,
        max_size_mb=4000.0,
        cutoff=None,
    ))

    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        # Three ebooks at varying qualities.
        for i, q, sz in [(1, "epub", 1000), (2, "mobi", 2000), (3, "pdf", 4000)]:
            b = Book(title=f"E{i}", author_id=author.id)
            session.add(b)
            session.flush()
            session.add(Edition(book_id=b.id, format=MediaFormat.EBOOK,
                                file_path=f"/e{i}", quality=q, size_bytes=sz))
        # One audiobook (no cutoff configured).
        b = Book(title="A1", author_id=author.id)
        session.add(b)
        session.flush()
        session.add(Edition(book_id=b.id, format=MediaFormat.AUDIOBOOK,
                            file_path="/a", quality="mp3", size_bytes=5000))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["quality_profiles"]
        assert [r["format"] for r in rows] == ["ebook", "audiobook", "comic", "magazine", "manga"]
        by_fmt = {r["format"]: r for r in rows}

        # eBook: cutoff="epub". One epub at-or-above (1000), two below (mobi+pdf = 6000).
        e = by_fmt["ebook"]
        assert e["cutoff"] == "epub"
        assert e["at_or_above"] == {"count": 1, "size_bytes": 1000}
        assert e["below"] == {"count": 2, "size_bytes": 6000}

        # Audiobook: no cutoff. Single edition lands in at-or-above.
        a = by_fmt["audiobook"]
        assert a["cutoff"] is None
        assert a["at_or_above"] == {"count": 1, "size_bytes": 5000}
        assert a["below"] == {"count": 0, "size_bytes": 0}

        # Comic / magazine: no editions, both buckets zero.
        for kind in ("comic", "magazine"):
            assert by_fmt[kind]["at_or_above"] == {"count": 0, "size_bytes": 0}
            assert by_fmt[kind]["below"] == {"count": 0, "size_bytes": 0}


def test_time_periods_bucket_by_download_age(tmp_path, monkeypatch):
    """Per-time-period row sums imported editions into disjoint age windows.
    Buckets are fixed in chronological order, hidden ones still present, and
    individual sums add up to library_size_bytes (no overlap, no gap)."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    now = datetime.now()
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        # One book per bucket so the schema's one-edition-per-(book,format)
        # invariant doesn't collide.
        books = [Book(title=f"B{i}", author_id=author.id) for i in range(6)]
        session.add_all(books)
        session.flush()
        # Each edition uses a distinct format so all six can coexist for
        # different books — which they do here, but be explicit anyway.
        session.add(Edition(book_id=books[0].id, format=MediaFormat.EBOOK,
                            file_path="/0.epub", size_bytes=100,
                            downloaded_at=now - timedelta(days=2)))
        session.add(Edition(book_id=books[1].id, format=MediaFormat.EBOOK,
                            file_path="/1.epub", size_bytes=200,
                            downloaded_at=now - timedelta(days=20)))
        session.add(Edition(book_id=books[2].id, format=MediaFormat.EBOOK,
                            file_path="/2.epub", size_bytes=400,
                            downloaded_at=now - timedelta(days=60)))
        session.add(Edition(book_id=books[3].id, format=MediaFormat.EBOOK,
                            file_path="/3.epub", size_bytes=800,
                            downloaded_at=now - timedelta(days=200)))
        session.add(Edition(book_id=books[4].id, format=MediaFormat.EBOOK,
                            file_path="/4.epub", size_bytes=1600,
                            downloaded_at=now - timedelta(days=500)))
        session.add(Edition(book_id=books[5].id, format=MediaFormat.EBOOK,
                            file_path="/5.epub", size_bytes=3200,
                            downloaded_at=None))
        # Pre-import row (file_path null) — must not appear in any bucket.
        b6 = Book(title="B6", author_id=author.id)
        session.add(b6)
        session.flush()
        session.add(Edition(book_id=b6.id, format=MediaFormat.EBOOK, size_bytes=999,
                            downloaded_at=now - timedelta(days=1)))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["time_periods"]
        assert [r["period"] for r in rows] == [
            "last_7d", "8_to_30d", "31_to_90d", "91_to_365d", "older", "never",
        ]
        by_period = {r["period"]: r for r in rows}
        assert by_period["last_7d"] == {"period": "last_7d", "count": 1, "size_bytes": 100}
        assert by_period["8_to_30d"] == {"period": "8_to_30d", "count": 1, "size_bytes": 200}
        assert by_period["31_to_90d"] == {"period": "31_to_90d", "count": 1, "size_bytes": 400}
        assert by_period["91_to_365d"] == {"period": "91_to_365d", "count": 1, "size_bytes": 800}
        assert by_period["older"] == {"period": "older", "count": 1, "size_bytes": 1600}
        assert by_period["never"] == {"period": "never", "count": 1, "size_bytes": 3200}
        # Disjoint buckets must sum to library_size_bytes.
        assert sum(r["size_bytes"] for r in rows) == body["library_size_bytes"]


def test_grab_statuses_breakdown_counts_and_imported_size(tmp_path, monkeypatch):
    """Per-grab-status row reports count for every status and size_bytes for
    IMPORTED only. Multiple IMPORTED grabs against the same (book, format) —
    classic upgrade history — must not double-count the Edition's size."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        b1 = Book(title="X", author_id=author.id)
        b2 = Book(title="Y", author_id=author.id)
        session.add_all([b1, b2])
        session.flush()
        # b1: imported edition, with two IMPORTED grabs in history (upgrade).
        session.add(Edition(book_id=b1.id, format=MediaFormat.EBOOK, file_path="/x.epub", size_bytes=2000))
        session.add(Grab(book_id=b1.id, release_title="x v1", info_hash="11" * 20, format=MediaFormat.EBOOK, status=GrabStatus.IMPORTED))
        session.add(Grab(book_id=b1.id, release_title="x v2", info_hash="12" * 20, format=MediaFormat.EBOOK, status=GrabStatus.IMPORTED))
        # b2: imported edition with one grab.
        session.add(Edition(book_id=b2.id, format=MediaFormat.AUDIOBOOK, file_path="/y/", size_bytes=5000))
        session.add(Grab(book_id=b2.id, release_title="y", info_hash="22" * 20, format=MediaFormat.AUDIOBOOK, status=GrabStatus.IMPORTED))
        # Active in-flight grabs across statuses — should count, no size.
        session.add(Grab(book_id=b1.id, release_title="g", info_hash="33" * 20, format=MediaFormat.AUDIOBOOK, status=GrabStatus.GRABBED))
        session.add(Grab(book_id=b2.id, release_title="i", info_hash="44" * 20, format=MediaFormat.EBOOK, status=GrabStatus.IMPORTING))
        session.add(Grab(book_id=b1.id, release_title="f1", info_hash="55" * 20, format=MediaFormat.COMIC, status=GrabStatus.FAILED, error="x"))
        session.add(Grab(book_id=b2.id, release_title="f2", info_hash="66" * 20, format=MediaFormat.COMIC, status=GrabStatus.FAILED, error="y"))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["grab_statuses"]
        assert [r["status"] for r in rows] == ["grabbed", "importing", "imported", "failed"]
        by_status = {r["status"]: r for r in rows}
        assert by_status["grabbed"] == {"status": "grabbed", "count": 1, "size_bytes": 0}
        assert by_status["importing"] == {"status": "importing", "count": 1, "size_bytes": 0}
        # Three IMPORTED grabs (two for b1, one for b2), but only two distinct
        # editions — size should be 2000 + 5000 = 7000, not double-counted.
        assert by_status["imported"] == {"status": "imported", "count": 3, "size_bytes": 7000}
        assert by_status["failed"] == {"status": "failed", "count": 2, "size_bytes": 0}


def test_statuses_breakdown_covers_all_book_statuses(tmp_path, monkeypatch):
    """Per-status row aggregates imported editions by Book.status. All four
    BookStatus values appear in fixed enum order even when their count is 0,
    so the frontend can stably index into the array."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        b_dl = Book(title="DL", author_id=author.id, status=BookStatus.DOWNLOADED)
        b_miss = Book(title="MISS", author_id=author.id, status=BookStatus.MISSING)
        b_dling = Book(title="DLING", author_id=author.id, status=BookStatus.DOWNLOADING)
        # No book in WANTED with content — that bucket should be 0 but present.
        session.add_all([b_dl, b_miss, b_dling])
        session.flush()
        session.add(Edition(book_id=b_dl.id, format=MediaFormat.EBOOK, file_path="/dl.epub", size_bytes=4000))
        session.add(Edition(book_id=b_miss.id, format=MediaFormat.EBOOK, file_path="/m.epub", size_bytes=1500))
        session.add(Edition(book_id=b_dling.id, format=MediaFormat.EBOOK, file_path="/dling.epub", size_bytes=200))
        # Pre-import row on a downloaded book — must not appear.
        session.add(Edition(book_id=b_dl.id, format=MediaFormat.AUDIOBOOK, size_bytes=999))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["statuses"]
        assert [r["status"] for r in rows] == ["wanted", "downloading", "downloaded", "missing"]
        by_status = {r["status"]: r for r in rows}
        assert by_status["wanted"] == {"status": "wanted", "count": 0, "size_bytes": 0}
        assert by_status["downloading"] == {"status": "downloading", "count": 1, "size_bytes": 200}
        assert by_status["downloaded"] == {"status": "downloaded", "count": 1, "size_bytes": 4000}
        assert by_status["missing"] == {"status": "missing", "count": 1, "size_bytes": 1500}


def test_days_daily_timeline_chronological(tmp_path, monkeypatch):
    """Per-day row aggregates imported editions by YYYY-MM-DD of
    Edition.downloaded_at. Variable-length, sorted chronologically
    with unknown last. Multiple imports same day fold; midnight
    boundary at the start of the next day stays distinct."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    from datetime import datetime as _datetime
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        cases = [
            ("D1A", _datetime(2024, 3, 4, 8, 0, 0), 100),    # 2024-03-04
            ("D1B", _datetime(2024, 3, 4, 23, 59, 0), 200),  # 2024-03-04 — folds
            ("D2", _datetime(2024, 3, 5, 0, 0, 0), 400),     # 2024-03-05 (boundary)
            ("D3", _datetime(2023, 12, 31, 12, 0, 0), 800),  # 2023-12-31 (year-prior)
            ("UNK", None, 50),
        ]
        for i, (title, ts, sz) in enumerate(cases):
            book = Book(title=f"{title}{i}", author_id=author.id)
            session.add(book)
            session.flush()
            session.add(Edition(book_id=book.id, format=MediaFormat.EBOOK,
                                file_path=f"/{title}{i}.epub", size_bytes=sz,
                                downloaded_at=ts))
        # Pre-import row — must not appear.
        b_extra = Book(title="X", author_id=author.id)
        session.add(b_extra)
        session.flush()
        session.add(Edition(book_id=b_extra.id, format=MediaFormat.AUDIOBOOK, size_bytes=999,
                            downloaded_at=_datetime(2024, 3, 4, 12, 0, 0)))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["days"]
        assert [r["day"] for r in rows] == [
            "2023-12-31", "2024-03-04", "2024-03-05", None,
        ]
        by_d = {r["day"]: r for r in rows}
        # Same-day fold: 100 + 200 = 300.
        assert by_d["2024-03-04"] == {"day": "2024-03-04", "count": 2, "size_bytes": 300}
        # Midnight is the start of the next day — must NOT fold with the prior day.
        assert by_d["2024-03-05"] == {"day": "2024-03-05", "count": 1, "size_bytes": 400}
        assert by_d["2023-12-31"] == {"day": "2023-12-31", "count": 1, "size_bytes": 800}
        assert by_d[None] == {"day": None, "count": 1, "size_bytes": 50}
        # Disjoint buckets must sum to library_size_bytes.
        assert sum(r["size_bytes"] for r in rows) == body["library_size_bytes"]


def test_year_weeks_keep_cross_year_weeks_distinct(tmp_path, monkeypatch):
    """Per-year-week row aggregates by YYYY-WW (no cross-year fold —
    distinct from weeks_of_year). Cross-year same-week imports stay as
    separate rows; same-year-same-week fold together. Chronological with
    unknown last."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    from datetime import datetime as _datetime
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        # 2024-03-04 is Mon of week 10 (%W). 2023-03-06 is also week 10
        # but in a different year — must NOT fold here. 2024-03-05 is
        # the same week as 2024-03-04 — must fold.
        cases = [
            ("Y23W10", _datetime(2023, 3, 6, 12, 0, 0), 200),
            ("Y24W10A", _datetime(2024, 3, 4, 12, 0, 0), 400),
            ("Y24W10B", _datetime(2024, 3, 5, 12, 0, 0), 100),  # folds with Y24W10A
            ("Y24W30", _datetime(2024, 7, 22, 12, 0, 0), 1600),
            ("UNK", None, 50),
        ]
        for i, (title, ts, sz) in enumerate(cases):
            book = Book(title=f"{title}{i}", author_id=author.id)
            session.add(book)
            session.flush()
            session.add(Edition(book_id=book.id, format=MediaFormat.EBOOK,
                                file_path=f"/{title}{i}.epub", size_bytes=sz,
                                downloaded_at=ts))
        # Pre-import row — must not appear.
        b_extra = Book(title="X", author_id=author.id)
        session.add(b_extra)
        session.flush()
        session.add(Edition(book_id=b_extra.id, format=MediaFormat.AUDIOBOOK, size_bytes=999,
                            downloaded_at=_datetime(2024, 5, 1, 9, 0, 0)))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["year_weeks"]
        # Expected: 2023 week 10, 2024 week 10 (folded), 2024 week 30, unknown.
        # Three distinct year-weeks plus unknown — cross-year stays separate.
        assert len(rows) == 4
        keys = [r["year_week"] for r in rows]
        assert keys[-1] is None
        non_null = keys[:-1]
        assert non_null == sorted(non_null)
        assert len(set(non_null)) == 3
        # Find the 2024 week 10 row (count=2, size=500 — same-year fold).
        same_year_fold = next(r for r in rows if r["count"] == 2)
        assert same_year_fold["size_bytes"] == 500
        # The other 2024 week and the 2023 week each have count=1.
        single_count_rows = [r for r in rows if r["count"] == 1 and r["year_week"] is not None]
        assert len(single_count_rows) == 2
        assert {r["size_bytes"] for r in single_count_rows} == {200, 1600}
        # Unknown row carries the null-downloaded_at fixture.
        assert rows[-1] == {"year_week": None, "count": 1, "size_bytes": 50}
        # Disjoint buckets must sum to library_size_bytes.
        assert sum(r["size_bytes"] for r in rows) == body["library_size_bytes"]


def test_halves_aggregate_year_months_into_year_halves(tmp_path, monkeypatch):
    """Per-half-year row aggregates imported editions by year-half. Months 1-6
    → H1, 7-12 → H2. Boundary tested: June (6) lands in H1, July (7) in H2."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    from datetime import datetime as _datetime
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        cases = [
            # 2023-H1: Jan + Jun (boundary 6 → H1).
            ("23H1A", _datetime(2023, 1, 5, 12, 0, 0), 100),
            ("23H1B", _datetime(2023, 6, 30, 12, 0, 0), 200),
            # 2023-H2: Jul (boundary 7 → H2).
            ("23H2", _datetime(2023, 7, 1, 12, 0, 0), 800),
            # 2024-H2: Dec.
            ("24H2", _datetime(2024, 12, 31, 23, 59, 0), 4000),
            ("UNK", None, 50),
        ]
        for i, (title, ts, sz) in enumerate(cases):
            book = Book(title=f"{title}{i}", author_id=author.id)
            session.add(book)
            session.flush()
            session.add(Edition(book_id=book.id, format=MediaFormat.EBOOK,
                                file_path=f"/{title}{i}.epub", size_bytes=sz,
                                downloaded_at=ts))
        # Pre-import row — must not appear.
        b_extra = Book(title="X", author_id=author.id)
        session.add(b_extra)
        session.flush()
        session.add(Edition(book_id=b_extra.id, format=MediaFormat.AUDIOBOOK, size_bytes=999,
                            downloaded_at=_datetime(2024, 4, 1, 9, 0, 0)))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["halves"]
        assert [r["half"] for r in rows] == ["2023-H1", "2023-H2", "2024-H2", None]
        by_h = {r["half"]: r for r in rows}
        # 2023-H1: Jan + Jun (boundary) = 100 + 200 = 300.
        assert by_h["2023-H1"] == {"half": "2023-H1", "count": 2, "size_bytes": 300}
        # 2023-H2: Jul (boundary).
        assert by_h["2023-H2"] == {"half": "2023-H2", "count": 1, "size_bytes": 800}
        assert by_h["2024-H2"] == {"half": "2024-H2", "count": 1, "size_bytes": 4000}
        assert by_h[None] == {"half": None, "count": 1, "size_bytes": 50}
        # Disjoint buckets must sum to library_size_bytes.
        assert sum(r["size_bytes"] for r in rows) == body["library_size_bytes"]


def test_quarters_aggregate_year_months_into_year_quarters(tmp_path, monkeypatch):
    """Per-quarter row aggregates imported editions by year-quarter of
    Edition.downloaded_at (2024-Q1 etc.). Months 1-3 → Q1, 4-6 → Q2,
    7-9 → Q3, 10-12 → Q4. Variable-length, chronological, unknown last."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    from datetime import datetime as _datetime
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        cases = [
            # 2023-Q1: Jan + Mar — Q1 fold across two months.
            ("Q1A", _datetime(2023, 1, 5, 12, 0, 0), 100),
            ("Q1B", _datetime(2023, 3, 31, 12, 0, 0), 200),
            # 2024-Q2: April only.
            ("Q2", _datetime(2024, 4, 1, 12, 0, 0), 400),
            # 2024-Q4 boundary: October (month 10 → Q4).
            ("Q4_LO", _datetime(2024, 10, 1, 12, 0, 0), 800),
            # 2024-Q4 upper: December.
            ("Q4_HI", _datetime(2024, 12, 31, 23, 59, 0), 1600),
            ("UNK", None, 50),
        ]
        for i, (title, ts, sz) in enumerate(cases):
            book = Book(title=f"{title}{i}", author_id=author.id)
            session.add(book)
            session.flush()
            session.add(Edition(book_id=book.id, format=MediaFormat.EBOOK,
                                file_path=f"/{title}{i}.epub", size_bytes=sz,
                                downloaded_at=ts))
        # Pre-import row — must not appear.
        b_extra = Book(title="X", author_id=author.id)
        session.add(b_extra)
        session.flush()
        session.add(Edition(book_id=b_extra.id, format=MediaFormat.AUDIOBOOK, size_bytes=999,
                            downloaded_at=_datetime(2024, 7, 1, 9, 0, 0)))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["quarters"]
        assert [r["quarter"] for r in rows] == ["2023-Q1", "2024-Q2", "2024-Q4", None]
        by_q = {r["quarter"]: r for r in rows}
        # 2023-Q1: Jan + Mar fold = 100 + 200 = 300.
        assert by_q["2023-Q1"] == {"quarter": "2023-Q1", "count": 2, "size_bytes": 300}
        assert by_q["2024-Q2"] == {"quarter": "2024-Q2", "count": 1, "size_bytes": 400}
        # 2024-Q4: Oct boundary + Dec = 800 + 1600 = 2400.
        assert by_q["2024-Q4"] == {"quarter": "2024-Q4", "count": 2, "size_bytes": 2400}
        assert by_q[None] == {"quarter": None, "count": 1, "size_bytes": 50}
        # Disjoint buckets must sum to library_size_bytes.
        assert sum(r["size_bytes"] for r in rows) == body["library_size_bytes"]


def test_years_variable_length_chronological(tmp_path, monkeypatch):
    """Per-year row aggregates imported editions by year of
    Edition.downloaded_at. Variable-length, sorted chronologically with
    unknown last. Editions in the same calendar year fold together."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    from datetime import datetime as _datetime
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        cases = [
            ("Y23A", _datetime(2023, 1, 5, 12, 0, 0), 1000),
            ("Y23B", _datetime(2023, 11, 30, 12, 0, 0), 500),
            ("Y24", _datetime(2024, 6, 1, 12, 0, 0), 4000),
            ("Y22", _datetime(2022, 12, 31, 23, 59, 0), 200),
            ("UNK", None, 50),
        ]
        for i, (title, ts, sz) in enumerate(cases):
            book = Book(title=f"{title}{i}", author_id=author.id)
            session.add(book)
            session.flush()
            session.add(Edition(book_id=book.id, format=MediaFormat.EBOOK,
                                file_path=f"/{title}{i}.epub", size_bytes=sz,
                                downloaded_at=ts))
        # Pre-import row — must not appear.
        b_extra = Book(title="X", author_id=author.id)
        session.add(b_extra)
        session.flush()
        session.add(Edition(book_id=b_extra.id, format=MediaFormat.AUDIOBOOK, size_bytes=999,
                            downloaded_at=_datetime(2024, 5, 1, 9, 0, 0)))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["years"]
        assert [r["year"] for r in rows] == [2022, 2023, 2024, None]
        by_y = {r["year"]: r for r in rows}
        # 2023 folds: 1000 + 500 = 1500.
        assert by_y[2023] == {"year": 2023, "count": 2, "size_bytes": 1500}
        assert by_y[2022] == {"year": 2022, "count": 1, "size_bytes": 200}
        assert by_y[2024] == {"year": 2024, "count": 1, "size_bytes": 4000}
        assert by_y[None] == {"year": None, "count": 1, "size_bytes": 50}
        # Disjoint buckets must sum to library_size_bytes.
        assert sum(r["size_bytes"] for r in rows) == body["library_size_bytes"]


def test_year_months_variable_length_chronological(tmp_path, monkeypatch):
    """Per-year-month row aggregates imported editions by YYYY-MM of
    Edition.downloaded_at. Variable-length: only year-months with content
    surface. Distinct from month_of_year — March 2024 and March 2023 stay
    as separate rows here."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    from datetime import datetime as _datetime
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        cases = [
            ("MAR23", _datetime(2023, 3, 31, 12, 0, 0), 200),
            ("JAN24", _datetime(2024, 1, 5, 12, 0, 0), 1000),
            ("MAR24A", _datetime(2024, 3, 1, 12, 0, 0), 400),
            ("MAR24B", _datetime(2024, 3, 28, 12, 0, 0), 100),  # folds with MAR24A
            ("DEC24", _datetime(2024, 12, 31, 23, 59, 0), 4000),
            ("UNK", None, 50),
        ]
        for i, (title, ts, sz) in enumerate(cases):
            book = Book(title=f"{title}{i}", author_id=author.id)
            session.add(book)
            session.flush()
            session.add(Edition(book_id=book.id, format=MediaFormat.EBOOK,
                                file_path=f"/{title}{i}.epub", size_bytes=sz,
                                downloaded_at=ts))
        # Pre-import row — must not appear.
        b_extra = Book(title="X", author_id=author.id)
        session.add(b_extra)
        session.flush()
        session.add(Edition(book_id=b_extra.id, format=MediaFormat.AUDIOBOOK, size_bytes=999,
                            downloaded_at=_datetime(2024, 6, 1, 9, 0, 0)))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["year_months"]
        # Chronological with unknown last. Mar 2023 / Jan 2024 / Mar 2024 / Dec 2024.
        assert [r["year_month"] for r in rows] == [
            "2023-03", "2024-01", "2024-03", "2024-12", None,
        ]
        by_ym = {r["year_month"]: r for r in rows}
        assert by_ym["2023-03"] == {"year_month": "2023-03", "count": 1, "size_bytes": 200}
        assert by_ym["2024-01"] == {"year_month": "2024-01", "count": 1, "size_bytes": 1000}
        # March 2024: two editions fold together → count=2, size=500.
        assert by_ym["2024-03"] == {"year_month": "2024-03", "count": 2, "size_bytes": 500}
        assert by_ym["2024-12"] == {"year_month": "2024-12", "count": 1, "size_bytes": 4000}
        # Unknown holds the null-downloaded_at row.
        assert by_ym[None] == {"year_month": None, "count": 1, "size_bytes": 50}
        # Disjoint buckets must sum to library_size_bytes.
        assert sum(r["size_bytes"] for r in rows) == body["library_size_bytes"]


def test_weeks_of_year_variable_length_chronological(tmp_path, monkeypatch):
    """Per-week-of-year row aggregates imported editions by ISO-ish week of
    Edition.downloaded_at. Variable-length: only weeks with content surface,
    sorted by week number, with unknown last. Cross-year same-week imports
    fold together."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    from datetime import datetime as _datetime
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        # SQLite %W with Monday-as-first-day: 2024-01-08 is week 02,
        # 2024-03-04 is week 10, 2023-03-06 is also week 10. Across-year
        # week-10 entries should fold.
        cases = [
            ("W02", _datetime(2024, 1, 8, 12, 0, 0), 100),     # week 02
            ("W10A", _datetime(2024, 3, 4, 12, 0, 0), 200),    # week 10
            ("W10B", _datetime(2023, 3, 6, 12, 0, 0), 300),    # week 10 (different year)
            ("W30", _datetime(2024, 7, 22, 12, 0, 0), 400),    # week ~30
            ("UNK", None, 50),
        ]
        for i, (title, ts, sz) in enumerate(cases):
            book = Book(title=f"{title}{i}", author_id=author.id)
            session.add(book)
            session.flush()
            session.add(Edition(book_id=book.id, format=MediaFormat.EBOOK,
                                file_path=f"/{title}{i}.epub", size_bytes=sz,
                                downloaded_at=ts))
        # Pre-import row — must not appear in any bucket.
        b_extra = Book(title="X", author_id=author.id)
        session.add(b_extra)
        session.flush()
        session.add(Edition(book_id=b_extra.id, format=MediaFormat.AUDIOBOOK, size_bytes=999,
                            downloaded_at=_datetime(2024, 5, 5, 9, 0, 0)))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["weeks_of_year"]
        # Variable-length: only weeks with content + an unknown row at end.
        # We don't pin exact week numbers across SQLite versions but verify:
        #   - every non-null week is unique and ordered
        #   - the unknown row is last
        weeks = [r["week"] for r in rows]
        assert weeks[-1] is None  # unknown last
        non_null = weeks[:-1]
        assert all(isinstance(w, int) for w in non_null)
        assert non_null == sorted(non_null)
        assert len(set(non_null)) == len(non_null)  # no duplicate week rows
        # Total non-null editions across the breakdown: 4 imported (W02, two W10s, W30).
        # Two of them collapsed into one week-10 row (count=2), so 3 non-null rows.
        assert len(non_null) == 3
        # Week-10 row must have count 2 and combined size 500.
        week10 = next(r for r in rows if r["count"] == 2)
        assert week10["size_bytes"] == 500
        # Unknown row holds the null-downloaded_at fixture.
        assert rows[-1] == {"week": None, "count": 1, "size_bytes": 50}
        # Disjoint buckets must sum to library_size_bytes.
        assert sum(r["size_bytes"] for r in rows) == body["library_size_bytes"]


def test_month_of_year_buckets_jan_through_dec(tmp_path, monkeypatch):
    """Per-month-of-year row aggregates imported editions by month of
    Edition.downloaded_at. Thirteen fixed rows (1..12 plus unknown).
    Calendar order is fixed regardless of which months are populated."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    from datetime import datetime as _datetime
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        cases = [
            ("JAN", _datetime(2024, 1, 15, 12, 0, 0), 1000),
            ("MAR1", _datetime(2024, 3, 1, 12, 0, 0), 200),
            ("MAR2", _datetime(2023, 3, 31, 12, 0, 0), 300),  # different year, same month — folds
            ("DEC", _datetime(2024, 12, 31, 23, 59, 0), 4000),
            ("UNK", None, 50),
        ]
        for i, (title, ts, sz) in enumerate(cases):
            book = Book(title=f"{title}{i}", author_id=author.id)
            session.add(book)
            session.flush()
            session.add(Edition(book_id=book.id, format=MediaFormat.EBOOK,
                                file_path=f"/{title}{i}.epub", size_bytes=sz,
                                downloaded_at=ts))
        # Pre-import row — must not appear.
        b_extra = Book(title="X", author_id=author.id)
        session.add(b_extra)
        session.flush()
        session.add(Edition(book_id=b_extra.id, format=MediaFormat.AUDIOBOOK, size_bytes=999,
                            downloaded_at=_datetime(2024, 6, 1, 9, 0, 0)))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["month_of_year"]
        assert len(rows) == 13  # 12 months + unknown
        assert [r["month"] for r in rows] == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, None]
        by_m = {r["month"]: r for r in rows}
        # January populated.
        assert by_m[1] == {"month": 1, "count": 1, "size_bytes": 1000}
        # March: cross-year fold (Mar 2024 + Mar 2023) = 200 + 300 = 500.
        assert by_m[3] == {"month": 3, "count": 2, "size_bytes": 500}
        # December populated.
        assert by_m[12] == {"month": 12, "count": 1, "size_bytes": 4000}
        # February through November stay zero — empty rows still present.
        for empty_month in (2, 4, 5, 6, 7, 8, 9, 10, 11):
            assert by_m[empty_month] == {"month": empty_month, "count": 0, "size_bytes": 0}
        # Unknown holds the null-downloaded_at row.
        assert by_m[None] == {"month": None, "count": 1, "size_bytes": 50}
        # Disjoint buckets must sum to library_size_bytes.
        assert sum(r["size_bytes"] for r in rows) == body["library_size_bytes"]


def test_day_of_week_buckets_in_iso_order(tmp_path, monkeypatch):
    """Per-day-of-week row aggregates imported editions by weekday of
    Edition.downloaded_at. Eight fixed buckets in ISO Monday-first order:
    mon..sun, then unknown. SQLite returns 0=Sun..6=Sat — verify the map
    correctly translates that to ISO semantics."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    from datetime import datetime as _datetime
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        # 2024-01-01 was a Monday. Run 7 sequential days to hit each bucket.
        cases = [
            ("MON", _datetime(2024, 1, 1, 12, 0, 0), 100),    # Mon
            ("TUE", _datetime(2024, 1, 2, 12, 0, 0), 200),    # Tue
            ("WED", _datetime(2024, 1, 3, 12, 0, 0), 400),    # Wed
            ("THU", _datetime(2024, 1, 4, 12, 0, 0), 800),    # Thu
            ("FRI", _datetime(2024, 1, 5, 12, 0, 0), 1600),   # Fri
            ("SAT", _datetime(2024, 1, 6, 12, 0, 0), 3200),   # Sat (SQLite %w = 6)
            ("SUN", _datetime(2024, 1, 7, 12, 0, 0), 6400),   # Sun (SQLite %w = 0)
            ("MON2", _datetime(2024, 1, 8, 12, 0, 0), 50),    # Mon — folds with MON
            ("UNK", None, 25),                                 # unknown
        ]
        for i, (title, ts, sz) in enumerate(cases):
            book = Book(title=f"{title}{i}", author_id=author.id)
            session.add(book)
            session.flush()
            session.add(Edition(book_id=book.id, format=MediaFormat.EBOOK,
                                file_path=f"/{title}{i}.epub", size_bytes=sz,
                                downloaded_at=ts))
        # Pre-import row — must not appear.
        b_extra = Book(title="X", author_id=author.id)
        session.add(b_extra)
        session.flush()
        session.add(Edition(book_id=b_extra.id, format=MediaFormat.AUDIOBOOK, size_bytes=999,
                            downloaded_at=_datetime(2024, 1, 4, 9, 0, 0)))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["day_of_week"]
        assert [r["day"] for r in rows] == [
            "mon", "tue", "wed", "thu", "fri", "sat", "sun", "unknown",
        ]
        by_d = {r["day"]: r for r in rows}
        # Mondays fold: 100 + 50 = 150.
        assert by_d["mon"] == {"day": "mon", "count": 2, "size_bytes": 150}
        assert by_d["tue"] == {"day": "tue", "count": 1, "size_bytes": 200}
        assert by_d["wed"] == {"day": "wed", "count": 1, "size_bytes": 400}
        assert by_d["thu"] == {"day": "thu", "count": 1, "size_bytes": 800}
        assert by_d["fri"] == {"day": "fri", "count": 1, "size_bytes": 1600}
        # Saturday — SQLite returns "6", must map to "sat", not get lost.
        assert by_d["sat"] == {"day": "sat", "count": 1, "size_bytes": 3200}
        # Sunday — SQLite returns "0", must map to "sun", not "unknown".
        assert by_d["sun"] == {"day": "sun", "count": 1, "size_bytes": 6400}
        assert by_d["unknown"] == {"day": "unknown", "count": 1, "size_bytes": 25}
        # Disjoint buckets must sum to library_size_bytes.
        assert sum(r["size_bytes"] for r in rows) == body["library_size_bytes"]


def test_seconds_of_minute_61_rows_in_clock_order(tmp_path, monkeypatch):
    """Per-second-of-minute row aggregates by exact second 0..59 plus unknown.
    61 fixed rows. Imports across different minutes/hours/days at the same
    second-of-minute fold together (recurring view)."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    from datetime import datetime as _datetime
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        cases = [
            ("S00_A", _datetime(2024, 1, 1, 3, 0, 0), 100),     # second 0
            ("S00_B", _datetime(2024, 3, 5, 17, 30, 0), 200),   # second 0 — folds
            ("S30", _datetime(2024, 1, 1, 9, 15, 30), 800),     # second 30
            ("S59", _datetime(2024, 1, 1, 23, 59, 59), 1600),   # second 59 (boundary)
            ("UNK", None, 50),
        ]
        for i, (title, ts, sz) in enumerate(cases):
            book = Book(title=f"{title}{i}", author_id=author.id)
            session.add(book)
            session.flush()
            session.add(Edition(book_id=book.id, format=MediaFormat.EBOOK,
                                file_path=f"/{title}{i}.epub", size_bytes=sz,
                                downloaded_at=ts))
        # Pre-import row — must not appear.
        b_extra = Book(title="X", author_id=author.id)
        session.add(b_extra)
        session.flush()
        session.add(Edition(book_id=b_extra.id, format=MediaFormat.AUDIOBOOK, size_bytes=999,
                            downloaded_at=_datetime(2024, 1, 1, 5, 0, 0)))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["seconds_of_minute"]
        assert len(rows) == 61
        assert [r["second"] for r in rows] == list(range(60)) + [None]
        by_s = {r["second"]: r for r in rows}
        # Cross-minute fold at second=0: 100 + 200 = 300, count=2.
        assert by_s[0] == {"second": 0, "count": 2, "size_bytes": 300}
        assert by_s[30] == {"second": 30, "count": 1, "size_bytes": 800}
        assert by_s[59] == {"second": 59, "count": 1, "size_bytes": 1600}
        assert by_s[None] == {"second": None, "count": 1, "size_bytes": 50}
        # Spot-check empty seconds.
        for empty_s in [1, 15, 31, 45]:
            assert by_s[empty_s] == {"second": empty_s, "count": 0, "size_bytes": 0}
        # Disjoint buckets must sum to library_size_bytes.
        assert sum(r["size_bytes"] for r in rows) == body["library_size_bytes"]


def test_minutes_of_hour_61_rows_in_clock_order(tmp_path, monkeypatch):
    """Per-minute-of-hour row aggregates by exact minute 0..59 plus unknown.
    61 fixed rows. Same minute across different hours/days folds together
    (the recurring view) — useful for spotting cron-like clusters."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    from datetime import datetime as _datetime
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        cases = [
            ("M00_H03", _datetime(2024, 1, 1, 3, 0, 0), 100),    # minute 0
            ("M00_H17", _datetime(2024, 1, 1, 17, 0, 0), 200),   # minute 0 — folds with above
            ("M30", _datetime(2024, 1, 1, 9, 30, 0), 800),       # minute 30
            ("M59", _datetime(2024, 1, 1, 23, 59, 0), 1600),     # minute 59 (boundary)
            ("UNK", None, 50),
        ]
        for i, (title, ts, sz) in enumerate(cases):
            book = Book(title=f"{title}{i}", author_id=author.id)
            session.add(book)
            session.flush()
            session.add(Edition(book_id=book.id, format=MediaFormat.EBOOK,
                                file_path=f"/{title}{i}.epub", size_bytes=sz,
                                downloaded_at=ts))
        # Pre-import row — must not appear.
        b_extra = Book(title="X", author_id=author.id)
        session.add(b_extra)
        session.flush()
        session.add(Edition(book_id=b_extra.id, format=MediaFormat.AUDIOBOOK, size_bytes=999,
                            downloaded_at=_datetime(2024, 1, 1, 5, 0, 0)))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["minutes_of_hour"]
        assert len(rows) == 61  # 60 minutes + unknown
        assert [r["minute"] for r in rows] == list(range(60)) + [None]
        by_m = {r["minute"]: r for r in rows}
        # Cross-hour fold at minute=0 (the two real fixtures plus the
        # pre-import row's :00 — but that pre-import has file_path=None
        # so it must not appear). Only 100 + 200 = 300, count=2.
        assert by_m[0] == {"minute": 0, "count": 2, "size_bytes": 300}
        assert by_m[30] == {"minute": 30, "count": 1, "size_bytes": 800}
        assert by_m[59] == {"minute": 59, "count": 1, "size_bytes": 1600}
        assert by_m[None] == {"minute": None, "count": 1, "size_bytes": 50}
        # Spot-check empty minutes.
        for empty_m in [1, 15, 31, 45]:
            assert by_m[empty_m] == {"minute": empty_m, "count": 0, "size_bytes": 0}
        # Disjoint buckets must sum to library_size_bytes.
        assert sum(r["size_bytes"] for r in rows) == body["library_size_bytes"]


def test_hours_of_day_25_rows_in_clock_order(tmp_path, monkeypatch):
    """Per-hour-of-day row aggregates by exact hour 0..23 plus unknown.
    Twenty-five rows, fixed clock order — empty hours stay in the array
    for shape stability. Imports across multiple days at the same hour
    fold together (the seasonal/recurring view, not the timeline)."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    from datetime import datetime as _datetime
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        cases = [
            ("H02_DAY1", _datetime(2024, 1, 1, 2, 0, 0), 100),
            ("H02_DAY2", _datetime(2024, 3, 5, 2, 30, 0), 200),  # cross-day fold at hour=2
            ("H14", _datetime(2024, 1, 1, 14, 0, 0), 800),
            ("H23", _datetime(2024, 1, 1, 23, 59, 59), 1600),
            ("UNK", None, 50),
        ]
        for i, (title, ts, sz) in enumerate(cases):
            book = Book(title=f"{title}{i}", author_id=author.id)
            session.add(book)
            session.flush()
            session.add(Edition(book_id=book.id, format=MediaFormat.EBOOK,
                                file_path=f"/{title}{i}.epub", size_bytes=sz,
                                downloaded_at=ts))
        # Pre-import row — must not appear.
        b_extra = Book(title="X", author_id=author.id)
        session.add(b_extra)
        session.flush()
        session.add(Edition(book_id=b_extra.id, format=MediaFormat.AUDIOBOOK, size_bytes=999,
                            downloaded_at=_datetime(2024, 1, 1, 5, 0, 0)))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["hours_of_day"]
        assert len(rows) == 25  # 24 hours + unknown
        assert [r["hour"] for r in rows] == list(range(24)) + [None]
        by_h = {r["hour"]: r for r in rows}
        # Hour 2 folds across days: 100 + 200 = 300.
        assert by_h[2] == {"hour": 2, "count": 2, "size_bytes": 300}
        assert by_h[14] == {"hour": 14, "count": 1, "size_bytes": 800}
        assert by_h[23] == {"hour": 23, "count": 1, "size_bytes": 1600}
        assert by_h[None] == {"hour": None, "count": 1, "size_bytes": 50}
        # Empty hours present with count==0.
        for empty_h in [0, 1, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 15, 16, 17, 18, 19, 20, 21, 22]:
            assert by_h[empty_h] == {"hour": empty_h, "count": 0, "size_bytes": 0}
        # Disjoint buckets must sum to library_size_bytes.
        assert sum(r["size_bytes"] for r in rows) == body["library_size_bytes"]


def test_time_of_day_buckets_by_hour(tmp_path, monkeypatch):
    """Per-time-of-day row aggregates imported editions by the hour of
    Edition.downloaded_at. Five fixed disjoint buckets:
    night (0-5), morning (6-11), afternoon (12-17), evening (18-23), unknown.
    Boundary hours land in the *upper* bucket: 6 → morning, 12 → afternoon."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    from datetime import datetime as _datetime
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        cases = [
            ("N1", _datetime(2024, 1, 1, 2, 0, 0), 100),    # night
            ("N2", _datetime(2024, 1, 1, 5, 59, 0), 200),   # night
            ("M_BD", _datetime(2024, 1, 1, 6, 0, 0), 400),  # morning (boundary)
            ("M_LATE", _datetime(2024, 1, 1, 11, 30, 0), 800),  # morning
            ("A_BD", _datetime(2024, 1, 1, 12, 0, 0), 1600),    # afternoon (boundary)
            ("E_NIGHT", _datetime(2024, 1, 1, 23, 30, 0), 3200),  # evening
            ("UNK", None, 50),                              # unknown
        ]
        for i, (title, ts, sz) in enumerate(cases):
            book = Book(title=f"{title}{i}", author_id=author.id)
            session.add(book)
            session.flush()
            session.add(Edition(book_id=book.id, format=MediaFormat.EBOOK,
                                file_path=f"/{title}{i}.epub", size_bytes=sz,
                                downloaded_at=ts))
        # Pre-import row — must not appear.
        b_extra = Book(title="X", author_id=author.id)
        session.add(b_extra)
        session.flush()
        session.add(Edition(book_id=b_extra.id, format=MediaFormat.AUDIOBOOK, size_bytes=999,
                            downloaded_at=_datetime(2024, 1, 1, 3, 0, 0)))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["time_of_day"]
        assert [r["period"] for r in rows] == [
            "night", "morning", "afternoon", "evening", "unknown",
        ]
        by_p = {r["period"]: r for r in rows}
        # Night: N1 + N2 = 100 + 200 = 300.
        assert by_p["night"] == {"period": "night", "count": 2, "size_bytes": 300}
        # Morning: M_BD (boundary 6) + M_LATE = 400 + 800 = 1200.
        assert by_p["morning"] == {"period": "morning", "count": 2, "size_bytes": 1200}
        # Afternoon: A_BD only.
        assert by_p["afternoon"] == {"period": "afternoon", "count": 1, "size_bytes": 1600}
        # Evening: E_NIGHT only.
        assert by_p["evening"] == {"period": "evening", "count": 1, "size_bytes": 3200}
        # Unknown: UNK with null downloaded_at.
        assert by_p["unknown"] == {"period": "unknown", "count": 1, "size_bytes": 50}
        # Disjoint buckets must sum to library_size_bytes.
        assert sum(r["size_bytes"] for r in rows) == body["library_size_bytes"]


def test_decades_added_bucket_by_created_at_decade(tmp_path, monkeypatch):
    """Per-decade-added row aggregates imported editions by Book.created_at
    decade — when the catalog row appeared, not when the file arrived. Same
    shape as `decades` (which keys off published_date)."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    from datetime import date as _date, datetime as _datetime
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        cases = [
            ("Old", _datetime(2018, 6, 1, 9, 0, 0), 1000),    # 2010s
            ("Old2", _datetime(2019, 12, 31, 23, 0, 0), 500), # 2010s — folds with Old
            ("Now", _datetime(2024, 1, 5, 9, 0, 0), 4000),    # 2020s
            ("Boundary", _datetime(2020, 1, 1, 0, 0, 0), 2000),  # 2020s (boundary)
        ]
        for i, (title, ts, sz) in enumerate(cases):
            book = Book(
                title=f"{title}{i}",
                author_id=author.id,
                published_date=_date(2000, 1, 1),
                created_at=ts,
            )
            session.add(book)
            session.flush()
            session.add(Edition(book_id=book.id, format=MediaFormat.EBOOK,
                                file_path=f"/{title}{i}.epub", size_bytes=sz))
        # Pre-import row — must not appear in any bucket.
        b_extra = Book(title="X", author_id=author.id,
                       created_at=_datetime(2024, 5, 1, 9, 0, 0))
        session.add(b_extra)
        session.flush()
        session.add(Edition(book_id=b_extra.id, format=MediaFormat.AUDIOBOOK, size_bytes=999))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["decades_added"]
        # Chronological. created_at is NOT NULL by server_default so the
        # unknown bucket isn't expected to surface here.
        assert [r["decade"] for r in rows] == [2010, 2020]
        by_d = {r["decade"]: r for r in rows}
        # 2010s: 1000 + 500 = 1500.
        assert by_d[2010] == {"decade": 2010, "count": 2, "size_bytes": 1500}
        # 2020s: 4000 (Now) + 2000 (Boundary) = 6000.
        assert by_d[2020] == {"decade": 2020, "count": 2, "size_bytes": 6000}
        # All decades together must sum to library_size_bytes (no unknown bucket here).
        assert sum(r["size_bytes"] for r in rows) == body["library_size_bytes"]


def test_decade_published_vs_added_unions_both_axes(tmp_path, monkeypatch):
    """Cross-axis decade table: rows cover the union of decades present on
    either Book.published_date OR Book.created_at, so a book published in
    1985 and added in 2024 shows up on *both* the 1980 and 2020 rows
    (under their respective columns). Decades present on only one axis
    appear with zero on the other."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    from datetime import date as _date, datetime as _datetime
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        # Book A: published 1985, added 2024 — populates 1980 published
        # and 2020 added.
        b_a = Book(
            title="A1",
            author_id=author.id,
            published_date=_date(1985, 1, 1),
            created_at=_datetime(2024, 6, 1, 12, 0, 0),
        )
        # Book B: published 2010, added 2010 — populates 2010 on both axes.
        b_b = Book(
            title="B1",
            author_id=author.id,
            published_date=_date(2010, 3, 3),
            created_at=_datetime(2010, 4, 4, 9, 0, 0),
        )
        # Book C: published null, added 2024 — populates None published
        # and 2020 added.
        b_c = Book(
            title="C1",
            author_id=author.id,
            published_date=None,
            created_at=_datetime(2024, 7, 7, 9, 0, 0),
        )
        session.add_all([b_a, b_b, b_c])
        session.flush()
        session.add(Edition(book_id=b_a.id, format=MediaFormat.EBOOK, file_path="/a.epub", size_bytes=1000))
        session.add(Edition(book_id=b_b.id, format=MediaFormat.EBOOK, file_path="/b.epub", size_bytes=2000))
        session.add(Edition(book_id=b_c.id, format=MediaFormat.EBOOK, file_path="/c.epub", size_bytes=4000))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["decade_published_vs_added"]
        # Expected union: {1980, 2010, 2020, None}. Chronological with None last.
        assert [r["decade"] for r in rows] == [1980, 2010, 2020, None]
        by_d = {r["decade"]: r for r in rows}
        # 1980: published has Book A (1000); nothing was added in 1980.
        assert by_d[1980]["published_size_bytes"] == 1000
        assert by_d[1980]["published_count"] == 1
        assert by_d[1980]["added_size_bytes"] == 0
        assert by_d[1980]["added_count"] == 0
        # 2010: both axes have Book B (same row appears on both sides).
        assert by_d[2010]["published_size_bytes"] == 2000
        assert by_d[2010]["added_size_bytes"] == 2000
        assert by_d[2010]["published_count"] == 1
        assert by_d[2010]["added_count"] == 1
        # 2020: nothing was published in 2020 in this fixture; A and C were
        # both added in 2024 → 1000 + 4000 = 5000.
        assert by_d[2020]["published_size_bytes"] == 0
        assert by_d[2020]["published_count"] == 0
        assert by_d[2020]["added_size_bytes"] == 5000
        assert by_d[2020]["added_count"] == 2
        # Unknown row: book C had null published_date.
        assert by_d[None]["published_size_bytes"] == 4000
        assert by_d[None]["published_count"] == 1
        assert by_d[None]["added_size_bytes"] == 0
        assert by_d[None]["added_count"] == 0


def test_decades_bucket_by_decade_chronologically(tmp_path, monkeypatch):
    """Per-decade row aggregates imported editions by decade of publish year.
    Variable-length: one row per non-empty decade. Books in the same decade
    fold together. Sorted chronologically with the null/unknown row appended
    at the end, not interleaved."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    from datetime import date as _date
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        cases = [
            ("E1", _date(1985, 1, 1), 1000),   # 1980s
            ("E2", _date(1989, 6, 1), 500),    # 1980s — folds with E1
            ("R1", _date(2010, 3, 3), 4000),   # 2010s
            ("R2", _date(2024, 7, 7), 8000),   # 2020s
            ("ANC", _date(1850, 1, 1), 200),   # 1850s
            ("???", None, 50),                 # unknown
        ]
        for i, (title, pub, sz) in enumerate(cases):
            book = Book(title=f"{title}{i}", author_id=author.id, published_date=pub)
            session.add(book)
            session.flush()
            session.add(Edition(book_id=book.id, format=MediaFormat.EBOOK,
                                file_path=f"/{title}{i}.epub", size_bytes=sz))
        # Pre-import row — must not appear.
        b_extra = Book(title="X", author_id=author.id, published_date=_date(2024, 5, 1))
        session.add(b_extra)
        session.flush()
        session.add(Edition(book_id=b_extra.id, format=MediaFormat.AUDIOBOOK, size_bytes=999))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["decades"]
        # Chronological order with unknown at end.
        assert [r["decade"] for r in rows] == [1850, 1980, 2010, 2020, None]
        by_decade = {r["decade"]: r for r in rows}
        # 1980s: 1000 + 500 = 1500.
        assert by_decade[1980] == {"decade": 1980, "count": 2, "size_bytes": 1500}
        assert by_decade[1850] == {"decade": 1850, "count": 1, "size_bytes": 200}
        assert by_decade[2010] == {"decade": 2010, "count": 1, "size_bytes": 4000}
        assert by_decade[2020] == {"decade": 2020, "count": 1, "size_bytes": 8000}
        assert by_decade[None] == {"decade": None, "count": 1, "size_bytes": 50}
        # All decades together must sum to library_size_bytes.
        assert sum(r["size_bytes"] for r in rows) == body["library_size_bytes"]


def test_publication_eras_bucket_by_year(tmp_path, monkeypatch):
    """Per-publication-era row aggregates imported editions by Book.published_date
    year. Eight fixed disjoint era buckets covering pre-1900 through 2020+, plus
    'unknown' for null. Boundary years (1900, 1950, 1980, 2000, 2010, 2020) land
    in the *upper* era — i.e., 2000 is in 2000_2009, not 1980_1999."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    from datetime import date as _date
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        # One book per era, plus a null and a couple of boundary cases.
        cases = [
            ("Beowulf", _date(800, 1, 1), 100),       # pre_1900
            ("Bleak House", _date(1853, 6, 1), 200),  # pre_1900
            ("ULY", _date(1922, 2, 2), 400),          # 1900_1949
            ("Hub", _date(1950, 1, 1), 800),          # 1950_1979 (boundary)
            ("HLY", _date(1985, 3, 3), 1600),         # 1980_1999
            ("PHM", _date(2000, 1, 1), 3200),         # 2000_2009 (boundary)
            ("WND", _date(2015, 7, 7), 6400),         # 2010_2019
            ("RND", _date(2024, 1, 1), 12800),        # 2020_plus
            ("???", None, 50),                         # unknown
        ]
        for i, (title, pub, sz) in enumerate(cases):
            book = Book(title=f"{title}{i}", author_id=author.id, published_date=pub)
            session.add(book)
            session.flush()
            session.add(Edition(book_id=book.id, format=MediaFormat.EBOOK,
                                file_path=f"/{title}{i}.epub", size_bytes=sz))
        # Pre-import row — must not appear.
        b_extra = Book(title="X", author_id=author.id, published_date=_date(2024, 5, 1))
        session.add(b_extra)
        session.flush()
        session.add(Edition(book_id=b_extra.id, format=MediaFormat.AUDIOBOOK, size_bytes=999))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["publication_eras"]
        assert [r["era"] for r in rows] == [
            "pre_1900", "1900_1949", "1950_1979", "1980_1999",
            "2000_2009", "2010_2019", "2020_plus", "unknown",
        ]
        by_era = {r["era"]: r for r in rows}
        # 100 + 200 = 300 in pre_1900 (Beowulf + Bleak House).
        assert by_era["pre_1900"] == {"era": "pre_1900", "count": 2, "size_bytes": 300}
        assert by_era["1900_1949"] == {"era": "1900_1949", "count": 1, "size_bytes": 400}
        assert by_era["1950_1979"] == {"era": "1950_1979", "count": 1, "size_bytes": 800}
        assert by_era["1980_1999"] == {"era": "1980_1999", "count": 1, "size_bytes": 1600}
        # 2000 is on the boundary — must land in 2000_2009 not 1980_1999.
        assert by_era["2000_2009"] == {"era": "2000_2009", "count": 1, "size_bytes": 3200}
        assert by_era["2010_2019"] == {"era": "2010_2019", "count": 1, "size_bytes": 6400}
        assert by_era["2020_plus"] == {"era": "2020_plus", "count": 1, "size_bytes": 12800}
        assert by_era["unknown"] == {"era": "unknown", "count": 1, "size_bytes": 50}
        # Disjoint buckets must sum to library_size_bytes.
        assert sum(r["size_bytes"] for r in rows) == body["library_size_bytes"]


def test_completeness_classifies_complete_vs_partial_by_intent(tmp_path, monkeypatch):
    """Completeness compares acquired_format_count to wanted_format_count
    (the want_* flags). 'complete' means every wanted format has at least
    one imported edition. 'partial' means some-but-not-all. Books without
    any imported editions don't show up at all (the file_path-not-null
    filter excludes them)."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()

        # B1: wants ebook only, has ebook → COMPLETE.
        b1 = Book(title="B1", author_id=author.id, want_ebook=True, want_audiobook=False)
        session.add(b1)
        session.flush()
        session.add(Edition(book_id=b1.id, format=MediaFormat.EBOOK, file_path="/b1.epub", size_bytes=1000))

        # B2: wants ebook + audiobook, has ebook only → PARTIAL.
        b2 = Book(title="B2", author_id=author.id, want_ebook=True, want_audiobook=True)
        session.add(b2)
        session.flush()
        session.add(Edition(book_id=b2.id, format=MediaFormat.EBOOK, file_path="/b2.epub", size_bytes=2000))

        # B3: wants ebook + audiobook + comic, has all three → COMPLETE.
        b3 = Book(title="B3", author_id=author.id,
                  want_ebook=True, want_audiobook=True, want_comic=True)
        session.add(b3)
        session.flush()
        session.add(Edition(book_id=b3.id, format=MediaFormat.EBOOK, file_path="/b3.epub", size_bytes=400))
        session.add(Edition(book_id=b3.id, format=MediaFormat.AUDIOBOOK, file_path="/b3.m4b", size_bytes=400))
        session.add(Edition(book_id=b3.id, format=MediaFormat.COMIC, file_path="/b3.cbz", size_bytes=200))

        # B4: wants only comic + magazine but has only comic → PARTIAL.
        b4 = Book(title="B4", author_id=author.id,
                  want_ebook=False, want_audiobook=False,
                  want_comic=True, want_magazine=True)
        session.add(b4)
        session.flush()
        session.add(Edition(book_id=b4.id, format=MediaFormat.COMIC, file_path="/b4.cbz", size_bytes=8000))

        # B5: wants nothing (all want_* false) but has an audiobook
        # (legacy / manual-edited row). With wanted_count=0 we count it
        # as complete — there's no intent left unfulfilled.
        b5 = Book(title="B5", author_id=author.id,
                  want_ebook=False, want_audiobook=False,
                  want_comic=False, want_magazine=False)
        session.add(b5)
        session.flush()
        session.add(Edition(book_id=b5.id, format=MediaFormat.AUDIOBOOK, file_path="/b5.m4b", size_bytes=300))

        # B6: pre-import only (no file_path). Doesn't appear at all.
        b6 = Book(title="B6", author_id=author.id, want_ebook=True)
        session.add(b6)
        session.flush()
        session.add(Edition(book_id=b6.id, format=MediaFormat.EBOOK, size_bytes=999))

        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["completeness"]
        assert [r["state"] for r in rows] == ["complete", "partial"]
        by_state = {r["state"]: r for r in rows}
        # Complete: B1 (1000) + B3 (1000) + B5 (300) = 2300, count=3.
        assert by_state["complete"] == {
            "state": "complete", "book_count": 3, "size_bytes": 2300,
        }
        # Partial: B2 (2000) + B4 (8000) = 10000, count=2.
        assert by_state["partial"] == {
            "state": "partial", "book_count": 2, "size_bytes": 10000,
        }
        # Disjoint sums reconcile to library_size_bytes.
        assert sum(r["size_bytes"] for r in rows) == body["library_size_bytes"]


def test_top_multi_format_authors_excludes_single_format_only_authors(tmp_path, monkeypatch):
    """Top multi-format authors leaderboard ranks authors by how many books
    they've collected in 2+ formats. An author with only single-format
    books is excluded entirely from this view — they have nothing to
    report on the multi-format axis."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        a1 = Author(name="Pairing Pro")     # 5 multi-format books → top
        a2 = Author(name="Half Pairer")     # 2 multi-format, 3 single-format
        a3 = Author(name="Single Only")     # 10 single-format → MUST NOT appear
        session.add_all([a1, a2, a3])
        session.flush()

        def add_multi(author, n):
            for i in range(n):
                book = Book(title=f"{author.name}-MF-{i}", author_id=author.id)
                session.add(book)
                session.flush()
                session.add(Edition(
                    book_id=book.id, format=MediaFormat.EBOOK,
                    file_path=f"/{author.name}-{i}.epub", size_bytes=100,
                ))
                session.add(Edition(
                    book_id=book.id, format=MediaFormat.AUDIOBOOK,
                    file_path=f"/{author.name}-{i}.m4b", size_bytes=400,
                ))

        def add_single(author, n):
            for i in range(n):
                book = Book(title=f"{author.name}-SF-{i}", author_id=author.id)
                session.add(book)
                session.flush()
                session.add(Edition(
                    book_id=book.id, format=MediaFormat.EBOOK,
                    file_path=f"/{author.name}-sf-{i}.epub", size_bytes=999,
                ))

        add_multi(a1, 5)        # 5 multi-format × (100 + 400) = 2500
        add_multi(a2, 2)        # 2 multi-format × 500 = 1000
        add_single(a2, 3)       # 3 single-format (excluded from MF size)
        add_single(a3, 10)      # 10 single-format → a3 must NOT appear
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        leaderboard = body["top_multi_format_authors"]
        rows = leaderboard["rows"]
        # Two authors qualify (a1, a2). a3 is excluded.
        assert leaderboard["total_authors_with_multi_format"] == 2
        assert len(rows) == 2  # No rollup since both fit in top 10.
        # Top: Pairing Pro with 5 multi-format books.
        assert rows[0]["name"] == "Pairing Pro"
        assert rows[0]["total_books"] == 5
        assert rows[0]["multi_format_books"] == 5
        assert rows[0]["size_bytes"] == 2500
        # Half Pairer: total_books reflects ALL imported books (5),
        # multi_format_books only counts the multi-format ones (2),
        # size_bytes only counts size of multi-format books (1000),
        # NOT the single-format slice (which would add 3 * 999).
        assert rows[1]["name"] == "Half Pairer"
        assert rows[1]["total_books"] == 5
        assert rows[1]["multi_format_books"] == 2
        assert rows[1]["size_bytes"] == 1000
        # a3 (Single Only) must not appear anywhere.
        assert all(r.get("author_id") != 3 for r in rows if r.get("author_id") is not None)


def test_top_editions_leaderboard_individual_file_sizes(tmp_path, monkeypatch):
    """Top editions leaderboard surfaces individual files. Distinct from
    top_books (which sums per book): a book with one giant edition can
    rank higher than a book with three medium-sized editions in this view
    while losing in top_books. Sums reconcile to library_size_bytes."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        # 11 single-edition books with descending sizes.
        for i in range(1, 12):
            book = Book(title=f"Book {i:02d}", author_id=author.id)
            session.add(book)
            session.flush()
            session.add(Edition(
                book_id=book.id, format=MediaFormat.EBOOK,
                file_path=f"/{i:02d}.epub", size_bytes=(13 - i) * 1000,
                quality="epub", source=f"src{i:02d}",
            ))
        # One giant single edition that beats Book 01: 50000 bytes.
        big_book = Book(title="Bigfile", author_id=author.id)
        session.add(big_book)
        session.flush()
        session.add(Edition(
            book_id=big_book.id, format=MediaFormat.AUDIOBOOK,
            file_path="/big.m4b", size_bytes=50000,
            quality="m4b", source="bigsrc",
        ))
        # Pre-import row — must not appear.
        session.add(Edition(book_id=big_book.id, format=MediaFormat.COMIC, size_bytes=999))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        leaderboard = body["top_editions"]
        rows = leaderboard["rows"]
        # 12 imported editions — top 10 named + 1 rollup = 11.
        assert len(rows) == 11
        assert leaderboard["total_editions"] == 12
        # Top row is the 50000-byte audiobook.
        assert rows[0]["book_title"] == "Bigfile"
        assert rows[0]["size_bytes"] == 50000
        assert rows[0]["format"] == "audiobook"
        assert rows[0]["quality"] == "m4b"
        assert rows[0]["source"] == "bigsrc"
        # 2nd is Book 01 (12000).
        assert rows[1]["book_title"] == "Book 01"
        assert rows[1]["size_bytes"] == 12000
        assert rows[1]["format"] == "ebook"
        # 10th is Book 09 (4000).
        assert rows[9]["book_title"] == "Book 09"
        assert rows[9]["size_bytes"] == 4000
        # Rollup carries the long tail (Book 10 + Book 11 = 3000 + 2000).
        rollup = rows[10]
        assert rollup["edition_id"] is None
        assert rollup["book_id"] is None
        assert "All other editions (2)" in rollup["book_title"]
        assert rollup["size_bytes"] == 5000
        # Sums reconcile to library_size_bytes.
        assert sum(r["size_bytes"] for r in rows) == body["library_size_bytes"]


def test_top_books_leaderboard_sums_editions_per_book(tmp_path, monkeypatch):
    """Top books leaderboard rolls each book's editions into one size and
    sorts books by that sum desc. A book with 3 small editions can place
    above a book with 1 large edition if its sum is bigger — surfaces
    multi-format heavyweights the per-author Pareto can't."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        a1 = Author(name="Author One")
        a2 = Author(name="Author Two")
        session.add_all([a1, a2])
        session.flush()
        # Single-edition books with descending sizes.
        for i in range(1, 12):
            book = Book(title=f"Solo {i:02d}", author_id=a1.id)
            session.add(book)
            session.flush()
            session.add(Edition(
                book_id=book.id, format=MediaFormat.EBOOK,
                file_path=f"/{i:02d}.epub", size_bytes=(13 - i) * 1000,
            ))
        # Multi-edition heavyweight: 3 editions on one book = 3000 + 3000 + 3000 = 9000.
        # Single editions of 9000 size = "Solo 04", "Solo 05" etc...
        # Solo 04 = 9000, Solo 05 = 8000. The multi-edition book should
        # rank higher than a 9000-size single-edition book in the descending sort.
        heavyweight = Book(title="Heavyweight", author_id=a2.id)
        session.add(heavyweight)
        session.flush()
        session.add(Edition(book_id=heavyweight.id, format=MediaFormat.EBOOK, file_path="/hw.epub", size_bytes=20000))
        session.add(Edition(book_id=heavyweight.id, format=MediaFormat.AUDIOBOOK, file_path="/hw.m4b", size_bytes=20000))
        session.add(Edition(book_id=heavyweight.id, format=MediaFormat.COMIC, file_path="/hw.cbz", size_bytes=20000))
        # Pre-import row — must not appear.
        b_skip = Book(title="Skip", author_id=a1.id)
        session.add(b_skip)
        session.flush()
        session.add(Edition(book_id=b_skip.id, format=MediaFormat.EBOOK, size_bytes=999))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        leaderboard = body["top_books"]
        rows = leaderboard["rows"]
        assert len(rows) == 11  # 10 named + 1 rollup (12 books with content)
        assert leaderboard["total_books"] == 12
        # Top row is the heavyweight: 60000 bytes across 3 editions.
        assert rows[0]["title"] == "Heavyweight"
        assert rows[0]["size_bytes"] == 60000
        assert rows[0]["edition_count"] == 3
        assert rows[0]["author"] == "Author Two"
        assert rows[0]["author_id"] is not None
        # 2nd place is Solo 01 with 12000.
        assert rows[1]["title"] == "Solo 01"
        assert rows[1]["size_bytes"] == 12000
        # Rollup carries the long tail (Solo 10 + Solo 11 = 3000 + 2000 — wait,
        # range goes 1..11 inclusive so 11 books total, top 10 leaves 1 in rollup).
        # Recount: heavyweight + Solo 01..11 = 12 named books.
        # Top 10 = heavyweight, Solo 01..09. Rollup = Solo 10 + Solo 11.
        assert rows[9]["title"] == "Solo 09"
        rollup = rows[10]
        assert rollup["book_id"] is None
        assert "All other books (2)" in rollup["title"]
        assert rollup["edition_count"] == 2  # one each from Solo 10 and Solo 11
        assert rollup["size_bytes"] == 3000 + 2000  # = 5000
        # Sums reconcile to library_size_bytes (every book with content shows up).
        assert sum(r["size_bytes"] for r in rows) == body["library_size_bytes"]


def test_top_download_clients_leaderboard_distinct_book_counting(tmp_path, monkeypatch):
    """Top download client leaderboard: top 10 + rollup. book_count is
    distinct(book_id), not edition count. Manual imports excluded.
    Future-proofed for multi-client by exercising both qbittorrent and
    a hypothetical deluge plus eight more synthetic clients."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        clients = [
            "qbittorrent", "deluge", "transmission", "sabnzbd", "rtorrent",
            "client06", "client07", "client08", "client09", "client10",
            "client11", "client12",
        ]
        for i, c in enumerate(clients):
            book = Book(title=f"Book {c}", author_id=author.id)
            session.add(book)
            session.flush()
            session.add(Edition(
                book_id=book.id, format=MediaFormat.EBOOK,
                file_path=f"/{c}.epub", size_bytes=(12 - i) * 1000,
                download_client=c,
            ))
        # Cross-edition fold check: qbittorrent gets a second edition for
        # the same book — book_count should still be 1, size should sum.
        first_book = session.query(Book).filter(Book.title == "Book qbittorrent").one()
        session.add(Edition(
            book_id=first_book.id, format=MediaFormat.AUDIOBOOK,
            file_path="/qb.m4b", size_bytes=500,
            download_client="qbittorrent",
        ))
        # Manual import (null download_client) — excluded.
        b_manual = Book(title="Manual", author_id=author.id)
        session.add(b_manual)
        session.flush()
        session.add(Edition(
            book_id=b_manual.id, format=MediaFormat.EBOOK,
            file_path="/manual.epub", size_bytes=50000,
            download_client=None,
        ))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        leaderboard = body["top_download_clients"]
        rows = leaderboard["rows"]
        assert len(rows) == 11
        assert leaderboard["total_clients"] == 12
        # Top row: qbittorrent with both editions of one book = 12000 + 500.
        assert rows[0]["client"] == "qbittorrent"
        assert rows[0]["size_bytes"] == 12500
        assert rows[0]["book_count"] == 1  # distinct, not edition count
        # 10th place is client10.
        assert rows[9]["client"] == "client10"
        assert rows[9]["size_bytes"] == 3000
        # Rollup: client11 + client12.
        rollup = rows[10]
        assert rollup["client"] is None
        assert "All other clients (2)" in rollup["name"]
        assert rollup["book_count"] == 2
        assert rollup["size_bytes"] == 2000 + 1000
        # Sums reconcile to "library size with known download client."
        with_client = sum(r["size_bytes"] for r in rows)
        assert with_client < body["library_size_bytes"]
        assert body["library_size_bytes"] == with_client + 50000


def test_top_indexers_leaderboard_distinct_book_counting(tmp_path, monkeypatch):
    """Top indexer leaderboard returns up to 10 named rows + rollup, sorted
    by size desc. CRITICAL: book_count is distinct(book_id) per source —
    one source supplying both ebook and audiobook of the same title is
    counted as one book, not two. Manual imports (null source) excluded."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        # 12 indexers with descending sizes (sources 01..12).
        for i in range(1, 13):
            book = Book(title=f"Book {i:02d}", author_id=author.id)
            session.add(book)
            session.flush()
            session.add(Edition(
                book_id=book.id, format=MediaFormat.EBOOK,
                file_path=f"/{i:02d}.epub", size_bytes=(13 - i) * 1000,
                source=f"src{i:02d}",
            ))
        # Cross-edition fold check: take src01, add a second edition (audiobook)
        # for the same book. The leaderboard's book_count for src01 should
        # stay at 1, but its size_bytes should now be the sum of both editions.
        first_book = session.query(Book).filter(Book.title == "Book 01").one()
        session.add(Edition(
            book_id=first_book.id, format=MediaFormat.AUDIOBOOK,
            file_path="/01.m4b", size_bytes=500,
            source="src01",
        ))
        # Manual import (null source) — excluded entirely.
        b_manual = Book(title="Manual", author_id=author.id)
        session.add(b_manual)
        session.flush()
        session.add(Edition(
            book_id=b_manual.id, format=MediaFormat.EBOOK,
            file_path="/manual.epub", size_bytes=50000,
            source=None,
        ))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        leaderboard = body["top_indexers"]
        rows = leaderboard["rows"]
        assert len(rows) == 11  # 10 named + 1 rollup
        assert leaderboard["total_indexers"] == 12
        # Top row is src01 with both editions of one book (12000 + 500).
        assert rows[0]["source"] == "src01"
        assert rows[0]["size_bytes"] == 12500
        # Cross-edition fold: book_count is 1 (distinct book), not 2 (editions).
        assert rows[0]["book_count"] == 1
        # 10th place is src10.
        assert rows[9]["source"] == "src10"
        assert rows[9]["size_bytes"] == 3000
        # Rollup: src11 + src12.
        rollup = rows[10]
        assert rollup["source"] is None
        assert "All other indexers (2)" in rollup["name"]
        assert rollup["book_count"] == 2
        assert rollup["size_bytes"] == 2000 + 1000
        # Sums reconcile to "library size with known indexer."
        with_indexer = sum(r["size_bytes"] for r in rows)
        assert with_indexer < body["library_size_bytes"]
        assert body["library_size_bytes"] == with_indexer + 50000


def test_top_languages_leaderboard_caps_at_top_10(tmp_path, monkeypatch):
    """Top language leaderboard returns up to 10 named rows + rollup, sorted
    by size desc. Books with null language are excluded entirely."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        # 12 distinct languages with descending sizes; mostly synthetic codes
        # since real ISO 639-1 only has ~180. Codes don't have to be real
        # for this test — the helper doesn't validate them.
        codes = ["en", "fr", "de", "es", "it", "pt", "ru", "ja", "zh", "ko", "xx", "yy"]
        # Sizes: en=12000, fr=11000, de=10000, ..., ko=3000, xx=2000, yy=1000.
        for i, code in enumerate(codes):
            book = Book(title=f"Book {code}", author_id=author.id, language=code)
            session.add(book)
            session.flush()
            session.add(Edition(
                book_id=book.id, format=MediaFormat.EBOOK,
                file_path=f"/{code}.epub", size_bytes=(12 - i) * 1000,
            ))
        # Null-language book — excluded entirely.
        b_null = Book(title="NullLang", author_id=author.id, language=None)
        session.add(b_null)
        session.flush()
        session.add(Edition(
            book_id=b_null.id, format=MediaFormat.EBOOK,
            file_path="/null.epub", size_bytes=50000,
        ))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        leaderboard = body["top_languages"]
        rows = leaderboard["rows"]
        assert len(rows) == 11  # 10 named + 1 rollup
        assert leaderboard["total_languages"] == 12
        # Top row.
        assert rows[0]["language"] == "en"
        assert rows[0]["size_bytes"] == 12000
        # 10th place.
        assert rows[9]["language"] == "ko"
        assert rows[9]["size_bytes"] == 3000
        # Rollup carries xx + yy.
        rollup = rows[10]
        assert rollup["language"] is None
        assert "All other languages (2)" in rollup["name"]
        assert rollup["book_count"] == 2
        assert rollup["size_bytes"] == 2000 + 1000
        # Sums reconcile to "library size with known language."
        with_language = sum(r["size_bytes"] for r in rows)
        assert with_language < body["library_size_bytes"]
        assert body["library_size_bytes"] == with_language + 50000


def test_top_publishers_leaderboard_caps_at_top_10(tmp_path, monkeypatch):
    """Top publisher leaderboard returns up to 10 named rows + rollup, sorted
    by size desc. Books with null publisher are excluded entirely. Punctuation/
    case variants stay distinct ("Tor" vs "Tor Books" are separate rows)."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        # 12 publishers with descending sizes.
        for i in range(1, 13):
            book = Book(
                title=f"Book {i:02d}",
                author_id=author.id,
                publisher=f"Publisher {i:02d}",
            )
            session.add(book)
            session.flush()
            session.add(Edition(
                book_id=book.id, format=MediaFormat.EBOOK,
                file_path=f"/{i:02d}.epub", size_bytes=(13 - i) * 1000,
            ))
        # Null-publisher book — excluded entirely.
        b_null = Book(title="NullPub", author_id=author.id, publisher=None)
        session.add(b_null)
        session.flush()
        session.add(Edition(
            book_id=b_null.id, format=MediaFormat.EBOOK,
            file_path="/null.epub", size_bytes=50000,
        ))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        leaderboard = body["top_publishers"]
        rows = leaderboard["rows"]
        assert len(rows) == 11  # 10 named + 1 rollup
        assert leaderboard["total_publishers"] == 12
        # Top row.
        assert rows[0]["publisher"] == "Publisher 01"
        assert rows[0]["size_bytes"] == 12000
        # 10th place.
        assert rows[9]["publisher"] == "Publisher 10"
        assert rows[9]["size_bytes"] == 3000
        # Rollup row.
        rollup = rows[10]
        assert rollup["publisher"] is None
        assert "All other publishers (2)" in rollup["name"]
        assert rollup["book_count"] == 2
        assert rollup["size_bytes"] == 2000 + 1000
        # Sums reconcile to "library size with known publisher" — null-publisher excluded.
        with_publisher = sum(r["size_bytes"] for r in rows)
        assert with_publisher < body["library_size_bytes"]
        assert body["library_size_bytes"] == with_publisher + 50000


def test_top_series_leaderboard_caps_at_top_10_excludes_standalone(tmp_path, monkeypatch):
    """Top series leaderboard returns up to 10 named rows + rollup, sorted
    by size desc. Standalone books (null series_id) are excluded entirely —
    sums reconcile to 'library size in series', a subset of library_size_bytes."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        # 12 series with descending sizes: S1=12000, S2=11000, ..., S12=1000.
        for i in range(1, 13):
            series = Series(name=f"Series {i:02d}", author_id=author.id)
            session.add(series)
            session.flush()
            book = Book(title=f"Book {i:02d}", author_id=author.id, series_id=series.id)
            session.add(book)
            session.flush()
            session.add(Edition(
                book_id=book.id, format=MediaFormat.EBOOK,
                file_path=f"/{i:02d}.epub", size_bytes=(13 - i) * 1000,
            ))
        # Standalone book (no series_id) — its size MUST NOT show up in any
        # row of the leaderboard, so the leaderboard sum is library minus this.
        b_solo = Book(title="Solo", author_id=author.id)
        session.add(b_solo)
        session.flush()
        session.add(Edition(
            book_id=b_solo.id, format=MediaFormat.EBOOK,
            file_path="/solo.epub", size_bytes=50000,
        ))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        leaderboard = body["top_series"]
        rows = leaderboard["rows"]
        assert len(rows) == 11  # 10 named + 1 rollup
        assert leaderboard["total_series"] == 12
        # Top row is largest series.
        assert rows[0]["name"] == "Series 01"
        assert rows[0]["size_bytes"] == 12000
        assert rows[0]["series_id"] is not None
        assert rows[0]["author_id"] is not None
        # 10th place is Series 10 with size 3000.
        assert rows[9]["name"] == "Series 10"
        assert rows[9]["size_bytes"] == 3000
        # Rollup row carries the long tail (S11 + S12 = 2000 + 1000).
        rollup = rows[10]
        assert rollup["series_id"] is None
        assert rollup["author_id"] is None
        assert "All other series (2)" in rollup["name"]
        assert rollup["book_count"] == 2
        assert rollup["size_bytes"] == 3000
        # Sums reconcile to "library size in series" — standalone book excluded.
        in_series = sum(r["size_bytes"] for r in rows)
        assert in_series < body["library_size_bytes"]
        assert body["library_size_bytes"] == in_series + 50000


def test_top_authors_leaderboard_caps_at_top_10_with_rest_rollup(tmp_path, monkeypatch):
    """Top author leaderboard returns up to 10 named rows sorted by size desc,
    plus a synthetic 'All other authors' rollup row when more than 10 authors
    have content. Total row count is capped at 11 (10 + rollup). Sums across
    the rows reconcile to library_size_bytes."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        # 12 authors with descending sizes: A1=12000, A2=11000, ..., A12=1000.
        # The top-10 leaderboard should include A1..A10; A11 and A12 fold
        # into the "All other authors" row.
        for i in range(1, 13):
            author = Author(name=f"Author {i:02d}")
            session.add(author)
            session.flush()
            book = Book(title=f"Book {i:02d}", author_id=author.id)
            session.add(book)
            session.flush()
            session.add(Edition(
                book_id=book.id, format=MediaFormat.EBOOK,
                file_path=f"/{i:02d}.epub", size_bytes=(13 - i) * 1000,
            ))
        # Pre-import row — must not appear at all.
        author_skip = Author(name="Skip")
        session.add(author_skip)
        session.flush()
        b_skip = Book(title="Skip", author_id=author_skip.id)
        session.add(b_skip)
        session.flush()
        session.add(Edition(book_id=b_skip.id, format=MediaFormat.EBOOK, size_bytes=999))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        leaderboard = body["top_authors"]
        rows = leaderboard["rows"]
        # 10 named + 1 rollup = 11.
        assert len(rows) == 11
        assert leaderboard["total_authors"] == 12
        # Top row is the largest author by size.
        assert rows[0]["name"] == "Author 01"
        assert rows[0]["size_bytes"] == 12000
        assert rows[0]["author_id"] is not None
        # Sorted descending across the named rows.
        named_sizes = [r["size_bytes"] for r in rows[:10]]
        assert named_sizes == sorted(named_sizes, reverse=True)
        # 10th place is Author 10 with size 3000.
        assert rows[9]["name"] == "Author 10"
        assert rows[9]["size_bytes"] == 3000
        # Rollup row: the long tail (A11+A12) — author_id null, count includes both.
        rollup = rows[10]
        assert rollup["author_id"] is None
        assert "All other authors (2)" in rollup["name"]
        assert rollup["book_count"] == 2
        assert rollup["size_bytes"] == 2000 + 1000
        # Sums reconcile to library_size_bytes.
        assert sum(r["size_bytes"] for r in rows) == body["library_size_bytes"]


def test_top_authors_leaderboard_no_rollup_when_under_threshold(tmp_path, monkeypatch):
    """When 10 or fewer authors have content, the rollup row is omitted —
    the leaderboard is the full list."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        for i in range(1, 4):
            author = Author(name=f"Author {i}")
            session.add(author)
            session.flush()
            book = Book(title=f"Book {i}", author_id=author.id)
            session.add(book)
            session.flush()
            session.add(Edition(
                book_id=book.id, format=MediaFormat.EBOOK,
                file_path=f"/{i}.epub", size_bytes=i * 100,
            ))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        leaderboard = body["top_authors"]
        rows = leaderboard["rows"]
        assert len(rows) == 3
        assert leaderboard["total_authors"] == 3
        # No rollup row.
        assert all(r["author_id"] is not None for r in rows)


def test_format_multiplicity_buckets_books_by_distinct_formats(tmp_path, monkeypatch):
    """Per-format-multiplicity row buckets each book by how many distinct
    formats it has imported content for. Four fixed rows (1..4 formats)
    matching the four want_* schema flags. Books with no imported editions
    don't appear; sums reconcile to library_size_bytes."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()

        # Book A: ebook only — 1 format.
        b_a = Book(title="A", author_id=author.id)
        session.add(b_a)
        session.flush()
        session.add(Edition(book_id=b_a.id, format=MediaFormat.EBOOK,
                            file_path="/a.epub", size_bytes=1000))

        # Book B: ebook + audiobook — 2 formats (the marquee pairing).
        b_b = Book(title="B", author_id=author.id)
        session.add(b_b)
        session.flush()
        session.add(Edition(book_id=b_b.id, format=MediaFormat.EBOOK,
                            file_path="/b.epub", size_bytes=2000))
        session.add(Edition(book_id=b_b.id, format=MediaFormat.AUDIOBOOK,
                            file_path="/b.m4b", size_bytes=4000))

        # Book C: ebook + comic + magazine — 3 formats.
        b_c = Book(title="C", author_id=author.id)
        session.add(b_c)
        session.flush()
        session.add(Edition(book_id=b_c.id, format=MediaFormat.EBOOK,
                            file_path="/c.epub", size_bytes=500))
        session.add(Edition(book_id=b_c.id, format=MediaFormat.COMIC,
                            file_path="/c.cbz", size_bytes=300))
        session.add(Edition(book_id=b_c.id, format=MediaFormat.MAGAZINE,
                            file_path="/c.pdf", size_bytes=200))

        # Book D: all four formats.
        b_d = Book(title="D", author_id=author.id)
        session.add(b_d)
        session.flush()
        for fmt, sz in [
            (MediaFormat.EBOOK, 100),
            (MediaFormat.AUDIOBOOK, 200),
            (MediaFormat.COMIC, 400),
            (MediaFormat.MAGAZINE, 800),
        ]:
            session.add(Edition(book_id=b_d.id, format=fmt,
                                file_path=f"/d.{fmt.value}", size_bytes=sz))

        # Book E: another single-format book (audiobook this time) —
        # folds with Book A in the "1 format" bucket.
        b_e = Book(title="E", author_id=author.id)
        session.add(b_e)
        session.flush()
        session.add(Edition(book_id=b_e.id, format=MediaFormat.AUDIOBOOK,
                            file_path="/e.m4b", size_bytes=5000))

        # Book F: pre-import only (no file_path). Must not appear at all.
        b_f = Book(title="F", author_id=author.id)
        session.add(b_f)
        session.flush()
        session.add(Edition(book_id=b_f.id, format=MediaFormat.EBOOK, size_bytes=999))

        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["format_multiplicity_ranges"]
        assert [r["formats"] for r in rows] == [1, 2, 3, 4]
        by_n = {r["formats"]: r for r in rows}
        # 1 format: Book A (1000) + Book E (5000) = 6000.
        assert by_n[1] == {"formats": 1, "book_count": 2, "size_bytes": 6000}
        # 2 formats: Book B (2000 + 4000 = 6000).
        assert by_n[2] == {"formats": 2, "book_count": 1, "size_bytes": 6000}
        # 3 formats: Book C (500 + 300 + 200 = 1000).
        assert by_n[3] == {"formats": 3, "book_count": 1, "size_bytes": 1000}
        # 4 formats: Book D (100 + 200 + 400 + 800 = 1500).
        assert by_n[4] == {"formats": 4, "book_count": 1, "size_bytes": 1500}
        # Sums reconcile to library_size_bytes.
        assert sum(r["size_bytes"] for r in rows) == body["library_size_bytes"]


def test_download_client_book_count_ranges_bucket_by_client_depth(tmp_path, monkeypatch):
    """Per-download-client-depth row aggregates: for each Edition.download_client,
    count distinct book_ids then bucket the clients. Five fixed rows. Manual
    imports (null download_client) excluded. Future-proofed for multi-client
    by exercising both qbittorrent and a hypothetical deluge in the fixture."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()

        def add_books(client, n, per_size, formats=None):
            formats = formats or [MediaFormat.EBOOK]
            for i in range(n):
                book = Book(title=f"{client or 'M'}-{i}", author_id=author.id)
                session.add(book)
                session.flush()
                for j, fmt in enumerate(formats):
                    session.add(Edition(
                        book_id=book.id, format=fmt,
                        file_path=f"/{client or 'M'}-{i}-{j}",
                        size_bytes=per_size, download_client=client,
                    ))

        # qbittorrent: 1 distinct book × 2 editions (ebook + audiobook).
        # Counts as 1 book → "1" bucket, size = 2 * 1000 = 2000.
        add_books("qbittorrent", 1, 1000, [MediaFormat.EBOOK, MediaFormat.AUDIOBOOK])
        # deluge (future client): 8 books → "6_to_10".
        add_books("deluge", 8, 100)
        # Manual imports (null) — excluded entirely.
        add_books(None, 4, 8000)
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["download_client_book_count_ranges"]
        assert [r["range"] for r in rows] == ["1", "2_to_5", "6_to_10", "11_to_25", "26_plus"]
        by_r = {r["range"]: r for r in rows}
        # qbittorrent: 1 distinct book, 2 editions, 2000 bytes total.
        assert by_r["1"] == {"range": "1", "client_count": 1, "book_count": 1, "size_bytes": 2000}
        assert by_r["2_to_5"] == {"range": "2_to_5", "client_count": 0, "book_count": 0, "size_bytes": 0}
        assert by_r["6_to_10"] == {"range": "6_to_10", "client_count": 1, "book_count": 8, "size_bytes": 800}
        assert by_r["11_to_25"] == {"range": "11_to_25", "client_count": 0, "book_count": 0, "size_bytes": 0}
        assert by_r["26_plus"] == {"range": "26_plus", "client_count": 0, "book_count": 0, "size_bytes": 0}
        # Sums reconcile to "library size with known download client."
        with_client = sum(r["size_bytes"] for r in rows)
        assert with_client == 2000 + 800
        assert body["library_size_bytes"] == with_client + 4 * 8000


def test_indexer_book_count_ranges_bucket_by_indexer_depth(tmp_path, monkeypatch):
    """Per-indexer-depth row aggregates: for each Edition.source, count
    distinct book_ids (one source supplying ebook + audiobook of the same
    title counts as ONE book, not two) then bucket the indexers. Five
    fixed rows. Editions with null source (manual imports) excluded."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()

        def add_books(source, n, per_size, formats=None):
            """Create n books, each with editions from `source`. If formats
            is given, create that many editions per book (same source)."""
            formats = formats or [MediaFormat.EBOOK]
            for i in range(n):
                book = Book(title=f"{source or 'M'}-{i}", author_id=author.id)
                session.add(book)
                session.flush()
                for j, fmt in enumerate(formats):
                    session.add(Edition(
                        book_id=book.id, format=fmt,
                        file_path=f"/{source or 'M'}-{i}-{j}",
                        size_bytes=per_size, source=source,
                    ))

        # Indexer "privatebooks": 1 distinct book but two editions of it
        # (ebook + audiobook). Should count as 1 book → "1" bucket, with
        # size = 2 * 1000 = 2000.
        add_books("privatebooks", 1, 1000, [MediaFormat.EBOOK, MediaFormat.AUDIOBOOK])
        # "abooks": 4 books → "2_to_5"
        add_books("abooks", 4, 250)
        # "torrentleech": 7 books → "6_to_10"
        add_books("torrentleech", 7, 100)
        # "iptorrents": 30 books → "26_plus"
        add_books("iptorrents", 30, 50)
        # Manual imports (null source): excluded entirely.
        add_books(None, 5, 8000)
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["indexer_book_count_ranges"]
        assert [r["range"] for r in rows] == ["1", "2_to_5", "6_to_10", "11_to_25", "26_plus"]
        by_r = {r["range"]: r for r in rows}
        # 1 distinct book × 2 editions × 1000 bytes = 2000 (book_count = 1, NOT 2).
        assert by_r["1"] == {"range": "1", "indexer_count": 1, "book_count": 1, "size_bytes": 2000}
        assert by_r["2_to_5"] == {"range": "2_to_5", "indexer_count": 1, "book_count": 4, "size_bytes": 1000}
        assert by_r["6_to_10"] == {"range": "6_to_10", "indexer_count": 1, "book_count": 7, "size_bytes": 700}
        assert by_r["11_to_25"] == {"range": "11_to_25", "indexer_count": 0, "book_count": 0, "size_bytes": 0}
        assert by_r["26_plus"] == {"range": "26_plus", "indexer_count": 1, "book_count": 30, "size_bytes": 1500}
        # Sums reconcile to "library size with known indexer."
        with_indexer = sum(r["size_bytes"] for r in rows)
        assert with_indexer == 2000 + 1000 + 700 + 1500  # 5200
        assert body["library_size_bytes"] == with_indexer + 5 * 8000


def test_language_book_count_ranges_bucket_by_language_depth(tmp_path, monkeypatch):
    """Per-language-depth row aggregates: for each language, count distinct
    imported books then bucket languages by that count. Five fixed rows.
    Books with null language are excluded entirely."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()

        def add_books(language, n, per_size):
            for i in range(n):
                book = Book(
                    title=f"{language or 'Unk'}-{i}",
                    author_id=author.id,
                    language=language,
                )
                session.add(book)
                session.flush()
                session.add(Edition(
                    book_id=book.id, format=MediaFormat.EBOOK,
                    file_path=f"/{language or 'Unk'}-{i}.epub", size_bytes=per_size,
                ))

        add_books("fr", 1, 1000)         # "1" bucket
        add_books("de", 5, 200)          # "2_to_5" boundary at upper edge → 1000
        add_books("es", 7, 100)          # "6_to_10" → 700
        add_books("en", 30, 50)          # "26_plus" → 1500
        # Null-language books — excluded entirely.
        add_books(None, 4, 8000)         # → 32000 of library not represented here
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["language_book_count_ranges"]
        assert [r["range"] for r in rows] == ["1", "2_to_5", "6_to_10", "11_to_25", "26_plus"]
        by_r = {r["range"]: r for r in rows}
        assert by_r["1"] == {"range": "1", "language_count": 1, "book_count": 1, "size_bytes": 1000}
        assert by_r["2_to_5"] == {"range": "2_to_5", "language_count": 1, "book_count": 5, "size_bytes": 1000}
        assert by_r["6_to_10"] == {"range": "6_to_10", "language_count": 1, "book_count": 7, "size_bytes": 700}
        assert by_r["11_to_25"] == {"range": "11_to_25", "language_count": 0, "book_count": 0, "size_bytes": 0}
        assert by_r["26_plus"] == {"range": "26_plus", "language_count": 1, "book_count": 30, "size_bytes": 1500}
        # Sums reconcile to "library size with known language" — not library_size_bytes.
        with_language = sum(r["size_bytes"] for r in rows)
        assert with_language == 1000 + 1000 + 700 + 1500  # 4200
        assert body["library_size_bytes"] == with_language + 4 * 8000


def test_publisher_book_count_ranges_bucket_by_publisher_depth(tmp_path, monkeypatch):
    """Per-publisher-depth row aggregates: for each publisher, count distinct
    imported books then bucket the publishers by that count. Five fixed
    rows. Books with null publisher are excluded entirely; punctuation/case
    variants ("Tor" vs "Tor Books") stay as distinct publishers."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()

        def add_books(publisher, n, per_size):
            for i in range(n):
                book = Book(
                    title=f"{publisher or 'Unk'}-{i}",
                    author_id=author.id,
                    publisher=publisher,
                )
                session.add(book)
                session.flush()
                session.add(Edition(
                    book_id=book.id, format=MediaFormat.EBOOK,
                    file_path=f"/{publisher or 'Unk'}-{i}.epub", size_bytes=per_size,
                ))

        # Tor Books: 1 book → "1"
        add_books("Tor Books", 1, 1000)
        # Tor (variant; not normalized): 4 → "2_to_5"
        add_books("Tor", 4, 250)
        # Penguin: 6 → "6_to_10" (boundary at lower edge)
        add_books("Penguin", 6, 100)
        # Random House: 30 → "26_plus"
        add_books("Random House", 30, 50)
        # Books with null publisher — excluded entirely.
        add_books(None, 5, 8000)
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["publisher_book_count_ranges"]
        assert [r["range"] for r in rows] == ["1", "2_to_5", "6_to_10", "11_to_25", "26_plus"]
        by_r = {r["range"]: r for r in rows}
        assert by_r["1"] == {"range": "1", "publisher_count": 1, "book_count": 1, "size_bytes": 1000}
        # "Tor" (4 books) — 1 publisher in this bucket; "Tor Books" is its own
        # row in "1" since variants stay distinct.
        assert by_r["2_to_5"] == {"range": "2_to_5", "publisher_count": 1, "book_count": 4, "size_bytes": 1000}
        assert by_r["6_to_10"] == {"range": "6_to_10", "publisher_count": 1, "book_count": 6, "size_bytes": 600}
        assert by_r["11_to_25"] == {"range": "11_to_25", "publisher_count": 0, "book_count": 0, "size_bytes": 0}
        assert by_r["26_plus"] == {"range": "26_plus", "publisher_count": 1, "book_count": 30, "size_bytes": 1500}
        # Sums reconcile to "library size with known publisher" — the
        # 5 null-publisher books at 8000 each (= 40000) are excluded.
        with_publisher = sum(r["size_bytes"] for r in rows)
        assert with_publisher == 1000 + 1000 + 600 + 1500  # 4100
        assert body["library_size_bytes"] == with_publisher + 5 * 8000


def test_series_book_count_ranges_bucket_by_series_depth(tmp_path, monkeypatch):
    """Per-series-depth row aggregates: for each series, count distinct
    imported books then bucket the *series* by that count. Five fixed
    rows (1, 2-5, 6-10, 11-25, 26+). Standalone books (null series_id)
    are excluded entirely — sums DO NOT reconcile to library_size_bytes,
    they reconcile to 'library size in series'."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        # Series A: 1 book → "1"
        s_one = Series(name="OneBook", author_id=author.id)
        # Series B: 4 books → "2_to_5"
        s_few = Series(name="Tetralogy", author_id=author.id)
        # Series C: 8 books → "6_to_10"
        s_some = Series(name="Octology", author_id=author.id)
        # Series D: 30 books → "26_plus"
        s_lots = Series(name="LongRunning", author_id=author.id)
        session.add_all([s_one, s_few, s_some, s_lots])
        session.flush()

        def add_books(series, n, per_size):
            for i in range(n):
                book = Book(
                    title=f"{series.name}-{i}",
                    author_id=author.id,
                    series_id=series.id,
                )
                session.add(book)
                session.flush()
                session.add(Edition(
                    book_id=book.id, format=MediaFormat.EBOOK,
                    file_path=f"/{series.name}-{i}.epub", size_bytes=per_size,
                ))

        add_books(s_one, 1, 1000)        # 1000 in series, "1" bucket
        add_books(s_few, 4, 250)         # 1000 in series, "2_to_5"
        add_books(s_some, 8, 100)        # 800 in series, "6_to_10"
        add_books(s_lots, 30, 50)        # 1500 in series, "26_plus"
        # Standalone book — must be excluded from series sums entirely.
        b_standalone = Book(title="Solo", author_id=author.id)
        session.add(b_standalone)
        session.flush()
        session.add(Edition(book_id=b_standalone.id, format=MediaFormat.EBOOK,
                            file_path="/solo.epub", size_bytes=8000))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["series_book_count_ranges"]
        assert [r["range"] for r in rows] == ["1", "2_to_5", "6_to_10", "11_to_25", "26_plus"]
        by_r = {r["range"]: r for r in rows}
        assert by_r["1"] == {"range": "1", "series_count": 1, "book_count": 1, "size_bytes": 1000}
        assert by_r["2_to_5"] == {"range": "2_to_5", "series_count": 1, "book_count": 4, "size_bytes": 1000}
        assert by_r["6_to_10"] == {"range": "6_to_10", "series_count": 1, "book_count": 8, "size_bytes": 800}
        assert by_r["11_to_25"] == {"range": "11_to_25", "series_count": 0, "book_count": 0, "size_bytes": 0}
        assert by_r["26_plus"] == {"range": "26_plus", "series_count": 1, "book_count": 30, "size_bytes": 1500}
        # Series buckets sum to "library size in series" — NOT to
        # library_size_bytes (the standalone 8000 is excluded).
        in_series = sum(r["size_bytes"] for r in rows)
        assert in_series == 1000 + 1000 + 800 + 1500  # 4300
        assert in_series < body["library_size_bytes"]
        assert body["library_size_bytes"] == in_series + 8000


def test_author_book_count_ranges_bucket_by_author_depth(tmp_path, monkeypatch):
    """Per-author-depth row aggregates: for each author, count distinct
    imported books then bucket the *authors* by that count. Five fixed
    rows: 1, 2-5, 6-10, 11-25, 26+. Boundaries inclusive on the upper
    edge: 5 books → 2_to_5; 6 → 6_to_10; 25 → 11_to_25; 26 → 26_plus.
    Authors with no imported content are excluded entirely."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        # Author A: 1 book → "1" bucket
        a_one = Author(name="One")
        # Author B: 3 books → "2_to_5"
        b_few = Author(name="Few")
        # Author C: 7 books → "6_to_10"
        c_some = Author(name="Some")
        # Author D: 15 books → "11_to_25"
        d_many = Author(name="Many")
        # Author E: 26 books → "26_plus" (boundary case)
        e_lots = Author(name="Lots")
        # Author F: 0 imported books — must NOT appear in any bucket.
        f_empty = Author(name="Empty")
        session.add_all([a_one, b_few, c_some, d_many, e_lots, f_empty])
        session.flush()

        def add_books(author, n, per_book_size):
            for i in range(n):
                book = Book(title=f"{author.name}-{i}", author_id=author.id)
                session.add(book)
                session.flush()
                session.add(Edition(
                    book_id=book.id, format=MediaFormat.EBOOK,
                    file_path=f"/{author.name}-{i}.epub", size_bytes=per_book_size,
                ))

        add_books(a_one, 1, 1000)
        add_books(b_few, 3, 500)         # 1500 total
        add_books(c_some, 7, 100)        # 700 total
        add_books(d_many, 15, 200)       # 3000 total
        add_books(e_lots, 26, 50)        # 1300 total
        # Author F seeded with one book that has no imported edition
        # — null file_path. Must not move them into any bucket.
        b_pending = Book(title="Pending", author_id=f_empty.id)
        session.add(b_pending)
        session.flush()
        session.add(Edition(book_id=b_pending.id, format=MediaFormat.EBOOK, size_bytes=999))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["author_book_count_ranges"]
        assert [r["range"] for r in rows] == ["1", "2_to_5", "6_to_10", "11_to_25", "26_plus"]
        by_r = {r["range"]: r for r in rows}
        # "1": Author A with 1 book × 1000 bytes.
        assert by_r["1"] == {"range": "1", "author_count": 1, "book_count": 1, "size_bytes": 1000}
        # "2_to_5": Author B with 3 books × 500 bytes = 1500.
        assert by_r["2_to_5"] == {"range": "2_to_5", "author_count": 1, "book_count": 3, "size_bytes": 1500}
        # "6_to_10": Author C with 7 books × 100 bytes = 700.
        assert by_r["6_to_10"] == {"range": "6_to_10", "author_count": 1, "book_count": 7, "size_bytes": 700}
        # "11_to_25": Author D with 15 books × 200 bytes = 3000.
        assert by_r["11_to_25"] == {"range": "11_to_25", "author_count": 1, "book_count": 15, "size_bytes": 3000}
        # "26_plus": Author E with 26 books × 50 bytes = 1300 (boundary).
        assert by_r["26_plus"] == {"range": "26_plus", "author_count": 1, "book_count": 26, "size_bytes": 1300}
        # All buckets together must sum to library_size_bytes (Author F excluded).
        assert sum(r["size_bytes"] for r in rows) == body["library_size_bytes"]


def test_edition_size_ranges_bucket_by_file_size(tmp_path, monkeypatch):
    """Per-edition-size row aggregates editions into binary file-size buckets:
    tiny <1MiB, small <10MiB, medium <100MiB, large <1GiB, huge >=1GiB,
    plus unknown (null size_bytes). Boundary inclusive on the upper edge:
    1MiB lands in 'small' not 'tiny' (we use strict < comparisons)."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    KIB = 1024
    MIB = KIB * 1024
    GIB = MIB * 1024
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        # One edition per bucket plus boundary cases.
        cases = [
            ("PDF_TINY", 500 * KIB),               # tiny
            ("EPUB_SMALL_BD_LO", MIB - 1),         # tiny — just below 1 MiB
            ("EPUB_SMALL_BD", MIB),                # small (boundary: < uses strict)
            ("EPUB_MID_SMALL", 5 * MIB),           # small
            ("CBZ_MEDIUM_BD", 10 * MIB),           # medium (boundary)
            ("CBZ_MEDIUM", 50 * MIB),              # medium
            ("AUDIO_LARGE_BD", 100 * MIB),         # large (boundary)
            ("AUDIO_LARGE", 500 * MIB),            # large
            ("AUDIO_HUGE", 2 * GIB),               # huge
            ("UNK", None),                         # unknown
        ]
        for i, (title, sz) in enumerate(cases):
            book = Book(title=f"{title}{i}", author_id=author.id)
            session.add(book)
            session.flush()
            session.add(Edition(book_id=book.id, format=MediaFormat.EBOOK,
                                file_path=f"/{title}{i}.epub", size_bytes=sz))
        # Pre-import row (file_path null) — must not appear at all.
        session.add(Edition(book_id=book.id, format=MediaFormat.AUDIOBOOK, size_bytes=999))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["edition_size_ranges"]
        assert [r["range"] for r in rows] == [
            "tiny", "small", "medium", "large", "huge", "unknown",
        ]
        by_r = {r["range"]: r for r in rows}
        # tiny: 500KiB + (MIB-1) = 2 editions.
        assert by_r["tiny"]["count"] == 2
        assert by_r["tiny"]["size_bytes"] == 500 * KIB + (MIB - 1)
        # small: MIB (boundary) + 5MIB = 2 editions.
        assert by_r["small"]["count"] == 2
        assert by_r["small"]["size_bytes"] == MIB + 5 * MIB
        # medium: 10MIB (boundary) + 50MIB = 2 editions.
        assert by_r["medium"]["count"] == 2
        assert by_r["medium"]["size_bytes"] == 10 * MIB + 50 * MIB
        # large: 100MIB (boundary) + 500MIB = 2 editions.
        assert by_r["large"]["count"] == 2
        assert by_r["large"]["size_bytes"] == 100 * MIB + 500 * MIB
        # huge: 2GIB.
        assert by_r["huge"]["count"] == 1
        assert by_r["huge"]["size_bytes"] == 2 * GIB
        # unknown: 1 edition with null size_bytes; bucket sums to 0.
        assert by_r["unknown"] == {"range": "unknown", "count": 1, "size_bytes": 0}
        # Known-size buckets must sum to library_size_bytes (unknown adds 0).
        assert sum(r["size_bytes"] for r in rows) == body["library_size_bytes"]


def test_page_count_ranges_disjoint_buckets(tmp_path, monkeypatch):
    """Per-page-count breakdown buckets imported editions into six fixed
    disjoint windows by Book.page_count. Boundaries are inclusive on the
    upper edge: 100 lands in 0_to_100, 101 in 101_to_300, etc. Null
    page_count buckets as 'unknown'. Sums reconcile to library_size_bytes."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        # One book per bucket including boundary cases.
        b_a = Book(title="A", author_id=author.id, page_count=80)      # 0_to_100
        b_b = Book(title="B", author_id=author.id, page_count=100)     # 0_to_100 boundary
        b_c = Book(title="C", author_id=author.id, page_count=250)     # 101_to_300
        b_d = Book(title="D", author_id=author.id, page_count=420)     # 301_to_500
        b_e = Book(title="E", author_id=author.id, page_count=700)     # 501_to_800
        b_f = Book(title="F", author_id=author.id, page_count=1200)    # 801_plus
        b_g = Book(title="G", author_id=author.id, page_count=None)    # unknown
        session.add_all([b_a, b_b, b_c, b_d, b_e, b_f, b_g])
        session.flush()
        for book, sz in [(b_a, 100), (b_b, 200), (b_c, 400), (b_d, 800),
                         (b_e, 1600), (b_f, 3200), (b_g, 50)]:
            session.add(Edition(book_id=book.id, format=MediaFormat.EBOOK,
                                file_path=f"/{book.title}.epub", size_bytes=sz))
        # Pre-import row — must not appear in any bucket.
        session.add(Edition(book_id=b_a.id, format=MediaFormat.AUDIOBOOK, size_bytes=999))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["page_count_ranges"]
        assert [r["range"] for r in rows] == [
            "0_to_100", "101_to_300", "301_to_500", "501_to_800", "801_plus", "unknown",
        ]
        by_range = {r["range"]: r for r in rows}
        # 80 + 100 = 300 (b_a + b_b sum into the same bucket).
        assert by_range["0_to_100"] == {"range": "0_to_100", "count": 2, "size_bytes": 300}
        assert by_range["101_to_300"] == {"range": "101_to_300", "count": 1, "size_bytes": 400}
        assert by_range["301_to_500"] == {"range": "301_to_500", "count": 1, "size_bytes": 800}
        assert by_range["501_to_800"] == {"range": "501_to_800", "count": 1, "size_bytes": 1600}
        assert by_range["801_plus"] == {"range": "801_plus", "count": 1, "size_bytes": 3200}
        assert by_range["unknown"] == {"range": "unknown", "count": 1, "size_bytes": 50}
        # Disjoint buckets must sum to library_size_bytes.
        assert sum(r["size_bytes"] for r in rows) == body["library_size_bytes"]


def test_languages_breakdown_groups_and_buckets_unknown(tmp_path, monkeypatch):
    """Per-language row aggregates imported editions by Book.language. Codes
    are normalized at the metadata layer (en/eng map to en), so identical
    language codes fold together. Null buckets as 'unknown'."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        b1 = Book(title="X1", author_id=author.id, language="en")
        b2 = Book(title="X2", author_id=author.id, language="en")
        b3 = Book(title="X3", author_id=author.id, language="fr")
        b4 = Book(title="X4", author_id=author.id, language=None)
        session.add_all([b1, b2, b3, b4])
        session.flush()
        session.add(Edition(book_id=b1.id, format=MediaFormat.EBOOK, file_path="/1.epub", size_bytes=1000))
        session.add(Edition(book_id=b2.id, format=MediaFormat.EBOOK, file_path="/2.epub", size_bytes=2500))
        session.add(Edition(book_id=b3.id, format=MediaFormat.EBOOK, file_path="/3.epub", size_bytes=4000))
        session.add(Edition(book_id=b4.id, format=MediaFormat.COMIC, file_path="/4.cbz", size_bytes=500))
        # Pre-import row — must not appear.
        session.add(Edition(book_id=b1.id, format=MediaFormat.AUDIOBOOK, size_bytes=999))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["languages"]
        assert len(rows) == 3
        # Sorted by size desc: fr (4000) > en (3500) > unknown (500).
        assert [r["language"] for r in rows] == ["fr", "en", "unknown"]
        by_lang = {r["language"]: r for r in rows}
        # Two English editions fold together.
        assert by_lang["en"] == {"language": "en", "count": 2, "size_bytes": 3500}
        assert by_lang["fr"] == {"language": "fr", "count": 1, "size_bytes": 4000}
        assert by_lang["unknown"] == {"language": "unknown", "count": 1, "size_bytes": 500}


def test_publishers_breakdown_groups_and_buckets_unknown(tmp_path, monkeypatch):
    """Per-publisher row aggregates imported editions by Book.publisher.
    Same-name publishers fold; null publisher buckets as 'unknown';
    sorted by size desc. Punctuation/case variants stay as distinct
    rows — that's the operator's call to clean up, not ours."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        # Two Tor Books titles — should fold into one row.
        b1 = Book(title="X1", author_id=author.id, publisher="Tor Books")
        b2 = Book(title="X2", author_id=author.id, publisher="Tor Books")
        # Distinct case/punctuation — must remain separate.
        b3 = Book(title="X3", author_id=author.id, publisher="Tor")
        # Unknown publisher.
        b4 = Book(title="X4", author_id=author.id, publisher=None)
        session.add_all([b1, b2, b3, b4])
        session.flush()
        session.add(Edition(book_id=b1.id, format=MediaFormat.EBOOK, file_path="/1.epub", size_bytes=1000))
        session.add(Edition(book_id=b2.id, format=MediaFormat.EBOOK, file_path="/2.epub", size_bytes=2500))
        session.add(Edition(book_id=b3.id, format=MediaFormat.EBOOK, file_path="/3.epub", size_bytes=4000))
        session.add(Edition(book_id=b4.id, format=MediaFormat.COMIC, file_path="/4.cbz", size_bytes=500))
        # Pre-import row — must not appear.
        session.add(Edition(book_id=b1.id, format=MediaFormat.AUDIOBOOK, size_bytes=999))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["publishers"]
        assert len(rows) == 3
        # Sorted by size desc: Tor (4000) > Tor Books (3500) > unknown (500).
        assert [r["publisher"] for r in rows] == ["Tor", "Tor Books", "unknown"]
        by_pub = {r["publisher"]: r for r in rows}
        # Two Tor Books editions fold together.
        assert by_pub["Tor Books"] == {"publisher": "Tor Books", "count": 2, "size_bytes": 3500}
        assert by_pub["Tor"] == {"publisher": "Tor", "count": 1, "size_bytes": 4000}
        assert by_pub["unknown"] == {"publisher": "unknown", "count": 1, "size_bytes": 500}


def test_description_states_split_by_description_presence(tmp_path, monkeypatch):
    """Per-description-presence row aggregates imported editions by
    Book.description IS NULL — same axis logic as isbn/cover, rounding out
    the trio of rescan-fillable Book fields."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        b_with = Book(title="W", author_id=author.id, description="A long description.")
        b_without = Book(title="N", author_id=author.id, description=None)
        session.add_all([b_with, b_without])
        session.flush()
        session.add(Edition(book_id=b_with.id, format=MediaFormat.EBOOK, file_path="/w.epub", size_bytes=1500))
        session.add(Edition(book_id=b_without.id, format=MediaFormat.EBOOK, file_path="/n.epub", size_bytes=4000))
        # Pre-import row on a described book — must not appear.
        session.add(Edition(book_id=b_with.id, format=MediaFormat.AUDIOBOOK, size_bytes=999))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["description_states"]
        assert [r["state"] for r in rows] == ["with_description", "without_description"]
        by_state = {r["state"]: r for r in rows}
        assert by_state["with_description"] == {"state": "with_description", "count": 1, "size_bytes": 1500}
        assert by_state["without_description"] == {"state": "without_description", "count": 1, "size_bytes": 4000}
        # Two disjoint buckets must sum to library_size_bytes.
        assert sum(r["size_bytes"] for r in rows) == body["library_size_bytes"]


def test_cover_states_split_by_cover_presence(tmp_path, monkeypatch):
    """Per-cover-presence row aggregates imported editions by Book.cover_url.
    Empty-string covers are not null and bucket as 'has cover' — matches the
    same boundary as ISBN."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        b_with = Book(title="W", author_id=author.id, cover_url="https://example.com/x.jpg")
        b_without = Book(title="N", author_id=author.id, cover_url=None)
        session.add_all([b_with, b_without])
        session.flush()
        session.add(Edition(book_id=b_with.id, format=MediaFormat.EBOOK, file_path="/w.epub", size_bytes=1500))
        session.add(Edition(book_id=b_without.id, format=MediaFormat.EBOOK, file_path="/n.epub", size_bytes=4000))
        # Pre-import row on a covered book — must not appear.
        session.add(Edition(book_id=b_with.id, format=MediaFormat.AUDIOBOOK, size_bytes=999))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["cover_states"]
        assert [r["state"] for r in rows] == ["with_cover", "without_cover"]
        by_state = {r["state"]: r for r in rows}
        assert by_state["with_cover"] == {"state": "with_cover", "count": 1, "size_bytes": 1500}
        assert by_state["without_cover"] == {"state": "without_cover", "count": 1, "size_bytes": 4000}
        # Two disjoint buckets must sum to library_size_bytes.
        assert sum(r["size_bytes"] for r in rows) == body["library_size_bytes"]


def test_isbn_states_split_by_isbn_presence(tmp_path, monkeypatch):
    """Per-ISBN-presence row aggregates imported editions by Book.isbn13.
    Empty-string ISBNs are *not* null, so they're treated as 'has ISBN' —
    documenting the boundary helps operator interpret the breakdown."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        b_with = Book(title="W", author_id=author.id, isbn13="9781234567890")
        b_without = Book(title="N", author_id=author.id, isbn13=None)
        session.add_all([b_with, b_without])
        session.flush()
        session.add(Edition(book_id=b_with.id, format=MediaFormat.EBOOK, file_path="/w.epub", size_bytes=1500))
        session.add(Edition(book_id=b_without.id, format=MediaFormat.EBOOK, file_path="/n.epub", size_bytes=4000))
        # Pre-import row on a book with ISBN — must not appear.
        session.add(Edition(book_id=b_with.id, format=MediaFormat.AUDIOBOOK, size_bytes=999))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["isbn_states"]
        assert [r["state"] for r in rows] == ["with_isbn", "without_isbn"]
        by_state = {r["state"]: r for r in rows}
        assert by_state["with_isbn"] == {"state": "with_isbn", "count": 1, "size_bytes": 1500}
        assert by_state["without_isbn"] == {"state": "without_isbn", "count": 1, "size_bytes": 4000}
        # Two disjoint buckets must sum to library_size_bytes.
        assert sum(r["size_bytes"] for r in rows) == body["library_size_bytes"]


def test_series_monitor_states_breakdown_three_buckets(tmp_path, monkeypatch):
    """Per-series-monitor-state has three buckets so totals reconcile to
    library_size_bytes: monitored series, unmonitored series, no_series
    (books with null series_id)."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        s1 = Series(name="Watched", author_id=author.id, monitored=True)
        s2 = Series(name="Archived", author_id=author.id, monitored=False)
        session.add_all([s1, s2])
        session.flush()
        b_mon = Book(title="M", author_id=author.id, series_id=s1.id)
        b_unmon = Book(title="U", author_id=author.id, series_id=s2.id)
        b_solo = Book(title="Solo", author_id=author.id)  # no series_id
        session.add_all([b_mon, b_unmon, b_solo])
        session.flush()
        session.add(Edition(book_id=b_mon.id, format=MediaFormat.EBOOK, file_path="/m.epub", size_bytes=1000))
        session.add(Edition(book_id=b_unmon.id, format=MediaFormat.EBOOK, file_path="/u.epub", size_bytes=2500))
        session.add(Edition(book_id=b_solo.id, format=MediaFormat.EBOOK, file_path="/s.epub", size_bytes=4000))
        # Pre-import row on a monitored-series book — must not appear.
        session.add(Edition(book_id=b_mon.id, format=MediaFormat.AUDIOBOOK, size_bytes=999))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["series_monitor_states"]
        assert [r["state"] for r in rows] == ["monitored", "unmonitored", "no_series"]
        by_state = {r["state"]: r for r in rows}
        assert by_state["monitored"] == {"state": "monitored", "count": 1, "size_bytes": 1000}
        assert by_state["unmonitored"] == {"state": "unmonitored", "count": 1, "size_bytes": 2500}
        assert by_state["no_series"] == {"state": "no_series", "count": 1, "size_bytes": 4000}
        # Three disjoint buckets must sum to library_size_bytes.
        assert sum(r["size_bytes"] for r in rows) == body["library_size_bytes"]


def test_author_monitor_states_breakdown_splits_by_author(tmp_path, monkeypatch):
    """Per-author-monitor-state row aggregates imported editions split by
    Author.monitored, joining through Book. A monitored author's
    unmonitored book still counts as monitored-author bytes — this
    breakdown is about author state, not book state."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        a1 = Author(name="Monitored", monitored=True)
        a2 = Author(name="Archived", monitored=False)
        session.add_all([a1, a2])
        session.flush()
        # a1: two editions, one on a monitored book, one on an unmonitored
        # book — both still count as "monitored-author" bytes.
        b1 = Book(title="M1", author_id=a1.id, monitored=True)
        b2 = Book(title="M2", author_id=a1.id, monitored=False)
        # a2: one edition on a monitored book — still counts as
        # "unmonitored-author" because the author is the axis here.
        b3 = Book(title="A1", author_id=a2.id, monitored=True)
        session.add_all([b1, b2, b3])
        session.flush()
        session.add(Edition(book_id=b1.id, format=MediaFormat.EBOOK, file_path="/m1.epub", size_bytes=1000))
        session.add(Edition(book_id=b2.id, format=MediaFormat.EBOOK, file_path="/m2.epub", size_bytes=2500))
        session.add(Edition(book_id=b3.id, format=MediaFormat.COMIC, file_path="/a1.cbz", size_bytes=500))
        # Pre-import row on a monitored author — must not appear.
        session.add(Edition(book_id=b1.id, format=MediaFormat.AUDIOBOOK, size_bytes=999))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["author_monitor_states"]
        assert [r["state"] for r in rows] == ["monitored", "unmonitored"]
        by_state = {r["state"]: r for r in rows}
        assert by_state["monitored"] == {"state": "monitored", "count": 2, "size_bytes": 3500}
        assert by_state["unmonitored"] == {"state": "unmonitored", "count": 1, "size_bytes": 500}


def test_monitor_states_breakdown_splits_monitored(tmp_path, monkeypatch):
    """Per-monitor-state row aggregates imported editions split by Book.monitored.
    Always two rows in fixed order (monitored, unmonitored), even if one is empty."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        # Two monitored books, one unmonitored.
        b1 = Book(title="M1", author_id=author.id, monitored=True)
        b2 = Book(title="M2", author_id=author.id, monitored=True)
        b3 = Book(title="U1", author_id=author.id, monitored=False)
        session.add_all([b1, b2, b3])
        session.flush()
        # Monitored: two editions totalling 3500 bytes.
        session.add(Edition(book_id=b1.id, format=MediaFormat.EBOOK, file_path="/m1.epub", size_bytes=1000))
        session.add(Edition(book_id=b2.id, format=MediaFormat.EBOOK, file_path="/m2.epub", size_bytes=2500))
        # Unmonitored: one edition.
        session.add(Edition(book_id=b3.id, format=MediaFormat.COMIC, file_path="/u1.cbz", size_bytes=500))
        # Pre-import row on a monitored book — must not appear.
        session.add(Edition(book_id=b1.id, format=MediaFormat.AUDIOBOOK, size_bytes=999))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["monitor_states"]
        assert [r["state"] for r in rows] == ["monitored", "unmonitored"]
        by_state = {r["state"]: r for r in rows}
        assert by_state["monitored"] == {"state": "monitored", "count": 2, "size_bytes": 3500}
        assert by_state["unmonitored"] == {"state": "unmonitored", "count": 1, "size_bytes": 500}


def test_indexers_breakdown_groups_by_source(tmp_path, monkeypatch):
    """Per-indexer row aggregates imported editions by Edition.source.
    Null source bucketed as "manual"; sorted by size desc."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        b = Book(title="X", author_id=author.id)
        session.add(b)
        session.flush()
        # Two editions from "privatebooks" (different formats — should fold together)
        session.add(Edition(book_id=b.id, format=MediaFormat.EBOOK, file_path="/a.epub", source="privatebooks", size_bytes=1000))
        session.add(Edition(book_id=b.id, format=MediaFormat.AUDIOBOOK, file_path="/a/", source="privatebooks", size_bytes=5_000_000))
        # One from "abooks"
        b2 = Book(title="Y", author_id=author.id)
        session.add(b2)
        session.flush()
        session.add(Edition(book_id=b2.id, format=MediaFormat.EBOOK, file_path="/b.epub", source="abooks", size_bytes=2000))
        # Manual import (no source)
        b3 = Book(title="Z", author_id=author.id)
        session.add(b3)
        session.flush()
        session.add(Edition(book_id=b3.id, format=MediaFormat.COMIC, file_path="/c.cbz", source=None, size_bytes=500))
        # Pre-import row with file_path null but a source — must not appear
        session.add(Edition(book_id=b.id, format=MediaFormat.MAGAZINE, source="ghost", size_bytes=999))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["indexers"]
        assert len(rows) == 3
        assert [r["source"] for r in rows] == ["privatebooks", "abooks", "manual"]
        by_src = {r["source"]: r for r in rows}
        assert by_src["privatebooks"] == {"source": "privatebooks", "count": 2, "size_bytes": 5_001_000}
        assert by_src["abooks"] == {"source": "abooks", "count": 1, "size_bytes": 2000}
        assert by_src["manual"] == {"source": "manual", "count": 1, "size_bytes": 500}


def test_qualities_breakdown_groups_by_format_and_quality(tmp_path, monkeypatch):
    """Per-quality row exists for each (format, quality) bucket of imported
    editions, sorted by size desc, with null quality bucketed as "unknown"."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        b1 = Book(title="X", author_id=author.id)
        b2 = Book(title="Y", author_id=author.id)
        session.add_all([b1, b2])
        session.flush()
        # Two epubs (different books, same quality bucket — should fold into one row)
        session.add(Edition(book_id=b1.id, format=MediaFormat.EBOOK, file_path="/a.epub", quality="epub", size_bytes=1000))
        session.add(Edition(book_id=b2.id, format=MediaFormat.EBOOK, file_path="/b.epub", quality="epub", size_bytes=2000))
        # One mp3 audiobook
        session.add(Edition(book_id=b1.id, format=MediaFormat.AUDIOBOOK, file_path="/a/", quality="mp3", size_bytes=5_000_000))
        # One legacy edition with no quality stamp
        session.add(Edition(book_id=b2.id, format=MediaFormat.COMIC, file_path="/c.cbz", quality=None, size_bytes=500))
        # Pre-import row (file_path null) — must not appear at all
        session.add(Edition(book_id=b1.id, format=MediaFormat.MAGAZINE, quality="pdf", size_bytes=999))
        session.commit()

    with TestClient(app) as c:
        body = c.get("/api/system/stats").json()
        rows = body["qualities"]
        # Expect exactly three rows: (audiobook,mp3), (ebook,epub), (comic,unknown).
        assert len(rows) == 3
        # Sorted by size desc: audiobook 5MB > ebook 3000 > comic 500.
        assert [(r["format"], r["quality"]) for r in rows] == [
            ("audiobook", "mp3"),
            ("ebook", "epub"),
            ("comic", "unknown"),
        ]
        by_key = {(r["format"], r["quality"]): r for r in rows}
        assert by_key[("ebook", "epub")] == {
            "format": "ebook", "quality": "epub", "count": 2, "size_bytes": 3000,
        }
        assert by_key[("audiobook", "mp3")]["count"] == 1
        assert by_key[("audiobook", "mp3")]["size_bytes"] == 5_000_000
        assert by_key[("comic", "unknown")]["count"] == 1
        assert by_key[("comic", "unknown")]["size_bytes"] == 500


def test_authors_endpoint_includes_size_bytes(tmp_path, monkeypatch):
    """Per-author size sums imported editions across all of that author's books,
    excludes editions whose file_path is null, and is independent across authors."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        a1 = Author(name="Alpha")
        a2 = Author(name="Beta")
        session.add_all([a1, a2])
        session.flush()
        b1 = Book(title="A1", author_id=a1.id)
        b2 = Book(title="A2", author_id=a1.id)
        b3 = Book(title="B1", author_id=a2.id)
        session.add_all([b1, b2, b3])
        session.flush()
        # Alpha: two imported editions across two books + one pre-import row.
        session.add(Edition(book_id=b1.id, format=MediaFormat.EBOOK, file_path="/a1.epub", size_bytes=1000))
        session.add(Edition(book_id=b2.id, format=MediaFormat.EBOOK, file_path="/a2.epub", size_bytes=2500))
        session.add(Edition(book_id=b2.id, format=MediaFormat.COMIC, size_bytes=999))  # null file_path
        # Beta: one imported edition.
        session.add(Edition(book_id=b3.id, format=MediaFormat.EBOOK, file_path="/b1.epub", size_bytes=4000))
        session.commit()
        a1_id, a2_id = a1.id, a2.id

    with TestClient(app) as c:
        rows = c.get("/api/authors").json()
        by_id = {r["id"]: r for r in rows}
        assert by_id[a1_id]["size_bytes"] == 3500
        assert by_id[a2_id]["size_bytes"] == 4000

        single = c.get(f"/api/authors/{a1_id}").json()
        assert single["size_bytes"] == 3500


def test_series_endpoint_includes_size_bytes(tmp_path, monkeypatch):
    """Per-series size sums imported editions across the series' books,
    excludes editions whose file_path is null, and ignores books not in the series."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        s1 = Series(name="Cantos", author_id=author.id)
        s2 = Series(name="Other", author_id=author.id)
        session.add_all([s1, s2])
        session.flush()
        # s1: two imported editions across two books + one null file_path row.
        b1 = Book(title="Hyperion", author_id=author.id, series_id=s1.id)
        b2 = Book(title="Fall of Hyperion", author_id=author.id, series_id=s1.id)
        # s2: one imported edition.
        b3 = Book(title="Endymion", author_id=author.id, series_id=s2.id)
        # Standalone book (no series) — must not bleed into either total.
        b4 = Book(title="Solo", author_id=author.id)
        session.add_all([b1, b2, b3, b4])
        session.flush()
        session.add(Edition(book_id=b1.id, format=MediaFormat.EBOOK, file_path="/h.epub", size_bytes=1500))
        session.add(Edition(book_id=b2.id, format=MediaFormat.EBOOK, file_path="/foh.epub", size_bytes=2500))
        session.add(Edition(book_id=b2.id, format=MediaFormat.COMIC, size_bytes=999))  # null file_path
        session.add(Edition(book_id=b3.id, format=MediaFormat.EBOOK, file_path="/e.epub", size_bytes=4000))
        session.add(Edition(book_id=b4.id, format=MediaFormat.EBOOK, file_path="/s.epub", size_bytes=8000))
        session.commit()
        s1_id, s2_id = s1.id, s2.id

    with TestClient(app) as c:
        rows = c.get("/api/series").json()
        by_id = {r["id"]: r for r in rows}
        assert by_id[s1_id]["size_bytes"] == 4000
        assert by_id[s2_id]["size_bytes"] == 4000

        single = c.get(f"/api/series/{s1_id}").json()
        assert single["size_bytes"] == 4000


def test_backfill_edition_sizes_idempotent(tmp_path, monkeypatch):
    """Running backfill twice doesn't churn books that already have sizes,
    and skips editions whose file went missing on disk."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    real = tmp_path / "real.epub"
    real.write_bytes(b"x" * 256)
    missing = tmp_path / "gone.epub"
    # Don't create `missing`.

    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        book = Book(title="X", author_id=author.id)
        session.add(book)
        session.flush()
        session.add(Edition(book_id=book.id, format=MediaFormat.EBOOK, file_path=str(real)))
        session.add(Edition(book_id=book.id, format=MediaFormat.COMIC, file_path=str(missing)))
        session.commit()

    out = backfill_edition_sizes()
    assert out == {"scanned": 2, "updated": 1, "missing_files": 1}

    # Second run: nothing left to size (the real one is already stamped, the
    # missing one stays null because the file is still gone).
    out = backfill_edition_sizes()
    assert out == {"scanned": 1, "updated": 0, "missing_files": 1}
