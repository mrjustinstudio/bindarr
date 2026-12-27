"""/api/system/library/audit — Edition file_path freshness check."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.main import app
from bindarr.models import Author, Book, Edition, MediaFormat


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def _seed(tmp_path, *, with_real_file: bool, with_phantom_file: bool):
    """Seed an Author + Book + 0–2 Editions matching the requested mix."""
    with SessionLocal() as session:
        author = Author(name="Test Author")
        session.add(author)
        session.flush()
        book = Book(title="Test Book", author_id=author.id)
        session.add(book)
        session.flush()
        if with_real_file:
            real = tmp_path / "real.epub"
            real.write_bytes(b"x")
            session.add(
                Edition(book_id=book.id, format=MediaFormat.EBOOK, file_path=str(real))
            )
        if with_phantom_file:
            session.add(
                Edition(
                    book_id=book.id,
                    format=MediaFormat.EBOOK,
                    file_path=str(tmp_path / "gone.epub"),
                )
            )
        session.commit()


def test_audit_clean_when_all_files_exist(tmp_path):
    _seed(tmp_path, with_real_file=True, with_phantom_file=False)
    with TestClient(app) as c:
        r = c.get("/api/system/library/audit")
        assert r.status_code == 200
        body = r.json()
        assert body["total_editions"] == 1
        assert body["missing_count"] == 0
        assert body["missing"] == []


def test_audit_flags_missing_paths(tmp_path):
    _seed(tmp_path, with_real_file=True, with_phantom_file=True)
    with TestClient(app) as c:
        body = c.get("/api/system/library/audit").json()
        assert body["total_editions"] == 2
        assert body["missing_count"] == 1
        row = body["missing"][0]
        assert row["book_title"] == "Test Book"
        assert row["book_author"] == "Test Author"
        assert row["format"] == "ebook"
        assert row["file_path"].endswith("gone.epub")


def test_audit_cleanup_removes_missing_rows_only(tmp_path):
    """Cleanup deletes Edition rows whose file is gone, leaves real
    files alone, and never touches the file on disk — the audit/cleanup
    pair only mutates the database."""
    _seed(tmp_path, with_real_file=True, with_phantom_file=True)
    real_path = tmp_path / "real.epub"
    assert real_path.exists()

    with TestClient(app) as c:
        body = c.post("/api/system/library/audit/cleanup").json()
        assert body["removed"] == 1
        assert body["books_recomputed"] == 1

        # File on disk for the kept edition must remain — audit cleanup
        # is db-only, never disk.
        assert real_path.exists()

        # Re-running the audit now shows zero missing.
        after = c.get("/api/system/library/audit").json()
        assert after["total_editions"] == 1
        assert after["missing_count"] == 0


def test_audit_cleanup_no_op_when_clean(tmp_path):
    _seed(tmp_path, with_real_file=True, with_phantom_file=False)
    with TestClient(app) as c:
        body = c.post("/api/system/library/audit/cleanup").json()
        assert body["removed"] == 0
        assert body["books_recomputed"] == 0


def test_audit_cleanup_reverifies_before_deleting(tmp_path):
    """If the file reappears between audit and cleanup, the row is kept.
    Re-verification is the whole point — operators run audit, fix mount
    points, then click Cleanup; rows that got their file back must be
    spared."""
    _seed(tmp_path, with_real_file=False, with_phantom_file=True)
    # The phantom path was tmp_path / "gone.epub" — create the file
    # before cleanup runs to simulate the operator restoring access.
    (tmp_path / "gone.epub").write_bytes(b"x")
    with TestClient(app) as c:
        body = c.post("/api/system/library/audit/cleanup").json()
        assert body["removed"] == 0


def test_audit_groups_duplicate_file_paths(tmp_path):
    """Two Editions pointing at the same file_path appear as one
    duplicate group. Rare corruption (botched manual import etc.) —
    grouped so the operator can identify which row really owns the
    path and remove the others by hand."""
    real = tmp_path / "shared.epub"
    real.write_bytes(b"x")
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        b1 = Book(title="B1", author_id=author.id)
        b2 = Book(title="B2", author_id=author.id)
        session.add(b1)
        session.add(b2)
        session.flush()
        # Two editions pointing at the same on-disk file but different books.
        session.add(Edition(book_id=b1.id, format=MediaFormat.EBOOK, file_path=str(real)))
        session.add(Edition(book_id=b2.id, format=MediaFormat.EBOOK, file_path=str(real)))
        session.commit()
    with TestClient(app) as c:
        body = c.get("/api/system/library/audit").json()
        assert body["duplicate_count"] == 1
        group = body["duplicates"][0]
        assert group["file_path"].endswith("shared.epub")
        assert {e["book_title"] for e in group["editions"]} == {"B1", "B2"}


def test_audit_no_duplicates_when_paths_unique(tmp_path):
    _seed(tmp_path, with_real_file=True, with_phantom_file=True)
    with TestClient(app) as c:
        body = c.get("/api/system/library/audit").json()
        assert body["duplicate_count"] == 0
        assert body["duplicates"] == []


def test_audit_alert_emits_when_missing_count_rises(monkeypatch, tmp_path):
    """The rescan-loop hook compares current audit counts against the
    last seen and emits a notification when missing or duplicates rise.
    Drops don't trigger — the operator already knows when they fix
    things."""
    from bindarr.services.rescan import maybe_emit_audit_alert
    from bindarr import runtime_config

    emitted = []
    monkeypatch.setattr(
        "bindarr.services.rescan.notifications.emit",
        lambda event, **ctx: emitted.append((event, ctx)),
    )

    # Seed: one healthy edition.
    real = tmp_path / "real.epub"
    real.write_bytes(b"x")
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        book = Book(title="B", author_id=author.id)
        session.add(book)
        session.flush()
        session.add(Edition(book_id=book.id, format=MediaFormat.EBOOK, file_path=str(real)))
        session.commit()

    def _force_next():
        # The audit walk is gated on audit_interval_hours; clearing the
        # last-run stamp ensures each call actually re-walks rather than
        # short-circuiting on "within interval".
        runtime_config.set_("audit_last_run_at", "")

    # Initial run: 0 missing, 0 duplicates → no alert (counts match
    # the implicit baseline of 0).
    _force_next()
    out = maybe_emit_audit_alert()
    assert out["missing"] == 0
    assert emitted == []

    # Now break one path. Rescan picks up a delta of 1 newly missing.
    real.unlink()
    _force_next()
    out = maybe_emit_audit_alert()
    assert out["missing"] == 1
    assert out["new_missing"] == 1
    assert len(emitted) == 1
    event, ctx = emitted[0]
    assert event == "library_audit_alert"
    assert ctx["new_missing"] == 1

    # A subsequent call with the same state should not re-alert — the
    # missing-count baseline now includes the bad row.
    _force_next()
    out = maybe_emit_audit_alert()
    assert out["new_missing"] == 0
    assert len(emitted) == 1

    # Restoring the file drops the count; that's a quiet positive,
    # not an alert.
    real.write_bytes(b"x")
    _force_next()
    out = maybe_emit_audit_alert()
    assert out["missing"] == 0
    assert out["new_missing"] == 0
    assert len(emitted) == 1


def test_audit_alert_embed_lists_new_signal():
    """Embed leads with "what's new" and pads with totals so the
    operator can decide whether to open Settings → Maintenance."""
    from bindarr.services import notifications

    embed = notifications.build_embed(
        "library_audit_alert",
        {"missing": 5, "duplicates": 1, "new_missing": 2, "new_duplicates": 1},
    )
    assert embed["title"].startswith("🔍")
    assert "newly missing" in embed["description"]
    assert "new duplicate" in embed["description"]
    field_names = {f["name"] for f in embed["fields"]}
    assert "Missing files (total)" in field_names
    assert "Duplicate paths (total)" in field_names


def test_audit_skips_editions_without_file_path(tmp_path):
    # An Edition with file_path=None is a pre-import slot, not a missing
    # file — it should never show up on the audit.
    with SessionLocal() as session:
        author = Author(name="A")
        session.add(author)
        session.flush()
        book = Book(title="B", author_id=author.id)
        session.add(book)
        session.flush()
        session.add(Edition(book_id=book.id, format=MediaFormat.EBOOK, file_path=None))
        session.commit()
    with TestClient(app) as c:
        body = c.get("/api/system/library/audit").json()
        assert body["total_editions"] == 0
        assert body["missing_count"] == 0
