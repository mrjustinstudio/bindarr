import json

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

from typing import Literal

from .. import download, notifications, runtime_config, urlbase
from ..config import settings as static_settings
from ..words import tr
from ..indexers import prowlarr as _prowlarr
from ..models import MediaFormat
from ..organize.importer import DEFAULT_TEMPLATES
from ..services.intervals import INTERVALS, all_intervals
from ..services import download_care, kavita, key_health, path_mappings, search_backoff, seeding

router = APIRouter()

# Keys whose value is sensitive and should be masked in GET responses.
SECRET_KEYS = {
    "google_books_api_key",
    "comicvine_api_key",
    "hardcover_api_key",
    "prowlarr_api_key",
    "qbittorrent_password",
    "deluge_password",
    "transmission_password",
    "sabnzbd_api_key",
    "discord_webhook_url",
    "notify_webhook_url",
    "ntfy_token",
    "pushover_app_token",
    "slack_webhook_url",
    "smtp_password",
    "kavita_api_key",
    "audiobookshelf_api_key",
} | download.EXTRA_SECRET_KEYS | notifications.SECRET_KEYS

# Keys the user may write through the API. Anything not on this list is rejected
# so we don't accidentally expose internal config knobs.
WRITABLE_KEYS = {
    "google_books_api_key",
    "comicvine_api_key",
    "hardcover_api_key",
    "prowlarr_url",
    "prowlarr_api_key",
    "prowlarr_timeout_seconds",
    "prowlarr_indexer_ids",
    "remote_path_mappings",
    "qbittorrent_url",
    "qbittorrent_username",
    "qbittorrent_password",
    "download_client",
    "deluge_url",
    "deluge_password",
    "transmission_url",
    "transmission_username",
    "transmission_password",
    "sabnzbd_url",
    "sabnzbd_api_key",
    "watcher_interval_seconds",
    "grab_interval_seconds",
    "discovery_interval_seconds",
    "rescan_interval_seconds",
    "lists_interval_seconds",
    "discord_webhook_url",
    "notify_webhook_url",
    "ntfy_url",
    "ntfy_token",
    "pushover_user_key",
    "pushover_app_token",
    "slack_webhook_url",
    "smtp_host",
    "smtp_port",
    "smtp_username",
    "smtp_password",
    "smtp_from",
    "smtp_to",
    "smtp_use_tls",
    "notification_log_retention",
    "notify_on_imported",
    "notify_on_import_failed",
    "notify_on_grab_failed",
    "notify_on_discovered",
    "notify_on_library_audit_alert",
    # When true, suppresses per-fail grab_failed notifications and
    # instead sends one rolled-up Discord embed every 24h listing
    # failures from the last day. Operators with frequent failures
    # find the per-fail spam noisy; the digest preserves the same
    # signal in fewer messages.
    "notify_grab_failed_digest_enabled",
    # Auto-rotated DB snapshots. Default-on for safety; the rescan
    # loop tail takes a snapshot every 24h and prunes to keep_count.
    "auto_backup_enabled",
    "auto_backup_keep_count",
    "update_check_enabled",
    # Auto-retry: re-pick FAILED grabs older than N hours on the
    # next sweep. 0 disables. Operator-controlled; default 6h gives
    # a reasonable balance between speed and not hammering indexers
    # on a release that genuinely won't return.
    "auto_retry_after_hours",
    # Auto-grab knobs the operator can tighten. min_seeders is a
    # quality lever (skip 0-seeder torrents); max_per_sweep caps how
    # many books a single sweep tick attempts (Prowlarr rate-limit
    # accommodation).
    "min_seeders",
    "max_per_sweep",
    # Library audit: the rescan-loop tail calls maybe_emit_audit_alert
    # but the walk itself is gated on this interval. 0 disables.
    "audit_interval_hours",
    # Host tab — operator-tunable runtime knobs. log_level applies on
    # next start (uvicorn reads it at boot). application_url is the
    # base URL Bindarr lives at; used in notification backlinks so a
    # Discord embed can deep-link to the relevant book detail page.
    "log_level",
    "application_url",
    "url_base",
    # Release-lookup TTL cache (operator-tunable, 0 disables). Keeps
    # /releases responsive on rapid format-tab switches without
    # hammering Prowlarr.
    "search_cache_ttl_seconds",
    # Per-format path templates. Empty string falls back to the
    # default in organize/importer.py::DEFAULT_TEMPLATES — operators
    # who haven't customized stay on the *arr-style layout.
    "path_template_ebook",
    "path_template_audiobook",
    "path_template_comic",
    "path_template_magazine",
    "path_template_manga",
    # When on, the import pipeline writes cover.jpg + book.nfo next
    # to each imported edition for downstream scanners (Calibre,
    # Plex, etc.). Default off — operators opt in.
    "emit_folder_metadata",
    # Languages books are wanted in (comma-separated codes, "all" for any);
    # author and series discovery skip other languages' records.
    "library_languages",
    # --- Sonarr/Radarr-style download handling.
    "search_backoff_max_hours",
    "seed_rules_enabled",
    "public_seed_ratio",
    "public_seed_minutes",
    "prefer_private_indexers",
    "stalled_download_hours",
    "remove_completed_public",
    "recycle_bin_path",
    "kavita_url",
    "kavita_api_key",
    "kavita_path_map",
    "audiobookshelf_url",
    "audiobookshelf_api_key",
    "audiobookshelf_path_map",
} | download.EXTRA_SETTING_KEYS | notifications.SETTING_KEYS

