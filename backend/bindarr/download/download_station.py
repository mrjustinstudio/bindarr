"""Synology Download Station client (DSM Web API).

Signs in with ``SYNO.API.Auth`` (session ``DownloadStation``) and drives
``SYNO.DownloadStation.Task`` v1: ``list``, ``create`` and ``delete``.
``create`` doesn't return the new task's id, so ``add`` lists the tasks
before and after and takes the new one. Task ids look like ``dbid_123``;
that is the download's id here.

Download Station reports a task's folder relative to the shared folders
(``downloads/bindarr``); Bindarr reads finished files at
``/<that folder>/<task title>``, so mount the share into Bindarr at that
path. The optional destination setting picks the folder for Bindarr's
downloads (and only tasks in it are listed). Ported from Arcadarr.

Not supported: deleting files (Task API v1 can't), share limits.
"""

from __future__ import annotations

from typing import Any

import httpx

from .base import DownloadClientUnavailable, DownloadJob, SettingField, http_error, setting
from ..words import keep

URL_KEY = "download_station_url"
USER_KEY = "download_station_username"
PASS_KEY = "download_station_password"
DEST_KEY = "download_station_destination"

FIELDS = (
    SettingField(key=URL_KEY, label=keep("Synology URL"), placeholder="http://192.168.1.10:5000"),
    SettingField(key=USER_KEY, label=keep("Username"), help=keep("A DSM account allowed to use Download Station, without two-step sign-in.")),
    SettingField(key=PASS_KEY, label=keep("Password"), secret=True),
    SettingField(
        key=DEST_KEY,
        label=keep("Destination folder (optional)"),
        placeholder="downloads/bindarr",
        help=keep("A shared folder path without the volume, e.g. downloads/bindarr. Only tasks in it are listed."),
    ),
)

TASK_API = "SYNO.DownloadStation.Task"

_STATES = {
    "finished": "pausedUP",
    "seeding": "uploading",
    "downloading": "downloading",
    "waiting": "queuedDL",
    "paused": "pausedDL",
    "hash_checking": "checkingDL",
    "filehosting_waiting": "queuedDL",
    "extracting": "processing",
    "finishing": "processing",
    "error": "error",
}
_DONE = {"pausedUP", "uploading"}

_SIGN_IN_ERRORS = {
    400: "No such account or wrong password.",
    401: "That account is disabled.",
    402: "That account isn't allowed to use Download Station.",
    403: "Two-step sign-in is on for that account; use one without it.",
}
_SESSION_GONE = {105, 106, 107, 119}


class DownloadStationClient:
    name = "download_station"
    label = "Download Station"
    protocol = "torrent"
    fields = FIELDS
    note = (
        keep("Bindarr reads finished downloads at /<shared folder>/<name>, so mount that share into "
        "Bindarr at the same path. Removing a download leaves its files on the NAS.")
    )

    @staticmethod
    def is_configured() -> bool:
        return bool(setting(URL_KEY) and setting(USER_KEY))

    @classmethod
    def from_config(cls) -> DownloadStationClient:
        url, user = setting(URL_KEY), setting(USER_KEY)
        if not url or not user:
            raise DownloadClientUnavailable("Download Station needs a URL and a username. Set them in Settings.")
        return cls(url, user, setting(PASS_KEY) or "", setting(DEST_KEY) or "")

    def __init__(self, url: str, username: str, password: str, destination: str = "") -> None:
        self.base_url = url.rstrip("/")
        self.username = username
        self.password = password
        self.destination = destination.strip("/")
        self._sid: str | None = None

    async def _http(self, path: str, params: dict, post: bool = False) -> dict:
        try:
            async with httpx.AsyncClient(timeout=30.0) as c:
                url = f"{self.base_url}/webapi/{path}"
                r = await (c.post(url, data=params) if post else c.get(url, params=params))
                r.raise_for_status()
                return r.json() or {}
        except httpx.HTTPError as e:
            raise http_error("Download Station", e) from None
        except ValueError:
            raise DownloadClientUnavailable("That address doesn't answer as a Synology") from None

    async def _login(self) -> str:
        data = await self._http(
            "auth.cgi",
            {
                "api": "SYNO.API.Auth",
                "version": "3",
                "method": "login",
                "account": self.username,
                "passwd": self.password,
                "session": "DownloadStation",
                "format": "sid",
            },
            post=True,
        )
        if not data.get("success"):
            code = (data.get("error") or {}).get("code")
            raise DownloadClientUnavailable(_SIGN_IN_ERRORS.get(code, f"Synology sign-in failed (code {code})."))
        self._sid = str(data["data"]["sid"])
        return self._sid

    async def _api(self, method: str, **params: Any) -> dict:
        for attempt in (1, 2):
            sid = self._sid or await self._login()
            body = {"api": TASK_API, "version": "1", "method": method, "_sid": sid, **params}
            data = await self._http("DownloadStation/task.cgi", body, post=method in ("create", "delete"))
            if data.get("success"):
                return data.get("data") or {}
            code = (data.get("error") or {}).get("code")
            if code in _SESSION_GONE and attempt == 1:
                self._sid = None
                continue
            raise DownloadClientUnavailable(f"Download Station refused {method} (code {code})")
        raise DownloadClientUnavailable("Download Station kept refusing the session")

    async def test(self) -> dict:
        data = await self._api("list")
        return {"version": "", "tasks": int(data.get("total") or 0)}

    async def _ids(self) -> set[str]:
        return {t["id"] for t in (await self._api("list")).get("tasks") or [] if t.get("id")}

    async def add(
        self, magnet_or_url: str, save_path: str | None = None, category: str | None = None
    ) -> str | None:
        before = await self._ids()
        extra = {"destination": self.destination} if self.destination else {}
        await self._api("create", uri=magnet_or_url, **extra)
        new = sorted(await self._ids() - before)
        return new[-1] if new else None

    async def list(self, category: str | None = None) -> list[DownloadJob]:
        data = await self._api("list", additional="detail,transfer")
        jobs: list[DownloadJob] = []
        for t in data.get("tasks") or []:
            detail = (t.get("additional") or {}).get("detail") or {}
            if self.destination and (detail.get("destination") or "").strip("/") != self.destination:
                continue
            jobs.append(_task_job(t))
        return jobs

    async def remove(self, client_id: str, delete_files: bool = False) -> None:
        # Task API v1 can't delete files; the download stays on the NAS.
        await self._api("delete", id=client_id, force_complete="false")


def _task_job(t: dict) -> DownloadJob:
    add = t.get("additional") or {}
    detail = add.get("detail") or {}
    transfer = add.get("transfer") or {}
    size = int(t.get("size") or 0)
    done = int(transfer.get("size_downloaded") or 0)
    status = str(t.get("status") or "").lower()
    state = _STATES.get(status, status)
    complete = state in _DONE
    dest = (detail.get("destination") or "").strip("/")
    title = t.get("title") or ""
    save_path = f"/{dest}" if dest else None
    speed = int(transfer.get("speed_download") or 0)
    return DownloadJob(
        client_id=str(t.get("id") or ""),
        name=title,
        progress=1.0 if complete else min((done / size) if size else 0.0, 1.0),
        state=state,
        content_path=f"{save_path}/{title}" if save_path and title else None,
        save_path=save_path,
        completed=complete,
        download_speed_bytes_sec=speed or None,
        size_bytes=size or None,
    )
