"""Transmission client (RPC at ``/transmission/rpc``).

Transmission guards its RPC with a session token: a ``409`` answer carries the
token in ``X-Transmission-Session-Id`` and the request is sent again with it.
Auth, when set, is HTTP basic.

``.torrent`` URLs are downloaded by Bindarr itself (``qbittorrent.fetch_torrent``)
and sent as ``metainfo``, so the info hash comes from the file. Categories use
torrent labels (Transmission 4+); older versions ignore them, so listing keeps
unlabelled torrents too and matching stays by info hash.

Not supported: per-torrent share limits (Transmission's own seeding settings apply).
"""

from __future__ import annotations

import base64
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx

from .. import runtime_config
from . import qbittorrent as _qb
from .base import DownloadClientUnavailable, DownloadJob
from .torrentfile import torrent_info_hash

FIELDS = [
    "hashString",
    "name",
    "percentDone",
    "status",
    "downloadDir",
    "sizeWhenDone",
    "rateDownload",
    "eta",
    "labels",
    "error",
    "secondsSeeding",
]

# Transmission status: 0 stopped, 1 check-wait, 2 checking, 3 download-wait,
# 4 downloading, 5 seed-wait, 6 seeding -> qBittorrent names (incomplete, complete).
_STATES = {
    0: ("stoppedDL", "stoppedUP"),
    1: ("checkingDL", "checkingUP"),
    2: ("checkingDL", "checkingUP"),
    3: ("queuedDL", "queuedUP"),
    4: ("downloading", "uploading"),
    5: ("queuedUP", "queuedUP"),
    6: ("uploading", "uploading"),
}
LOCAL_ERROR = 3  # error 1/2 are tracker warnings/errors, usually passing


class _Rpc:
    def __init__(self, http: httpx.AsyncClient, path: str) -> None:
        self.http = http
        self.path = path
        self.session_id = ""

    async def __call__(self, method: str, arguments: dict | None = None) -> dict:
        body = {"method": method, "arguments": arguments or {}}
        r = None
        for _ in range(2):
            r = await self.http.post(
                self.path, json=body, headers={"X-Transmission-Session-Id": self.session_id}
            )
            if r.status_code != 409:
                break
            self.session_id = r.headers.get("X-Transmission-Session-Id", "")
        assert r is not None
        if r.status_code == 401:
            raise DownloadClientUnavailable("Transmission authentication failed")
        r.raise_for_status()
        data = r.json() or {}
        if data.get("result") != "success":
            raise DownloadClientUnavailable(f"Transmission: {data.get('result') or 'request refused'}")
        return data.get("arguments") or {}


class TransmissionClient:
    name = "transmission"
    label = "Transmission"
    protocol = "torrent"

    @staticmethod
    def is_configured() -> bool:
        return bool(runtime_config.get_with_fallback("transmission_url"))

    @classmethod
    def from_config(cls) -> TransmissionClient:
        url = runtime_config.get_with_fallback("transmission_url")
        if not url:
            raise DownloadClientUnavailable("Transmission URL is required. Set it in Settings.")
        return cls(
            url,
            username=runtime_config.get_with_fallback("transmission_username"),
            password=runtime_config.get_with_fallback("transmission_password"),
        )

    def __init__(self, url: str, username: str | None = None, password: str | None = None) -> None:
        base = url.rstrip("/")
        # Accept "http://host:9091", ".../transmission" or the full ".../transmission/rpc".
        if base.endswith("/rpc"):
            self.base_url, self.rpc_path = base[: -len("/rpc")], "/rpc"
        elif base.endswith("/transmission"):
            self.base_url, self.rpc_path = base, "/rpc"
        else:
            self.base_url, self.rpc_path = base, "/transmission/rpc"
        self.username = username
        self.password = password

    @asynccontextmanager
    async def _session(self) -> AsyncIterator[_Rpc]:
        auth = (self.username, self.password or "") if self.username else None
        async with httpx.AsyncClient(base_url=self.base_url, timeout=20.0, auth=auth) as http:
            yield _Rpc(http, self.rpc_path)

    async def test(self) -> dict:
        async with self._session() as rpc:
            args = await rpc("session-get")
            return {"version": str(args.get("version") or "").split(" ")[0]}

    async def add(
        self,
        magnet_or_url: str,
        save_path: str | None = None,
        category: str | None = None,
    ) -> str | None:
        args: dict[str, Any] = {}
        if save_path:
            args["download-dir"] = save_path
        if category:
            args["labels"] = [category]
        file_hash = None
        if magnet_or_url.lower().startswith(("http://", "https://")):
            kind, payload = await _qb.fetch_torrent(magnet_or_url)
            if kind == "magnet":
                args["filename"] = str(payload)
                magnet_or_url = str(payload)
            else:
                torrent = bytes(payload)
                file_hash = torrent_info_hash(torrent)
                args["metainfo"] = base64.b64encode(torrent).decode("ascii")
        else:
            args["filename"] = magnet_or_url

        async with self._session() as rpc:
            res = await rpc("torrent-add", args)
        added = res.get("torrent-added") or res.get("torrent-duplicate") or {}
        got = str(added.get("hashString") or "").lower()
        return got or file_hash or _qb._magnet_btih(magnet_or_url)

    async def list(self, category: str | None = None) -> list[DownloadJob]:
        async with self._session() as rpc:
            res = await rpc("torrent-get", {"fields": FIELDS})
        jobs = []
        for t in res.get("torrents") or []:
            labels = t.get("labels") or []
            if category and labels and category not in labels:
                continue
            jobs.append(_to_job(t))
        return jobs

    async def remove(self, client_id: str, delete_files: bool = False) -> None:
        async with self._session() as rpc:
            await rpc("torrent-remove", {"ids": [client_id], "delete-local-data": bool(delete_files)})


def _to_job(t: dict) -> DownloadJob:
    progress = float(t.get("percentDone") or 0.0)
    finished = progress >= 1.0
    if int(t.get("error") or 0) == LOCAL_ERROR:
        state = "error"
    else:
        pair = _STATES.get(int(t.get("status") or 0), ("unknown", "unknown"))
        state = pair[1 if finished else 0]
    name = t.get("name") or ""
    save_path = t.get("downloadDir") or None
    content_path = f"{save_path.rstrip('/')}/{name}" if save_path and name else None
    eta = t.get("eta")
    speed = t.get("rateDownload")
    labels = t.get("labels") or []
    return DownloadJob(
        client_id=str(t.get("hashString") or "").lower(),
        name=name,
        progress=progress,
        state=state,
        category=labels[0] if labels else None,
        content_path=content_path,
        save_path=save_path,
        completed=state in _qb.COMPLETED_STATES,
        download_speed_bytes_sec=int(speed) if isinstance(speed, (int, float)) and speed > 0 else None,
        eta_seconds=int(eta) if isinstance(eta, (int, float)) and eta >= 0 else None,
        size_bytes=int(t.get("sizeWhenDone") or 0) or None,
        seeding_time_seconds=_qb._num(t.get("secondsSeeding"), int),
    )