# Settings declared by the newer download clients and notification channels
# (SettingField); the view and update below treat them alike.
EXTRA_FIELDS = tuple(f for n in download.CLIENTS for f in download.fields_of(n)) + tuple(
    f for cls in notifications.CHANNEL_CLASSES for f in cls.FIELDS
)
EXTRA_KEYS = frozenset(f.key for f in EXTRA_FIELDS)


def _saved_url_base() -> str:
    try:
        return urlbase.normalize(runtime_config.get_with_fallback("url_base"))
    except ValueError:
        return ""


def _bool_setting(key: str, default: bool = True) -> bool:
    raw = runtime_config.get(key)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _int_setting(key: str, default: int) -> int:
    raw = runtime_config.get(key)
    if raw is None:
        return default
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


_W = INTERVALS["watcher"]
_G = INTERVALS["grab"]
_D = INTERVALS["discovery"]
_R = INTERVALS["rescan"]
_L = INTERVALS["lists"]


class IntervalBoundsView(BaseModel):
    watcher: dict
    grab: dict
    discovery: dict
    rescan: dict
    lists: dict


class PathMapping(BaseModel):
    """Remote path mapping: the download client's folder and Bindarr's
    (services/path_mappings.py)."""

    remote: str = Field(max_length=1000)
    local: str = Field(max_length=1000)


class SettingsView(BaseModel):
    # The newer download clients' settings ride along as extra fields: each
    # plain one under its key, each secret as `<key>_set` (download.fields_of).
    model_config = ConfigDict(extra="allow")

    google_books_api_key_set: bool
    comicvine_api_key_set: bool
    hardcover_api_key_set: bool
    # Sites refusing the saved key now: site -> since when (UTC). Admins only,
    # like everything here; never the key (services/key_health.py).
    metadata_keys_refused: dict[str, str | None] = {}
    prowlarr_url: str | None
    prowlarr_api_key_set: bool
    prowlarr_timeout_seconds: int = 60
    # Prowlarr indexer ids Bindarr searches; empty = all of them.
    prowlarr_indexer_ids: list[int] = []
    remote_path_mappings: list[PathMapping] = []
    qbittorrent_url: str | None
    qbittorrent_username: str | None
    qbittorrent_password_set: bool
    # Which download client Bindarr uses: "auto" (first one set up) or a name.
    download_client: str = "auto"
    download_client_active: str | None = None
    deluge_url: str | None = None
    deluge_password_set: bool = False
    transmission_url: str | None = None
    transmission_username: str | None = None
    transmission_password_set: bool = False
    sabnzbd_url: str | None = None
    sabnzbd_api_key_set: bool = False
    watcher_interval_seconds: int
    grab_interval_seconds: int
    discovery_interval_seconds: int
    rescan_interval_seconds: int
    lists_interval_seconds: int
    interval_bounds: IntervalBoundsView
    discord_webhook_url_set: bool
    notify_webhook_url_set: bool
    ntfy_url: str | None
    ntfy_token_set: bool
    pushover_user_key: str | None
    pushover_app_token_set: bool
    slack_webhook_url_set: bool
    smtp_host: str | None
    smtp_port: int | None
    smtp_username: str | None
    smtp_password_set: bool
    smtp_from: str | None
    smtp_to: str | None
    smtp_use_tls: bool
    notification_log_retention: int
    notify_on_imported: bool
    notify_on_import_failed: bool
    notify_on_grab_failed: bool
    notify_on_discovered: bool
    notify_on_library_audit_alert: bool
    notify_grab_failed_digest_enabled: bool
    auto_backup_enabled: bool
    auto_backup_keep_count: int
    update_check_enabled: bool
    auto_retry_after_hours: int
    search_cache_ttl_seconds: int
    min_seeders: int
    max_per_sweep: int
    audit_interval_hours: int
    path_template_ebook: str
    path_template_audiobook: str
    path_template_comic: str
    path_template_magazine: str
    path_template_manga: str = ""
    path_template_defaults: dict[str, str]
    emit_folder_metadata: bool
    library_languages: str
    # Host tab.
    bind_host: str  # read-only display of the active uvicorn bind
    bind_port: int  # read-only display
    log_level: str  # editable, but applies on next start
    application_url: str | None  # editable, free-form
    url_base: str  # saved value ("" = root); applies after a restart
    url_base_active: str  # what this process serves under
    # --- Download handling: search back-off, seeding rules, stalled downloads.
    search_backoff_max_hours: int
    seed_rules_enabled: bool
    public_seed_ratio: float
    public_seed_minutes: int
    prefer_private_indexers: bool
    stalled_download_hours: int
    remove_completed_public: bool
    recycle_bin_path: str
    kavita_url: str | None
    kavita_api_key_set: bool
    kavita_path_map: str
    audiobookshelf_url: str | None = None
    audiobookshelf_api_key_set: bool = False
    audiobookshelf_path_map: str | None = None


