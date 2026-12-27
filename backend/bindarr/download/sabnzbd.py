"""SABnzbd client (Usenet; API at ``<url>/api``, key in the ``apikey`` field).

Only takes NZB downloads: Bindarr fetches the NZB from the indexer (Prowlarr's
download link) and uploads it with ``mode=addfile``, so a refused download
surfaces with the indexer's reason instead of failing silently inside SABnzbd.
Jobs are identified by SABnzbd's ``nzo_id`` (there is no info hash).

The category is passed as SABnzbd's ``cat``; when that category doesn't exist
in SABnzbd the job lands in the default one ("*"), so listing keeps those too.

Not supported: share limits / seeding (nothing to seed on Usenet), save paths
(SABnzbd decides by category).

Errors never include the request address, since it carries the API key.
"""

from __future__ import annotations

import re
from typing import Any

import httpx

from .. import runtime_config
from .base import DownloadClientUnavailable, DownloadJob

MIB = 1024 * 1024
HISTORY_LIMIT = 500

_QUEUE_STATES = {
    "downloading": "downloading",
    "paused": "pausedDL",
}
# History statuses other than these two are post-processing steps
# (Queued, Verifying, Repairing, Extracting, Moving, Running, ...).
_DONE = "Completed"
_FAILED = "Failed"


def _reason(text: str) -> str:
    t = re.sub(r"<[^>]+>", " ", text or "")
    t = re.sub(r"\?\S*", "?...", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t[:300] or "no details"


def looks_like_nzb(data: bytes) -> bool:
    return b"<nzb" in data[:4096].lower()


async def fetch_nzb(url: str) -> tuple[str, bytes]:
    """GET an NZB (e.g. Prowlarr's proxied download link). Returns (filename, bytes)."""
    try:
        async with httpx.AsyncClient(timeout=90.0, follow_redirects=True) as c:
            r = await c.get(url)
    except httpx.HTTPError as e:
        raise DownloadClientUnavailable(f"Could not download the NZB: {type(e).__name__}") from None
    if r.status_code != 200:
        raise DownloadClientUnavailable(f"Download refused (HTTP {r.status_code}): {_reason(r.text)}")
    if not looks_like_nzb(r.content):
        raise DownloadClientUnavailable(f"Download was not an NZB file: {_reason(r.text)}")
    m = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)', r.headers.get("content-disposition", ""))
    name = (m.group(1).strip() if m else "") or "bindarr.nzb"
    if not name.lower().endswith(".nzb"):
        name += ".nzb"
    return name, r.content


