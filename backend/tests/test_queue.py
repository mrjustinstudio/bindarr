"""Queue list endpoint — order param + status filter."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.main import app
from bindarr.models import Author, Book, Grab, GrabStatus, MediaFormat  # noqa: F401


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def _seed_failed_grabs():
    """Three failed grabs at distinct ages so order is unambiguous."""
    now = datetime.now()
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        book = Book(title="X", author_id=author.id)
        session.add(book)
        session.flush()
        for i, age_days in enumerate([1, 30, 7]):
            session.add(Grab(
                book_id=book.id,
                release_title=f"r-{age_days}",
                info_hash=f"{i:02d}" * 20,
                indexer="test",
                format=MediaFormat.EBOOK,
                status=GrabStatus.FAILED,
                error=f"err {age_days}d",
                created_at=now - timedelta(days=age_days),
            ))
        session.commit()


def test_queue_attention_counts_failed_and_stuck():
    """Attention endpoint returns failed count + stuck (active >= 24h)
    count as two separate signals — the sidebar badge is fine being
    blunt about totals, but the operator wants to know what kind of
    thing needs attention."""
    now = datetime.now()
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        book = Book(title="X", author_id=author.id)
        session.add(book)
        session.flush()
        # Two failed (always count, regardless of age).
        for i in range(2):
            session.add(Grab(
                book_id=book.id, release_title=f"f{i}", info_hash=f"a{i}" * 20,
                indexer="t", format=MediaFormat.EBOOK,
                status=GrabStatus.FAILED, created_at=now - timedelta(hours=1),
            ))
        # Three GRABBED: only the older two count as stuck. The fresh
        # one is in-flight, not stuck.
        for i, hours in enumerate([1, 25, 48]):
            session.add(Grab(
                book_id=book.id, release_title=f"g{i}", info_hash=f"b{i}" * 20,
                indexer="t", format=MediaFormat.EBOOK,
                status=GrabStatus.GRABBED, created_at=now - timedelta(hours=hours),
            ))
        # An IMPORTING grab past the threshold also counts as stuck —
        # an importing job that's hung for a day means the import
        # pipeline hit something weird.
        session.add(Grab(
            book_id=book.id, release_title="i0", info_hash="c" * 40,
            indexer="t", format=MediaFormat.EBOOK,
            status=GrabStatus.IMPORTING, created_at=now - timedelta(hours=30),
        ))
        session.commit()
    with TestClient(app) as c:
        body = c.get("/api/queue/attention").json()
        # Book.status defaults to WANTED on insert; the seeded book is
        # also monitored by default — picks up the wanted count too.
        assert body["failed"] == 2
        assert body["stuck"] == 3
        assert body["wanted"] == 1


def test_queue_attention_zero_when_nothing_to_show():
    with TestClient(app) as c:
        assert c.get("/api/queue/attention").json() == {"failed": 0, "stuck": 0, "wanted": 0}


def test_queue_attention_wanted_only_counts_monitored_wanted():
    """wanted = monitored Books in WANTED state. Unmonitored or already-
    downloaded books don't count — the badge is "things auto-grab is
    still chasing," not "library size."""
    from bindarr.models import BookStatus

    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        # Counted: monitored + wanted.
        session.add(Book(title="W1", author_id=author.id, monitored=True, status=BookStatus.WANTED))
        session.add(Book(title="W2", author_id=author.id, monitored=True, status=BookStatus.WANTED))
        # Skipped: monitored but already downloaded.
        session.add(Book(title="D",  author_id=author.id, monitored=True, status=BookStatus.DOWNLOADED))
        # Skipped: unmonitored, even though wanted.
        session.add(Book(title="U",  author_id=author.id, monitored=False, status=BookStatus.WANTED))
        session.commit()
    with TestClient(app) as c:
        body = c.get("/api/queue/attention").json()
        assert body["wanted"] == 2


def test_queue_default_order_is_newest_first():
    """Default ordering is preserved for back-compat — newest grabs first."""
    _seed_failed_grabs()
    with TestClient(app) as c:
        rows = c.get("/api/queue?status=failed").json()
        ages = [r["release_title"] for r in rows]
        # Newest = 1d-old, then 7d, then 30d.
        assert ages == ["r-1", "r-7", "r-30"]


def test_queue_order_oldest_flips_for_failed_triage():
    """order=oldest surfaces stuck-for-weeks failures first — the
    actionable ones, not the just-failed self-correcting ones."""
    _seed_failed_grabs()
    with TestClient(app) as c:
        rows = c.get("/api/queue?status=failed&order=oldest").json()
        ages = [r["release_title"] for r in rows]
        # Oldest first: 30d, 7d, 1d.
        assert ages == ["r-30", "r-7", "r-1"]


def test_queue_order_oldest_works_with_other_filters():
    """order=oldest composes with status + limit."""
    _seed_failed_grabs()
    with TestClient(app) as c:
        rows = c.get("/api/queue?status=failed&order=oldest&limit=2").json()
        assert [r["release_title"] for r in rows] == ["r-30", "r-7"]


def test_queue_bulk_delete_removes_only_specified_ids():
    _seed_failed_grabs()
    with TestClient(app) as c:
        rows = c.get("/api/queue?status=failed").json()
        ids = [rows[0]["id"], rows[1]["id"]]
        r = c.post("/api/queue/bulk/delete", json={"grab_ids": ids})
        assert r.json() == {"deleted": 2}
        # The third grab should still exist.
        remaining = c.get("/api/queue?status=failed").json()
        assert len(remaining) == 1
        assert remaining[0]["id"] not in ids


def test_queue_bulk_delete_idempotent_on_missing_ids():
    """Missing IDs don't error — returns the actual deleted count, which
    matches what the operator can re-run safely."""
    _seed_failed_grabs()
    with TestClient(app) as c:
        # 99999 doesn't exist; one real ID gets deleted.
        rows = c.get("/api/queue?status=failed").json()
        r = c.post(
            "/api/queue/bulk/delete",
            json={"grab_ids": [rows[0]["id"], 99999]},
        )
        assert r.json() == {"deleted": 1}


def test_queue_bulk_delete_empty_payload():
    with TestClient(app) as c:
        r = c.post("/api/queue/bulk/delete", json={"grab_ids": []})
        assert r.json() == {"deleted": 0}


def test_queue_bulk_retry_skips_non_failed_and_no_hash(monkeypatch):
    """Non-FAILED rows and rows without info_hash skip silently — same
    rule the per-grab retry endpoint enforces. qBittorrent unavailable
    bumps everything into skipped (best-effort across the batch)."""
    _seed_failed_grabs()
    with SessionLocal() as session:
        author = Author(name="A2")
        session.add(author)
        session.flush()
        book = Book(title="Y", author_id=author.id)
        session.add(book)
        session.flush()
        # IMPORTED grab — must skip (only FAILED rows retry).
        session.add(Grab(
            book_id=book.id, release_title="imp", info_hash="cc" * 20,
            indexer="t", format=MediaFormat.EBOOK, status=GrabStatus.IMPORTED,
        ))
        # FAILED but no info_hash — must skip.
        session.add(Grab(
            book_id=book.id, release_title="nohash", info_hash=None,
            indexer="t", format=MediaFormat.EBOOK,
            status=GrabStatus.FAILED, error="boom",
        ))
        session.commit()

    with TestClient(app) as c:
        all_rows = c.get("/api/queue").json()
        ids = [r["id"] for r in all_rows]
        r = c.post("/api/queue/bulk/retry", json={"grab_ids": ids})
        body = r.json()
        # qBittorrent isn't configured in tests — failed-with-hash grabs
        # land in skipped via the unavailable-client fallback. Non-FAILED
        # and no-hash rows skip via the SQL filter.
        assert body["retried"] == 0
        assert body["skipped"] >= 2  # at least the IMPORTED + no-hash rows
        assert isinstance(body["errors"], list)


def test_queue_bulk_retry_empty_payload():
    with TestClient(app) as c:
        r = c.post("/api/queue/bulk/retry", json={"grab_ids": []})
        assert r.json() == {"retried": 0, "skipped": 0, "errors": []}
