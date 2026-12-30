"""Download client layer.

Clients implement `DownloadClient` (see base.py). Torrents: qBittorrent,
Deluge, Transmission, rTorrent, Flood, Synology Download Station, aria2 and a
Torrent Blackhole folder. Usenet: SABnzbd, NZBGet and a Usenet Blackhole
folder. Bindarr uses one client at a time, picked by `get_active_client()`:

* the "download_client" setting names it (a key of CLIENTS); empty or "auto"
  means
* the first one that is set up, in FALLBACK_ORDER.

The clients added after the first four declare their own settings
(`fields`, SettingField); EXTRA_SETTING_KEYS / EXTRA_SECRET_KEYS collect them
for the settings API.

Grabbing only picks Prowlarr results whose protocol matches the active
client's (`client.protocol`: "torrent" or "usenet").
"""

from __future__ import annotations

from .. import runtime_config
from .aria2 import Aria2Client
from .base import DownloadClient, DownloadClientUnavailable, DownloadJob, SettingField
from .blackhole import TorrentBlackholeClient, UsenetBlackholeClient
from .deluge import DelugeClient
from .download_station import DownloadStationClient
from .flood import FloodClient
from .nzbget import NZBGetClient
from .qbittorrent import QBittorrentClient
from .rtorrent import RTorrentClient
from .sabnzbd import SABnzbdClient
from .transmission import TransmissionClient

PRIMARY_KEY = "download_client"

CLIENTS: dict[str, type] = {
    QBittorrentClient.name: QBittorrentClient,
    DelugeClient.name: DelugeClient,
    TransmissionClient.name: TransmissionClient,
    SABnzbdClient.name: SABnzbdClient,
    NZBGetClient.name: NZBGetClient,
    RTorrentClient.name: RTorrentClient,
    FloodClient.name: FloodClient,
    DownloadStationClient.name: DownloadStationClient,
    Aria2Client.name: Aria2Client,
    TorrentBlackholeClient.name: TorrentBlackholeClient,
    UsenetBlackholeClient.name: UsenetBlackholeClient,
}
# When no client is chosen: the first four (in their old order, so existing
# installs keep their client), then the newer ones, blackhole folders last.
FALLBACK_ORDER = (
    "qbittorrent",
    "deluge",
    "transmission",
    "sabnzbd",
    "rtorrent",
    "flood",
    "download_station",
    "aria2",
    "nzbget",
    "torrent_blackhole",
    "usenet_blackhole",
)


def fields_of(name: str) -> tuple[SettingField, ...]:
    """The self-declared settings of a client (empty for the first four,
    whose fields the Settings page draws itself)."""
    return tuple(getattr(CLIENTS[name], "fields", ()) or ())


EXTRA_SETTING_KEYS: frozenset[str] = frozenset(f.key for n in CLIENTS for f in fields_of(n))
EXTRA_SECRET_KEYS: frozenset[str] = frozenset(f.key for n in CLIENTS for f in fields_of(n) if f.secret)


def configured_names() -> list[str]:
    """Clients with a URL set, in fallback order."""
    return [n for n in FALLBACK_ORDER if CLIENTS[n].is_configured()]


def primary_choice() -> str:
    """The saved choice, or "auto"."""
    chosen = (runtime_config.get_with_fallback(PRIMARY_KEY) or "").strip().lower()
    return chosen if chosen in CLIENTS else "auto"


def active_name() -> str | None:
    """Name of the client get_active_client() would use, or None when none is set up."""
    chosen = primary_choice()
    if chosen != "auto":
        return chosen
    names = configured_names()
    return names[0] if names else None


def get_active_client() -> DownloadClient:
    """The download client to use. Raises DownloadClientUnavailable when none is
    set up, or when the chosen one is missing its address or key."""
    name = active_name()
    if name is None:
        raise DownloadClientUnavailable(
            "No download client is set up. Add one (qBittorrent, SABnzbd, ...) "
            "in Settings > Download clients."
        )
    return CLIENTS[name].from_config()


def client_label(name: str | None) -> str:
    cls = CLIENTS.get(name or "")
    return cls.label if cls is not None else "download client"


__all__ = [
    "CLIENTS",
    "EXTRA_SECRET_KEYS",
    "EXTRA_SETTING_KEYS",
    "SettingField",
    "fields_of",
    "DelugeClient",
    "DownloadClient",
    "DownloadClientUnavailable",
    "DownloadJob",
    "PRIMARY_KEY",
    "QBittorrentClient",
    "SABnzbdClient",
    "TransmissionClient",
    "active_name",
    "client_label",
    "configured_names",
    "get_active_client",
    "primary_choice",
]