class SettingsUpdate(BaseModel):
    # Extra keys are accepted only when they are a newer download client's or
    # notification channel's setting (EXTRA_KEYS); update_settings ignores the rest.
    model_config = ConfigDict(extra="allow")

    google_books_api_key: str | None = None
    comicvine_api_key: str | None = None
    hardcover_api_key: str | None = None
    prowlarr_url: str | None = None
    prowlarr_api_key: str | None = None
    prowlarr_timeout_seconds: int | None = Field(default=None, ge=10, le=300)
    # An empty list clears the choice: search all indexers.
    prowlarr_indexer_ids: list[int] | None = None
    remote_path_mappings: list[PathMapping] | None = None
    qbittorrent_url: str | None = None
    qbittorrent_username: str | None = None
    qbittorrent_password: str | None = None
    download_client: str | None = None
    deluge_url: str | None = None
    deluge_password: str | None = None
    transmission_url: str | None = None
    transmission_username: str | None = None
    transmission_password: str | None = None
    sabnzbd_url: str | None = None
    sabnzbd_api_key: str | None = None
    watcher_interval_seconds: int | None = Field(default=None, ge=_W.min, le=_W.max)
    grab_interval_seconds: int | None = Field(default=None, ge=_G.min, le=_G.max)
    discovery_interval_seconds: int | None = Field(default=None, ge=_D.min, le=_D.max)
    rescan_interval_seconds: int | None = Field(default=None, ge=_R.min, le=_R.max)
    lists_interval_seconds: int | None = Field(default=None, ge=_L.min, le=_L.max)
    discord_webhook_url: str | None = None
    notify_webhook_url: str | None = None
    ntfy_url: str | None = None
    ntfy_token: str | None = None
    pushover_user_key: str | None = None
    pushover_app_token: str | None = None
    slack_webhook_url: str | None = None
    smtp_host: str | None = None
    smtp_port: int | None = Field(default=None, ge=1, le=65535)
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_from: str | None = None
    smtp_to: str | None = None
    smtp_use_tls: bool | None = None
    notification_log_retention: int | None = Field(default=None, ge=10, le=10000)
    notify_on_imported: bool | None = None
    notify_on_import_failed: bool | None = None
    notify_on_grab_failed: bool | None = None
    notify_on_discovered: bool | None = None
    notify_on_library_audit_alert: bool | None = None
    notify_grab_failed_digest_enabled: bool | None = None
    auto_backup_enabled: bool | None = None
    auto_backup_keep_count: int | None = Field(default=None, ge=1, le=365)
    update_check_enabled: bool | None = None
    auto_retry_after_hours: int | None = Field(default=None, ge=0, le=720)
    search_cache_ttl_seconds: int | None = Field(default=None, ge=0, le=86400)
    min_seeders: int | None = Field(default=None, ge=0, le=1000)
    max_per_sweep: int | None = Field(default=None, ge=1, le=100)
    audit_interval_hours: int | None = Field(default=None, ge=0, le=720)
    path_template_ebook: str | None = None
    path_template_audiobook: str | None = None
    path_template_comic: str | None = None
    path_template_magazine: str | None = None
    path_template_manga: str | None = None
    emit_folder_metadata: bool | None = None
    library_languages: str | None = Field(default=None, max_length=200)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] | None = None
    application_url: str | None = None
    url_base: str | None = Field(default=None, max_length=200)
    # --- Download handling: search back-off, seeding rules, stalled downloads.
    search_backoff_max_hours: int | None = Field(default=None, ge=0, le=720)
    seed_rules_enabled: bool | None = None
    public_seed_ratio: float | None = Field(default=None, ge=0, le=100)
    public_seed_minutes: int | None = Field(default=None, ge=0, le=525600)
    prefer_private_indexers: bool | None = None
    stalled_download_hours: int | None = Field(default=None, ge=0, le=720)
    remove_completed_public: bool | None = None
    recycle_bin_path: str | None = None
    kavita_url: str | None = None
    kavita_api_key: str | None = None
    kavita_path_map: str | None = None
    audiobookshelf_url: str | None = None
    audiobookshelf_api_key: str | None = None
    audiobookshelf_path_map: str | None = None


    @field_validator("url_base")
    @classmethod
    def _url_base(cls, value: str | None) -> str | None:
        return None if value is None else urlbase.normalize(value)

    @field_validator("download_client")
    @classmethod
    def _known_client(cls, value: str | None) -> str | None:
        if value in (None, "", "auto") or value in download.CLIENTS:
            return value
        raise ValueError(f"unknown download client: {value}")


