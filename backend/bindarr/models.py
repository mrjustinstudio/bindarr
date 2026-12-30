"""Domain model.

v1 ships ebooks only. The schema is shaped so audiobook/comic/magazine support is
additive: a Book has many Editions, and Edition.format is the discriminator for
what kind of file we're tracking. The ebook+audiobook pairing differentiator is
expressed as two Editions of the same Book sharing a parent.
"""

from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import Date, DateTime, ForeignKey, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


class MediaFormat(StrEnum):
    EBOOK = "ebook"
    AUDIOBOOK = "audiobook"
    COMIC = "comic"
    MAGAZINE = "magazine"
    MANGA = "manga"


class BookStatus(StrEnum):
    WANTED = "wanted"
    DOWNLOADING = "downloading"
    DOWNLOADED = "downloaded"
    MISSING = "missing"


class GrabStatus(StrEnum):
    GRABBED = "grabbed"
    IMPORTING = "importing"
    IMPORTED = "imported"
    FAILED = "failed"


class Author(Base):
    __tablename__ = "authors"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Several library folders: where this one's new files go (None: ask
    # the next level up; services/library_folders.target_for).
    library_folder_id: Mapped[int | None] = mapped_column()
    name: Mapped[str] = mapped_column(String(255), index=True)
    foreign_id: Mapped[str | None] = mapped_column(String(128), index=True)
    metadata_provider: Mapped[str | None] = mapped_column(String(64))
    monitored: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    # Stamped each time refresh_author_books completes (manual refresh
    # button or discovery sweep). Null = never refreshed since this
    # column existed (added retroactively via _add_missing_columns) or
    # since the row was created. Surfaced on the Authors page so
    # operators can see which authors are stale.
    last_refreshed_at: Mapped[datetime | None] = mapped_column(DateTime)
    # Number of new Book rows the most recent refresh added. Useful
    # delta surface — a refresh-now that produced nothing is meaningful
    # (e.g., bibliography is up to date) and an old refresh that
    # produced 12 is signal the operator might want to act on.
    last_refresh_added: Mapped[int | None] = mapped_column()
    # Optional per-author quality overrides. JSON-encoded dict keyed by
    # format_kind ("ebook"/"audiobook"/"comic"/"magazine"), each value
    # is the JSON form of a QualityProfile. Empty / missing keys fall
    # through to the global profile. Series-level overrides win over
    # author-level when both exist.
    quality_overrides: Mapped[str | None] = mapped_column(Text)
    # Monitor option for books discovery finds (services/author_monitor.py):
    # "all" (or empty), "future", "missing" or "none"; monitor_since is the "future" day.
    monitor_new: Mapped[str | None] = mapped_column(String(16))
    monitor_since: Mapped[date | None] = mapped_column(Date)
    # Set when an import brought this author over with searches on hold
    # (services/readarr_import.py); books discovery adds inherit it.
    search_hold: Mapped[str | None] = mapped_column(String(32))

    series: Mapped[list["Series"]] = relationship(back_populates="author", cascade="all, delete-orphan")
    books: Mapped[list["Book"]] = relationship(back_populates="author", cascade="all, delete-orphan")


