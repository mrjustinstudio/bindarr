"""qBittorrent Web API client.

Construction: prefer `QBittorrentClient.from_config()` so callers don't need to
know whether config came from the Settings UI (DB) or env vars. Auth is the
cookie-based /api/v2/auth/login flow; some installs run with auth disabled,
in which case we skip the login step.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx

from .. import runtime_config
from .base import DownloadClientUnavailable, DownloadJob
from .torrentfile import looks_like_torrent, torrent_info_hash


__all__ = ["DownloadClientUnavailable", "QBittorrentClient", "fetch_torrent"]


def _reason(text: str) -> str:
    """Short, single-line reason from an error page (no query strings)."""
    import re

    t = re.sub(r"(?is)<(style|script)\b.*?</\1>", " ", text or "")
    t = re.sub(r"<[^>]+>", " ", t)
    t = re.sub(r"\?\S*", "?...", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t[:300] or "no details"


def _magnet_btih(uri: str) -> str | None:
    """Info hash from a magnet link (hex or base32 btih), else None."""
    import base64
    import re

    m = re.search(r"xt=urn:btih:([0-9A-Za-z]+)", uri or "")
    if not m:
        return None
    v = m.group(1)
    if len(v) == 40:
        return v.lower()
    if len(v) == 32:
        try:
            return base64.b32decode(v.upper()).hex()
        except Exception:
            return None
    return None


async def fetch_torrent(url: str) -> tuple[str, bytes | str]:
    """Download a .torrent file for qBittorrent.

    GET a .torrent URL (e.g. Prowlarr's proxied download link). Returns
    ("torrent", bytes), or ("magnet", uri) when the indexer redirects to a
    magnet link. Raises DownloadClientUnavailable with the indexer's own
    reason when the download is refused or is not a torrent file."""
    async with httpx.AsyncClient(timeout=90.0, follow_redirects=False) as c:
        for _ in range(6):
            r = await c.get(url)
            if r.is_redirect:
                loc = r.headers.get("location", "")
                if loc.lower().startswith("magnet:"):
                    return "magnet", loc
                url = str(r.next_request.url) if r.next_request is not None else loc
                continue
            if r.status_code != 200:
                raise DownloadClientUnavailable(
                    f"Download refused (HTTP {r.status_code}): {_reason(r.text)}"
                )
            if not looks_like_torrent(r.content):
                raise DownloadClientUnavailable(
                    f"Download was not a torrent file: {_reason(r.text)}"
                )
            return "torrent", r.content
    raise DownloadClientUnavailable("Download redirected too many times")


class QBittorrentClient:
    name = "qbittorrent"
    label = "qBittorrent"
    protocol = "torrent"

    @staticmethod
    def is_configured() -> bool:
        return bool(runtime_config.get_with_fallback("qbittorrent_url"))

    @classmethod
    def from_config(cls) -> QBittorrentClient:
        url = runtime_config.get_with_fallback("qbittorrent_url")
        if not url:
            raise DownloadClientUnavailable(
                "qBittorrent URL is required. Set it in Settings."
            )
        return cls(
            url,
            username=runtime_config.get_with_fallback("qbittorrent_username"),
            password=runtime_config.get_with_fallback("qbittorrent_password"),
        )

    def __init__(self, url: str, username: str | None = None, password: str | None = None) -> None:
        self.base_url = url.rstrip("/")
        self.username = username
        self.password = password

    @asynccontextmanager
    async def _session(self) -> AsyncIterator[httpx.AsyncClient]:
        async with httpx.AsyncClient(base_url=self.base_url, timeout=20.0) as client:
            if self.username:
                r = await client.post(
                    "/api/v2/auth/login",
                    data={"username": self.username, "password": self.password or ""},
                    headers={"Referer": self.base_url},
                )
                if r.status_code != 200 or r.text.strip() != "Ok.":
                    raise DownloadClientUnavailable("qBittorrent authentication failed")
            yield client

    async def test(self) -> dict:
        async with self._session() as c:
            r = await c.get("/api/v2/app/version")
            r.raise_for_status()
            return {"version": r.text.strip().lstrip("v")}

    async def add(
        self,
        magnet_or_url: str,
        save_path: str | None = None,
        category: str | None = None,
    ) -> str | None:
        """Add a torrent and resolve its info_hash.

        Returns the info_hash of the newly-added torrent, or None when
        we couldn't determine it (rare race or upstream weirdness). The
        old return value (echoing the input URL) was unused by callers,
        so the change is safe.

        Resolution strategy: snapshot the category before adding, post
        the URL, list afterwards, take the diff. Works uniformly for
        magnet links, .torrent URLs, and .nzb-style URLs without
        special-casing — the host figures out what kind of source it
        accepted, we just observe what it ended up with.
        """
        # Download .torrent URLs here instead of handing the URL to
        # qBittorrent. qBittorrent fetches URLs in the background, so the
        # snapshot/diff below usually ran before the torrent existed (info_hash
        # None, so the watcher never imported it), and a refused download (a
        # tracker's VIP-only release, HTTP 406) was lost silently. Now the hash comes from the file
        # itself and a refusal raises with the indexer's reason.
        if magnet_or_url.lower().startswith(("http://", "https://")):
            kind, payload = await fetch_torrent(magnet_or_url)
            if kind == "magnet":
                magnet_or_url = str(payload)
            else:
                return await self._add_torrent_file(
                    bytes(payload), save_path=save_path, category=category
                )
        magnet_hash = _magnet_btih(magnet_or_url)
        data: dict[str, str] = {"urls": magnet_or_url}
        if save_path:
            data["savepath"] = save_path
        if category:
            data["category"] = category

        async with self._session() as c:
            # Snapshot existing hashes in the target category so we can
            # diff after add. Skipped when no category is set — we'd
            # have nothing to scope the diff against and might capture
            # an unrelated concurrent add.
            known: set[str] = set()
            if category:
                params = {"category": category}
                r = await c.get("/api/v2/torrents/info", params=params)
                if r.status_code == 200:
                    known = {str(t.get("hash", "")).lower() for t in r.json()}

            r = await c.post("/api/v2/torrents/add", data=data)
            r.raise_for_status()
            # qBittorrent returns "Ok." on success or a non-200 / "Fails." otherwise.
            if r.text.strip().lower() == "fails.":
                raise DownloadClientUnavailable("qBittorrent rejected the torrent")

            if category:
                r = await c.get("/api/v2/torrents/info", params={"category": category})
                if r.status_code == 200:
                    new_hashes = {
                        str(t.get("hash", "")).lower() for t in r.json()
                    } - known
                    # One new hash → the operator's add. Anything else
                    # (zero, multiple) is ambiguous; leave it None and
                    # let the watcher fall back to manual import or
                    # whatever the operator chooses.
                    if len(new_hashes) == 1:
                        return next(iter(new_hashes))
        return magnet_hash  # was None

    async def _add_torrent_file(
        self,
        torrent: bytes,
        save_path: str | None = None,
        category: str | None = None,
    ) -> str:
        """Upload .torrent bytes, return its hash."""
        info_hash = torrent_info_hash(torrent)
        form: dict[str, str] = {}
        if save_path:
            form["savepath"] = save_path
        if category:
            form["category"] = category
        async with self._session() as c:
            r = await c.post(
                "/api/v2/torrents/add",
                data=form,
                files={"torrents": (f"{info_hash}.torrent", torrent, "application/x-bittorrent")},
            )
            r.raise_for_status()
            if r.text.strip().lower() == "fails.":
                # Already in qBittorrent counts as added; anything else is a refusal.
                r2 = await c.get("/api/v2/torrents/info", params={"hashes": info_hash})
                if r2.status_code == 200 and r2.json():
                    return info_hash
                raise DownloadClientUnavailable("qBittorrent rejected the torrent file")
        return info_hash

    async def list(self, category: str | None = None) -> list[DownloadJob]:
        params = {"category": category} if category else None
        async with self._session() as c:
            r = await c.get("/api/v2/torrents/info", params=params)
            r.raise_for_status()
            return [_to_job(t) for t in r.json()]

    async def remove(self, client_id: str, delete_files: bool = False) -> None:
        async with self._session() as c:
            await c.post(
                "/api/v2/torrents/delete",
                data={"hashes": client_id, "deleteFiles": str(delete_files).lower()},
            )

    async def set_share_limits(
        self,
        client_id: str,
        ratio_limit: float,
        seeding_time_minutes: int,
        inactive_seeding_time_minutes: int = -2,
    ) -> None:
        """Per-torrent seeding goal, like Sonarr/Radarr's
        per-indexer "seed ratio / seed time". qBittorrent values: -2 = use the
        global limit, -1 = no limit. qBittorrent 4.6+ wants all three fields."""
        async with self._session() as c:
            r = await c.post(
                "/api/v2/torrents/setShareLimits",
                data={
                    "hashes": client_id,
                    "ratioLimit": str(ratio_limit),
                    "seedingTimeLimit": str(int(seeding_time_minutes)),
                    "inactiveSeedingTimeLimit": str(int(inactive_seeding_time_minutes)),
                },
            )
            r.raise_for_status()


# qBittorrent state strings that mean "download is finished" (still seeding,
# paused after finish, etc.). See qBittorrent Web API docs.
COMPLETED_STATES = {
    "uploading",
    "stalledUP",
    "pausedUP",
    "stoppedUP",  # qBittorrent 5 name for pausedUP
    "queuedUP",
    "checkingUP",
    "forcedUP",
}


def _to_job(t: dict) -> DownloadJob:
    state = t.get("state", "")
    # qBittorrent ships eta=8640000 as "unknown / not applicable"
    # (e.g. completed torrents, paused). Map that sentinel to None
    # so consumers can render "—" rather than "100 days remaining."
    raw_eta = t.get("eta")
    eta = None
    if isinstance(raw_eta, int) and 0 <= raw_eta < 8_640_000:
        eta = raw_eta
    raw_speed = t.get("dlspeed")
    speed = int(raw_speed) if isinstance(raw_speed, (int, float)) and raw_speed > 0 else None
    return DownloadJob(
        client_id=str(t.get("hash", "")).lower(),
        name=t.get("name", ""),
        progress=float(t.get("progress", 0.0)),
        state=state,
        category=t.get("category") or None,
        content_path=t.get("content_path"),
        save_path=t.get("save_path"),
        completed=state in COMPLETED_STATES,
        download_speed_bytes_sec=speed,
        eta_seconds=eta,
        size_bytes=int(t.get("size") or 0) or None,
        ratio_limit=_num(t.get("ratio_limit"), float),
        seeding_time_limit=_num(t.get("seeding_time_limit"), int),
        seeding_time_seconds=_num(t.get("seeding_time"), int),
    )


def _num(value, kind):
    """Tolerant number parse for optional qBittorrent fields."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        return kind(value)
    except (TypeError, ValueError):
        return None
