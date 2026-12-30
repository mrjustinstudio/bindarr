"""Remote path mappings: the download client sees its files under one path,
Bindarr under another (a client in another container, on a seedbox, or on
another machine with the folder shared). Each mapping swaps the client's
folder prefix for Bindarr's, as Sonarr and Radarr do.

Stored as JSON in `remote_path_mappings`: [{"remote": "/downloads",
"local": "/data/downloads"}, ...]. The longest matching remote folder wins;
a path no mapping matches is used as the client gave it. With no mappings
nothing changes.
"""

from __future__ import annotations

import json
from dataclasses import replace

from . import knobs

KEY = "remote_path_mappings"


def load(raw: str | None = None) -> list[dict]:
    """The saved mappings, cleaned. Bad JSON or rows are dropped."""
    if raw is None:
        raw = knobs.get_str(KEY)
    try:
        items = json.loads(raw or "[]")
    except ValueError:
        return []
    out = []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        remote = str(it.get("remote") or "").strip()
        local = str(it.get("local") or "").strip()
        if remote and local:
            out.append({"remote": remote, "local": local})
    return out


def _norm(path: str) -> str:
    p = path.replace("\\", "/")
    return p.rstrip("/") or "/"


def localize(path: str | None, mappings: list[dict] | None = None) -> str | None:
    """The client's path as Bindarr sees it."""
    if not path:
        return path
    maps = load() if mappings is None else mappings
    p = _norm(path)
    best = None
    for m in maps:
        r = _norm(m["remote"])
        # Windows paths compare without case.
        pp, rr = (p.lower(), r.lower()) if ":" in r[:3] else (p, r)
        if pp == rr or pp.startswith(rr.rstrip("/") + "/"):
            if best is None or len(r) > len(_norm(best["remote"])):
                best = m
    if best is None:
        return path
    rest = p[len(_norm(best["remote"])):].lstrip("/")
    local = best["local"]
    # A Windows folder (C:\\... or \\\\server\\share) keeps backslashes.
    sep = "\\" if (":" in local[:3] or local.startswith("\\\\")) and "/" not in local else "/"
    base = local.rstrip("/\\")
    if not rest:
        return base or local
    return base + sep + rest.replace("/", sep)


def localize_jobs(jobs: list) -> list:
    """Download jobs with content_path mapped (DownloadJob is a dataclass or
    a pydantic model; both are copied, not changed)."""
    maps = load()
    if not maps:
        return jobs
    out = []
    for j in jobs:
        new = localize(getattr(j, "content_path", None), maps)
        if new == getattr(j, "content_path", None):
            out.append(j)
        elif hasattr(j, "model_copy"):
            out.append(j.model_copy(update={"content_path": new}))
        else:
            out.append(replace(j, content_path=new))
    return out