class Series(Base):
    __tablename__ = "series"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Several library folders: where this one's new files go (None: ask
    # the next level up; services/library_folders.target_for).
    library_folder_id: Mapped[int | None] = mapped_column()
    name: Mapped[str] = mapped_column(String(255), index=True)
    author_id: Mapped[int] = mapped_column(ForeignKey("authors.id"))
    # Pair (metadata_provider, foreign_id) when the series came from a
    # provider that exposes a stable series/volume ID — primarily
    # ComicVine. refresh_series_books routes through provider.volume_works
    # when both are set; otherwise falls back to author-bibliography.
    foreign_id: Mapped[str | None] = mapped_column(String(128), index=True)
    metadata_provider: Mapped[str | None] = mapped_column(String(64))
    monitored: Mapped[bool] = mapped_column(default=False)
    # Mirrors Author.last_refreshed_at — stamped each time
    # refresh_series_books completes.
    last_refreshed_at: Mapped[datetime | None] = mapped_column(DateTime)
    # Same delta surface as Author.last_refresh_added; series also
    # tracks "linked" because an existing Book can be attached to the
    # series as well as a new one being added.
    last_refresh_added: Mapped[int | None] = mapped_column()
    last_refresh_linked: Mapped[int | None] = mapped_column()
    # Same shape as Author.quality_overrides — JSON dict keyed by
    # format_kind. When set, takes precedence over the author-level
    # override for books in this series.
    quality_overrides: Mapped[str | None] = mapped_column(Text)
    # What the series is: None for a book series or a ComicVine run,
    # "manga" (volumes from AniList / MangaDex, services/manga.py) or
    # "magazine" (a magazine title whose dated issues are found in the
    # indexers, services/magazines.py).
    kind: Mapped[str | None] = mapped_column(String(16), index=True)
    # Manga and magazines: "all" wants every new volume or issue discovery
    # finds, "none" lists them unwanted. monitor_since is the day the title
    # was added: magazine issues dated before it are only listed.
    monitor_new: Mapped[str | None] = mapped_column(String(16))
    monitor_since: Mapped[date | None] = mapped_column(Date)
    # Manga: also want chapters that aren't in a volume yet.
    include_chapters: Mapped[bool | None] = mapped_column()
    cover_url: Mapped[str | None] = mapped_column(String(1024))
    description: Mapped[str | None] = mapped_column(Text)
    # Manga: MangaDex's id for the title (its volume and chapter list),
    # found from the AniList id on the first refresh.
    mangadex_id: Mapped[str | None] = mapped_column(String(64))
    # Manga: the other names it goes by (JSON list), which releases often use.
    alt_names: Mapped[str | None] = mapped_column(Text)

    author: Mapped[Author] = relationship(back_populates="series")
    books: Mapped[list["Book"]] = relationship(back_populates="series")