def _client_settings() -> dict:
    """The newer download clients' and notification channels' settings:
    plain values by key, secrets only as `<key>_set`."""
    out: dict = {}
    for f in EXTRA_FIELDS:
        raw = runtime_config.get_with_fallback(f.key)
        if f.secret:
            out[f"{f.key}_set"] = bool(raw)
        elif f.kind == "bool":
            out[f.key] = None if raw is None else raw.strip().lower() in ("1", "true", "yes", "on")
        else:
            out[f.key] = raw
    return out


def _view() -> SettingsView:
    snap = all_intervals()
    return SettingsView(
        **_client_settings(),
        google_books_api_key_set=bool(key_health.saved_key("google_books")),
        comicvine_api_key_set=bool(key_health.saved_key("comicvine")),
        hardcover_api_key_set=bool(key_health.saved_key("hardcover")),
        metadata_keys_refused={
            site: state["since"] for site in key_health.SITES if (state := key_health.refused(site))
        },
        prowlarr_url=runtime_config.get_with_fallback("prowlarr_url"),
        prowlarr_api_key_set=bool(runtime_config.get_with_fallback("prowlarr_api_key")),
        prowlarr_timeout_seconds=int(_prowlarr.configured_timeout()),
        prowlarr_indexer_ids=_prowlarr.configured_indexer_ids(),
        remote_path_mappings=[PathMapping(**m) for m in path_mappings.load()],
        qbittorrent_url=runtime_config.get_with_fallback("qbittorrent_url"),
        qbittorrent_username=runtime_config.get_with_fallback("qbittorrent_username"),
        qbittorrent_password_set=bool(runtime_config.get_with_fallback("qbittorrent_password")),
        download_client=download.primary_choice(),
        download_client_active=download.active_name(),
        deluge_url=runtime_config.get_with_fallback("deluge_url"),
        deluge_password_set=bool(runtime_config.get_with_fallback("deluge_password")),
        transmission_url=runtime_config.get_with_fallback("transmission_url"),
        transmission_username=runtime_config.get_with_fallback("transmission_username"),
        transmission_password_set=bool(runtime_config.get_with_fallback("transmission_password")),
        sabnzbd_url=runtime_config.get_with_fallback("sabnzbd_url"),
        sabnzbd_api_key_set=bool(runtime_config.get_with_fallback("sabnzbd_api_key")),
        watcher_interval_seconds=snap["watcher"],
        grab_interval_seconds=snap["grab"],
        discovery_interval_seconds=snap["discovery"],
        rescan_interval_seconds=snap["rescan"],
        lists_interval_seconds=snap["lists"],
        interval_bounds=IntervalBoundsView(
            watcher={"default": _W.default, "min": _W.min, "max": _W.max},
            grab={"default": _G.default, "min": _G.min, "max": _G.max},
            discovery={"default": _D.default, "min": _D.min, "max": _D.max},
            rescan={"default": _R.default, "min": _R.min, "max": _R.max},
            lists={"default": _L.default, "min": _L.min, "max": _L.max},
        ),
        discord_webhook_url_set=bool(runtime_config.get_with_fallback("discord_webhook_url")),
        notify_webhook_url_set=bool(runtime_config.get_with_fallback("notify_webhook_url")),
        ntfy_url=runtime_config.get_with_fallback("ntfy_url"),
        ntfy_token_set=bool(runtime_config.get_with_fallback("ntfy_token")),
        pushover_user_key=runtime_config.get_with_fallback("pushover_user_key"),
        pushover_app_token_set=bool(runtime_config.get_with_fallback("pushover_app_token")),
        slack_webhook_url_set=bool(runtime_config.get_with_fallback("slack_webhook_url")),
        smtp_host=runtime_config.get_with_fallback("smtp_host"),
        smtp_port=_int_setting("smtp_port", default=0) or None,
        smtp_username=runtime_config.get_with_fallback("smtp_username"),
        smtp_password_set=bool(runtime_config.get_with_fallback("smtp_password")),
        smtp_from=runtime_config.get_with_fallback("smtp_from"),
        smtp_to=runtime_config.get_with_fallback("smtp_to"),
        smtp_use_tls=_bool_setting("smtp_use_tls", default=True),
        notification_log_retention=_int_setting("notification_log_retention", default=200),
        notify_on_imported=_bool_setting("notify_on_imported"),
        notify_on_import_failed=_bool_setting("notify_on_import_failed"),
        notify_on_grab_failed=_bool_setting("notify_on_grab_failed"),
        notify_on_discovered=_bool_setting("notify_on_discovered"),
        notify_on_library_audit_alert=_bool_setting("notify_on_library_audit_alert"),
        notify_grab_failed_digest_enabled=_bool_setting(
            "notify_grab_failed_digest_enabled", default=False
        ),
        auto_backup_enabled=_bool_setting("auto_backup_enabled", default=True),
        auto_backup_keep_count=_int_setting("auto_backup_keep_count", default=7),
        update_check_enabled=_bool_setting("update_check_enabled", default=True),
        auto_retry_after_hours=_int_setting("auto_retry_after_hours", default=0),
        search_cache_ttl_seconds=_int_setting("search_cache_ttl_seconds", default=300),
        min_seeders=_int_setting("min_seeders", default=1),
        max_per_sweep=_int_setting("max_per_sweep", default=5),
        audit_interval_hours=_int_setting("audit_interval_hours", default=24),
        path_template_ebook=runtime_config.get("path_template_ebook") or "",
        path_template_audiobook=runtime_config.get("path_template_audiobook") or "",
        path_template_comic=runtime_config.get("path_template_comic") or "",
        path_template_magazine=runtime_config.get("path_template_magazine") or "",
        path_template_manga=runtime_config.get("path_template_manga") or "",
        # Defaults surfaced to the UI so the placeholder in each input
        # shows what the format will use when left blank, and the
        # "Reset to default" button has something concrete to write.
        path_template_defaults={
            "ebook": DEFAULT_TEMPLATES[MediaFormat.EBOOK],
            "audiobook": DEFAULT_TEMPLATES[MediaFormat.AUDIOBOOK],
            "comic": DEFAULT_TEMPLATES[MediaFormat.COMIC],
            "magazine": DEFAULT_TEMPLATES[MediaFormat.MAGAZINE],
            "manga": DEFAULT_TEMPLATES[MediaFormat.MANGA],
        },
        emit_folder_metadata=_bool_setting("emit_folder_metadata", default=False),
        library_languages=runtime_config.get("library_languages") or "en",
        bind_host=static_settings.host,
        bind_port=static_settings.port,
        # log_level: prefer the runtime override; fall back to the env
        # value (which is what the running daemon currently uses).
        log_level=(runtime_config.get("log_level") or static_settings.log_level).upper(),
        application_url=runtime_config.get("application_url"),
        url_base=_saved_url_base(),
        url_base_active=urlbase.current(),
        # --- Download handling: search back-off, seeding rules, stalled downloads.
        search_backoff_max_hours=search_backoff.max_hours(),
        seed_rules_enabled=seeding.rules_enabled(),
        public_seed_ratio=seeding.public_ratio(),
        public_seed_minutes=seeding.public_minutes(),
        prefer_private_indexers=seeding.prefer_private(),
        stalled_download_hours=download_care.stalled_hours(),
        remove_completed_public=download_care.remove_public_enabled(),
        recycle_bin_path=runtime_config.get("recycle_bin_path") or "",
        kavita_url=runtime_config.get("kavita_url"),
        kavita_api_key_set=bool(runtime_config.get("kavita_api_key")),
        kavita_path_map=runtime_config.get("kavita_path_map") or kavita.DEFAULT_PATH_MAP,
        audiobookshelf_url=runtime_config.get("audiobookshelf_url"),
        audiobookshelf_api_key_set=bool(runtime_config.get("audiobookshelf_api_key")),
        audiobookshelf_path_map=runtime_config.get("audiobookshelf_path_map"),
    )


