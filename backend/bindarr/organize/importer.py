"""Path templating and import planning.

Templates default to one folder per book, the layout Audiobookshelf reads:

  ebook:     {author}/{book_folder}/{title}{ext}
  audiobook: {author}/audiobooks/{book_folder}              (folder)
  comic:     {author}/comics/{series_prefix}{title}{ext}
  magazine:  Magazines/{series}/{title}{ext}          (Kavita: one folder per title)
  manga:     Manga/{series}/{title}{ext}              (Kavita: "One Piece Vol. 01")

Each per-format template is operator-overridable via
`runtime_config["path_template_<kind>"]`. Bad templates fall back to
the default rather than refusing the import — operators can iterate
on layout without breaking the pipeline.

Available placeholders:
  {author}            Sanitized author name
  {title}             Sanitized book title
  {series}            Sanitized series name (empty when none)
  {series_position}   "01", "02", … (empty when no position)
  {series_prefix}     Computed: "{series} - {position}. ", "{series} - ",
                      or "" depending on what's set; the most ergonomic
                      placeholder for the common "Series Name - 01. "
                      filename style.
  {book_folder}       The book's own folder: "Series/Book 2 - Title",
                      "Series/Title" (no position) or "Title" (no series).
                      Contains its own "/" so a series is one folder.
  {ext}               File extension including dot ("", ".epub", …);
                      empty for audiobook-folder destinations.
  {format}            "ebook" / "audiobook" / "comic" / "magazine" / "manga"
"""

from dataclasses import dataclass
import os
from pathlib import Path

from .. import runtime_config
from ..models import Book, Edition, MediaFormat


@dataclass
class ImportPlan:
    source: Path
    destination: Path
    rename: bool = True


# Default templates — match the original hardcoded behavior so
# upgrading from a pre-template build keeps the same on-disk layout.
DEFAULT_TEMPLATES = {
    MediaFormat.EBOOK: "{author}/{book_folder}/{title}{ext}",
    MediaFormat.AUDIOBOOK: "{author}/audiobooks/{book_folder}",
    MediaFormat.COMIC: "{author}/comics/{series_prefix}{title}{ext}",
    # One folder per magazine title (an issue not in a title goes straight
    # into Magazines/), one per manga series: the layout Kavita reads.
    MediaFormat.MAGAZINE: "Magazines/{series}/{title}{ext}",
    MediaFormat.MANGA: "Manga/{series}/{title}{ext}",
}


def template_key(format: MediaFormat) -> str:
    """runtime_config key for a format's template override."""
    return f"path_template_{format.value}"


def _build_context(book: Book, edition: Edition, source_suffix: str | None) -> dict:
    if book.series and book.series_position is not None:
        series_prefix = f"{book.series.name} - {int(book.series_position):02d}. "
    elif book.series:
        series_prefix = f"{book.series.name} - "
    else:
        series_prefix = ""

    series_position = (
        f"{int(book.series_position):02d}" if book.series_position is not None else ""
    )

    ext = source_suffix or ""
    if ext and not ext.startswith("."):
        ext = f".{ext}"
    # Audiobook destination is a folder; suppress any incidental file ext.
    if edition.format == MediaFormat.AUDIOBOOK:
        ext = ""

    title = _safe(book.title)
    if book.series and book.series_position is not None:
        pos = float(book.series_position)
        number = str(int(pos)) if pos.is_integer() else f"{pos:g}"
        book_folder = f"{_safe(book.series.name)}/Book {number} - {title}"
    elif book.series:
        book_folder = f"{_safe(book.series.name)}/{title}"
    else:
        book_folder = title

    return {
        "book_folder": book_folder,
        "author": _safe(book.author.name) if book.author else "Unknown",
        "title": _safe(book.title),
        "series": _safe(book.series.name) if book.series else "",
        "series_position": series_position,
        "series_prefix": _safe(series_prefix),
        "ext": ext,
        "format": edition.format.value if hasattr(edition.format, "value") else str(edition.format),
    }