class Book(Base):
    __tablename__ = "books"
    __table_args__ = (UniqueConstraint("foreign_id", "metadata_provider", name="uq_book_foreign"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    # Several library folders: where this one's new files go (None: ask
    # the next level up; services/library_folders.target_for).
    library_folder_id: Mapped[int | None] = mapped_column()
    title: Mapped[str] = mapped_column(String(512), index=True)
    author_id: Mapped[int] = mapped_column(ForeignKey("authors.id"))
    series_id: Mapped[int | None] = mapped_column(ForeignKey("series.id"))
    series_position: Mapped[float | None] = mapped_column()
    foreign_id: Mapped[str | None] = mapped_column(String(128), index=True)
    metadata_provider: Mapped[str | None] = mapped_column(String(64))
    isbn13: Mapped[str | None] = mapped_column(String(13), index=True)
    cover_url: Mapped[str | None] = mapped_column(String(1024))
    description: Mapped[str | None] = mapped_column(Text)
    published_date: Mapped[date | None] = mapped_column(Date, index=True)
    # Publisher imprint as supplied by metadata providers. Free-form
    # string — no enum or ID since publishers proliferate and merge over
    # time. Populated by google_books and open_library at add/rescan
    # time; left null for ComicVine (publisher lives on the volume, not
    # the issue, and we'd need a follow-up call to fetch it).
    publisher: Mapped[str | None] = mapped_column(String(255), index=True)
    # Language code, lowercase ISO 639-1 ("en", "fr", "ja"). google_books
    # ships it directly; open_library returns a list, we take [0] and
    # strip "/languages/" if present. Left null when the provider
    # doesn't expose it; null buckets as "unknown" in the breakdown.
    language: Mapped[str | None] = mapped_column(String(8), index=True)
    # Page count from the metadata provider. google_books exposes
    # `volumeInfo.pageCount`; open_library exposes
    # `number_of_pages_median`. Skewed by edition (mass-market vs
    # hardcover) but stable enough as a relative-size signal. Left null
    # for ComicVine (issues have a different page semantic) and for
    # records the provider doesn't carry it on.
    page_count: Mapped[int | None] = mapped_column()
    monitored: Mapped[bool] = mapped_column(default=True)
    # Per-field locks against rescan-loop overwrite. JSON-encoded list
    # of field names ("title", "description", "cover_url", etc.). When
    # a field is locked, the rescan loop refuses to overwrite it from
    # provider data — the operator's manual edit wins. Null / missing
    # treats nothing as locked (back-compat for pre-feature rows).
    field_locks: Mapped[str | None] = mapped_column(Text)
    # Format intentions — a book can want any combination of formats.
    # The marquee "acquire ebook AND audiobook simultaneously" feature is
    # just both flags set; auto-grab and import then run independently
    # per format. Comics, magazines and manga use the same shape.
    want_ebook: Mapped[bool] = mapped_column(default=True)
    want_audiobook: Mapped[bool] = mapped_column(default=False)
    want_comic: Mapped[bool] = mapped_column(default=False)
    want_magazine: Mapped[bool] = mapped_column(default=False)
    # Manga volumes and chapters (Series.kind == "manga"). Added by
    # migration 3 for older databases.
    want_manga: Mapped[bool] = mapped_column(default=False)
    # "readarr" (etc.) while a moved-over book waits for the person to let
    # Bindarr search for it; the grab sweep skips it. A search the person
    # starts on the book still runs.
    search_hold: Mapped[str | None] = mapped_column(String(32), index=True)
    status: Mapped[BookStatus] = mapped_column(default=BookStatus.WANTED)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    author: Mapped[Author] = relationship(back_populates="books")
    series: Mapped[Series | None] = relationship(back_populates="books")
    editions: Mapped[list["Edition"]] = relationship(back_populates="book", cascade="all, delete-orphan")


class Edition(Base):
    """A specific format/file for a Book.

    Pairing the ebook+audiobook of a title is two Editions on the same Book.
    """

    __tablename__ = "editions"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Indexed: _resolve_edition and the Library audit walk filter on
    # (book_id) and (book_id, format) heavily. SQLite doesn't auto-
    # index foreign keys, so an explicit index here keeps lookups
    # O(log n) on the editions count.
    book_id: Mapped[int] = mapped_column(ForeignKey("books.id"), index=True)
    format: Mapped[MediaFormat] = mapped_column()
    file_path: Mapped[str | None] = mapped_column(String(1024))
    quality: Mapped[str | None] = mapped_column(String(64))
    source: Mapped[str | None] = mapped_column(String(128))
    # Size on disk in bytes — file size for ebook/comic/magazine, total
    # tree size for audiobook folders. Stamped at import time. Nullable
    # for editions that pre-date this column (light migration adds it).
    size_bytes: Mapped[int | None] = mapped_column()
    # Which download client fetched this edition's payload — copied from
    # Grab.download_client at import time. Null for editions imported
    # manually (no Grab) or before this column existed; the /system/stats
    # aggregation buckets nulls as "manual".
    download_client: Mapped[str | None] = mapped_column(String(64))
    downloaded_at: Mapped[datetime | None] = mapped_column(DateTime)

    book: Mapped[Book] = relationship(back_populates="editions")


class Grab(Base):
    """A queued download — created when /grab is called, resolved by the watcher.

    The watcher matches qBittorrent torrents (filtered by category="bindarr") to
    Grab rows by `info_hash`. For non-magnet downloads (.torrent / NZB) the hash
    isn't known at grab time, so those rows stay in GRABBED indefinitely until
    a future iteration reconciles them by another mechanism.
    """

    __tablename__ = "grabs"

    id: Mapped[int] = mapped_column(primary_key=True)
    book_id: Mapped[int] = mapped_column(ForeignKey("books.id"), index=True)
    release_title: Mapped[str] = mapped_column(String(512))
    info_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    indexer: Mapped[str | None] = mapped_column(String(64))
    # Which download client this grab was dispatched to. Currently always
    # "qbittorrent" since that's the only wired client; left nullable so
    # legacy rows and future not-yet-dispatched grabs can stay open.
    download_client: Mapped[str | None] = mapped_column(String(64))
    format: Mapped[MediaFormat] = mapped_column(default=MediaFormat.EBOOK)
    # Indexed: heavy filter on the queue/history endpoints
    # (active = GRABBED|IMPORTING; failed = FAILED). Without an
    # index a 50k-grab History gets slow.
    status: Mapped[GrabStatus] = mapped_column(default=GrabStatus.GRABBED, index=True)
    error: Mapped[str | None] = mapped_column(Text)
    # Indexed: history endpoint orders by created_at desc with paging.
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)
    imported_at: Mapped[datetime | None] = mapped_column(DateTime)
    # Download-handling fields. All nullable, so db._add_missing_columns
    # adds them to an existing database on start-up.
    # True when the release came from a private tracker: such torrents seed with no
    # limit and are never removed by Bindarr. None = not known yet (older rows).
    private: Mapped[bool | None] = mapped_column()
    # Stall detection: last download progress seen and when it last went up.
    progress_seen: Mapped[float | None] = mapped_column()
    progress_changed_at: Mapped[datetime | None] = mapped_column(DateTime)
    # Set once Bindarr removed a finished public torrent from the download client
    # (or found it already gone), so it is not tried again.
    removed_from_client_at: Mapped[datetime | None] = mapped_column(DateTime)

    book: Mapped["Book"] = relationship()


class SearchState(Base):
    """When each (book, format) was last searched by the
    automatic sweep, and how many searches in a row found nothing.

    The sweep searches books that were never searched first, then the ones searched
    longest ago, and waits longer between searches the more often a book came up
    empty (like Sonarr/Radarr, which rely on new uploads instead of searching every
    missing title again and again). Keeps indexers' daily search limits safe.
    """

    __tablename__ = "search_states"
    __table_args__ = (UniqueConstraint("book_id", "format", name="uq_search_state_book_format"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    book_id: Mapped[int] = mapped_column(ForeignKey("books.id"), index=True)
    format: Mapped[MediaFormat] = mapped_column()
    last_searched_at: Mapped[datetime | None] = mapped_column(DateTime)
    misses: Mapped[int] = mapped_column(default=0)


class BlocklistEntry(Base):
    """A release that must not be grabbed again for this
    book and format (Sonarr/Radarr's Blocklist). Added when a download could not be
    added, stalled, errored or vanished. Removing the entry allows it again."""

    __tablename__ = "blocklist"

    id: Mapped[int] = mapped_column(primary_key=True)
    book_id: Mapped[int] = mapped_column(ForeignKey("books.id"), index=True)
    format: Mapped[MediaFormat] = mapped_column()
    release_title: Mapped[str] = mapped_column(String(512))
    indexer: Mapped[str | None] = mapped_column(String(64))
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)

    book: Mapped["Book"] = relationship()


class IndexerStatus(Base):
    """An indexer that refused grabs (HTTP 429 or 5xx) is paused as a whole,
    for longer after each refusal in a row (services/indexer_status.py). Times
    are UTC."""

    __tablename__ = "indexer_status"

    name: Mapped[str] = mapped_column(String(128), primary_key=True)
    failures: Mapped[int] = mapped_column(default=0)
    paused_until: Mapped[datetime | None] = mapped_column(DateTime)
    last_error: Mapped[str | None] = mapped_column(Text)
    last_failure_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime)


class NotificationLog(Base):
    """One row per outbound notification dispatch attempt.

    Filled in by `services.notifications._dispatch` after each channel's
    send finishes (success or failure). Lets the operator answer "did
    Discord actually get my last import notification?" without tailing
    server logs. Pruned to the most recent N rows by the dispatch path
    so the table doesn't grow unbounded.
    """

    __tablename__ = "notification_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    event: Mapped[str] = mapped_column(String(64), index=True)
    channel: Mapped[str] = mapped_column(String(32))  # 'discord' | 'webhook'
    ok: Mapped[bool] = mapped_column()
    error: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(String(512))
    summary: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), index=True
    )


