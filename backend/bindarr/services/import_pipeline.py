"""Import pipeline.

When a grab finishes downloading, the watcher hands the on-disk path here.
We dispatch on `Grab.format` to handle ebook (single file) vs audiobook
(typically a folder of chapters) and produce a corresponding `Edition`.

For ebooks we hardlink the largest matching file into the library, falling
back to copy on cross-filesystem / unsupported targets. Move would break
seeding, so we never move.

For audiobooks we copy the whole content folder (or single audio file) into
a per-title folder under the author. Hardlinking a folder isn't a thing on
common filesystems; we copy. Cheap-ish for ebooks, less cheap for big
audiobooks but acceptable for v1.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

import httpx
from sqlalchemy.orm import Session

from .. import runtime_config
from ..models import Edition, Grab, GrabStatus, MediaFormat
from ..organize import epub_meta, library_scan, recycle, render_path
from ..organize.importer import OutsideLibrary
from . import book_status, knobs, notifications
from .matching import display_name, file_as, folder_title, language_code, same_title

log = logging.getLogger(__name__)

EBOOK_EXTS = {".epub", ".mobi", ".azw", ".azw3", ".kepub", ".pdf"}
AUDIOBOOK_EXTS = {".m4b", ".m4a", ".mp3", ".flac", ".opus", ".ogg", ".aac", ".wav"}
COMIC_EXTS = {".cbz", ".cbr", ".cb7", ".pdf"}
MAGAZINE_EXTS = {".pdf", ".epub", ".cbz", ".cbr"}
MANGA_EXTS = {".cbz", ".cbr", ".cb7", ".epub", ".pdf", ".zip"}

class ImportProblem(RuntimeError):
    """An import that can't go ahead, in Bindarr's own words (no file of the
    right kind, a read-only folder). Its text is stored in Grab.error and
    shown; any other exception is stored as a set sentence (the log has it)."""


IMPORT_FAILED = "The import failed: Bindarr couldn't read or write a file. The log has the details."


class WrongBook(ImportProblem):
    """The download is not the book it was grabbed for (another title inside,
    or the very file another book already has). The release goes on the
    book's blocklist so the next sweep tries a different one."""


# btih is base32 (32 chars) or hex (40 chars). v2 hashes are 64 hex.
_MAGNET_HASH = re.compile(r"xt=urn:btih:([A-Za-z0-9]+)", re.IGNORECASE)


def extract_info_hash(magnet_url: str | None, download_url: str | None = None) -> str | None:
    if magnet_url:
        m = _MAGNET_HASH.search(magnet_url)
        if m:
            return m.group(1).lower()
    return None


def find_ebook_file(content_path: Path) -> Path | None:
    """Pick the largest file with an ebook extension, file or folder."""
    return _find_largest(content_path, EBOOK_EXTS)


def find_comic_file(content_path: Path) -> Path | None:
    """Pick the largest file with a comic extension."""
    return _find_largest(content_path, COMIC_EXTS)


def find_magazine_file(content_path: Path) -> Path | None:
    """Pick the largest file with a magazine extension."""
    return _find_largest(content_path, MAGAZINE_EXTS)


def _real_file(p: Path) -> bool:
    """A file inside a download that is itself a file, not a link: a link
    in a download (to /etc/shadow, to another book) is never imported."""
    return p.is_file() and not p.is_symlink()


def has_audiobook_content(content_path: Path) -> bool:
    """Whether the content path looks like an audiobook (any audio file)."""
    if not content_path.exists():
        return False
    if content_path.is_file():
        return content_path.suffix.lower() in AUDIOBOOK_EXTS
    return any(_real_file(p) and p.suffix.lower() in AUDIOBOOK_EXTS for p in content_path.rglob("*"))


def _find_largest(content_path: Path, allowed: set[str]) -> Path | None:
    if not content_path.exists():
        return None
    if content_path.is_file():
        return content_path if content_path.suffix.lower() in allowed else None
    candidates = [
        p for p in content_path.rglob("*") if _real_file(p) and p.suffix.lower() in allowed
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_size)


