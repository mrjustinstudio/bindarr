import os
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="BINDARR_", env_file=".env", extra="ignore")

    data_dir: Path = Path("./data")
    host: str = "0.0.0.0"
    port: int = 8000
    # Sub-path behind a reverse proxy, e.g. "/bindarr" (urlbase.py). Settings > Host wins.
    url_base: str = ""
    # Addresses of reverse proxies whose X-Forwarded-For / -Proto headers
    # we believe (comma-separated, or "*" for any). Behind one, this is
    # what gives the sign-in limit the visitor's real address and marks
    # the session cookie Secure over HTTPS. A proxy in front of a Docker
    # container usually connects from the bridge gateway (172.17.0.1).
    trusted_proxies: str = "127.0.0.1"

    # Standard Python logging level name. Read at startup by main.run().
    # Useful when shipping logs to a central collector that wants debug
    # detail without code changes.
    log_level: str = "INFO"

    # Development only: trust the Vite dev server's origin
    # (http://localhost:5173) without a key or sign-in, so `npm run dev`
    # works. Never set this on a server others can reach: anyone can send
    # that Origin header.
    dev_mode: bool = False
    # Which sites may show Bindarr in a frame (CSP frame-ancestors). The
    # default allows only Bindarr itself; dashboards that embed it set e.g.
    # "'self' https://home.example".
    frame_ancestors: str = "'self'"

    google_books_api_key: str | None = None
    open_library_base_url: str = "https://openlibrary.org"
    comicvine_api_key: str | None = None

    prowlarr_enabled: bool = False
    prowlarr_url: str | None = None
    prowlarr_api_key: str | None = None

    qbittorrent_url: str | None = None
    qbittorrent_username: str | None = None
    qbittorrent_password: str | None = None

    # Other download clients. `download_client` picks which one Bindarr uses
    # ("qbittorrent", "deluge", "transmission", "sabnzbd"); empty = the first
    # one set up, in that order.
    download_client: str | None = None
    deluge_url: str | None = None
    deluge_password: str | None = None
    transmission_url: str | None = None
    transmission_username: str | None = None
    transmission_password: str | None = None
    sabnzbd_url: str | None = None
    sabnzbd_api_key: str | None = None

    @property
    def db_path(self) -> Path:
        return self.data_dir / "bindarr.db"

    @property
    def library_dir(self) -> Path:
        # BINDARR_LIBRARY_DIR is read directly here rather than as a
        # pydantic field so the override stays a single fallback path.
        # Operators on Helm/Synology/Unraid use this to put the library
        # on a NAS share while keeping SQLite on fast local storage.
        override = os.environ.get("BINDARR_LIBRARY_DIR")
        if override:
            return Path(override)
        return self.data_dir / "library"


settings = Settings()
