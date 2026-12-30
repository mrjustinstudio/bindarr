"""What a hostile download, metadata site or reading list can't do on import
(the security pass): names never climb out of the library, the recycle bin
never takes a library folder, links in a download are never followed, a
release's own name can't point the blackhole client elsewhere, and an EPUB
can't unpack to gigabytes. No database, no network: plain objects and
tmp_path."""

from __future__ import annotations

import os
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from bindarr.models import MediaFormat
from bindarr.organize import importer


@pytest.fixture(autouse=True)
def _default_templates(monkeypatch):
    monkeypatch.setattr(importer, "_resolve_template", lambda fmt: importer.DEFAULT_TEMPLATES[fmt])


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
    (MediaFormat.MANGA, "..", None, ".."),
    (MediaFormat.EBOOK, "a\x00b", "c\x01d", None),
])
def test_names_never_leave_the_library(tmp_path, fmt, title, author, series):
    base = tmp_path / "library"
    dest = importer.render_path(_book(title, author, series), SimpleNamespace(format=fmt), ".epub", base=base)
    full = os.path.abspath(dest)
    root = os.path.abspath(base)
    assert full != root and os.path.commonpath([root, full]) == root, dest
    assert ".." not in Path(dest).relative_to(base).parts
    assert "\x00" not in str(dest)


def test_ordinary_names_are_unchanged(tmp_path):
    dest = importer.render_path(_book("Mr. Mercedes", "Stephen King"), SimpleNamespace(format=MediaFormat.EBOOK),
                                ".epub", base=tmp_path)
    assert dest == tmp_path / "Stephen King" / "Mr. Mercedes" / "Mr. Mercedes.epub"


def test_the_recycle_bin_never_removes_a_library_folder(tmp_path, monkeypatch):
    from bindarr.organize import recycle

    lib = tmp_path / "library"
    (lib / "Author" / "Book").mkdir(parents=True)
    (lib / "Author" / "Book" / "b.epub").write_text("x")
    folder = SimpleNamespace(path=str(lib), read_only=False, name="Books", id=1)
    monkeypatch.setattr(recycle, "_folders", lambda: [folder])
    from bindarr.services import library_folders
    monkeypatch.setattr(library_folders, "path_of", lambda f: Path(f.path))
    monkeypatch.setattr(recycle, "bin_path", lambda: None)
    assert recycle.remove(lib, "test") == "kept"
    assert recycle.remove(tmp_path, "test") == "kept"  # holds the library
    assert (lib / "Author" / "Book" / "b.epub").exists()
    assert recycle.remove(lib / "Author" / "Book", "test") == "deleted"



def test_the_recycle_bin_keeps_anything_in_no_library_folder(tmp_path, monkeypatch):
    """A book 0.7.0 filed outside its library stays where it is."""
    from bindarr.organize import recycle
    from bindarr.services import library_folders

    books, comics = tmp_path / "books", tmp_path / "comics"
    folders = [SimpleNamespace(path=str(books), read_only=False, name="Books", id=1),
               SimpleNamespace(path=str(comics), read_only=False, name="Comics", id=2)]
    monkeypatch.setattr(recycle, "_folders", lambda: folders)
    monkeypatch.setattr(library_folders, "path_of", lambda f: Path(f.path))
    monkeypatch.setattr(recycle, "bin_path", lambda: None)
    outside = tmp_path / "...epub"
    outside.write_text("0.7.0 put me here")
    assert recycle.remove(outside, "test") == "kept"
    assert recycle.remove(tmp_path / "elsewhere-missing.epub", "test") == "missing"
    assert outside.exists()
    in_second = comics / "Saga" / "Saga 01.cbz"
    in_second.parent.mkdir(parents=True)
    in_second.write_text("x")
    assert recycle.remove(in_second, "test") == "deleted" and not in_second.exists()