class Setting(Base):
    """Runtime-mutable key/value settings (API keys, integration URLs, toggles).

    Reads fall back to the static `config.settings` env-loaded values when a
    key is unset, so existing BINDARR_* env-var configs keep working.
    """

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )


class ImportList(Base):
    """A reading list Bindarr follows (Readarr's Import Lists): a Goodreads shelf,
    an Open Library shelf, Hardcover's Want to Read, or a CSV export uploaded
    once. Each sync adds the list's new books as wanted in the chosen formats.
    Books are never removed when they leave a list. A list whose source closed
    for good (services.import_lists.RETIRED) is paused and kept until deleted.
    """

    __tablename__ = "import_lists"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    kind: Mapped[str] = mapped_column(String(32))
    source: Mapped[str] = mapped_column(String(512), default="")
    shelf: Mapped[str | None] = mapped_column(String(128))
    want_ebook: Mapped[bool] = mapped_column(default=True)
    want_audiobook: Mapped[bool] = mapped_column(default=False)
    enabled: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_error: Mapped[str | None] = mapped_column(Text)
    last_added: Mapped[int] = mapped_column(default=0)
    # Another Bindarr's API key (kind "bindarr"); never sent back to the page.
    api_key: Mapped[str | None] = mapped_column(String(256))

    items: Mapped[list["ImportListItem"]] = relationship(
        back_populates="import_list", cascade="all, delete-orphan"
    )


