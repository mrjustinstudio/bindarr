"""One book, one folder: no second copies, right book only, details Audiobookshelf reads.

Built from the duplicates found in the eBooks library on 2026-12-13: Ready
Player Two filed three times (once under a Hebrew "Ready Player One" record),
The Collapsing Empire twice, a Ready Player One PDF dropped in the series
folder, Project Hail Mary filed under a Korean "Artemis".
"""

from __future__ import annotations

import os
import zipfile
from pathlib import Path

import pytest

from bindarr import runtime_config
from bindarr.api._library import CandidateIn, add_book
from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.indexers.prowlarr import Release
from bindarr.metadata import BookCandidate
from bindarr.models import (
    Author,
    BlocklistEntry,
    Book,
    BookStatus,
    Edition,
    Grab,
    GrabStatus,
    MediaFormat,
    Series,
)
from bindarr.organize import epub_meta, library_scan
from bindarr.services import knobs
from bindarr.services.discovery import diff_candidates
from bindarr.services.grab_sweep import adopt_from_library, releases_for_book
from bindarr.services.import_pipeline import import_grab, write_missing_opfs
from bindarr.services.matching import (
    display_name,
    file_as,
    folder_title,
    release_matches,
    same_title,
    wanted_language,
)


@pytest.fixture(autouse=True)
def _reset(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.delenv("BINDARR_LIBRARY_DIR", raising=False)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def _epub(path: Path, title: str, author: str = "Ernest Cline", isbn: str | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    ident = f"<dc:identifier>urn:isbn:{isbn}</dc:identifier>" if isbn else ""
    opf = (
        '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="2.0">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f"<dc:title>{title}</dc:title><dc:creator>{author}</dc:creator>"
        f"<dc:language>en</dc:language>{ident}</metadata></package>"
    )
    container = (
        '<?xml version="1.0"?><container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" '
        'version="1.0"><rootfiles><rootfile full-path="OEBPS/content.opf" '
        'media-type="application/oebps-package+xml"/></rootfiles></container>'
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml", container)
        z.writestr("OEBPS/content.opf", opf)
        z.writestr("OEBPS/text.html", f"<p>{title} {os.urandom(8).hex()}</p>")
    return path


def _book(session, title, author="Ernest Cline", **kw) -> Book:
    a = session.query(Author).filter(Author.name == author).first()
    if a is None:
        a = Author(name=author)
        session.add(a)
        session.flush()
    book = Book(title=title, author_id=a.id, want_ebook=True, monitored=True, **kw)
    session.add(book)
    session.flush()
    return book


def _grab(session, book, release="Release [EPUB]") -> Grab:
    grab = Grab(book_id=book.id, release_title=release, info_hash=os.urandom(20).hex(),
                indexer="test", status=GrabStatus.GRABBED, format=MediaFormat.EBOOK)
    session.add(grab)
    session.commit()
    return grab


def _library_with_ready_player() -> Path:
    """The eBooks library as tidied on Dec 9: a series folder with a folder per book."""
    lib = settings.library_dir
    _epub(lib / "Ernest Cline/Ready Player One/Book 1 - Ready Player One/Ready Player One.epub",
          "Ready Player One")
    _epub(lib / "Ernest Cline/Ready Player One/Book 2 - Ready Player Two/Ready Player Two.epub",
          "Ready Player Two (9781524761356)", "Cline, Ernest")
    _epub(lib / "George R.R. Martin/Fevre Dream/Fevre Dream.epub", "Fevre Dream", "George R.R. Martin")
    return lib


# ---- matching -------------------------------------------------------------


@pytest.mark.parametrize(
    ("a", "b", "same"),
    [
        ("Artemis: A Novel", "Artemis", True),
        ("Ready Player Two (9781524761356)", "Ready Player Two", True),
        ("The Collapsing Empire (The Interdependency)", "The Collapsing Empire", True),
        ("Fire & Blood (A Song of Ice and Fire)", "Fire and Blood", True),
        ("Cosmic Queries : StarTalk's Guide to Who We Are", "Cosmic Queries", True),
        ("Lesser Evil", "Star Wars: Thrawn Ascendancy (Book III: Lesser Evil)", True),
        ("Thrawn: Alliances", "Thrawn, Alliances", True),
        ("Thrawn: Alliances", "Thrawn", False),
        ("Thrawn: Alliances", "Thrawn: Treason", False),
        ("Ready Player One", "Ready Player Two", False),
        ("Star Wars: Thrawn Ascendancy (Book II: Greater Good)",
         "Star Wars: Thrawn Ascendancy (Book III: Lesser Evil)", False),
        ("שחקן מספר אחת", "Ready Player One", False),
        ("שחקן מספר אחת", "שחקן מספר אחת", True),
    ],
)
def test_same_title(a, b, same):
    assert same_title(a, b) is same
    assert same_title(b, a) is same


@pytest.mark.parametrize(
    ("release", "title", "author", "ok"),
    [
        ("Ernest Cline - Ready Player Two (2020) [EPUB]", "Ready Player Two", "Ernest Cline", True),
        ("Ready.Player.One.by.Ernest.Cline.epub", "Ready Player One", "Ernest Cline", True),
        # A Hebrew record of Ready Player One must not fetch Ready Player Two.
        ("Ernest Cline - Ready Player Two (2020) [EPUB]", "שחקן מספר אחת", "Ernest Cline", False),
        ("Project Hail Mary - Andy Weir", "아르테미스", "Andy Weir", False),
        ("Andy Weir - 아르테미스", "아르테미스", "Andy Weir", True),
        ("First Contact by Someone Else", "Contact", "Carl Sagan", False),
        ("Contact by Carl Sagan [EPUB]", "Contact", "Carl Sagan", True),
        ("Lesser Evil by Timothy Zahn", "Star Wars: Thrawn Ascendancy (Book III: Lesser Evil)",
         "Timothy Zahn", True),
    ],
)
def test_release_matches(release, title, author, ok):
    assert release_matches(release, title, author) is ok


def test_folder_names_and_author_names():
    assert folder_title("Book 2 - Ready Player Two") == "Ready Player Two"
    assert folder_title("Book 4.5 - A Feast for Crows") == "A Feast for Crows"
    assert folder_title("2010 Odisea dos (Spanish)") == "2010 Odisea dos (Spanish)"
    assert folder_title("1984") == "1984"
    assert display_name("Cline, Ernest") == "Ernest Cline"
    assert display_name("Kelleher, Colm A.;Knapp, George") == "Kelleher, Colm A.;Knapp, George"
    assert file_as("Ernest Cline") == "Cline, Ernest"
    assert file_as("Cline, Ernest") == "Cline, Ernest"


def test_languages():
    en = {"en"}
    assert wanted_language("Ready Player One", "en", en)
    assert wanted_language("Ready Player One", "eng", en)
    assert not wanted_language("Ready Player Two", "de", en)
    assert not wanted_language("שחקן מספר אחת", None, en)  # no language given: the script tells
    assert wanted_language("Ready Player One", None, en)
    assert wanted_language("שחקן מספר אחת", "he", set())  # every language
    assert knobs.library_languages() == {"en"}
    runtime_config.set_("library_languages", "en, fr")
    assert knobs.library_languages() == {"en", "fr"}
    runtime_config.set_("library_languages", "all")
    assert knobs.library_languages() == set()


def test_epub_check(tmp_path):
    rpt = epub_meta.read(_epub(tmp_path / "a.epub", "Ready Player Two (9781524761356)", isbn="9781524761356"))
    assert rpt.title == "Ready Player Two (9781524761356)"
    assert "9781524761356" in rpt.isbns
    assert epub_meta.is_book(rpt, "Ready Player Two", None)
    assert not epub_meta.is_book(rpt, "שחקן מספר אחת", None)
    assert not epub_meta.is_book(rpt, "Ready Player One", None)
    assert epub_meta.is_book(rpt, "Some Other Name", "9781524761356")  # the ISBN says so
    knight = epub_meta.read(_epub(tmp_path / "b.epub", "Dunk and Egg 1 - The Hedge Knight"))
    assert epub_meta.is_book(knight, "The Hedge Knight", None)
    (tmp_path / "broken.epub").write_bytes(b"not a zip")
    assert epub_meta.read(tmp_path / "broken.epub") is None


# ---- discovery and adding -------------------------------------------------


def _cand(title, language="en", foreign_id=None):
    return BookCandidate(provider="google_books", foreign_id=foreign_id or title, title=title,
                         authors=["Ernest Cline"], language=language)


def test_discovery_skips_other_languages_and_same_titles():
    with SessionLocal() as session:
        existing = [_book(session, "The Collapsing Empire", "Ernest Cline")]
        new = diff_candidates(
            [
                _cand("שחקן מספר אחת", None),
                _cand("Ready Player Two", "de"),
                _cand("Ready Player Two", "en", "rpt-en"),
                _cand("The Collapsing Empire (The Interdependency)"),
                _cand("Armada"),
                _cand("Armada: A Novel", "en", "armada-2"),
            ],
            existing,
            "Ernest Cline",
            {"en"},
        )
    assert [(c.title, c.foreign_id) for c in new] == [
        ("Ready Player Two", "rpt-en"),
        ("Armada", "Armada"),
    ]


def test_add_book_finds_the_same_book_under_another_record():
    with SessionLocal() as session:
        first = add_book(session, "ebook", CandidateIn(
            provider="google_books", foreign_id="g1", title="The Collapsing Empire (The Interdependency)",
            authors=["John Scalzi"]))
        again = add_book(session, "audiobook", CandidateIn(
            provider="hardcover", foreign_id="h9", title="The Collapsing Empire", authors=["Scalzi, John"]))
        assert again.id == first.id
        assert again.want_ebook and again.want_audiobook
        by_isbn = add_book(session, "ebook", CandidateIn(
            provider="open_library", foreign_id="ol1", title="Something else entirely",
            authors=["Nobody"], isbn13=None))
        assert by_isbn.id != first.id
        assert session.query(Book).count() == 2


# ---- the library check ----------------------------------------------------


def test_finds_the_book_folder_not_the_series_folder():
    lib = _library_with_ready_player()
    look = library_scan.LibraryLook()
    with SessionLocal() as session:
        rpo = _book(session, "Ready Player One")
        martin = _book(session, "Fevre Dream", "George R. R. Martin")
        hebrew = _book(session, "שחקן מספר אחת")
        assert look.book_folder(rpo, MediaFormat.EBOOK) == lib / "Ernest Cline/Ready Player One/Book 1 - Ready Player One"
        # Another spelling of the author's name is the same author folder.
        assert look.book_folder(martin, MediaFormat.EBOOK) == lib / "George R.R. Martin/Fevre Dream"
        assert look.book_folder(hebrew, MediaFormat.EBOOK) is None
        assert look.book_folder(rpo, MediaFormat.AUDIOBOOK) is None


def test_a_second_format_joins_the_books_folder(tmp_path):
    """The Ready Player One PDF went into the series folder; it belongs with the EPUB."""
    lib = _library_with_ready_player()
    download = tmp_path / "downloads" / "rpo"
    download.mkdir(parents=True)
    (download / "Ready Player One.pdf").write_bytes(b"%PDF-1.4 ready player one")
    with SessionLocal() as session:
        book = _book(session, "Ready Player One")
        grab = _grab(session, book, "Ready Player One by Ernest Cline [PDF]")
        assert import_grab(session, grab, download)
        edition = session.query(Edition).filter(Edition.book_id == book.id).one()
        assert Path(edition.file_path) == (
            lib / "Ernest Cline/Ready Player One/Book 1 - Ready Player One/Ready Player One.pdf"
        )
    assert not (lib / "Ernest Cline/Ready Player One/Ready Player One.pdf").exists()


def test_new_book_goes_under_the_existing_author_spelling(tmp_path):
    lib = _library_with_ready_player()
    download = tmp_path / "downloads" / "windhaven"
    _epub(download / "Windhaven.epub", "Windhaven", "George R. R. Martin")
    with SessionLocal() as session:
        book = _book(session, "Windhaven", "George R. R. Martin")
        grab = _grab(session, book, "Windhaven by George R. R. Martin [EPUB]")
        assert import_grab(session, grab, download)
        edition = session.query(Edition).filter(Edition.book_id == book.id).one()
        assert Path(edition.file_path) == lib / "George R.R. Martin/Windhaven/Windhaven.epub"
    assert not (lib / "George R. R. Martin").exists()


def test_a_book_already_there_is_adopted_not_grabbed():
    lib = _library_with_ready_player()
    with SessionLocal() as session:
        rpt = _book(session, "Ready Player Two")
        nowhere = _book(session, "Armada")
        assert adopt_from_library(session, [rpt, nowhere]) == 1
        session.commit()
        edition = session.query(Edition).filter(Edition.book_id == rpt.id).one()
        assert Path(edition.file_path) == (
            lib / "Ernest Cline/Ready Player One/Book 2 - Ready Player Two/Ready Player Two.epub"
        )
        assert edition.quality == "epub" and edition.source == "library" and edition.size_bytes > 0
        assert rpt.status == BookStatus.DOWNLOADED
        assert session.query(Edition).filter(Edition.book_id == nowhere.id).count() == 0
        # A copy set aside by hand: the edition is pointed at the one still there.
        edition.file_path = str(lib / "Ernest Cline/Ready Player Two/Ready Player Two.epub")
        session.commit()
        assert adopt_from_library(session, [rpt]) == 1
        assert "Book 2 - Ready Player Two" in edition.file_path
        # Already right: nothing to do.
        assert adopt_from_library(session, [rpt]) == 0


def test_a_different_book_in_the_download_is_refused_and_blocklisted(tmp_path):
    download = tmp_path / "downloads" / "rpt"
    _epub(download / "Ready Player Two.epub", "Ready Player Two (9781524761356)")
    with SessionLocal() as session:
        hebrew = _book(session, "שחקן מספר אחת")
        grab = _grab(session, hebrew, "Ernest Cline - Ready Player Two [EPUB]")
        assert import_grab(session, grab, download) is False
        assert grab.status == GrabStatus.FAILED
        assert "different book" in grab.error
        assert session.query(BlocklistEntry).filter(BlocklistEntry.book_id == hebrew.id).count() == 1
        assert session.query(Edition).filter(Edition.file_path.isnot(None)).count() == 0


def test_the_same_file_is_not_filed_as_a_second_book(tmp_path):
    lib = _library_with_ready_player()
    kept = lib / "Ernest Cline/Ready Player One/Book 2 - Ready Player Two/Ready Player Two.epub"
    download = tmp_path / "downloads" / "rpt"
    download.mkdir(parents=True)
    (download / "Ready Player Two.epub").write_bytes(kept.read_bytes())
    with SessionLocal() as session:
        rpt = _book(session, "Ready Player Two")
        adopt_from_library(session, [rpt])
        session.commit()
        # A second record of the same book, by a title the file doesn't contradict.
        other = _book(session, "Ready Player Two: Special Edition Of Some Kind")
        grab = _grab(session, other, "Ready Player Two [EPUB]")
        assert import_grab(session, grab, download) is False
        assert "already in the library" in grab.error


def test_releases_for_book_drops_other_books_and_taken_releases():
    with SessionLocal() as session:
        rpt = _book(session, "Ready Player Two")
        hebrew = _book(session, "שחקן מספר אחת")
        session.add(Grab(book_id=rpt.id, release_title="Ernest Cline - Ready Player Two [EPUB]",
                         info_hash="aa" * 20, status=GrabStatus.IMPORTED, format=MediaFormat.EBOOK))
        session.commit()
        releases = [
            Release(guid="1", title="Ernest Cline - Ready Player Two [EPUB]", indexer="x", protocol="torrent", info_hash="AA" * 20),
            Release(guid="2", title="Ready Player Two by Ernest Cline [AZW3]", indexer="x", protocol="torrent"),
            Release(guid="3", title="Armada by Ernest Cline", indexer="x", protocol="torrent"),
        ]
        assert [r.guid for r in releases_for_book(session, hebrew, MediaFormat.EBOOK, releases)] == []
        second = _book(session, "Ready Player Two", foreign_id="second")
        assert [r.guid for r in releases_for_book(session, second, MediaFormat.EBOOK, releases)] == ["2"]


# ---- details Audiobookshelf reads -----------------------------------------


def test_metadata_opf_in_the_books_own_folder(tmp_path):
    runtime_config.set_("emit_folder_metadata", "true")
    lib = settings.library_dir
    download = tmp_path / "downloads" / "ce"
    _epub(download / "The Collapsing Empire.azw3.epub", "The Collapsing Empire", "John Scalzi")
    with SessionLocal() as session:
        author = Author(name="Scalzi, John")
        session.add(author)
        session.flush()
        series = Series(name="The Interdependency", author_id=author.id)
        session.add(series)
        session.flush()
        book = _book(session, "The Collapsing Empire (The Interdependency)", "Scalzi, John",
                     series_id=series.id, series_position=1, isbn13="9780765388896", language="en",
                     description="Space & empire")
        grab = _grab(session, book, "The Collapsing Empire by John Scalzi [EPUB]")
        assert import_grab(session, grab, download)
        path = Path(session.query(Edition).one().file_path)
    assert path.parent == lib / "Scalzi, John/The Interdependency/Book 1 - The Collapsing Empire (The Interdependency)"
    opf = (path.parent / "metadata.opf").read_text(encoding="utf-8")
    assert "<dc:title>The Collapsing Empire</dc:title>" in opf
    assert 'opf:file-as="Scalzi, John">John Scalzi</dc:creator>' in opf
    assert 'content="The Interdependency"' in opf and 'name="calibre:series_index" content="1"' in opf
    assert "<dc:language>en</dc:language>" in opf and "Space &amp; empire" in opf
    assert 'opf:scheme="ISBN">9780765388896<' in opf
    # Written once; a later pass leaves it alone.
    with SessionLocal() as session:
        assert write_missing_opfs(session) == 0


def test_startup_writes_missing_opfs_only_in_book_folders():
    runtime_config.set_("emit_folder_metadata", "true")
    lib = _library_with_ready_player()
    loose = _epub(lib / "Ernest Cline/Armada.epub", "Armada")
    with SessionLocal() as session:
        rpt = _book(session, "Ready Player Two", language="de")
        adopt_from_library(session, [rpt])
        armada = _book(session, "Armada")
        session.add(Edition(book_id=armada.id, format=MediaFormat.EBOOK, file_path=str(loose)))
        session.commit()
        folder = Path(session.query(Edition).filter(Edition.book_id == rpt.id).one().file_path).parent
        opf = (folder / "metadata.opf").read_text(encoding="utf-8")
        assert "<dc:language>" not in opf  # "de" isn't a library language: likely a wrong label
        (folder / "metadata.opf").unlink()
        assert write_missing_opfs(session) == 1
    assert (folder / "metadata.opf").exists()
    assert not (lib / "Ernest Cline/metadata.opf").exists()


def test_adopting_saves_each_copy_so_other_writers_never_wait(monkeypatch):
    """A big library check (50,000 books) must not hold the database's write
    lock from the first copy it adopts to the last: sign-ins, imports and the
    discovery sweep would each wait and fail with "database is locked"."""
    import sqlite3

    _library_with_ready_player()
    real_adopt = library_scan.adopt
    probed = []

    def adopt(session, book, fmt, look):
        if book.title == "Armada":  # after Ready Player Two was adopted
            other = sqlite3.connect(engine.url.database, timeout=0)
            try:
                other.execute("UPDATE books SET title = title WHERE id = ?", (book.id,))
                other.commit()
                probed.append("wrote")
            finally:
                other.close()
        return real_adopt(session, book, fmt, look)

    monkeypatch.setattr(library_scan, "adopt", adopt)
    with SessionLocal() as session:
        rpt = _book(session, "Ready Player Two")
        nowhere = _book(session, "Armada")
        session.commit()
        assert adopt_from_library(session, [rpt, nowhere]) == 1
    assert probed == ["wrote"]


def test_the_library_check_asks_the_database_the_same_few_times_for_any_number_of_books():
    from sqlalchemy import event

    from bindarr.db import engine as the_engine
    from bindarr.services import grab_sweep

    _library_with_ready_player()

    def statements(n):
        with SessionLocal() as session:
            for i in range(n):
                _book(session, f"Made-up Title {n}-{i}")
            session.commit()
        seen = []

        def count(_c, _cur, statement, *_a, **_k):
            seen.append(statement.split("FROM")[1][:60] if "FROM" in statement else statement[:60])

        event.listen(the_engine, "before_cursor_execute", count)
        try:
            grab_sweep._eligible_targets(5)
        finally:
            event.remove(the_engine, "before_cursor_execute", count)
        return seen

    few, many = statements(5), statements(40)
    assert len(many) - len(few) < 10, (len(few), len(many))


def test_a_system_error_is_stored_as_our_own_sentence(tmp_path, monkeypatch):
    """Grab.error is shown on Activity and History: an OSError's own text (paths,
    the system's words) stays in the log, and a set sentence is stored."""
    from bindarr.services import import_pipeline

    download = tmp_path / "downloads" / "rpt"
    _epub(download / "Ready Player Two.epub", "Ready Player Two (9781524761356)")

    def boom(*_a, **_k):
        raise PermissionError(13, "Permission denied", "C:/private/library/secret.epub")

    monkeypatch.setattr(import_pipeline, "_import_ebook", boom)
    with SessionLocal() as session:
        book = _book(session, "Ready Player Two")
        grab = _grab(session, book, "Ernest Cline - Ready Player Two [EPUB]")
        assert import_grab(session, grab, download) is False
        assert grab.error == import_pipeline.IMPORT_FAILED
        assert "private" not in grab.error


def test_our_own_import_sentences_are_kept(tmp_path):
    download = tmp_path / "downloads" / "empty"
    download.mkdir(parents=True)
    (download / "notes.txt").write_text("x")
    with SessionLocal() as session:
        book = _book(session, "Ready Player Two")
        grab = _grab(session, book, "Ernest Cline - Ready Player Two [EPUB]")
        assert import_grab(session, grab, download) is False
        assert grab.error.startswith("No ebook file")
