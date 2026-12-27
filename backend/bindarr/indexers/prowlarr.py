"""Prowlarr indexer client.

Construction: prefer `ProwlarrIndexer.from_config()` so callers don't need to
know whether the URL/key came from the Settings UI (DB) or env vars. If the
required config isn't present, `ProwlarrUnavailable` is raised — callers must
handle that explicitly (Bindarr must remain useful with no Prowlarr).
"""

from __future__ import annotations

import httpx
from pydantic import BaseModel, Field

from .. import runtime_config


class ProwlarrUnavailable(RuntimeError):
    pass


# A Prowlarr search waits for its slowest indexer; some public ones take
# 15-30 s. Settings > Connections > Prowlarr can change it.
DEFAULT_TIMEOUT_SECONDS = 60
MIN_TIMEOUT_SECONDS = 10
MAX_TIMEOUT_SECONDS = 300
TIMEOUT_KEY = "prowlarr_timeout_seconds"
# Comma-separated Prowlarr indexer ids to search; unset or empty means all.
INDEXER_IDS_KEY = "prowlarr_indexer_ids"


def configured_timeout() -> float:
    try:
        value = int(runtime_config.get(TIMEOUT_KEY) or DEFAULT_TIMEOUT_SECONDS)
    except (TypeError, ValueError):
        value = DEFAULT_TIMEOUT_SECONDS
    return float(min(max(value, MIN_TIMEOUT_SECONDS), MAX_TIMEOUT_SECONDS))


def parse_indexer_ids(raw: str | None) -> list[int]:
    ids: list[int] = []
    for part in (raw or "").split(","):
        part = part.strip()
        if part.isdigit() and int(part) not in ids:
            ids.append(int(part))
    return ids


def configured_indexer_ids() -> list[int]:
    try:
        return parse_indexer_ids(runtime_config.get(INDEXER_IDS_KEY))
    except Exception:
        return []


class Release(BaseModel):
    guid: str
    title: str
    indexer: str
    protocol: str  # "torrent" | "usenet"
    size_bytes: int = 0
    seeders: int | None = None
    leechers: int | None = None
    publish_date: str | None = None
    download_url: str | None = None
    magnet_url: str | None = None
    info_hash: str | None = None
    categories: list[int] = Field(default_factory=list)


class ProwlarrIndexer:
    name = "prowlarr"

    @classmethod
    def from_config(cls) -> ProwlarrIndexer:
        url = runtime_config.get_with_fallback("prowlarr_url")
        api_key = runtime_config.get_with_fallback("prowlarr_api_key")
        if not url or not api_key:
            raise ProwlarrUnavailable(
                "Prowlarr URL and API key are required. Set them in Settings."
            )
        return cls(
            url,
            api_key,
            timeout=configured_timeout(),
            indexer_ids=configured_indexer_ids(),
        )

    def __init__(
        self,
        url: str,
        api_key: str,
        *,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        indexer_ids: list[int] | None = None,
    ) -> None:
        self.base_url = url.rstrip("/")
        self.headers = {"X-Api-Key": api_key}
        self.timeout = timeout
        self.indexer_ids = list(indexer_ids or [])

    def _client(self, timeout: float | None = None) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.base_url,
            headers=self.headers,
            timeout=timeout if timeout is not None else self.timeout,
        )

    async def test(self) -> dict:
        async with self._client() as c:
            r = await c.get("/api/v1/system/status")
            r.raise_for_status()
            payload = r.json()
        return {"version": payload.get("version"), "app_name": payload.get("appName")}

    async def list_indexers(self) -> list[dict]:
        """Prowlarr's indexers, for choosing which ones Bindarr searches."""
        async with self._client(timeout=20.0) as c:
            r = await c.get("/api/v1/indexer")
            r.raise_for_status()
            data = r.json()
        out = []
        for item in data if isinstance(data, list) else []:
            if not isinstance(item, dict) or not isinstance(item.get("id"), int):
                continue
            out.append({
                "id": item["id"],
                "name": str(item.get("name") or f"Indexer {item['id']}"),
                "protocol": item.get("protocol") or "torrent",
                "privacy": item.get("privacy"),
                "enabled": bool(item.get("enable", True)),
            })
        return sorted(out, key=lambda i: i["name"].lower())

    async def search(self, query: str, categories: list[int] | None = None) -> list[Release]:
        params: list[tuple[str, str]] = [("query", query)]
        if categories:
            params.extend(("categories", str(c)) for c in categories)
        # Only the chosen indexers (none chosen: Prowlarr searches them all).
        params.extend(("indexerIds", str(i)) for i in self.indexer_ids)
        async with self._client() as c:
            r = await c.get("/api/v1/search", params=params)
            r.raise_for_status()
            data = r.json()
        return [_to_release(item) for item in data]


def _to_release(item: dict) -> Release:
    return Release(
        guid=str(item.get("guid") or item.get("infoHash") or item.get("title", "")),
        title=item.get("title", ""),
        indexer=item.get("indexer", "unknown"),
        protocol=item.get("protocol", "torrent"),
        size_bytes=int(item.get("size") or 0),
        seeders=item.get("seeders"),
        leechers=item.get("leechers") if item.get("leechers") is not None else item.get("peers"),
        publish_date=item.get("publishDate"),
        download_url=item.get("downloadUrl"),
        magnet_url=item.get("magnetUrl"),
        info_hash=item.get("infoHash"),
        categories=[c for c in (item.get("categories") or []) if isinstance(c, int)],
    )
