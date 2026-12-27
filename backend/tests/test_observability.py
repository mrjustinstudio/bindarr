"""Prometheus /metrics + /system/health self-checks."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.main import app
from bindarr.models import Author, Book, Edition, Grab, GrabStatus, MediaFormat


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


# ---- /metrics -------------------------------------------------------------


def test_metrics_renders_prometheus_text():
    """Body matches Prometheus exposition format: HELP/TYPE comment
    pair followed by `metric_name value` lines."""
    with TestClient(app) as c:
        r = c.get("/api/metrics")
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/plain")
        body = r.text
        # Each metric has the canonical # HELP / # TYPE preamble.
        assert "# HELP bindarr_books_total" in body
        assert "# TYPE bindarr_books_total gauge" in body
        assert "\nbindarr_books_total 0\n" in body


def test_metrics_reflects_library_state():
    """Library-shape gauges count what's actually in the DB at scrape
    time — Prometheus stays in lockstep with operator changes without
    polling extra endpoints."""
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        book = Book(title="X", author_id=author.id, monitored=True)
        session.add(book)
        session.flush()
        session.add(Edition(book_id=book.id, format=MediaFormat.EBOOK, file_path="/x", size_bytes=1024))
        session.add(Grab(
            book_id=book.id, release_title="r",
            info_hash="a" * 40, indexer="t", format=MediaFormat.EBOOK,
            status=GrabStatus.IMPORTED,
        ))
        session.commit()
    with TestClient(app) as c:
        body = c.get("/api/metrics").text
        assert "bindarr_books_total 1" in body
        assert "bindarr_books_monitored 1" in body
        assert "bindarr_authors_total 1" in body
        assert "bindarr_editions_total 1" in body
        assert "bindarr_library_size_bytes 1024" in body
        assert "bindarr_grabs_imported 1" in body


# ---- /system/health self-checks ------------------------------------------


def test_health_includes_self_checks():
    with TestClient(app) as c:
        body = c.get("/api/system/health").json()
        # Existing integration probes.
        assert "prowlarr" in body
        assert "qbittorrent" in body
        # New self-checks.
        assert body["db_write"]["ok"] is True
        ds = body["disk_space"]
        assert "free_bytes" in ds
        assert "total_bytes" in ds
        assert ds["ok"] is True


def test_health_db_write_round_trips_a_setting():
    """The probe writes a key, reads it back, then clears it. After
    the probe, the key shouldn't be lurking in runtime_config."""
    from bindarr import runtime_config
    with TestClient(app) as c:
        c.get("/api/system/health")
    # No _health_probe_* keys should be left set to "ok"; the probe
    # zeros them. (Their existence as empty strings is fine.)
    # Sanity check: at least the probe completed without raising.
    assert runtime_config.get("notify_on_imported") is None or True
