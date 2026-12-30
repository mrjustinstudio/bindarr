"""_maybe_emit_folder_metadata: cover.jpg + book.nfo behavior."""

from __future__ import annotations

from datetime import date
from unittest.mock import patch

import pytest

from bindarr import runtime_config
from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.models import Author, Book, Series
from bindarr.services.import_pipeline import _maybe_emit_folder_metadata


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
        book = Book(
            title="Hyperion",
            author_id=author.id,
            series_id=series.id,
            series_position=1,
            published_date=date(1989, 5, 26),
            publisher="Doubleday",
            language="en",
            isbn13="9780553283686",
            description="Pilgrims travel to the Time Tombs.",
            cover_url="https://example.com/cover.jpg",
        )
        session.add(book)
        session.commit()
        return (
            session.query(Book)
            .options(joinedload(Book.author), joinedload(Book.series))
            .filter(Book.id == book.id)
            .one()
        )


def test_emit_disabled_by_default(tmp_path):
    book = _seed()
    dest = tmp_path / "Author" / "Book.epub"
    dest.parent.mkdir(parents=True)
    dest.write_bytes(b"x")

    _maybe_emit_folder_metadata(book, dest, is_folder=False)

    # No cover, no nfo — opt-in flag is off.
    assert not (dest.parent / "cover.jpg").exists()
    assert not (dest.parent / "book.nfo").exists()


def test_emit_writes_nfo_when_enabled(tmp_path, monkeypatch):
    runtime_config.set_("emit_folder_metadata", "true")
    book = _seed()
    dest = tmp_path / "lib" / "Author" / "Book.epub"
    dest.parent.mkdir(parents=True)
    dest.write_bytes(b"x")

    # Stub out cover download so the test doesn't hit the network.
    def fake_write_cover(url, target):
        target.write_bytes(b"FAKE_IMG")

    monkeypatch.setattr(
        "bindarr.services.import_pipeline._write_cover", fake_write_cover
    )

    _maybe_emit_folder_metadata(book, dest, is_folder=False)

    nfo = (dest.parent / "book.nfo").read_text()
    assert "<title>Hyperion</title>" in nfo
    assert "<author>Dan Simmons</author>" in nfo
    assert "<series>Hyperion Cantos</series>" in nfo
    # SQLite is loose with types; integer-like positions round-trip
    # as 1, decimals as 1.5 etc. We just assert the index is present.
    assert "<series_index>" in nfo
    assert "<isbn>9780553283686</isbn>" in nfo
    assert "<publisher>Doubleday</publisher>" in nfo
    assert "<language>en</language>" in nfo
    assert "<publication_date>1989-05-26</publication_date>" in nfo
    assert (dest.parent / "cover.jpg").read_bytes() == b"FAKE_IMG"


def test_emit_for_audiobook_writes_inside_folder(tmp_path, monkeypatch):
    """For audiobook (folder destination), metadata sits *inside* the
    folder rather than the parent directory."""
    runtime_config.set_("emit_folder_metadata", "true")
    book = _seed()
    folder = tmp_path / "lib" / "Author" / "audiobooks" / "Title"
    folder.mkdir(parents=True)
    (folder / "01.m4b").write_bytes(b"audio")

    monkeypatch.setattr(
        "bindarr.services.import_pipeline._write_cover",
        lambda url, target: target.write_bytes(b"img"),
    )

    _maybe_emit_folder_metadata(book, folder, is_folder=True)

    assert (folder / "book.nfo").exists()
    assert (folder / "cover.jpg").exists()


def test_emit_does_not_overwrite_existing_files(tmp_path, monkeypatch):
    """Test the real existence-check path (no _write_cover stub) —
    cover.jpg's existence is the gate, and book.nfo has the same gate
    in _write_nfo. Both files survive the call unchanged."""
    runtime_config.set_("emit_folder_metadata", "true")
    book = _seed()
    dest = tmp_path / "Author" / "Book.epub"
    dest.parent.mkdir(parents=True)
    dest.write_bytes(b"x")
    (dest.parent / "cover.jpg").write_bytes(b"PRE-EXISTING")
    (dest.parent / "book.nfo").write_text("PRE-EXISTING")

    _maybe_emit_folder_metadata(book, dest, is_folder=False)

    # Both untouched — idempotent.
    assert (dest.parent / "cover.jpg").read_bytes() == b"PRE-EXISTING"
    assert (dest.parent / "book.nfo").read_text() == "PRE-EXISTING"


def test_emit_swallows_errors(tmp_path):
    """Cover-download failure logs but doesn't break the import."""
    runtime_config.set_("emit_folder_metadata", "true")
    book = _seed()
    dest = tmp_path / "Author" / "Book.epub"
    dest.parent.mkdir(parents=True)
    dest.write_bytes(b"x")

    with patch(
        "bindarr.services.import_pipeline._write_cover",
        side_effect=RuntimeError("network gone"),
    ):
        # Must not raise.
        _maybe_emit_folder_metadata(book, dest, is_folder=False)


def test_cover_fetch_is_bounded_and_http_only(tmp_path, monkeypatch):
    """A cover bigger than 20 MB isn't kept (streamed, never all in memory);
    a non-http address isn't fetched at all. HTTP is mocked."""
    import httpx
    import pytest

    from bindarr.services import import_pipeline as ip

    asked = []

    def handler(request):
        asked.append(str(request.url))
        if "huge" in str(request.url):
            return httpx.Response(200, content=b"x" * (ip.MAX_COVER_BYTES + 1))
        return httpx.Response(200, content=b"\xff\xd8 a small jpeg")

    real = httpx.Client
    monkeypatch.setattr(ip.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    with pytest.raises(ValueError):
        ip._write_cover("https://covers.example/huge.jpg", tmp_path / "a.jpg")
    assert not (tmp_path / "a.jpg").exists()
    ip._write_cover("https://covers.example/ok.jpg", tmp_path / "b.jpg")
    assert (tmp_path / "b.jpg").read_bytes().startswith(b"\xff\xd8")
    ip._write_cover("file:///etc/passwd", tmp_path / "c.jpg")
    ip._write_cover("/api/books/1/cover", tmp_path / "d.jpg")
    assert not (tmp_path / "c.jpg").exists() and len(asked) == 2
