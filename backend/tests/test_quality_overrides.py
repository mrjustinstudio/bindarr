"""Per-author / per-series quality profile overrides."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.main import app
from bindarr.models import Author, Book, Series
from bindarr.services.quality import (
    DEFAULTS,
    QualityProfile,
    get_profile_for,
    set_override,
)


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def _seed():
    with SessionLocal() as session:
        from sqlalchemy.orm import joinedload
        author = Author(name="Dan Simmons")
        session.add(author)
        session.flush()
        series = Series(name="Hyperion Cantos", author_id=author.id)
        session.add(series)
        session.flush()
        book_in_series = Book(
            title="Hyperion", author_id=author.id, series_id=series.id, series_position=1
        )
        book_no_series = Book(title="The Crook Factory", author_id=author.id)
        session.add(book_in_series)
        session.add(book_no_series)
        session.commit()
        # Re-fetch with relationships eagerly loaded so get_profile_for
        # can read book.series and book.author without lazy-loads.
        b1 = (
            session.query(Book)
            .options(joinedload(Book.author), joinedload(Book.series))
            .filter(Book.id == book_in_series.id)
            .one()
        )
        b2 = (
            session.query(Book)
            .options(joinedload(Book.author), joinedload(Book.series))
            .filter(Book.id == book_no_series.id)
            .one()
        )
        return author.id, series.id, b1, b2


# ---- set_override (pure helper) ------------------------------------------


def test_set_override_round_trip():
    p = QualityProfile(format_order=["epub", "pdf"], min_size_mb=1, max_size_mb=10)
    raw = set_override(None, "ebook", p)
    assert raw is not None
    parsed = json.loads(raw)
    assert "ebook" in parsed
    assert parsed["ebook"]["format_order"] == ["epub", "pdf"]


def test_set_override_remove_collapses_to_none():
    """Removing the only override returns None so the column can be
    nulled rather than left as '{}'."""
    p = QualityProfile(format_order=["epub"])
    raw = set_override(None, "ebook", p)
    assert set_override(raw, "ebook", None) is None


def test_set_override_remove_keeps_others():
    raw = set_override(None, "ebook", QualityProfile(format_order=["epub"]))
    raw = set_override(raw, "audiobook", QualityProfile(format_order=["m4b"]))
    raw = set_override(raw, "ebook", None)
    parsed = json.loads(raw)
    assert "ebook" not in parsed
    assert "audiobook" in parsed


# ---- get_profile_for resolution order ------------------------------------


def test_no_overrides_returns_global_default():
    """Without any override, get_profile_for falls back to the global
    profile (which itself is DEFAULTS when runtime_config is empty)."""
    _, _, book, _ = _seed()
    profile = get_profile_for(book, "ebook")
    assert profile.format_order == DEFAULTS["ebook"].format_order


def test_author_override_applies_to_all_author_books(tmp_path):
    author_id, _, book_in_series, book_no_series = _seed()
    custom = QualityProfile(format_order=["azw3"], min_size_mb=0, max_size_mb=50)
    with SessionLocal() as session:
        author = session.get(Author, author_id)
        author.quality_overrides = set_override(None, "ebook", custom)
        session.commit()

    # Re-fetch books with the new author state.
    with SessionLocal() as session:
        from sqlalchemy.orm import joinedload
        b1 = (
            session.query(Book)
            .options(joinedload(Book.author), joinedload(Book.series))
            .filter(Book.id == book_in_series.id)
            .one()
        )
        b2 = (
            session.query(Book)
            .options(joinedload(Book.author), joinedload(Book.series))
            .filter(Book.id == book_no_series.id)
            .one()
        )

    assert get_profile_for(b1, "ebook").format_order == ["azw3"]
    assert get_profile_for(b2, "ebook").format_order == ["azw3"]
    # Other formats untouched — author override is per-format-kind.
    assert get_profile_for(b1, "audiobook").format_order == DEFAULTS["audiobook"].format_order


def test_series_override_beats_author_override():
    author_id, series_id, book_in_series, book_no_series = _seed()
    author_profile = QualityProfile(format_order=["epub"], max_size_mb=200)
    series_profile = QualityProfile(format_order=["pdf"], max_size_mb=500)

    with SessionLocal() as session:
        author = session.get(Author, author_id)
        series = session.get(Series, series_id)
        author.quality_overrides = set_override(None, "ebook", author_profile)
        series.quality_overrides = set_override(None, "ebook", series_profile)
        session.commit()

    with SessionLocal() as session:
        from sqlalchemy.orm import joinedload
        b1 = (
            session.query(Book)
            .options(joinedload(Book.author), joinedload(Book.series))
            .filter(Book.id == book_in_series.id)
            .one()
        )
        b2 = (
            session.query(Book)
            .options(joinedload(Book.author), joinedload(Book.series))
            .filter(Book.id == book_no_series.id)
            .one()
        )

    # Series book uses the series profile; author-only book falls back
    # to the author profile.
    assert get_profile_for(b1, "ebook").format_order == ["pdf"]
    assert get_profile_for(b2, "ebook").format_order == ["epub"]


# ---- API endpoints --------------------------------------------------------


def test_api_set_then_get_then_delete_author_override():
    author_id, _, _, _ = _seed()
    profile_payload = {
        "format_order": ["epub", "pdf"],
        "min_size_mb": 1.0,
        "max_size_mb": 50.0,
    }
    with TestClient(app) as c:
        # No overrides initially.
        assert c.get(f"/api/authors/{author_id}/quality-overrides").json() == {}

        r = c.put(
            f"/api/authors/{author_id}/quality-overrides/ebook",
            json=profile_payload,
        )
        assert r.status_code == 200

        body = c.get(f"/api/authors/{author_id}/quality-overrides").json()
        assert "ebook" in body
        assert body["ebook"]["format_order"] == ["epub", "pdf"]

        r = c.delete(f"/api/authors/{author_id}/quality-overrides/ebook")
        assert r.status_code == 200
        assert c.get(f"/api/authors/{author_id}/quality-overrides").json() == {}


def test_api_rejects_unknown_format_kind():
    author_id, _, _, _ = _seed()
    with TestClient(app) as c:
        r = c.put(
            f"/api/authors/{author_id}/quality-overrides/podcast",
            json={"format_order": ["mp3"]},
        )
        assert r.status_code == 400


def test_api_404_on_missing_author():
    with TestClient(app) as c:
        r = c.get("/api/authors/9999/quality-overrides")
        assert r.status_code == 404


def test_api_series_endpoint_round_trip():
    _, series_id, _, _ = _seed()
    with TestClient(app) as c:
        c.put(
            f"/api/series/{series_id}/quality-overrides/comic",
            json={"format_order": ["cbz"], "max_size_mb": 1500},
        )
        body = c.get(f"/api/series/{series_id}/quality-overrides").json()
        assert "comic" in body
        c.delete(f"/api/series/{series_id}/quality-overrides/comic")
        assert c.get(f"/api/series/{series_id}/quality-overrides").json() == {}
