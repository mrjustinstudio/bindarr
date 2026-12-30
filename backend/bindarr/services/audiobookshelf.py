"""Ask Audiobookshelf to rescan after an import, like Radarr's "Connect" to
Plex or Jellyfin. Optional: nothing happens until a URL and API key are set.

Audiobookshelf's API: ``GET /api/libraries`` lists the libraries with their
folders, ``POST /api/libraries/<id>/scan`` scans one. Both take the API key
(Settings → API Keys, or a user's token) as ``Authorization: Bearer``.

Bindarr scans only the libraries whose folders hold an imported file. When
Audiobookshelf sees the library under another path, ``audiobookshelf_path_map``
holds "bindarr prefix=Audiobookshelf prefix" pairs separated by ";" (the same
format as Kavita's); with no map the paths are taken as they are. Errors are
logged and never stop an import.
"""

from __future__ import annotations

import logging

import httpx

from . import knobs
from .kavita import map_path, parse_map
from ..words import tr, tr_n

log = logging.getLogger(__name__)

TIMEOUT_SECONDS = 10.0


def configured() -> tuple[str, str] | None:
    url = knobs.get_str("audiobookshelf_url").strip().rstrip("/")
    key = knobs.get_str("audiobookshelf_api_key").strip()
    if not url or not key:
        return None
    return url, key


def _mapped(paths: list[str]) -> list[str]:
    pairs = parse_map(knobs.get_str("audiobookshelf_path_map"))
    out = []
    for p in paths:
        p = str(p).replace("\\", "/")
        if pairs:
            m = map_path(p, pairs)
            if m is not None:
                out.append(m)
        else:
            out.append(p)
    return out


def libraries_for(paths: list[str], libraries: list[dict]) -> list[str]:
    """Ids of the libraries with a folder that holds one of ``paths`` (pure)."""
    ids: list[str] = []
    for lib in libraries:
        for folder in lib.get("folders") or []:
            root = str(folder.get("fullPath") or "").replace("\\", "/").rstrip("/")
            if root and any(p == root or p.startswith(root + "/") for p in paths):
                if lib.get("id") and lib["id"] not in ids:
                    ids.append(lib["id"])
                break
    return ids


async def _libraries(c: httpx.AsyncClient) -> list[dict]:
    r = await c.get("/api/libraries")
    r.raise_for_status()
    data = r.json()
    libs = data.get("libraries") if isinstance(data, dict) else data
    return libs if isinstance(libs, list) else []


async def scan_after_import(paths: list[str]) -> int:
    """Scan each library that holds a new file. Returns how many scans started."""
    cfg = configured()
    if cfg is None or not paths:
        return 0
    url, key = cfg
    mapped = _mapped(paths)
    if not mapped:
        return 0
    ok = 0
    try:
        async with httpx.AsyncClient(
            base_url=url, timeout=TIMEOUT_SECONDS, headers={"Authorization": f"Bearer {key}"}
        ) as c:
            for lib_id in libraries_for(mapped, await _libraries(c)):
                r = await c.post(f"/api/libraries/{lib_id}/scan")
                if r.status_code < 300:
                    ok += 1
                else:
                    log.warning("audiobookshelf: scan of library %s answered %s", lib_id, r.status_code)
    except Exception as e:  # noqa: BLE001 - a rescan must never stop an import
        log.warning("audiobookshelf: scan request failed: %s", type(e).__name__)
    return ok


async def test() -> dict:
    """Settings page "Test": checks the URL and key without scanning anything."""
    cfg = configured()
    if cfg is None:
        return {"ok": False, "error": tr("Audiobookshelf URL and API key are both needed")}
    url, key = cfg
    try:
        async with httpx.AsyncClient(
            base_url=url, timeout=TIMEOUT_SECONDS, headers={"Authorization": f"Bearer {key}"}
        ) as c:
            libs = await _libraries(c)
    except httpx.HTTPStatusError as e:
        code = e.response.status_code
        if code in (401, 403):
            return {"ok": False, "error": tr("Audiobookshelf refused the API key ({status})", status=code)}
        return {"ok": False, "error": tr("Audiobookshelf answered {status}", status=code)}
    except Exception as e:  # noqa: BLE001
        return {
            "ok": False,
            "error": tr("Could not reach Audiobookshelf ({reason})", reason=type(e).__name__),
        }
    names = ", ".join(str(lib.get("name")) for lib in libs[:5])
    n = len(libs)
    if names:
        detail = tr_n(
            n,
            "Audiobookshelf answered; {n} library: {names}",
            "Audiobookshelf answered; {n} libraries: {names}",
            names=names,
        )
    else:
        detail = tr_n(n, "Audiobookshelf answered; {n} library", "Audiobookshelf answered; {n} libraries")
    return {"ok": True, "detail": detail}