def _clear(destination: Path) -> None:
    """Move a file out of the way of its replacement. A file in a read-only
    library folder is never overwritten: the import stops instead."""
    if recycle.remove(destination, "Replaced by a better copy (upgrade)") == "kept":
        raise ImportProblem(f"{destination.name} is in a read-only library folder; it was left as it is.")


def _hardlink_or_copy_file(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() and destination.stat().st_size == source.stat().st_size:
        return
    if destination.exists():
        _clear(destination)
    try:
        os.link(source, destination)
    except OSError:
        shutil.copy2(source, destination)


def _copy_tree(source: Path, destination: Path) -> None:
    """Place source content at destination, hardlinking files when on
    the same filesystem and copying when not.

    Audiobook content is multi-file by nature (chapter splits, m4b
    cuesheets, occasional embedded covers) and a hardlinked tree
    leaves disk usage flat after import — same inode, two names. When
    library_dir lives on a different volume from the qBittorrent
    download dir, os.link raises EXDEV and we fall back to copy
    per-file rather than aborting the import.
    """
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        # Idempotent — assume an earlier import already populated it.
        return
    if source.is_file():
        try:
            os.link(source, destination)
        except OSError:
            shutil.copy2(source, destination)
        return
    # Directory: walk and hardlink-or-copy each file. Subdirectories
    # mkdir-as-we-go; we don't preserve dir mtime since the contents
    # are what the watcher / operator look at.
    for src_root, dirs, files in os.walk(source):
        rel = Path(src_root).relative_to(source)
        dst_root = destination / rel
        dst_root.mkdir(parents=True, exist_ok=True)
        for d in dirs:
            (dst_root / d).mkdir(parents=True, exist_ok=True)
        for name in files:
            src_file = Path(src_root) / name
            dst_file = dst_root / name
            if dst_file.exists() or src_file.is_symlink():
                continue  # a link in a download is never followed
            try:
                os.link(src_file, dst_file)
            except OSError:
                shutil.copy2(src_file, dst_file)


def _resolve_edition(session: Session, book_id: int, fmt: MediaFormat) -> tuple[Edition, Path | None]:
    """Return (edition, old_path).

    For an upgrade we reuse the existing Edition row (same primary key) so
    callers and queries see in-place replacement, and remove old_path after
    the new file is in place.
    """
    existing = (
        session.query(Edition)
        .filter(Edition.book_id == book_id, Edition.format == fmt)
        .first()
    )
    if existing is not None and existing.file_path:
        return existing, Path(existing.file_path)
    if existing is not None:
        # Row exists but file_path is None (previous failed import) — reuse.
        return existing, None
    return Edition(book_id=book_id, format=fmt), None


def _replace_file(old_path: Path | None, source: Path, destination: Path) -> None:
    """Place `source` at `destination`, removing `old_path` afterward.

    If old_path == destination we delete first so the hardlink/copy can
    overwrite. If old_path != destination, we copy first and only remove the
    old file once the new is in place — so a failed import leaves the
    existing library file intact.
    """
    # Replaced files go to the recycle bin when one is set.
    if old_path is not None and old_path == destination and destination.exists():
        _clear(destination)
    _hardlink_or_copy_file(source, destination)
    if old_path is not None and old_path != destination and old_path.exists():
        try:
            recycle.remove(old_path, "Replaced by a better copy (upgrade)")
        except Exception:
            log.warning("could not remove old library file %s", old_path)


def measure_path(path: Path) -> int:
    """Bytes on disk: file size for files, total tree size for folders.

    Used to stamp Edition.size_bytes at import time and to backfill
    pre-existing rows. Missing paths return 0 (caller decides what to
    do with that — we return rather than raise so a partial-cleanup
    library doesn't crash a sweep).
    """
    try:
        # Sizes only: the path is an edition's, set by an import or by an admin (api/books.py).
        # codeql[py/path-injection]
        if path.is_file():
            # Sizes only: the path is an edition's, set by an import or by an admin (api/books.py).
            # codeql[py/path-injection]
            return path.stat().st_size
        # Sizes only: the path is an edition's, set by an import or by an admin (api/books.py).
        # codeql[py/path-injection]
        if path.is_dir():
            total = 0
            # Sizes only: the path is an edition's, set by an import or by an admin (api/books.py).
            # codeql[py/path-injection]
            for p in path.rglob("*"):
                if p.is_file():
                    try:
                        total += p.stat().st_size
                    except OSError:
                        pass
            return total
    except OSError:
        return 0
    return 0


def _single_file_target(source: Path, folder: Path) -> Path:
    """Where a single-file audiobook download (one .m4b or
    .mp3) goes - inside the book's folder, named after the folder:
    Audiobooks/Author/Title/Title.mp3. Upstream copied the file to the folder
    path itself, leaving a file called "Title" with no extension and no folder,
    which Audiobookshelf ignores and next to which no cover could be written."""
    return folder / f"{folder.name}{source.suffix.lower()}"


def _replace_tree(old_path: Path | None, source: Path, destination: Path) -> None:
    """Folder-shaped variant of `_replace_file` for audiobooks."""
    if old_path is not None and old_path == destination and destination.exists():
        _clear(destination)
    if source.is_file():
        _copy_tree(source, _single_file_target(source, destination))
    else:
        _copy_tree(source, destination)
    if old_path is not None and old_path != destination and old_path.exists():
        try:
            recycle.remove(old_path, "Replaced by a better copy (upgrade)")
        except Exception:
            log.warning("could not remove old library folder %s", old_path)


def repair_single_file_audiobooks(session: Session) -> int:
    """Move audiobooks an older build filed as a bare
    file (see `_single_file_target`) into their folder. The edition keeps its
    file_path (the folder path, as for every audiobook); the file becomes
    <folder>/<folder name>.<quality>, and the cover.jpg / book.nfo that could
    not be written at import time are written now. Editions whose format
    (quality) is unknown are left alone and logged. Returns how many moved."""
    fixed = 0
    editions = (
        session.query(Edition)
        .filter(Edition.format == MediaFormat.AUDIOBOOK, Edition.file_path.isnot(None))
        .all()
    )
    for edition in editions:
        folder = Path(edition.file_path)
        if not folder.is_file():
            continue
        ext = (edition.quality or "").strip().lower().lstrip(".")
        if not ext.isalnum():
            log.warning("repair: %s is a bare file of unknown type; left alone", folder)
            continue
        parked = folder.with_name(folder.name + ".bindarr-repair")
        try:
            folder.rename(parked)
            folder.mkdir()
            parked.rename(folder / f"{folder.name}.{ext}")
        except OSError:
            log.exception("repair: could not move %s into its folder", folder)
            try:  # put the file back where it was
                if parked.exists():
                    if folder.is_dir() and not any(folder.iterdir()):
                        folder.rmdir()
                    if not folder.exists():
                        parked.rename(folder)
            except OSError:
                log.exception("repair: could not restore %s (it is at %s)", folder, parked)
            continue
        fixed += 1
        log.warning("repair: moved single-file audiobook into %s/", folder)
        _maybe_emit_folder_metadata(edition.book, folder, is_folder=True)
    return fixed


def import_grab(session: Session, grab: Grab, content_path: Path) -> bool:
    """Run the import for a finished grab. Returns True on success.

    When the library folder the file should go to is offline (another NAS
    switched off), the grab stays waiting with a plain note and the watcher
    tries again on its next run: nothing is written anywhere else."""
    from . import library_folders

    target = library_folders.target_for(session, grab.book, grab.format)
    if not library_folders.online(target, session):
        grab.error = f"Waiting: the library folder “{target.name}” is offline. Bindarr will try again."
        session.commit()
        log.info("import of grab %d waits: folder %s is offline", grab.id, target.name)
        return False
    grab.status = GrabStatus.IMPORTING
    session.commit()

    try:
        if grab.format == MediaFormat.AUDIOBOOK:
            edition = _import_audiobook(session, grab, content_path)
        elif grab.format == MediaFormat.COMIC:
            edition = _import_comic(session, grab, content_path)
        elif grab.format == MediaFormat.MAGAZINE:
            edition = _import_magazine(session, grab, content_path)
        elif grab.format == MediaFormat.MANGA:
            edition = _import_manga(session, grab, content_path)
        else:
            edition = _import_ebook(session, grab, content_path)

        grab.status = GrabStatus.IMPORTED
        grab.imported_at = datetime.now()
        grab.error = None
        book_status.recompute(session, grab.book)
        session.commit()
        log.info(
            "imported %s for book %d (%s) -> %s",
            grab.format,
            grab.book_id,
            grab.book.title,
            edition.file_path,
        )
        notifications.emit(
            "imported",
            book_title=grab.book.title,
            book_author=grab.book.author.name if grab.book.author else None,
            cover_url=grab.book.cover_url,
            format=grab.format.value,
            indexer=grab.indexer,
            quality=edition.quality,
        )
        return True
    except Exception as e:
        log.exception("import failed for grab %d", grab.id)
        grab.status = GrabStatus.FAILED
        # Only Bindarr's own sentences are kept: an OSError's text holds paths
        # and the system's words. The traceback is in the log above.
        grab.error = str(e) if isinstance(e, (ImportProblem, OutsideLibrary)) else IMPORT_FAILED
        if isinstance(e, WrongBook) and grab.release_title:
            from . import blocklist

            blocklist.add(session, grab.book_id, grab.format, grab.release_title, grab.indexer, str(e))
        book_status.recompute(session, grab.book)
        session.commit()
        notifications.emit(
            "import_failed",
            book_title=grab.book.title if grab.book else "?",
            book_author=grab.book.author.name if grab.book and grab.book.author else None,
            cover_url=grab.book.cover_url if grab.book else None,
            format=grab.format.value if grab.format else "",
            error=str(e),
        )
        return False


def _import_ebook(session: Session, grab: Grab, content_path: Path) -> Edition:
    source = find_ebook_file(content_path)
    if source is None:
        raise ImportProblem(
            f"No ebook file (epub/mobi/azw/pdf) found in {content_path}"
        )
    if source.suffix.lower() == ".epub":
        meta = epub_meta.read(source)
        book = grab.book
        if meta is not None and not epub_meta.is_book(meta, book.title, book.isbn13):
            raise WrongBook(
                f"The download is a different book: “{meta.title}”, not “{book.title}”"
            )
    return _import_single_file(session, grab, MediaFormat.EBOOK, source)


def _import_comic(session: Session, grab: Grab, content_path: Path) -> Edition:
    source = find_comic_file(content_path)
    if source is None:
        raise ImportProblem(
            f"No comic file (cbz/cbr/cb7/pdf) found in {content_path}"
        )
    return _import_single_file(session, grab, MediaFormat.COMIC, source)


def _import_magazine(session: Session, grab: Grab, content_path: Path) -> Edition:
    source = find_magazine_file(content_path)
    if source is None:
        raise ImportProblem(
            f"No magazine file (pdf/epub/cbz/cbr) found in {content_path}"
        )
    return _import_single_file(session, grab, MediaFormat.MAGAZINE, source)


def _manga_files(content_path: Path) -> list[Path]:
    if not content_path.exists():
        return []
    if content_path.is_file():
        return [content_path] if content_path.suffix.lower() in MANGA_EXTS else []
    return sorted(p for p in content_path.rglob("*") if _real_file(p) and p.suffix.lower() in MANGA_EXTS)


def _file_item(path: Path, kind: str) -> float | None:
    """The one volume (or chapter) a file's name says, or None."""
    from . import manga

    rng = manga.release_range(path.stem, kind)
    return rng[0] if rng and rng[0] == rng[1] else None


def _import_manga(session: Session, grab: Grab, content_path: Path) -> Edition:
    """File the volume (or chapter) the grab was for. A pack's other files
    that are volumes the series wants and doesn't have are filed too, each
    under its own volume."""
    from . import manga

    files = _manga_files(content_path)
    if not files:
        raise ImportProblem(f"No manga file (cbz/cbr/cb7/epub/pdf) found in {content_path}")
    it = manga.item_of(grab.book)
    source = None
    if it is not None:
        kind, n = it
        exact = [f for f in files if _file_item(f, kind) == n]
        if exact:
            source = max(exact, key=lambda p: p.stat().st_size)
        else:
            # An omnibus file ("v01-03") holds it too.
            holding = [f for f in files if _file_covers(f, kind, n)]
            if holding:
                source = holding[0]
    if source is None:
        if len(files) == 1:
            source = files[0]
        else:
            what = manga.item_title("", it[0], it[1]).strip() if it else "this volume"
            raise ImportProblem(f"No file for {what} among the {len(files)} files in {content_path}")
    edition = _import_single_file(session, grab, MediaFormat.MANGA, source)
    if it is not None and len(files) > 1:
        _import_manga_pack(session, grab, files, source, it[0])
    return edition


def _file_covers(path: Path, kind: str, n: float) -> bool:
    from . import manga, serial_names

    return serial_names.covers(manga.release_range(path.stem, kind), n)


def _import_manga_pack(session: Session, grab: Grab, files: list[Path], done: Path, kind: str) -> int:
    from . import manga

    wanted = manga.pack_items(session, grab.book)
    filed = 0
    for f in files:
        if f == done:
            continue
        n = _file_item(f, kind)
        book = wanted.get((kind, n)) if n is not None else None
        if book is None:
            continue
        try:
            _import_single_file(session, grab, MediaFormat.MANGA, f, book=book)
            session.flush()
            session.expire(book, ["editions"])
            book_status.recompute(session, book)
            filed += 1
        except Exception:  # noqa: BLE001
            log.exception("manga pack: could not file %s as %s", f.name, book.title)
    if filed:
        log.info("manga pack %r: filed %d more volume(s)", grab.release_title, filed)
    return filed


def _import_single_file(
    session: Session, grab: Grab, fmt: MediaFormat, source: Path, book=None
) -> Edition:
    """Place a single file into the library, creating or upgrading the Edition.
    `book` is the grab's book unless given (another volume of a manga pack)."""
    book = book if book is not None else grab.book
    twin = library_scan.same_file_elsewhere(session, source, book.id)
    if twin is not None:
        raise WrongBook(
            f"This file is already in the library as “{twin.book.title}”"
        )
    edition, old_path = _resolve_edition(session, book.id, fmt)
    is_new = edition.id is None

    edition.quality = source.suffix.lower().lstrip(".")
    edition.source = grab.indexer or "prowlarr"
    edition.download_client = grab.download_client
    if is_new:
        session.add(edition)
        session.flush()  # need the row pinned before render_path uses its fields

    # One book, one folder: an upgrade or another format joins the folder the
    # book already has; a new book follows the template.
    destination = library_scan.place(
        book, fmt, render_path(book, edition, source.suffix.lower()), old_path,
        source.suffix.lower(),
    )
    _replace_file(old_path, source, destination)

    edition.file_path = str(destination)
    edition.size_bytes = measure_path(destination)
    edition.downloaded_at = datetime.now()
    _maybe_emit_folder_metadata(book, destination, is_folder=False)
    return edition


def _import_audiobook(session: Session, grab: Grab, content_path: Path) -> Edition:
    if not has_audiobook_content(content_path):
        raise ImportProblem(
            f"No audiobook files (m4b/mp3/flac/opus/ogg/aac) found in {content_path}"
        )
    edition, old_path = _resolve_edition(session, grab.book_id, MediaFormat.AUDIOBOOK)
    is_new = edition.id is None

    edition.quality = _dominant_audio_ext(content_path)
    edition.source = grab.indexer or "prowlarr"
    edition.download_client = grab.download_client
    if is_new:
        session.add(edition)
        session.flush()

    destination = library_scan.place(
        grab.book, MediaFormat.AUDIOBOOK, render_path(grab.book, edition), old_path
    )
    _replace_tree(old_path, content_path, destination)

    edition.file_path = str(destination)
    edition.size_bytes = measure_path(destination)
    edition.downloaded_at = datetime.now()
    _maybe_emit_folder_metadata(grab.book, destination, is_folder=True)
    return edition


# ---- Folder-level metadata emission ---------------------------------------
#
# Optional: when `emit_folder_metadata` is on, drop a cover.jpg and a
# book.nfo alongside each imported edition so calibre / kobo / Plex /
# whatever scanner the operator points at the library can pick up
# rich metadata without a round-trip to Bindarr's API. The default is
# off — most operators don't need it, and writing files near the
# imports has a small "what if it overwrites something" risk that
# deserves opt-in.


def _maybe_emit_folder_metadata(book, destination: Path, *, is_folder: bool) -> None:
    """Emit cover.jpg + book.nfo next to an imported edition.

    `destination` is the path returned by render_path — for ebook /
    comic / magazine that's the file itself, so metadata lands in the
    file's parent directory; for audiobook it's the folder, so
    metadata lands inside it. Errors here log and swallow — the
    import itself already succeeded and a missing companion file
    shouldn't surface as an import failure.
    """
    if not _emit_on():
        return
    target_dir = destination if is_folder else destination.parent
    try:
        if book.cover_url:
            _write_cover(book.cover_url, target_dir / "cover.jpg")
        _write_nfo(book, target_dir / "book.nfo")
        # Audiobookshelf ignores book.nfo (it reads "Title: ..." lines, not
        # XML) and otherwise takes an ebook's title and author from inside the
        # file ("Ready Player Two (9781524761356)" by "Cline, Ernest"). A
        # metadata.opf outranks both. Only in the book's own folder, never in
        # an author folder shared by several books.
        if same_title(folder_title(target_dir.name), book.title):
            write_opf(book, target_dir / "metadata.opf")
    except Exception:
        log.exception("folder metadata emit failed at %s", target_dir)


def _emit_on() -> bool:
    raw = runtime_config.get("emit_folder_metadata") or "false"
    return raw.strip().lower() in ("1", "true", "yes", "on")


def opf_for_edition(edition) -> bool:
    """Write metadata.opf in an ebook's or audiobook's own folder when there
    is none (with "Write cover.jpg and book.nfo" on). True when written."""
    if edition.format not in (MediaFormat.EBOOK, MediaFormat.AUDIOBOOK) or not edition.file_path:
        return False
    if not _emit_on():
        return False
    path = Path(edition.file_path)
    folder = path if edition.format == MediaFormat.AUDIOBOOK else path.parent
    book = edition.book
    if not folder.is_dir() or not same_title(folder_title(folder.name), book.title):
        return False
    try:
        return write_opf(book, folder / "metadata.opf")
    except OSError:
        log.exception("could not write metadata.opf in %s", folder)
        return False


def write_missing_opfs(session: Session) -> int:
    """Startup: metadata.opf for every book Bindarr has filed in a folder of
    its own that has no .opf yet. Returns how many were written."""
    if not _emit_on():
        return 0
    written = 0
    editions = (
        session.query(Edition)
        .filter(
            Edition.format.in_([MediaFormat.EBOOK, MediaFormat.AUDIOBOOK]),
            Edition.file_path.isnot(None),
        )
        .all()
    )
    for edition in editions:
        if opf_for_edition(edition):
            written += 1
    return written


# A cover is a picture: anything bigger isn't one, and isn't kept.
MAX_COVER_BYTES = 20 * 1024 * 1024


def _write_cover(url: str, dest: Path) -> None:
    """The book's cover beside it. Covers come from the metadata sites, so
    only http(s) addresses are fetched, and at most MAX_COVER_BYTES are read
    (streamed: a huge answer never sits in memory)."""
    if dest.exists():
        return  # idempotent — don't re-fetch on re-imports
    if not url.lower().startswith(("http://", "https://")):
        return  # e.g. /api/books/1/cover, an uploaded cover: already on disk
    with httpx.Client(timeout=10.0, follow_redirects=True) as c, c.stream("GET", url) as r:
        r.raise_for_status()
        data = bytearray()
        for chunk in r.iter_bytes():
            data += chunk
            if len(data) > MAX_COVER_BYTES:
                raise ValueError("cover is larger than 20 MB")
    dest.write_bytes(bytes(data))


def _write_nfo(book, dest: Path) -> None:
    """Minimal book.nfo following the loose convention used by Calibre /
    Plex book scanners: <book> root with title/author/description/etc.
    Not a strict schema; consumers tolerate missing fields."""
    if dest.exists():
        return  # idempotent
    parts = ["<?xml version=\"1.0\" encoding=\"UTF-8\"?>", "<book>"]
    parts.append(f"  <title>{xml_escape(book.title or '')}</title>")
    if book.author:
        parts.append(f"  <author>{xml_escape(book.author.name or '')}</author>")
    if book.series:
        parts.append(f"  <series>{xml_escape(book.series.name or '')}</series>")
        if book.series_position is not None:
            parts.append(f"  <series_index>{book.series_position}</series_index>")
    if book.published_date:
        parts.append(f"  <publication_date>{book.published_date.isoformat()}</publication_date>")
    if book.publisher:
        parts.append(f"  <publisher>{xml_escape(book.publisher)}</publisher>")
    if book.language:
        parts.append(f"  <language>{xml_escape(book.language)}</language>")
    if book.isbn13:
        parts.append(f"  <isbn>{xml_escape(book.isbn13)}</isbn>")
    if book.description:
        parts.append(f"  <description>{xml_escape(book.description)}</description>")
    parts.append("</book>")
    dest.write_text("\n".join(parts) + "\n", encoding="utf-8")


def write_opf(book, dest: Path, *, replace: bool = False) -> bool:
    """An OPF file Audiobookshelf reads: title, author ("First Last", with a
    "Last, First" sort name), series and number, language, ISBN, publisher,
    date and description. Leaves an existing .opf alone unless `replace`.
    Returns True when written."""
    if not replace and any(p.suffix.lower() == ".opf" for p in dest.parent.glob("*.opf")):
        return False
    title = book.title or ""
    series = book.series.name if book.series else None
    if series and title.endswith(f"({series})"):
        title = title[: -len(series) - 2].strip()
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="bindarr-id">',
        '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">',
        f"    <dc:title>{xml_escape(title)}</dc:title>",
    ]
    if book.author and book.author.name:
        name = display_name(book.author.name)
        lines.append(
            f'    <dc:creator opf:role="aut" opf:file-as="{xml_escape(file_as(name), {chr(34): "&quot;"})}">'
            f"{xml_escape(name)}</dc:creator>"
        )
    lang = language_code(book.language)
    allowed = knobs.library_languages()
    if lang and (not allowed or lang in allowed):
        lines.append(f"    <dc:language>{xml_escape(lang)}</dc:language>")
    if book.isbn13:
        lines.append(f'    <dc:identifier id="bindarr-id" opf:scheme="ISBN">{xml_escape(book.isbn13)}</dc:identifier>')
    else:
        lines.append(f'    <dc:identifier id="bindarr-id">bindarr:{book.id}</dc:identifier>')
    if book.publisher:
        lines.append(f"    <dc:publisher>{xml_escape(book.publisher)}</dc:publisher>")
    if book.published_date:
        lines.append(f"    <dc:date>{book.published_date.isoformat()}</dc:date>")
    if book.description:
        lines.append(f"    <dc:description>{xml_escape(book.description)}</dc:description>")
    if series:
        lines.append(f'    <meta name="calibre:series" content="{xml_escape(series, {chr(34): "&quot;"})}"/>')
        if book.series_position is not None:
            pos = float(book.series_position)
            number = str(int(pos)) if pos.is_integer() else f"{pos:g}"
            lines.append(f'    <meta name="calibre:series_index" content="{number}"/>')
    lines += ["  </metadata>", "</package>"]
    dest.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return True


def _dominant_audio_ext(content_path: Path) -> str:
    if content_path.is_file():
        return content_path.suffix.lower().lstrip(".")
    counts: dict[str, int] = {}
    for p in content_path.rglob("*"):
        if p.is_file():
            ext = p.suffix.lower()
            if ext in AUDIOBOOK_EXTS:
                counts[ext] = counts.get(ext, 0) + 1
    if not counts:
        return ""
    return max(counts.items(), key=lambda kv: kv[1])[0].lstrip(".")
