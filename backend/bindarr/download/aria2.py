"""aria2 client (JSON-RPC at ``<url>/jsonrpc``).

aria2 answers JSON-RPC when started with ``--enable-rpc``; the
``--rpc-secret`` goes first in every call as ``token:<secret>``.
``aria2.addTorrent`` takes a base64 .torrent (Bindarr fetches it, so the info
hash is known), ``aria2.addUri`` a magnet.

A download's id is its BitTorrent info hash, so it survives aria2 swapping a
magnet's metadata task for the real download. aria2 has no labels, so every
torrent it holds is listed. It can't delete files over RPC, so ``remove``
leaves them. Ported from Arcadarr's aria2 client.

Not supported: share limits (aria2's own --seed-ratio / --seed-time apply).
"""

from __future__ import annotations

import base64
import posixpath
from typing import Any

import httpx

from .base import DownloadClientUnavailable, DownloadJob, SettingField, http_error, setting
from .torrentfile import resolve
from ..words import keep

URL_KEY = "aria2_url"
SECRET_KEY = "aria2_secret"
DIR_KEY = "aria2_directory"

FIELDS = (
    SettingField(key=URL_KEY, label=keep("aria2 RPC URL"), placeholder="http://localhost:6800/jsonrpc"),
    SettingField(key=SECRET_KEY, label=keep("RPC secret"), secret=True, help=keep("aria2's --rpc-secret, if you set one.")),
    SettingField(key=DIR_KEY, label=keep("Download folder (optional)"), placeholder="/downloads/bindarr"),
)

_KEYS = [
    "gid",
    "status",
    "totalLength",
    "completedLength",
    "downloadSpeed",
    "dir",
    "files",
    "infoHash",
    "bittorrent",
    "followedBy",
    "seeder",
]

_STATES = {
    "active": "downloading",
    "waiting": "queuedDL",
    "paused": "pausedDL",
    "error": "error",
    "removed": "error",
}


class Aria2Client:
    name = "aria2"
    label = "aria2"
    protocol = "torrent"
    fields = FIELDS
    note = keep("Seeding limits come from aria2\u2019s own --seed-ratio and --seed-time. Removing a download leaves its files.")

    @staticmethod
    def is_configured() -> bool:
        return bool(setting(URL_KEY))

    @classmethod
    def from_config(cls) -> Aria2Client:
        url = setting(URL_KEY)
        if not url:
            raise DownloadClientUnavailable("aria2 URL is required. Set it in Settings.")
        return cls(url, setting(SECRET_KEY) or "", setting(DIR_KEY) or "")

    def __init__(self, url: str, secret: str = "", directory: str = "") -> None:
        base = url.rstrip("/")
        self.url = base if base.endswith("/jsonrpc") else f"{base}/jsonrpc"
        self.secret = secret
        self.directory = directory

    async def _call(self, method: str, *params: Any) -> Any:
        args = ([f"token:{self.secret}"] if self.secret else []) + list(params)
        body = {"jsonrpc": "2.0", "id": "bindarr", "method": method, "params": args}
        try:
            async with httpx.AsyncClient(timeout=30.0) as c:
                r = await c.post(self.url, json=body)
                data = r.json() if r.content else {}
                err = data.get("error") if isinstance(data, dict) else None
                if err:
                    msg = err.get("message") if isinstance(err, dict) else str(err)
                    if "Unauthorized" in str(msg):
                        raise DownloadClientUnavailable("aria2 refused the RPC secret")
                    raise DownloadClientUnavailable(f"aria2: {msg}")
                r.raise_for_status()
        except httpx.HTTPError as e:
            raise http_error("aria2", e) from None
        except ValueError:
            raise DownloadClientUnavailable("aria2 sent an answer that isn't JSON") from None
        return data.get("result")

    async def test(self) -> dict:
        info = await self._call("aria2.getVersion") or {}
        return {"version": str(info.get("version") or "")}

    def _options(self, save_path: str | None) -> dict:
        folder = save_path or self.directory
        return {"dir": folder} if folder else {}

    async def add(
        self, magnet_or_url: str, save_path: str | None = None, category: str | None = None
    ) -> str | None:
        kind, payload, info_hash = await resolve(magnet_or_url)
        if kind == "torrent":
            encoded = base64.b64encode(bytes(payload)).decode("ascii")
            await self._call("aria2.addTorrent", encoded, [], self._options(save_path))
        else:
            await self._call("aria2.addUri", [str(payload)], self._options(save_path))
        return info_hash

    async def _all(self) -> list[dict]:
        return (
            (await self._call("aria2.tellActive", _KEYS) or [])
            + (await self._call("aria2.tellWaiting", 0, 1000, _KEYS) or [])
            + (await self._call("aria2.tellStopped", 0, 1000, _KEYS) or [])
        )

    async def list(self, category: str | None = None) -> list[DownloadJob]:
        jobs: list[DownloadJob] = []
        for s in await self._all():
            if s.get("followedBy"):
                continue  # a magnet's metadata task, replaced by the real download
            if not s.get("infoHash"):
                continue  # not a torrent
            if not (s.get("bittorrent") or {}).get("info"):
                continue  # still fetching a magnet's metadata
            jobs.append(_status_job(s))
        return jobs

    async def remove(self, client_id: str, delete_files: bool = False) -> None:
        for s in await self._all():
            if client_id.lower() in (s.get("gid"), (s.get("infoHash") or "").lower()):
                if s.get("status") in ("active", "waiting", "paused"):
                    await self._call("aria2.forceRemove", s["gid"])
                else:
                    await self._call("aria2.removeDownloadResult", s["gid"])


def _name(s: dict) -> str:
    info = (s.get("bittorrent") or {}).get("info") or {}
    if info.get("name"):
        return str(info["name"])
    files = s.get("files") or []
    return posixpath.basename((files[0].get("path") if files else "") or "")


def _status_job(s: dict) -> DownloadJob:
    total = int(s.get("totalLength") or 0)
    done = int(s.get("completedLength") or 0)
    status = s.get("status") or ""
    finished = status == "complete" or (total > 0 and done >= total)
    if status == "complete":
        state = "pausedUP"
    elif finished and status == "active":
        state = "uploading"
    else:
        state = _STATES.get(status, status)
    name = _name(s)
    folder = s.get("dir") or None
    speed = int(s.get("downloadSpeed") or 0)
    return DownloadJob(
        client_id=(s.get("infoHash") or "").lower() or str(s.get("gid") or ""),
        name=name,
        progress=1.0 if finished else min((done / total) if total else 0.0, 1.0),
        state=state,
        content_path=f"{folder.rstrip('/')}/{name}" if folder and name else None,
        save_path=folder,
        completed=finished and state != "error",
        download_speed_bytes_sec=speed or None,
        size_bytes=total or None,
    )
