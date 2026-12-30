"""NZBGet client (Usenet; JSON-RPC at ``<url>/jsonrpc``, HTTP basic auth).

The user name and password are NZBGet's ``ControlUsername`` /
``ControlPassword``. Bindarr fetches the NZB itself (like SABnzbd, see
``sabnzbd.fetch_nzb``) and uploads it base64-encoded with ``append``, so an
indexer's refusal surfaces with its reason. ``append`` returns the NZBID,
which stands in for the info hash, as SABnzbd's ``nzo_id`` does.

Ported from Arcadarr's NZBGet client. Not supported: seeding (nothing to seed
on Usenet), save paths (NZBGet decides by category).
"""

from __future__ import annotations

import base64
import itertools
from typing import Any

import httpx

from .base import DownloadClientUnavailable, DownloadJob, SettingField, http_error, setting
from .sabnzbd import fetch_nzb
from ..words import keep

URL_KEY = "nzbget_url"
USER_KEY = "nzbget_username"
PASS_KEY = "nzbget_password"

FIELDS = (
    SettingField(key=URL_KEY, label=keep("NZBGet URL"), placeholder="http://localhost:6789"),
    SettingField(key=USER_KEY, label=keep("Username"), placeholder="nzbget"),
    SettingField(
        key=PASS_KEY,
        label=keep("Password"),
        secret=True,
        help=keep("NZBGet → Settings → Security → ControlUsername / ControlPassword."),
    ),
)

MIB = 1024 * 1024


class NZBGetClient:
    name = "nzbget"
    label = "NZBGet"
    protocol = "usenet"
    fields = FIELDS
    note = keep("Add a \u201cbindarr\u201d category in NZBGet to keep its downloads apart.")

    @staticmethod
    def is_configured() -> bool:
        return bool(setting(URL_KEY))

    @classmethod
    def from_config(cls) -> NZBGetClient:
        url = setting(URL_KEY)
        if not url:
            raise DownloadClientUnavailable("NZBGet URL is required. Set it in Settings.")
        return cls(url, setting(USER_KEY) or "", setting(PASS_KEY) or "")

    def __init__(self, url: str, username: str = "", password: str = "") -> None:
        base = url.rstrip("/")
        self.url = base if base.endswith("/jsonrpc") else f"{base}/jsonrpc"
        self.username = username
        self.password = password
        self._ids = itertools.count(1)

    async def _call(self, method: str, *params: Any) -> Any:
        auth = (self.username, self.password) if self.username or self.password else None
        body = {"jsonrpc": "2.0", "id": next(self._ids), "method": method, "params": list(params)}
        try:
            async with httpx.AsyncClient(timeout=30.0, auth=auth) as c:
                r = await c.post(self.url, json=body)
                r.raise_for_status()
                data = r.json() or {}
        except httpx.HTTPError as e:
            raise http_error("NZBGet", e) from None
        except ValueError:
            raise DownloadClientUnavailable("NZBGet sent an answer that isn't JSON") from None
        err = data.get("error")
        if err:
            msg = err.get("message") if isinstance(err, dict) else err
            raise DownloadClientUnavailable(f"NZBGet: {msg or 'request refused'}")
        return data.get("result")

    async def test(self) -> dict:
        return {"version": str(await self._call("version") or "")}

    async def add(
        self, magnet_or_url: str, save_path: str | None = None, category: str | None = None
    ) -> str | None:
        if not magnet_or_url.lower().startswith(("http://", "https://")):
            raise DownloadClientUnavailable("NZBGet only takes Usenet (NZB) downloads, not magnet links")
        filename, nzb = await fetch_nzb(magnet_or_url)
        # append(NZBFilename, Content, Category, Priority, AddToTop, AddPaused,
        #        DupeKey, DupeScore, DupeMode, PPParameters)
        nzb_id = await self._call(
            "append",
            filename,
            base64.b64encode(nzb).decode("ascii"),
            category or "",
            0,
            False,
            False,
            "",
            0,
            "SCORE",
            [],
        )
        try:
            ok = int(nzb_id) > 0
        except (TypeError, ValueError):
            ok = False
        if not ok:
            raise DownloadClientUnavailable("NZBGet didn't accept the NZB")
        return str(nzb_id)

    async def list(self, category: str | None = None) -> list[DownloadJob]:
        jobs: list[DownloadJob] = []
        for g in await self._call("listgroups", 0) or []:
            if category is None or (g.get("Category") or "") in (category, ""):
                jobs.append(_group_job(g))
        for h in await self._call("history", False) or []:
            if (h.get("Kind") or "NZB") != "NZB":
                continue
            if category is None or (h.get("Category") or "") in (category, ""):
                jobs.append(_history_job(h))
        return jobs

    async def remove(self, client_id: str, delete_files: bool = False) -> None:
        ids = [int(client_id)]
        queued = {str(g.get("NZBID")) for g in await self._call("listgroups", 0) or []}
        if client_id in queued:
            command = "GroupFinalDelete" if delete_files else "GroupDelete"
        else:
            command = "HistoryFinalDelete" if delete_files else "HistoryDelete"
        if not await self._call("editqueue", command, "", ids):
            raise DownloadClientUnavailable("NZBGet couldn't remove the download")


def _mb(v: Any) -> int:
    try:
        return int(float(v) * MIB)
    except (TypeError, ValueError):
        return 0


def _group_job(g: dict) -> DownloadJob:
    total = _mb(g.get("FileSizeMB"))
    left = _mb(g.get("RemainingSizeMB"))
    status = str(g.get("Status") or "").upper()
    if status.startswith("PAUSED"):
        state = "pausedDL"
    elif status == "QUEUED":
        state = "queuedDL"
    elif status in ("DOWNLOADING", "FETCHING"):
        state = "downloading"
    else:  # PP_QUEUED, LOADING_PARS, VERIFYING_SOURCES, REPAIRING, UNPACKING, MOVING, ...
        state = "processing"
    return DownloadJob(
        client_id=str(g.get("NZBID")),
        name=g.get("NZBName") or "",
        progress=min(((total - left) / total) if total else 0.0, 1.0),
        state=state,
        category=g.get("Category") or None,
        save_path=g.get("DestDir") or None,
        completed=False,
        size_bytes=total or None,
    )


def _history_job(h: dict) -> DownloadJob:
    status = str(h.get("Status") or "").upper()
    ok = status.startswith("SUCCESS")
    failed = status.startswith(("FAILURE", "DELETED", "WARNING"))
    state = "completed" if ok else ("error" if failed else "processing")
    path = h.get("FinalDir") or h.get("DestDir") or None
    return DownloadJob(
        client_id=str(h.get("NZBID")),
        name=h.get("Name") or h.get("NZBName") or "",
        progress=0.0 if failed else 1.0,
        state=state,
        category=h.get("Category") or None,
        content_path=path if ok else None,
        save_path=path,
        completed=ok,
        size_bytes=_mb(h.get("FileSizeMB")) or None,
    )
