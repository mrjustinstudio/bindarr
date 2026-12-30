"""Look in the library before grabbing or importing: the book may be there already.

One book is one folder. A book's folder is found under its author's folder
(any spelling of the author that differs only in dots and spaces, so
"George R.R. Martin" and "George R. R. Martin" are one author), up to three
levels down (Author/Title, Author/Series/Book 2 - Title ...), by its title.

Only ebooks and audiobooks are looked for this way; comics and magazines keep
their own layout (Kavita reads those).
"""

from __future__ import annotations

import hashlib
import logging
from datetime import datetime
from pathlib import Path

from ..models import Book, Edition, MediaFormat
from ..services.matching import folder_title, same_title, words
from .importer import _safe, render_path

log = logging.getLogger(__name__)

EBOOK_EXTS = {".epub", ".mobi", ".azw", ".azw3", ".kepub", ".pdf"}
AUDIO_EXTS = {".m4b", ".m4a", ".mp3", ".flac", ".opus", ".ogg", ".aac", ".wav"}
MEDIA_EXTS = EBOOK_EXTS | AUDIO_EXTS | {".cbz", ".cbr", ".cb7"}
LOOKED_FOR = (MediaFormat.EBOOK, MediaFormat.AUDIOBOOK)
DEPTH = 3


def _squash(name: str) -> str:
    return "".join(words(name))


class LibraryLook:
    """Folder listings for one sweep or import, so each author folder is read once."""

    def __init__(self) -> None:
        self._dirs: dict[Path, list[Path]] = {}
        self._folders = None

    def folder_state(self, session):
        """Which library folders are offline, worked out once per look."""
        if self._folders is None:
            from ..services import library_folders

            self._folders = library_folders.state(session)
        return self._folders

    def children(self, folder: Path) -> list[Path]:
        if folder not in self._dirs:
            try:
                self._dirs[folder] = sorted(folder.iterdir())
            except OSError:
                self._dirs[folder] = []
        return self._dirs[folder]

    def subfolders(self, folder: Path) -> list[Path]:
        return [c for c in self.children(folder) if c.is_dir()]

    def media_files(self, folder: Path, exts: set[str] = MEDIA_EXTS) -> list[Path]:
        return [c for c in self.children(folder) if c.is_file() and c.suffix.lower() in exts]

    # -- the author's folder ------------------------------------------------

    def rendered_author_dir(self, book: Book, fmt: MediaFormat) -> Path | None:
        """The author folder the path template puts this book under."""
        probe = Edition(format=fmt)
        path = render_path(book, probe, None if fmt == MediaFormat.AUDIOBOOK else ".epub")
        name = _safe(book.author.name) if book.author else "Unknown"
        for parent in path.parents:
            if parent.name == name:
                return parent
        return None

    def author_dir(self, book: Book, fmt: MediaFormat) -> Path | None:
        """The author's folder as it exists: the template's spelling, or another
        spelling of the same name. None when the author has no folder yet."""
        rendered = self.rendered_author_dir(book, fmt)
        if rendered is None:
            return None
        if rendered.is_dir():
            return rendered
        key = _squash(rendered.name)
        if not key:
            return None
        for sibling in self.subfolders(rendered.parent):
            if _squash(sibling.name) == key:
                return sibling
        return None

    # -- the book's folder --------------------------------------------------

    def _walk(self, top: Path):
        level = [top]
        for _ in range(DEPTH):
            nxt = []
            for folder in level:
                for sub in self.subfolders(folder):
                    yield sub
                    nxt.append(sub)
            level = nxt

    def _is_series_folder(self, folder: Path) -> bool:
        """A folder whose subfolders hold books: a series, not a book."""
        return any(self.media_files(sub) for sub in self.subfolders(folder))

    def book_folder(self, book: Book, fmt: MediaFormat) -> Path | None:
        """The folder this book already has in the library for this kind of
        media, if any: named after the book ("Book 2 - Title" counts), holding
        ebook files (for an ebook) or audio files (for an audiobook) itself, and
        not a series folder."""
        if fmt not in LOOKED_FOR or not book.title:
            return None
        top = self.author_dir(book, fmt)
        if top is None:
            return None
        exts = AUDIO_EXTS if fmt == MediaFormat.AUDIOBOOK else EBOOK_EXTS
        for folder in self._walk(top):
            if not same_title(folder_title(folder.name), book.title):
                continue
            if self.media_files(folder, exts) and not self._is_series_folder(folder):
                return folder
        return None

    def existing_copy(self, book: Book, fmt: MediaFormat) -> Path | None:
        """This book in this format, already on disk: the ebook file (largest
        if several) or the audiobook's folder."""
        folder = self.book_folder(book, fmt)
        if folder is None:
            return None
        if fmt == MediaFormat.AUDIOBOOK:
            return folder if self.media_files(folder, AUDIO_EXTS) else None
        files = self.media_files(folder, EBOOK_EXTS)
        if not files:
            return None
        return max(files, key=lambda f: f.stat().st_size)


