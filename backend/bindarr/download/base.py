from typing import Protocol

from pydantic import BaseModel


class DownloadClientUnavailable(RuntimeError):
    """The download client isn't set up, can't be reached, or refused a request."""


class DownloadJob(BaseModel):
    # Torrent clients: the info hash (lowercase hex). SABnzbd: its nzo_id.
    client_id: str
    name: str
    progress: float
    # qBittorrent's state vocabulary ("downloading", "uploading", "pausedDL",
    # "stoppedUP", "queuedDL", "checkingUP", "error", ...). The other clients
    # translate their own states into these names so the queue watcher, download
    # care and the Activity page work the same for every client. SABnzbd adds
    # "completed" (finished, nothing to seed) and "processing" (post-processing).
    state: str
    category: str | None = None
    content_path: str | None = None
    save_path: str | None = None
    completed: bool = False  # derived from `state`
    # Optional transfer telemetry — qBittorrent ships dlspeed (bytes/s)
    # and eta (seconds, 8640000 = "infinity / unknown" sentinel). Other
    # clients may not populate these; consumers should treat them as
    # advisory.
    download_speed_bytes_sec: int | None = None
    eta_seconds: int | None = None
    # Total size of the torrent's selected files, so the
    # queue watcher can tell when the copy on this machine is complete.
    size_bytes: int | None = None
    # The torrent's own share limits (qBittorrent: -2 = use the
    # global limit, -1 = no limit) and how long it has seeded, for the seeding rules.
    # Only qBittorrent reports the limits; None means "not reported".
    ratio_limit: float | None = None
    seeding_time_limit: int | None = None
    seeding_time_seconds: int | None = None


class DownloadClient(Protocol):
    """What every download client offers.

    Optional extras (check with ``hasattr`` before calling):
    ``set_share_limits(client_id, ratio, seeding_minutes, inactive_minutes)``
    (qBittorrent only).
    """

    name: str  # "qbittorrent", "deluge", "transmission", "sabnzbd"
    label: str  # shown to people: "qBittorrent", "Deluge", ...
    protocol: str  # "torrent" | "usenet": which Prowlarr results it can take

    async def test(self) -> dict: ...

    async def add(
        self, magnet_or_url: str, save_path: str | None = None, category: str | None = None
    ) -> str | None: ...

    async def list(self, category: str | None = None) -> list[DownloadJob]: ...

    async def remove(self, client_id: str, delete_files: bool = False) -> None: ...


class SettingField(BaseModel):
    """One setting of a download client that declares its own (the clients
    added after qBittorrent, Deluge, Transmission and SABnzbd). The Settings
    page draws these from ``GET /api/download-clients``; secrets are write-only
    there (the page only learns whether one is set)."""

    key: str
    label: str
    secret: bool = False
    kind: str = "text"  # "text" | "bool"
    placeholder: str = ""
    help: str = ""
    default: str = ""  # shown when nothing is saved ("true" ticks a bool)


def setting(key: str) -> str | None:
    """A client setting from runtime_config (stripped), or None."""
    from .. import runtime_config

    raw = runtime_config.get_with_fallback(key)
    return raw.strip() if isinstance(raw, str) and raw.strip() else None


def http_error(label: str, e: Exception) -> DownloadClientUnavailable:
    """Turn an httpx failure into a short message without the request address
    (which may carry a password or key)."""
    import httpx

    if isinstance(e, httpx.HTTPStatusError):
        code = e.response.status_code
        if code in (401, 403):
            return DownloadClientUnavailable(f"{label} refused the user name, password or key")
        return DownloadClientUnavailable(f"{label} returned HTTP {code}")
    return DownloadClientUnavailable(f"Could not reach {label}: {type(e).__name__}")