def test_deleting_a_book_filed_outside_keeps_it_and_says_so(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from bindarr.config import settings
    from bindarr.db import Base, SessionLocal, engine
    from bindarr.main import app
    from bindarr.models import Author, Book, Edition

    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    try:
        kept = settings.library_dir / "Someone" / "kept.epub"
        kept.parent.mkdir(parents=True)
        kept.write_text("library")
        beside = tmp_path / "...epub"
        beside.write_text("0.7.0 put me here")
        with SessionLocal() as s:
            author = Author(name="..")
            s.add(author)
            s.flush()
            book = Book(title="..", author_id=author.id, want_ebook=True, want_audiobook=True)
            s.add(book)
            s.flush()
            s.add(Edition(book_id=book.id, format=MediaFormat.EBOOK, file_path=str(beside)))
            s.add(Edition(book_id=book.id, format=MediaFormat.AUDIOBOOK, file_path=str(tmp_path / "data")))
            s.commit()
            book_id = book.id
        with TestClient(app) as c:
            r = c.delete(f"/api/books/{book_id}?delete_files=true")
        assert r.status_code == 200 and r.json()["files_deleted"] == 0
        assert beside.read_text() == "0.7.0 put me here"
        assert kept.read_text() == "library"
    finally:
        Base.metadata.drop_all(engine)


def _link_folder(target: Path, link: Path) -> None:
    """A link to a folder: a symlink, or on Windows without the right to make
    one, a junction (which needs no rights)."""
    try:
        os.symlink(target, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        if os.name != "nt":
            pytest.skip("this machine can't link folders")
        import _winapi

        _winapi.CreateJunction(str(target), str(link))


def _folders_at(monkeypatch, *paths, bin_dir=None):
    from bindarr.organize import recycle
    from bindarr.services import library_folders

    folders = [SimpleNamespace(path=str(p), read_only=False, name=f"F{i}", id=i) for i, p in enumerate(paths, 1)]
    monkeypatch.setattr(recycle, "_folders", lambda: folders)
    monkeypatch.setattr(library_folders, "path_of", lambda f: Path(f.path))
    monkeypatch.setattr(recycle, "bin_path", lambda: bin_dir)
    return recycle


def test_a_library_folder_that_is_a_link_still_lets_its_books_go(tmp_path, monkeypatch):
    """The folder is set as the link, the stored path is the real one."""
    real = tmp_path / "real-books"
    (real / "Author" / "Book").mkdir(parents=True)
    (real / "Author" / "Book" / "b.epub").write_text("x")
    (real / "Other" / "o.epub").parent.mkdir(parents=True)
    (real / "Other" / "o.epub").write_text("x")
    link = tmp_path / "books"
    _link_folder(real, link)
    comics = tmp_path / "comics"
    comics.mkdir()
    recycle = _folders_at(monkeypatch, comics, link)  # not the first folder
    assert recycle.remove(real / "Author" / "Book", "test") == "deleted"
    assert not (real / "Author" / "Book").exists()
    # Written either way, the folder itself and the folder above it stay.
    for kept in (real, link, tmp_path, link / "Other" / ".."):
        assert recycle.remove(kept, "test") == "kept", kept
    assert (real / "Other" / "o.epub").exists()


@pytest.mark.skipif(os.name != "nt", reason="capitals only differ this way on Windows")
def test_capitals_dont_make_a_book_look_outside_its_folder(tmp_path, monkeypatch):
    lib = tmp_path / "Library"
    (lib / "Author").mkdir(parents=True)
    (lib / "Author" / "b.epub").write_text("x")
    (lib / "Keep.epub").write_text("x")
    recycle = _folders_at(monkeypatch, tmp_path / "Comics", lib)
    stored = Path(str(lib / "Author" / "b.epub").upper())
    assert recycle.remove(stored, "test") == "deleted" and not (lib / "Author" / "b.epub").exists()
    assert recycle.remove(Path(str(lib).lower()), "test") == "kept"
    assert recycle.remove(Path(str(tmp_path).upper()), "test") == "kept"
    assert (lib / "Keep.epub").exists()


@pytest.mark.parametrize("with_bin", [False, True])
def test_a_linked_author_folder_loses_only_the_link(tmp_path, monkeypatch, with_bin):
    elsewhere = tmp_path / "other-drive" / "Author"
    elsewhere.mkdir(parents=True)
    (elsewhere / "b.epub").write_text("the real file")
    lib = tmp_path / "library"
    lib.mkdir()
    linked = lib / "Author"
    _link_folder(elsewhere, linked)
    bin_dir = tmp_path / "bin" if with_bin else None
    recycle = _folders_at(monkeypatch, tmp_path / "comics", lib, bin_dir=bin_dir)
    assert recycle.remove(linked, "test") == "deleted"
    assert not os.path.lexists(linked)
    assert (elsewhere / "b.epub").read_text() == "the real file"
    assert lib.exists()


@pytest.mark.parametrize("how", ["locked", "empty"])
def test_without_the_folder_list_the_library_and_outside_files_are_kept(tmp_path, monkeypatch, how):
    """A database that can't be read never turns the checks off."""
    from bindarr import db
    from bindarr.config import settings
    from bindarr.organize import recycle
    from bindarr.services import library_folders

    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    if how == "locked":
        def locked():
            raise RuntimeError("database is locked")
        monkeypatch.setattr(db, "SessionLocal", locked)
    else:
        monkeypatch.setattr(library_folders, "all_folders", lambda session: [])
    monkeypatch.setattr(recycle, "bin_path", lambda: None)
    lib = settings.library_dir
    (lib / "Author").mkdir(parents=True)
    (lib / "Author" / "b.epub").write_text("x")
    (lib / "Keep.epub").write_text("x")
    outside = tmp_path / "...epub"
    outside.write_text("0.7.0 put me here")
    assert recycle.remove(lib, "test") == "kept"
    assert recycle.remove(tmp_path, "test") == "kept"
    assert recycle.remove(outside, "test") == "kept" and outside.exists()
    assert recycle.remove(lib / "Author" / "b.epub", "test") == "deleted"
    assert (lib / "Keep.epub").exists()


def test_a_file_marked_as_a_reparse_point_is_an_ordinary_book(tmp_path, monkeypatch):
    """OneDrive and deduplicated files carry the reparse mark: they go to the
    recycle bin like any book, not unlinked past it."""
    lib = tmp_path / "library"
    book = lib / "Author" / "b.epub"
    book.parent.mkdir(parents=True)
    book.write_text("a OneDrive book")
    bin_dir = tmp_path / "bin"
    recycle = _folders_at(monkeypatch, lib, bin_dir=bin_dir)
    real_lstat = os.lstat

    def marked(path, *a, **k):
        st = real_lstat(path, *a, **k)
        if os.path.abspath(path) == os.path.abspath(book):
            return SimpleNamespace(**{n: getattr(st, n) for n in dir(st) if n.startswith("st_")},
                                   st_file_attributes=0x400)
        return st

    monkeypatch.setattr(recycle.os, "lstat", marked)
    assert recycle.remove(book, "test") == "recycled"
    assert not book.exists()
    assert [p.read_text() for p in bin_dir.rglob("b.epub")] == ["a OneDrive book"]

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


def test_an_epub_cant_unpack_a_huge_container(tmp_path):
    from bindarr.organize import epub_meta

    p = tmp_path / "bomb.epub"
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("META-INF/container.xml", b"<a>" + b" " * (epub_meta.MAX_OPF_BYTES + 10) + b"</a>")
    # Refused before it is read; nothing else in it, so no details.
    assert epub_meta.read(p) is None