def _resolve_template(format: MediaFormat) -> str:
    """Operator override if set and non-empty, default otherwise."""
    raw = runtime_config.get(template_key(format))
    if raw and raw.strip():
        return raw.strip()
    return DEFAULT_TEMPLATES[format]


def render_relative(book: Book, edition: Edition, source_suffix: str | None = None) -> Path:
    """Render the relative library destination — without library_dir prefix.

    Bad templates (unknown placeholder, malformed format string) fall back
    to the default for this format. We don't want a botched template edit
    to halt imports; the operator gets a working library at minimum, and
    the bad template can be fixed independently.
    """
    ctx = _build_context(book, edition, source_suffix)
    template = _resolve_template(edition.format)
    try:
        rendered = template.format_map(_DefaultBlank(ctx))
    except (ValueError, IndexError):
        rendered = DEFAULT_TEMPLATES[edition.format].format_map(_DefaultBlank(ctx))
    # The placeholders themselves are sanitized at context-build time
    # (slashes/backslashes stripped) so split-on-/ recovers exactly the
    # template's own path-separator slashes. Empty segments collapse so
    # a missing-series book doesn't leave a "//" in its path.
    parts = [_segment(seg.strip()) for seg in rendered.split("/")]
    parts = [seg for seg in parts if seg]
    return Path(*parts) if parts else Path(_safe(rendered) or "untitled")


def render_path(book: Book, edition: Edition, source_suffix: str | None = None,
                base: Path | None = None) -> Path:
    """Absolute on-disk destination: under `base` (rename keeps a file in
    its own library folder), else the library folder this book's new files
    go to (services/library_folders.target_for)."""
    if base is None:
        from ..services import library_folders

        base = library_folders.target_dir(book, edition.format)
    dest = Path(base) / render_relative(book, edition, source_suffix)
    # Belt and braces after _safe: the destination is strictly inside base.
    root = os.path.abspath(base)
    full = os.path.abspath(dest)
    if os.path.commonpath([root, full]) != root or full == root:
        raise OutsideLibrary(f"{dest} is not inside the library folder {base}")
    return dest


def plan_import(source: Path, book: Book, edition: Edition) -> ImportPlan:
    destination = render_path(book, edition, source.suffix)
    return ImportPlan(source=source, destination=destination)


# str.format raises KeyError on unknown placeholders — operator-friendly
# behavior is to render unknown ones as empty rather than crash. This
# mapping wrapper supplies "" for any missing key while still letting
# format_spec errors (':02d' on a non-int) propagate so we fall back
# to the default template.
class _DefaultBlank(dict):
    def __missing__(self, key):
        return ""


# Names Windows keeps for devices: a file called CON.epub can't be made there.
_WINDOWS_DEVICES = frozenset(
    {"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)} | {f"lpt{i}" for i in range(1, 10)}
)


def _safe(value: str) -> str:
    # Strips path-separator chars (/ \) plus the cross-platform unsafe
    # set. Each placeholder value passes through this before format,
    # so a "AC/DC"-style author name can't smuggle a path separator
    # into a segment that's supposed to be a single component.
    # Control characters (NUL included) go too, and a value that is only
    # dots ("..", from someone else's metadata or reading list) becomes "_":
    # it can never climb out of the library folder.
    out = "".join(c for c in value if c not in '<>:"/\\|?*' and ord(c) >= 32).strip()
    return _segment(out)


def _segment(seg: str) -> str:
    """One path segment that stays where it is put."""
    if seg and set(seg) == {"."}:
        return "_"
    if os.name == "nt" and seg.split(".")[0].lower() in _WINDOWS_DEVICES:
        return seg + "_"
    return seg


class OutsideLibrary(ValueError):
    """A rendered path that would leave its library folder; never used."""
