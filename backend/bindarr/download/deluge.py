"""Deluge client (Deluge Web UI JSON-RPC at ``/json``).

Auth is ``auth.login`` with the Web UI password, which sets a session cookie.
The Web UI must be connected to a Deluge daemon; when it isn't, we connect it
to the first host it knows (the usual single-daemon setup).

``.torrent`` URLs are downloaded by Bindarr itself (like qBittorrent, see
``qbittorrent.fetch_torrent``) and uploaded with ``core.add_torrent_file``, so
the info hash comes from the file and an indexer's refusal surfaces with its
reason. Categories use Deluge's Label plugin when it is enabled; without it
downloads still work, just unlabelled.

Not supported: per-torrent share limits (Deluge's own seeding settings apply).
"""

from __future__ import annotations

import base64
import itertools
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx

from .. import runtime_config
from . import qbittorrent as _qb
from .base import DownloadClientUnavailable, DownloadJob
from .torrentfile import torrent_info_hash

FIELDS = [
    "name",
    "hash",
    "progress",
    "state",
    "save_path",
    "total_wanted",
    "download_payload_rate",
    "eta",
    "label",
    "seeding_time",
    "is_finished",
]

# Deluge state -> qBittorrent state name, split by whether the data is complete.
_STATES = {
    "Downloading": ("downloading", "uploading"),
    "Seeding": ("uploading", "uploading"),
    "Paused": ("pausedDL", "pausedUP"),
    "Queued": ("queuedDL", "queuedUP"),
    "Checking": ("checkingDL", "checkingUP"),
    "Moving": ("moving", "moving"),
    "Allocating": ("allocating", "allocating"),
    "Error": ("error", "error"),
}


class _Rpc:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self.http = http
        self._ids = itertools.count(1)

    async def __call__(self, method: str, *params: Any) -> Any:
        r = await self.http.post(
            "/json", json={"id": next(self._ids), "method": method, "params": list(params)}
        )
        r.raise_for_status()
        data = r.json() or {}
        err = data.get("error")
        if err:
            msg = err.get("message") if isinstance(err, dict) else str(err)
            raise DownloadClientUnavailable(f"Deluge: {msg or 'request refused'}")
        return data.get("result")


class DelugeClient:
    name = "deluge"
    label = "Deluge"
    protocol = "torrent"

    @staticmethod
    def is_configured() -> bool:
        return bool(runtime_config.get_with_fallback("deluge_url"))

    @classmethod
    def from_config(cls) -> DelugeClient:
        url = runtime_config.get_with_fallback("deluge_url")
        if not url:
            raise DownloadClientUnavailable("Deluge URL is required. Set it in Settings.")
        return cls(url, password=runtime_config.get_with_fallback("deluge_password"))

    def __init__(self, url: str, password: str | None = None) -> None:
        base = url.rstrip("/")
        if base.endswith("/json"):
            base = base[: -len("/json")]
        self.base_url = base
        self.password = password

    @asynccontextmanager
    async def _session(self) -> AsyncIterator[_Rpc]:
        async with httpx.AsyncClient(base_url=self.base_url, timeout=20.0) as http:
            rpc = _Rpc(http)
            if not await rpc("auth.login", self.password or ""):
                raise DownloadClientUnavailable("Deluge authentication failed")
            if not await rpc("web.connected"):
                hosts = await rpc("web.get_hosts") or []
                if not hosts:
                    raise DownloadClientUnavailable(
                        "Deluge Web UI isn't connected to a Deluge daemon"
                    )
                await rpc("web.connect", hosts[0][0])
            yield rpc

    async def test(self) -> dict:
        async with self._session() as rpc:
            version = await rpc("daemon.info")
            return {"version": str(version or "").strip()}

    async def add(
        self,
        magnet_or_url: str,
        save_path: str | None = None,
        category: str | None = None,
    ) -> str | None:
        options: dict[str, Any] = {}
        if save_path:
            options["download_location"] = save_path
        torrent: bytes | None = None
        if magnet_or_url.lower().startswith(("http://", "https://")):
            kind, payload = await _qb.fetch_torrent(magnet_or_url)
            if kind == "magnet":
                magnet_or_url = str(payload)
            else:
                torrent = bytes(payload)

        async with self._session() as rpc:
            if torrent is not None:
                info_hash = torrent_info_hash(torrent)
                try:
                    await rpc(
                        "core.add_torrent_file",
                        f"{info_hash}.torrent",
                        base64.b64encode(torrent).decode("ascii"),
                        options,
                    )
                except DownloadClientUnavailable:
                    # Already in Deluge counts as added; anything else is a refusal.
                    if not await rpc("core.get_torrent_status", info_hash, ["name"]):
                        raise
            else:
                added = await rpc("core.add_torrent_magnet", magnet_or_url, options)
                info_hash = str(added or "").lower() or _qb._magnet_btih(magnet_or_url)
            if info_hash and category:
                await self._set_label(rpc, info_hash, category)
        return info_hash

    @staticmethod
    async def _set_label(rpc: _Rpc, info_hash: str, category: str) -> None:
        """Label plugin is optional: skip quietly when it's off."""
        label = category.lower()
        try:
            labels = await rpc("label.get_labels") or []
            if label not in labels:
                await rpc("label.add", label)
            await rpc("label.set_torrent", info_hash, label)
        except DownloadClientUnavailable:
            pass

    async def list(self, category: str | None = None) -> list[DownloadJob]:
        async with self._session() as rpc:
            result = None
            if category:
                try:
                    result = await rpc(
                        "core.get_torrents_status", {"label": category.lower()}, FIELDS
                    )
                except DownloadClientUnavailable:
                    result = None  # Label plugin off: list everything
            if result is None:
                result = await rpc("core.get_torrents_status", {}, FIELDS)
            return [_to_job(h, row) for h, row in (result or {}).items()]

    async def remove(self, client_id: str, delete_files: bool = False) -> None:
        async with self._session() as rpc:
            await rpc("core.remove_torrent", client_id, bool(delete_files))


def _to_job(info_hash: str, row: dict) -> DownloadJob:
    progress = float(row.get("progress") or 0.0) / 100.0
    finished = bool(row.get("is_finished")) or progress >= 1.0
    raw = str(row.get("state") or "")
    pair = _STATES.get(raw)
    state = pair[1 if finished else 0] if pair else raw.lower()
    name = row.get("name") or ""
    save_path = row.get("save_path") or None
    content_path = f"{save_path.rstrip('/')}/{name}" if save_path and name else None
    eta = row.get("eta")
    speed = row.get("download_payload_rate")
    return DownloadJob(
        client_id=str(row.get("hash") or info_hash).lower(),
        name=name,
        progress=min(progress, 1.0),
        state=state,
        category=row.get("label") or None,
        content_path=content_path,
        save_path=save_path,
        completed=state in _qb.COMPLETED_STATES,
        download_speed_bytes_sec=int(speed) if isinstance(speed, (int, float)) and speed > 0 else None,
        eta_seconds=int(eta) if isinstance(eta, (int, float)) and eta > 0 else None,
        size_bytes=int(row.get("total_wanted") or 0) or None,
        seeding_time_seconds=_qb._num(row.get("seeding_time"), int),
    )
