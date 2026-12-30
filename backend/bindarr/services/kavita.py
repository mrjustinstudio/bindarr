"""Ask Kavita to scan the folders Bindarr just imported into,
like Sonarr/Radarr's "Connect" notifications that tell Plex or Jellyfin to rescan.

Kavita's API: POST /api/Library/scan-folder with {apiKey, folderPath}. Kavita also
accepts the key as an `x-api-key` header (newer versions); both are sent.

Kavita and Bindarr see the library under different paths (Bindarr: /library/...,
Kavita: /comics, /magazines, /manga). `kavita_path_map` holds "bindarr prefix=kavita prefix"
pairs separated by ";". Paths that map to nothing are skipped (Kavita doesn't hold
that kind of book). Errors are logged and never stop an import.
"""

from __future__ import annotations

import logging
from pathlib import PurePosixPath

import httpx

from . import knobs
from ..words import tr, tr_n

log = logging.getLogger(__name__)

DEFAULT_PATH_MAP = "/library/Comics=/comics;/library/Magazines=/magazines;/library/Manga=/manga"
TIMEOUT_SECONDS = 5.0


def parse_map(raw: str | None) -> list[tuple[str, str]]:
    pairs = []
    for part in (raw or "").split(";"):
        if "=" not in part:
            continue
        src, dst = part.split("=", 1)
        src, dst = src.strip().rstrip("/"), dst.strip().rstrip("/")
        if src and dst:
            pairs.append((src, dst))
    pairs.sort(key=lambda p: len(p[0]), reverse=True)  # longest prefix first
    return pairs


def map_path(path: str, pairs: list[tuple[str, str]]) -> str | None:
    p = str(path).replace("\\", "/")
    for src, dst in pairs:
        if p == src or p.startswith(src + "/"):
            return dst + p[len(src):]
    return None


def folders_for(paths: list[str], pairs: list[tuple[str, str]]) -> list[str]:
    """The Kavita-side folder of each imported file (a series folder), deduplicated."""
    seen: list[str] = []
    for path in paths:
        mapped = map_path(path, pairs)
        if mapped is None:
            continue
        pp = PurePosixPath(mapped)
        folder = str(pp.parent) if pp.suffix else str(pp)
        if folder not in seen:
            seen.append(folder)
    return seen


def configured() -> tuple[str, str] | None:
    url = knobs.get_str("kavita_url").strip().rstrip("/")
    key = knobs.get_str("kavita_api_key").strip()
    if not url or not key:
        return None
    return url, key


async def scan_after_import(paths: list[str]) -> int:
    """Ask Kavita to scan each folder. Returns how many requests Kavita accepted."""
    cfg = configured()
    if cfg is None or not paths:
        return 0
    url, key = cfg
    pairs = parse_map(knobs.get_str("kavita_path_map", DEFAULT_PATH_MAP) or DEFAULT_PATH_MAP)
    ok = 0
    try:
        async with httpx.AsyncClient(base_url=url, timeout=TIMEOUT_SECONDS) as c:
            for folder in folders_for(paths, pairs):
                try:
                    r = await c.post(
                        "/api/Library/scan-folder",
                        json={"apiKey": key, "folderPath": folder, "abortOnNoSeriesMatch": False},
                        headers={"x-api-key": key},
                    )
                    if r.status_code < 300:
                        ok += 1
                    else:
                        log.warning("kavita: scan of %s answered %s", folder, r.status_code)
                except httpx.HTTPError as e:
                    log.warning("kavita: scan of %s failed: %s", folder, e)
    except Exception as e:
        log.warning("kavita: scan request failed: %s", e)
    return ok


async def test() -> dict:
    """Settings page "Test": checks the URL and key without scanning anything."""
    cfg = configured()
    if cfg is None:
        return {"ok": False, "error": tr("Kavita URL and API key are both needed")}
    url, key = cfg
    try:
        async with httpx.AsyncClient(base_url=url, timeout=TIMEOUT_SECONDS) as c:
            r = await c.get("/api/Library/libraries", headers={"x-api-key": key})
            if r.status_code == 401:
                # Older Kavita: trade the key for a token first.
                r2 = await c.post("/api/Plugin/authenticate", params={"apiKey": key, "pluginName": "Bindarr"})
                if r2.status_code < 300:
                    return {"ok": True, "detail": tr("Kavita accepted the API key")}
                return {
                    "ok": False,
                    "error": tr("Kavita refused the API key ({status})", status=r2.status_code),
                }
            if r.status_code < 300:
                n = len(r.json())
                return {
                    "ok": True,
                    "detail": tr_n(n, "Kavita answered; {n} library", "Kavita answered; {n} libraries"),
                }
            return {"ok": False, "error": tr("Kavita answered {status}", status=r.status_code)}
    except Exception as e:
        return {"ok": False, "error": tr("Could not reach Kavita: {reason}", reason=str(e))}