def _read_only(book: Book, path: Path) -> bool:
    """True when `path` is in a read-only library folder: an upgrade then
    goes to the book's writable folder and the old copy stays."""
    from sqlalchemy.orm import object_session

    from ..services import library_folders

    session = object_session(book)
    if session is None:
        return False
    return library_folders.FolderState(library_folders.all_folders(session), set()).read_only_path(path)


def place(book: Book, fmt: MediaFormat, rendered: Path, old_path: Path | None,
          suffix: str | None = None, look: LibraryLook | None = None) -> Path:
    """Where an import goes, so one book stays one folder.

    1. An upgrade stays in the folder the old copy is in, when that folder is
       the book's own (and not in a read-only library folder).
    2. Otherwise a folder the book already has gets the new file (an ebook in
       another format joins it; an audiobook replaces nothing, it *is* the folder).
    3. Otherwise the template's path, under the author's existing folder when
       the author is spelled differently there.
    """
    if fmt not in LOOKED_FOR:
        return rendered
    look = look or LibraryLook()
    ext = "" if fmt == MediaFormat.AUDIOBOOK else (suffix or rendered.suffix)
    name = f"{_safe(book.title)}{ext}" if book.title else rendered.name

    if old_path is not None and old_path.exists() and not _read_only(book, old_path):
        folder = old_path if fmt == MediaFormat.AUDIOBOOK else old_path.parent
        if same_title(folder_title(folder.name), book.title):
            return folder if fmt == MediaFormat.AUDIOBOOK else folder / name

    folder = look.book_folder(book, fmt)
    if folder is not None:
        return folder if fmt == MediaFormat.AUDIOBOOK else folder / name

    rendered_author = look.rendered_author_dir(book, fmt)
    existing_author = look.author_dir(book, fmt)
    if rendered_author and existing_author and existing_author != rendered_author:
        try:
            return existing_author / rendered.relative_to(rendered_author)
        except ValueError:
            pass
    return rendered


def adopt(session, book: Book, fmt: MediaFormat, look: LibraryLook) -> Edition | None:
    """Record a copy already in the library as this book's edition, so nothing
    is grabbed for it. Also re-points an edition whose file was moved away
    (set aside or renamed by hand) to the copy now in the library. Returns the
    edition when one was adopted or re-pointed."""
    if fmt not in LOOKED_FOR:
        return None
    edition = next((e for e in book.editions if e.format == fmt), None)
    if edition is not None and edition.file_path and Path(edition.file_path).exists():
        return None
    if edition is not None and edition.file_path and look.folder_state(session).offline_path(edition.file_path):
        # Its library folder is offline (another NAS switched off): the
        # file is out of reach, not gone, so it isn't re-pointed.
        return None
    found = look.existing_copy(book, fmt)
    if found is None:
        return None
    if edition is None:
        edition = Edition(format=fmt, source="library")
        book.editions.append(edition)
    edition.file_path = str(found)
    if fmt == MediaFormat.AUDIOBOOK:
        counts: dict[str, int] = {}
        for f in look.media_files(found, AUDIO_EXTS):
            counts[f.suffix.lower()] = counts.get(f.suffix.lower(), 0) + 1
        edition.quality = max(counts, key=counts.get).lstrip(".") if counts else None
        edition.size_bytes = sum(f.stat().st_size for f in found.rglob("*") if f.is_file())
    else:
        edition.quality = found.suffix.lower().lstrip(".")
        edition.size_bytes = found.stat().st_size
    try:
        edition.downloaded_at = datetime.fromtimestamp(found.stat().st_mtime)
    except OSError:
        edition.downloaded_at = datetime.now()
    log.info("already in the library: %s [%s] at %s", book.title, fmt.value, found)
    return edition


def file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def same_file_elsewhere(session, source: Path, book_id: int) -> Edition | None:
    """An edition of another book that is this very file (same size, same
    bytes): the same download about to be filed as a second book."""
    try:
        size = source.stat().st_size
    except OSError:
        return None
    others = (
        session.query(Edition)
        .filter(Edition.size_bytes == size, Edition.book_id != book_id, Edition.file_path.isnot(None))
        .all()
    )
    digest = None
    for other in others:
        path = Path(other.file_path)
        if not path.is_file():
            continue
        digest = digest or file_hash(source)
        if file_hash(path) == digest:
            return other
    return None