@router.get("", response_model=SettingsView)
def read_settings() -> SettingsView:
    return _view()


@router.put("", response_model=SettingsView)
def update_settings(payload: SettingsUpdate) -> SettingsView:
    data = payload.model_dump(exclude_unset=True)
    # A saved key never follows a new address: changing where a connection
    # points needs its key, token or password typed again.
    from ..services import secret_address

    moved = secret_address.check({k: v for k, v in data.items() if k in WRITABLE_KEYS})
    if moved:
        raise HTTPException(status_code=422, detail=tr(
            "You changed the address for {name}, so type its key or password again. "
            "Bindarr never sends a saved one to a new address.", name=moved))
    # A metadata key as pasted: spaces, line breaks, wrapping quotes and (for
    # Hardcover) a leading "Bearer " come off. Something that is only those
    # saves nothing and says so, rather than clearing the saved key.
    for setting, site in key_health.KEY_SETTINGS.items():
        if isinstance(data.get(setting), str) and data[setting] != "":
            cleaned = key_health.clean(site, data[setting])
            if not cleaned:
                raise HTTPException(status_code=422, detail=tr(
                    "That isn't a {site} key: paste the key itself. Nothing was saved.",
                    site=key_health.SITES[site][1]))
            data[setting] = cleaned
    # Every key of the form is saved in one transaction: a failure halfway
    # leaves the settings as they were, never half saved.
    to_save: dict[str, str | None] = {}
    for key, value in data.items():
        if key not in WRITABLE_KEYS:
            continue
        if key in EXTRA_KEYS and not isinstance(value, (str, bool, int, type(None))):
            continue
        # Empty string clears the value; None means "no change" (excluded above).
        # Ints are coerced to str — runtime_config stores everything as Text.
        if key == "download_client" and value == "auto":
            value = None  # "auto" is the default; store nothing
        if key == "url_base" and value == "" and static_settings.url_base.strip("/ "):
            value = "/"  # root, over BINDARR_URL_BASE (clearing would fall back to it)
        if key == "remote_path_mappings":
            rows = [
                {"remote": m["remote"].strip(), "local": m["local"].strip()}
                for m in (value or [])
                if m["remote"].strip() and m["local"].strip()
            ]
            value = json.dumps(rows) if rows else None
        if key == "prowlarr_indexer_ids":
            value = ",".join(str(i) for i in dict.fromkeys(value or []) if i >= 0)
        if key in EXTRA_KEYS and isinstance(value, bool):
            value = "true" if value else "false"
        to_save[key] = None if value is None or value == "" else str(value)
    runtime_config.set_many(to_save)
    for site, (site_key, _name) in key_health.SITES.items():
        if site_key in to_save:
            key_health.clear(site)  # a new key (or none) starts afresh
    return _view()


@router.post("/metadata/{site}/test")
async def test_metadata_key(site: str) -> dict:
    """Ask the site once with the saved key, even while it is refused: a
    good answer clears the warning, a refusal sets it. Always 200 with
    ``ok``; the reply never holds the key."""
    from ..services.connection_tests import record_test

    if site not in key_health.SITES:
        raise HTTPException(status_code=404, detail="unknown metadata site")
    return record_test(site, await key_health.test(site))
