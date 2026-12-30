"""Flood client (Flood's REST API).

Flood is a web front-end for rTorrent, qBittorrent or Transmission with its
own API: sign in with ``POST /api/auth/authenticate`` (a cookie comes back),
add with ``/api/torrents/add-urls`` or ``/api/torrents/add-files``, list with
``GET /api/torrents``, remove with ``/api/torrents/delete``.

Downloads get the category as a tag and only those are listed. A .torrent link
is downloaded by Bindarr, as for qBittorrent, so the info hash is known.
Ported from Arcadarr's Flood client.

Not supported: per-torrent share limits (the client behind Flood decides).
"""

from __future__ import annotations

import base64
from typing import Any

import httpx

from .base import DownloadClientUnavailable, DownloadJob, SettingField, http_error, setting
from .torrentfile import resolve
from ..words import keep

URL_KEY = "flood_url"
USER_KEY = "flood_username"
PASS_KEY = "flood_password"
DIR_KEY = "flood_directory"

FIELDS = (
    SettingField(key=URL_KEY, label=keep("Flood URL"), placeholder="http://localhost:3000"),
    SettingField(key=USER_KEY, label=keep("Username")),
    SettingField(key=PASS_KEY, label=keep("Password"), secret=True),
    SettingField(key=DIR_KEY, label=keep("Download folder (optional)"), placeholder="/downloads/bindarr"),
)


class FloodClient:
    name = "flood"
    label = "Flood"
    protocol = "torrent"
    fields = FIELDS
    note = keep("Seeding limits come from the torrent client behind Flood.")

    @staticmethod
    def is_configured() -> bool:
        return bool(setting(URL_KEY) and setting(USER_KEY))

    @classmethod
    def from_config(cls) -> FloodClient:
        url, user = setting(URL_KEY), setting(USER_KEY)
        if not url or not user:
            raise DownloadClientUnavailable("Flood needs a URL and a username. Set them in Settings.")
        return cls(url, user, setting(PASS_KEY) or "", setting(DIR_KEY) or "")

    def __init__(self, url: str, username: str, password: str, directory: str = "") -> None:
        base = url.rstrip("/")
        if base.endswith("/api"):
            base = base[: -len("/api")]
        self.base_url = base
        self.username = username
        self.password = password
        self.directory = directory

    async def _request(self, method: str, path: str, json: Any = None) -> Any:
        try:
            async with httpx.AsyncClient(base_url=self.base_url, timeout=30.0) as c:
                auth = await c.post(
                    "/api/auth/authenticate", json={"username": self.username, "password": self.password}
                )
                if auth.status_code in (401, 403, 422):
                    raise DownloadClientUnavailable("Flood refused the user name or password")
                auth.raise_for_status()
                r = await c.request(method, path, json=json)
                r.raise_for_status()
                return r.json() if r.content else None
        except httpx.HTTPError as e:
            raise http_error("Flood", e) from None
        except ValueError:
            raise DownloadClientUnavailable("Flood sent an answer that isn't JSON") from None

    async def test(self) -> dict:
        status = await self._request("GET", "/api/client/connection-test") or {}
        if status.get("isConnected") is False:
            raise DownloadClientUnavailable("Signed in to Flood, but Flood can't reach its torrent client")
        return {"version": ""}

    def _options(self, category: str | None, save_path: str | None) -> dict:
        opts: dict[str, Any] = {"start": True}
        if category:
            opts["tags"] = [category]
        folder = save_path or self.directory
        if folder:
            opts["destination"] = folder
        return opts

    async def add(
        self, magnet_or_url: str, save_path: str | None = None, category: str | None = None
    ) -> str | None:
        kind, payload, info_hash = await resolve(magnet_or_url)
        opts = self._options(category, save_path)
        if kind == "torrent":
            files = [base64.b64encode(bytes(payload)).decode("ascii")]
            await self._request("POST", "/api/torrents/add-files", {"files": files, **opts})
        else:
            await self._request("POST", "/api/torrents/add-urls", {"urls": [str(payload)], **opts})
        return info_hash

    async def list(self, category: str | None = None) -> list[DownloadJob]:
        data = await self._request("GET", "/api/torrents") or {}
        jobs: list[DownloadJob] = []
        for t in (data.get("torrents") or {}).values():
            if category and category not in (t.get("tags") or []):
                continue
            jobs.append(_torrent_job(t, category))
        return jobs

    async def remove(self, client_id: str, delete_files: bool = False) -> None:
        await self._request(
            "POST", "/api/torrents/delete", {"hashes": [client_id.upper()], "deleteData": bool(delete_files)}
        )


def _torrent_job(t: dict, category: str | None) -> DownloadJob:
    status = {str(s).lower() for s in t.get("status") or []}
    pct = float(t.get("percentComplete") or 0.0)
    done = "complete" in status or pct >= 100
    if "error" in status:
        state = "error"
    elif "checking" in status:
        state = "checkingUP" if done else "checkingDL"
    elif "seeding" in status:
        state = "uploading"
    elif done:
        state = "pausedUP"
    elif "stopped" in status:
        state = "pausedDL"
    else:
        state = "downloading"
    eta = t.get("eta")
    speed = t.get("downRate")
    directory = t.get("directory") or None
    name = t.get("name") or ""
    return DownloadJob(
        client_id=str(t.get("hash") or "").lower(),
        name=name,
        progress=min(pct / 100.0, 1.0),
        state=state,
        category=category if category in (t.get("tags") or []) else None,
        content_path=f"{directory.rstrip('/')}/{name}" if directory and name else None,
        save_path=directory,
        completed=state in ("uploading", "pausedUP", "checkingUP"),
        download_speed_bytes_sec=int(speed) if isinstance(speed, (int, float)) and speed > 0 else None,
        eta_seconds=int(eta) if isinstance(eta, (int, float)) and eta > 0 else None,
        size_bytes=int(t.get("sizeBytes") or 0) or None,
    )
