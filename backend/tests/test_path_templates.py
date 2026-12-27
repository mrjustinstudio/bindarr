"""Custom path templates: render rules + override + safe fallback."""

from __future__ import annotations

import pytest

from bindarr import runtime_config
from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.models import Author, Book, Edition, MediaFormat, Series
from bindarr.organize.importer import (
    DEFAULT_TEMPLATES,
    render_path,
    render_relative,
    template_key,
)


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def _seed_book(*, with_series=False, position=None):
    with SessionLocal() as session:
        author = Author(name="Dan Simmons")
        session.add(author)
        session.flush()
        series = None
        if with_series:
            series = Series(name="Hyperion Cantos", author_id=author.id)
            session.add(series)
            session.flush()
        book = Book(
            title="Hyperion",
            author_id=author.id,
            series_id=series.id if series else None,
            series_position=position,
        )
        session.add(book)
        session.flush()
        edition = Edition(book_id=book.id, format=MediaFormat.EBOOK)
        session.add(edition)
        session.commit()
        # Re-fetch with relationships eagerly available so render_path
        # can read book.author.name without dropping into lazy-load.
        return session.merge(book), session.merge(edition)


def _book(book_id):
    with SessionLocal() as session:
        from sqlalchemy.orm import joinedload
        return (
            session.query(Book)
            .options(joinedload(Book.author), joinedload(Book.series))
            .filter(Book.id == book_id)
            .one()
        )


# ---- defaults: one folder per book ----------------------------------------


def test_default_ebook_path_no_series():
    book, ed = _seed_book()
    book = _book(book.id)
    rel = render_relative(book, ed, ".epub")
    # No series: Author/Title/Title.epub
    assert rel.as_posix() == "Dan Simmons/Hyperion/Hyperion.epub"


def test_default_ebook_path_with_series_position():
    """A series is one folder, each book a folder in it named
    "Book N - Title", the layout Audiobookshelf reads."""
    book, ed = _seed_book(with_series=True, position=1)
    book = _book(book.id)
    rel = render_relative(book, ed, ".epub")
    assert rel.as_posix() == "Dan Simmons/Hyperion Cantos/Book 1 - Hyperion/Hyperion.epub"


def test_book_folder_half_position_and_no_position():
    book, ed = _seed_book(with_series=True, position=4.5)
    book = _book(book.id)
    assert render_relative(book, ed, ".epub").as_posix() == (
        "Dan Simmons/Hyperion Cantos/Book 4.5 - Hyperion/Hyperion.epub"
    )
    book.series_position = None
    assert render_relative(book, ed, ".epub").as_posix() == (
        "Dan Simmons/Hyperion Cantos/Hyperion/Hyperion.epub"
    )


def test_old_layout_still_available_as_an_override():
    runtime_config.set_(template_key(MediaFormat.EBOOK), "{author}/{series_prefix}{title}{ext}")
    book, ed = _seed_book(with_series=True, position=1)
    book = _book(book.id)
    rel = render_relative(book, ed, ".epub")
    assert rel.as_posix() == "Dan Simmons/Hyperion Cantos - 01.Hyperion.epub"


def test_default_audiobook_is_a_folder():
    book, _ = _seed_book()
    book = _book(book.id)
    with SessionLocal() as session:
        ab = Edition(book_id=book.id, format=MediaFormat.AUDIOBOOK)
        session.add(ab)
        session.commit()
        ab = session.merge(ab)
    rel = render_relative(book, ab)
    # Audiobooks are folders — destination has no extension.
    assert rel.as_posix() == "Dan Simmons/audiobooks/Hyperion"


# ---- override --------------------------------------------------------------


def test_operator_override_takes_effect():
    runtime_config.set_(template_key(MediaFormat.EBOOK), "library/{author}/{title}{ext}")
    book, ed = _seed_book()
    book = _book(book.id)
    rel = render_relative(book, ed, ".epub")
    assert rel.as_posix() == "library/Dan Simmons/Hyperion.epub"


def test_blank_override_falls_back_to_default():
    runtime_config.set_(template_key(MediaFormat.EBOOK), "")
    book, ed = _seed_book()
    book = _book(book.id)
    rel = render_relative(book, ed, ".epub")
    assert rel.as_posix() == DEFAULT_TEMPLATES[MediaFormat.EBOOK].format(
        author="Dan Simmons",
        book_folder="Hyperion",
        series_prefix="",
        title="Hyperion",
        ext=".epub",
    )


def test_unknown_placeholder_silently_blank():
    """Unknown placeholders render as empty rather than crashing — the
    template is operator-edited so we want graceful behavior. The
    template still renders, just without the unknown segment."""
    runtime_config.set_(template_key(MediaFormat.EBOOK), "{author}/{nope}/{title}{ext}")
    book, ed = _seed_book()
    book = _book(book.id)
    rel = render_relative(book, ed, ".epub")
    # The middle "{nope}" segment renders blank and the splitter drops
    # the empty path component.
    assert rel.as_posix() == "Dan Simmons/Hyperion.epub"


def test_invalid_format_spec_falls_back_to_default():
    """A truly malformed template (bad format spec like {ext:invalid})
    falls back to the default rather than refusing the import."""
    runtime_config.set_(template_key(MediaFormat.EBOOK), "{ext:%}")
    book, ed = _seed_book()
    book = _book(book.id)
    rel = render_relative(book, ed, ".epub")
    # Default template path; the absurd template never produced output.
    assert "Hyperion" in str(rel)


# ---- placeholder safety ---------------------------------------------------


def test_slashes_in_placeholder_are_stripped():
    """An author name like "AC/DC" can't smuggle a path separator
    into a single segment."""
    with SessionLocal() as session:
        author = Author(name="AC/DC")
        session.add(author)
        session.flush()
        book = Book(title="Back in Black", author_id=author.id)
        session.add(book)
        session.flush()
        ed = Edition(book_id=book.id, format=MediaFormat.EBOOK)
        session.add(ed)
        session.commit()
        b = _book(book.id)
        rel = render_relative(b, ed, ".epub")
    # Slash stripped: "AC/DC" → "ACDC".
    assert "AC/DC" not in str(rel)
    assert rel.as_posix() == "ACDC/Back in Black/Back in Black.epub"


def test_render_path_anchors_to_library_dir(tmp_path, monkeypatch):
    """Absolute path is library_dir / relative — operator-overridable
    library location flows through."""
    library = tmp_path / "lib"
    monkeypatch.setattr(
        type(settings), "library_dir", property(lambda self: library)
    )
    book, ed = _seed_book()
    book = _book(book.id)
    abs_path = render_path(book, ed, ".epub")
    assert str(abs_path).startswith(str(library))