class ImportListItem(Base):
    """One book seen on an import list, and what Bindarr did with it."""

    __tablename__ = "import_list_items"
    __table_args__ = (UniqueConstraint("list_id", "item_key", name="uq_import_list_item"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    list_id: Mapped[int] = mapped_column(ForeignKey("import_lists.id"), index=True)
    item_key: Mapped[str] = mapped_column(String(256))
    title: Mapped[str] = mapped_column(String(512))
    author: Mapped[str | None] = mapped_column(String(256))
    isbn13: Mapped[str | None] = mapped_column(String(13))
    # pending | added | in_library | not_found
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    book_id: Mapped[int | None] = mapped_column(ForeignKey("books.id"), index=True)
    note: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(default=0)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(DateTime)

    import_list: Mapped["ImportList"] = relationship(back_populates="items")
    book: Mapped["Book | None"] = relationship()


class User(Base):
    """A person who signs in (DESIGN-RULES A8). Roles: "admin" can do
    everything; "user" can browse read-only. `session_version` goes up on a
    password reset or role change, which ends that person's sessions
    everywhere (their cookies carry the old number)."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64))
    # Lower-cased name: names are unique whatever their case.
    username_key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(256))
    role: Mapped[str] = mapped_column(String(16), default="user")
    session_version: Mapped[int] = mapped_column(default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime)
    # The language the pages come in (en, es, fr, de, pt-BR); None follows
    # the browser. Nullable, so _add_missing_columns adds it on upgrade.
    language: Mapped[str | None] = mapped_column(String(16), default=None)


class SignIn(Base):
    """One signed-in browser: its cookie names this row's `sid`. Signing out
    deletes the row, which ends that sign-in on the server and nowhere else;
    a password reset or role change still ends them all (session_version)."""

    __tablename__ = "sign_ins"

    id: Mapped[int] = mapped_column(primary_key=True)
    sid: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    user_id: Mapped[int] = mapped_column(index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class AuditEvent(Base):
    """What admins did, for System > Events: who, what, to what, when."""

    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)
    actor: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(64))
    target: Mapped[str | None] = mapped_column(String(128))
    detail: Mapped[str | None] = mapped_column(Text)


class LibraryFolder(Base):
    """A folder that holds books (Radarr's root folders). Folder 1 is the
    install's own library folder: its path is None and follows
    BINDARR_LIBRARY_DIR (or <data>/library), as it always has."""

    __tablename__ = "library_folders"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    path: Mapped[str | None] = mapped_column(String(1024))
    read_only: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    # How many items the last scan found here; an empty folder that had
    # some is an unmounted share, so it counts as offline.
    last_scan_items: Mapped[int | None] = mapped_column()


class ScanItem(Base):
    """One thing a library-folder scan found: a book file, or an audiobook's
    folder. The scan only reads; confirming an item records an Edition at
    the file's present path. Nothing is ever moved, renamed or deleted.

    status: matched (sure) | unsure | unmatched | second_copy (the book
    already has this format elsewhere: shown, never replaces it) |
    confirmed | ignored | known (already recorded at this path)."""

    __tablename__ = "scan_items"
    __table_args__ = (UniqueConstraint("folder_id", "rel_path", name="uq_scan_item_path"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    folder_id: Mapped[int] = mapped_column(index=True)
    rel_path: Mapped[str] = mapped_column(String(2048))
    format: Mapped[str] = mapped_column(String(16))
    size_bytes: Mapped[int | None] = mapped_column()
    mtime: Mapped[float | None] = mapped_column()
    status: Mapped[str] = mapped_column(String(16), index=True, default="unmatched")
    guess_title: Mapped[str | None] = mapped_column(String(512))
    guess_author: Mapped[str | None] = mapped_column(String(256))
    isbn13: Mapped[str | None] = mapped_column(String(13))
    book_id: Mapped[int | None] = mapped_column(index=True)
    # A metadata match found by "Look up the rest" (BookCandidate as JSON),
    # added as a new book when the item is confirmed.
    candidate: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(String(512))
    seen_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