class SABnzbdClient:
    name = "sabnzbd"
    label = "SABnzbd"
    protocol = "usenet"

    @staticmethod
    def is_configured() -> bool:
        return bool(runtime_config.get_with_fallback("sabnzbd_url"))

    @classmethod
    def from_config(cls) -> SABnzbdClient:
        url = runtime_config.get_with_fallback("sabnzbd_url")
        if not url:
            raise DownloadClientUnavailable("SABnzbd URL is required. Set it in Settings.")
        key = runtime_config.get_with_fallback("sabnzbd_api_key")
        if not key:
            raise DownloadClientUnavailable("SABnzbd API key is required. Set it in Settings.")
        return cls(url, api_key=key)

    def __init__(self, url: str, api_key: str) -> None:
        base = url.rstrip("/")
        self.api_url = base if base.endswith("/api") else f"{base}/api"
        self.api_key = api_key

    async def _call(
        self, params: dict[str, Any], files: dict | None = None
    ) -> Any:
        fields = {**params, "apikey": self.api_key, "output": "json"}
        try:
            async with httpx.AsyncClient(timeout=30.0) as c:
                if files is not None:
                    r = await c.post(self.api_url, data=fields, files=files)
                else:
                    r = await c.get(self.api_url, params=fields)
        except httpx.HTTPError as e:
            raise DownloadClientUnavailable(f"Could not reach SABnzbd: {type(e).__name__}") from None
        if r.status_code in (401, 403):
            raise DownloadClientUnavailable("SABnzbd refused the API key")
        if r.status_code != 200:
            raise DownloadClientUnavailable(f"SABnzbd returned HTTP {r.status_code}")
        try:
            data = r.json()
        except ValueError:
            raise DownloadClientUnavailable(f"SABnzbd: {_reason(r.text)}") from None
        if isinstance(data, dict) and data.get("status") is False:
            raise DownloadClientUnavailable(f"SABnzbd: {data.get('error') or 'request refused'}")
        return data

    async def test(self) -> dict:
        # mode=queue needs a valid key (mode=version doesn't), so it checks both.
        await self._call({"mode": "queue", "limit": "1"})
        data = await self._call({"mode": "version"})
        return {"version": str((data or {}).get("version") or "")}

    async def add(
        self,
        magnet_or_url: str,
        save_path: str | None = None,
        category: str | None = None,
    ) -> str | None:
        if not magnet_or_url.lower().startswith(("http://", "https://")):
            raise DownloadClientUnavailable(
                "SABnzbd only takes Usenet (NZB) downloads, not magnet links"
            )
        filename, nzb = await fetch_nzb(magnet_or_url)
        params: dict[str, Any] = {"mode": "addfile"}
        if category:
            params["cat"] = category
        data = await self._call(params, files={"name": (filename, nzb, "application/x-nzb")})
        ids = (data or {}).get("nzo_ids") or []
        if not ids:
            raise DownloadClientUnavailable("SABnzbd didn't accept the NZB")
        return str(ids[0])

    async def list(self, category: str | None = None) -> list[DownloadJob]:
        queue = await self._call({"mode": "queue"})
        history = await self._call({"mode": "history", "limit": str(HISTORY_LIMIT)})
        keep = {category, "*", "", None} if category else None
        jobs: list[DownloadJob] = []
        for slot in ((queue or {}).get("queue") or {}).get("slots") or []:
            if keep is None or slot.get("cat") in keep:
                jobs.append(_queue_job(slot))
        for slot in ((history or {}).get("history") or {}).get("slots") or []:
            if keep is None or slot.get("category") in keep:
                jobs.append(_history_job(slot))
        return jobs

    async def remove(self, client_id: str, delete_files: bool = False) -> None:
        """Deletes the job from the queue and from history (it is in one of them)."""
        flag = "1" if delete_files else "0"
        failures = 0
        for mode in ("queue", "history"):
            try:
                await self._call({"mode": mode, "name": "delete", "value": client_id, "del_files": flag})
            except DownloadClientUnavailable:
                failures += 1
        if failures == 2:
            raise DownloadClientUnavailable("SABnzbd couldn't remove the job")


def _float(v: Any) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _timeleft(v: Any) -> int | None:
    """'1:02:03' or '2:01:02:03' (days first) -> seconds."""
    parts = str(v or "").split(":")
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return None
    if len(nums) < 2:
        return None
    secs = 0
    for n, unit in zip(reversed(nums), (1, 60, 3600, 86400), strict=False):
        secs += n * unit
    return secs or None


def _queue_job(slot: dict) -> DownloadJob:
    state = _QUEUE_STATES.get(str(slot.get("status") or "").lower(), "queuedDL")
    return DownloadJob(
        client_id=str(slot.get("nzo_id") or ""),
        name=slot.get("filename") or "",
        progress=min(_float(slot.get("percentage")) / 100.0, 1.0),
        state=state,
        category=slot.get("cat") or None,
        completed=False,
        eta_seconds=_timeleft(slot.get("timeleft")) if state == "downloading" else None,
        size_bytes=int(_float(slot.get("mb")) * MIB) or None,
    )


def _history_job(slot: dict) -> DownloadJob:
    status = str(slot.get("status") or "")
    if status == _DONE:
        state = "completed"
    elif status == _FAILED:
        state = "error"
    else:
        state = "processing"
    storage = slot.get("storage") or None
    return DownloadJob(
        client_id=str(slot.get("nzo_id") or ""),
        name=slot.get("name") or "",
        progress=0.0 if state == "error" else 1.0,
        state=state,
        category=slot.get("category") or None,
        content_path=storage if state == "completed" else None,
        save_path=storage,
        completed=state == "completed",
        size_bytes=int(slot.get("bytes") or 0) or None,
    )
