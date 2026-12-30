"""rTorrent / ruTorrent client (XML-RPC over HTTP).

rTorrent speaks XML-RPC through the web server in front of it: usually
``http://host/RPC2``, or ruTorrent's
``http://host/rutorrent/plugins/httprpc/action.php`` (set the full address in
the URL field). Basic auth when the web server asks for it.

Downloads are tagged with ``d.custom1 = <category>`` (ruTorrent shows custom1
as the label) and only those are listed. rTorrent's API can't delete a
torrent's data, so ``remove`` takes the torrent out of rTorrent and leaves its
files. Ported from Arcadarr's rTorrent client.

Not supported: per-torrent share limits (rTorrent's own seeding settings apply).
"""

from __future__ import annotations

import xmlrpc.client
from typing import Any

import httpx

from .base import DownloadClientUnavailable, DownloadJob, SettingField, http_error, setting
from .torrentfile import resolve
from ..words import keep

URL_KEY = "rtorrent_url"
USER_KEY = "rtorrent_username"
PASS_KEY = "rtorrent_password"
DIR_KEY = "rtorrent_directory"

FIELDS = (
    SettingField(
        key=URL_KEY,
        label=keep("rTorrent XML-RPC URL"),
        placeholder="http://localhost/RPC2",
        help=keep("ruTorrent: http://host/rutorrent/plugins/httprpc/action.php"),
    ),
    SettingField(key=USER_KEY, label=keep("Username"), placeholder="leave empty if there is no login"),
    SettingField(key=PASS_KEY, label=keep("Password"), secret=True),
    SettingField(key=DIR_KEY, label=keep("Download folder (optional)"), placeholder="/downloads/bindarr"),
)

_FIELDS = (
    "d.hash=",
    "d.name=",
    "d.size_bytes=",
    "d.completed_bytes=",
    "d.complete=",
    "d.state=",
    "d.directory=",
    "d.base_path=",
    "d.custom1=",
    "d.hashing=",
    "d.down.rate=",
)


class RTorrentClient:
    name = "rtorrent"
    label = "rTorrent"
    protocol = "torrent"
    fields = FIELDS
    note = keep("Seeding limits come from rTorrent\u2019s own settings. Removing a download leaves its files.")

    @staticmethod
    def is_configured() -> bool:
        return bool(setting(URL_KEY))

    @classmethod
    def from_config(cls) -> RTorrentClient:
        url = setting(URL_KEY)
        if not url:
            raise DownloadClientUnavailable("rTorrent URL is required. Set it in Settings.")
        return cls(url, setting(USER_KEY) or "", setting(PASS_KEY) or "", setting(DIR_KEY) or "")

    def __init__(self, url: str, username: str = "", password: str = "", directory: str = "") -> None:
        self.url = url.rstrip("/")
        if self.url.count("/") <= 2:  # bare host: rTorrent's usual mount point
            self.url += "/RPC2"
        self.username = username
        self.password = password
        self.directory = directory

    async def _call(self, method: str, *params: Any) -> Any:
        body = xmlrpc.client.dumps(tuple(params), method, allow_none=False)
        auth = (self.username, self.password) if self.username or self.password else None
        try:
            async with httpx.AsyncClient(timeout=30.0, auth=auth) as c:
                r = await c.post(self.url, content=body.encode("utf-8"), headers={"Content-Type": "text/xml"})
                r.raise_for_status()
        except httpx.HTTPError as e:
            raise http_error("rTorrent", e) from None
        try:
            (result,), _ = xmlrpc.client.loads(r.content)
        except xmlrpc.client.Fault as f:
            raise DownloadClientUnavailable(f"rTorrent: {f.faultString}") from None
        except Exception:
            raise DownloadClientUnavailable("That address doesn't answer as rTorrent XML-RPC") from None
        return result

    async def test(self) -> dict:
        return {"version": str(await self._call("system.client_version") or "")}

    def _commands(self, category: str | None, save_path: str | None) -> list[str]:
        cmds = [f"d.custom1.set={category}"] if category else []
        folder = save_path or self.directory
        if folder:
            cmds.append(f"d.directory.set={folder}")
        return cmds

    async def add(
        self, magnet_or_url: str, save_path: str | None = None, category: str | None = None
    ) -> str | None:
        kind, payload, info_hash = await resolve(magnet_or_url)
        cmds = self._commands(category, save_path)
        if kind == "torrent":
            await self._call("load.raw_start", "", xmlrpc.client.Binary(bytes(payload)), *cmds)
        else:
            await self._call("load.start", "", str(payload), *cmds)
        return info_hash

    async def list(self, category: str | None = None) -> list[DownloadJob]:
        rows = await self._call("d.multicall2", "", "main", *_FIELDS) or []
        jobs: list[DownloadJob] = []
        for row in rows:
            d = dict(zip((f[2:-1] for f in _FIELDS), row, strict=False))
            if category and (d.get("custom1") or "") != category:
                continue
            jobs.append(_row_job(d))
        return jobs

    async def remove(self, client_id: str, delete_files: bool = False) -> None:
        # rTorrent can't delete data over XML-RPC; the files stay.
        await self._call("d.erase", client_id.upper())


def _row_job(d: dict) -> DownloadJob:
    size = int(d.get("size_bytes") or 0)
    done = int(d.get("completed_bytes") or 0)
    complete = bool(d.get("complete"))
    started = bool(d.get("state"))
    if int(d.get("hashing") or 0):
        state = "checkingUP" if complete else "checkingDL"
    elif complete:
        state = "uploading" if started else "pausedUP"
    else:
        state = "downloading" if started else "pausedDL"
    speed = int(d.get("down.rate") or 0)
    return DownloadJob(
        client_id=str(d.get("hash") or "").lower(),
        name=d.get("name") or "",
        progress=1.0 if complete else min((done / size) if size else 0.0, 1.0),
        state=state,
        category=d.get("custom1") or None,
        # base_path is the torrent's own file or folder; empty while stopped.
        content_path=d.get("base_path") or None,
        save_path=d.get("directory") or None,
        completed=complete,
        download_speed_bytes_sec=speed or None,
        size_bytes=size or None,
    )
