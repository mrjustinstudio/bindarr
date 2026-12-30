"""What a hostile download, metadata site or reading list can't do on import
(0.7.1): names never climb out of the library, the recycle bin never takes
the library folder, links in a download are never followed, and a release's
own name can't point the blackhole client elsewhere. No network."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from bindarr.config import settings
from bindarr.models import MediaFormat
from bindarr.organize import importer


@pytest.fixture(autouse=True)
def _library(tmp_path, monkeypatch):
    monkeypatch.setattr(importer, "_resolve_template", lambda fmt: importer.DEFAULT_TEMPLATES[fmt])
    lib = tmp_path / "library"
    monkeypatch.setattr(settings.__class__, "library_dir", property(lambda self: lib))
    return tmp_path / "library"


def _book(title, author="Author", series=None, position=None):
    return SimpleNamespace(
        title=title, author=SimpleNamespace(name=author) if author is not None else None,
        series=SimpleNamespace(name=series) if series is not None else None,
        series_position=position, published_date=None, publisher=None, isbn13=None, language=None,
    )


@pytest.mark.parametrize(("fmt", "title", "author", "series"), [
    (MediaFormat.AUDIOBOOK, "..", "X", ".."),
    (MediaFormat.AUDIOBOOK, "..", "..", None),
    (MediaFormat.COMIC, "x", "..", None),
    (MediaFormat.EBOOK, "x", "..", ".."),
    (MediaFormat.EBOOK, "...", "....", None),
    (MediaFormat.EBOOK, "a\x00b", "c\x01d", None),
])
def test_names_never_leave_the_library(_library, fmt, title, author, series):
    dest = importer.render_path(_book(title, author, series), SimpleNamespace(format=fmt), ".epub")
    full = os.path.abspath(dest)
    root = os.path.abspath(_library)
    assert full != root and os.path.commonpath([root, full]) == root, dest
    assert ".." not in Path(dest).relative_to(_library).parts
    assert "\x00" not in str(dest)


def test_ordinary_names_are_unchanged(_library):
    dest = importer.render_path(_book("Mr. Mercedes", "Stephen King"), SimpleNamespace(format=MediaFormat.EBOOK),
                                ".epub")
    assert Path(dest).relative_to(_library).parts[0] == "Stephen King"
    assert Path(dest).name == "Mr. Mercedes.epub"


def test_the_recycle_bin_never_removes_the_library_folder(tmp_path, _library, monkeypatch):
    from bindarr.organize import recycle

    (_library / "Author" / "Book").mkdir(parents=True)
    (_library / "Author" / "Book" / "b.epub").write_text("x")
    monkeypatch.setattr(recycle, "bin_path", lambda: None)
    assert recycle.remove(_library, "test") == "kept"
    assert recycle.remove(tmp_path, "test") == "kept"  # holds the library
    assert (_library / "Author" / "Book" / "b.epub").exists()
    assert recycle.remove(_library / "Author" / "Book", "test") == "deleted"


def _can_link() -> bool:
    try:
        probe = Path(os.environ.get("TEMP", "/tmp")) / f"bindarr-link-probe-{os.getpid()}"
        probe.symlink_to(__file__)
        probe.unlink()
        return True
    except (OSError, NotImplementedError):
        return False


@pytest.mark.skipif(not _can_link(), reason="this machine can't make symlinks")
def test_links_in_a_download_are_never_imported(tmp_path):
    from bindarr.services import import_pipeline as ip

    secret = tmp_path / "secret.pdf"
    secret.write_bytes(b"x" * 5000)
    dl = tmp_path / "download"
    dl.mkdir()
    (dl / "real.pdf").write_bytes(b"y" * 10)
    (dl / "big.pdf").symlink_to(secret)
    assert ip._find_largest(dl, {".pdf"}) == dl / "real.pdf"

    book = tmp_path / "audiobook"
    book.mkdir()
    (book / "01.mp3").write_bytes(b"a")
    (book / "02.mp3").symlink_to(secret)
    ip._copy_tree(book, tmp_path / "library" / "Book")
    assert (tmp_path / "library" / "Book" / "01.mp3").exists()
    assert not (tmp_path / "library" / "Book" / "02.mp3").exists()


@pytest.mark.parametrize("name", ["/etc", "../../media", "..", "a/../../b", "x\x00y", "C:\\Windows"])
def test_a_release_name_cant_point_the_blackhole_elsewhere(tmp_path, name):
    from bindarr.download.blackhole import TorrentBlackholeClient

    c = TorrentBlackholeClient(tmp_path / "watch", tmp_path / "done")
    got = c._inside_completed(name)
    assert got is None or os.path.commonpath([os.path.abspath(tmp_path / "done"), os.path.abspath(got)]) \
        == os.path.abspath(tmp_path / "done")
    assert c._inside_completed("Dune (1965) [EPUB]") == Path(os.path.abspath(tmp_path / "done" / "Dune (1965) [EPUB]"))


# --- A book 0.7.0 already filed outside the library, or at its root -------------
# 0.7.1 leaves it where it is: deleting the book or the edition, Search again and
# an upgrade all keep it, and none of them says the file was deleted.

@pytest.fixture
def _db(tmp_path, monkeypatch):
    from bindarr.db import Base, engine

    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def _filed_by_070(tmp_path, _library):
    """What 0.7.0 made of author ".." and title "..": an ebook beside the library
    and an audiobook whose folder is the one holding the library."""
    from bindarr.db import SessionLocal
    from bindarr.models import Author, Book, Edition

    (_library / "Someone" / "Kept").mkdir(parents=True)
    (_library / "Someone" / "Kept" / "kept.epub").write_text("library")
    beside = tmp_path / "...epub"
    beside.write_text("0.7.0 put me here")
    with SessionLocal() as s:
        author = Author(name="..")
        s.add(author)
        s.flush()
        book = Book(title="..", author_id=author.id, want_ebook=True, want_audiobook=True)
        s.add(book)
        s.flush()
        s.add(Edition(book_id=book.id, format=MediaFormat.EBOOK, file_path=str(beside), size_bytes=17))
        s.add(Edition(book_id=book.id, format=MediaFormat.AUDIOBOOK, file_path=str(tmp_path)))
        s.commit()
        return book.id, beside


def _library_intact(_library, beside):
    assert (_library / "Someone" / "Kept" / "kept.epub").read_text() == "library"
    assert beside.read_text() == "0.7.0 put me here"


def test_deleting_a_book_filed_outside_keeps_its_files_and_says_so(tmp_path, _library, _db):
    from fastapi.testclient import TestClient

    from bindarr.main import app

    book_id, beside = _filed_by_070(tmp_path, _library)
    with TestClient(app) as c:
        r = c.delete(f"/api/books/{book_id}?delete_files=true")
    assert r.status_code == 200
    assert r.json()["files_deleted"] == 0  # "kept" is not a deletion
    _library_intact(_library, beside)


def test_deleting_an_edition_filed_outside_keeps_the_file_and_says_so(tmp_path, _library, _db):
    from fastapi.testclient import TestClient

    from bindarr.db import SessionLocal
    from bindarr.main import app
    from bindarr.models import Edition

    book_id, beside = _filed_by_070(tmp_path, _library)
    with SessionLocal() as s:
        ids = [e.id for e in s.query(Edition).filter(Edition.book_id == book_id)]
    with TestClient(app) as c:
        for edition_id in ids:
            r = c.delete(f"/api/books/{book_id}/editions/{edition_id}?delete_file=true")
            assert r.json() == {"deleted": True, "file_deleted": False}
    _library_intact(_library, beside)


def test_search_again_on_a_copy_filed_outside_keeps_it(tmp_path, _library, _db, monkeypatch):
    from fastapi.testclient import TestClient

    from bindarr.api import books as books_api
    from bindarr.main import app

    async def no_search(book_ids):
        return None

    monkeypatch.setattr(books_api.grab_sweep, "grab_for_books", no_search)
    book_id, beside = _filed_by_070(tmp_path, _library)
    with TestClient(app) as c:
        for fmt in ("ebook", "audiobook"):
            r = c.post(f"/api/books/{book_id}/search-again", json={"format": fmt})
            assert r.status_code == 200 and r.json()["deleted"] is None
    _library_intact(_library, beside)


def test_an_upgrade_of_a_copy_filed_outside_leaves_the_old_one(tmp_path, _library):
    from bindarr.organize import recycle
    from bindarr.services import import_pipeline

    beside = tmp_path / "...epub"
    beside.write_text("0.7.0 put me here")
    new = tmp_path / "downloads" / "better.epub"
    new.parent.mkdir()
    new.write_text("better")
    dest = _library / "Author" / "Title.epub"
    import_pipeline._replace_file(beside, new, dest)
    assert dest.read_text() == "better"
    assert beside.read_text() == "0.7.0 put me here"
    # An audiobook "folder" that holds the library is never replaced either.
    assert recycle.remove(tmp_path, "upgrade") == "kept"
    assert (_library / "Author" / "Title.epub").exists()


def test_the_recycle_bin_keeps_anything_outside_the_library(tmp_path, _library, monkeypatch):
    from bindarr.organize import recycle

    monkeypatch.setattr(recycle, "bin_path", lambda: None)
    outside = tmp_path / "elsewhere" / "file.epub"
    outside.parent.mkdir()
    outside.write_text("x")
    assert recycle.remove(outside, "test") == "kept"
    assert recycle.remove(outside.parent, "test") == "kept"
    assert outside.exists()
    inside = _library / "A" / "b.epub"
    inside.parent.mkdir(parents=True)
    inside.write_text("x")
    assert recycle.remove(inside, "test") == "deleted" and not inside.exists()
