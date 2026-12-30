"""Kapowarr: comic runs (volumes), their issues and files.

Checked against Kapowarr 1.3.2 (pyproject.toml, branch main):
backend/internals/db.py and frontend/api.py.

Two ways in:
- Its API (address + key). Kapowarr reads the key only from the address
  (?api_key=), so safety.Web keeps it out of logs, redirects and errors.
  Only GET /api/volumes, /api/volumes/<id>, /api/rootfolder and
  /api/system/about are asked; never settings, credentials, download
  clients, indexers or /api/auth.
- A copy of Kapowarr.db. Only these tables and columns are read (ReadOnlyDb
  refuses the rest): root_folders (id, folder), volumes (id, comicvine_id,
  title, year, publisher, monitored, folder), issues (id, volume_id,
  comicvine_id, issue_number, calculated_issue_number, title, date,
  monitored), files (id, filepath, size), issues_files (file_id, issue_id).
  Never config (its API key, password hash and ComicVine key), credentials
  (logins for download sites), external_download_clients or indexer_clients.
"""

from __future__ import annotations

from pathlib import Path

from ...words import tr
from .core import MBook, MFile, MSeries, Snapshot
from .safety import ReadOnlyDb, SourceError, Web

APP = "Kapowarr"
HOLD = "kapowarr"
CHECKED = "Kapowarr 1.3.2"
DB_TABLES = {
    "root_folders": {"id", "folder"},
    "volumes": {"id", "comicvine_id", "title", "year", "publisher", "monitored", "folder"},
    "issues": {"id", "volume_id", "comicvine_id", "issue_number", "calculated_issue_number", "title", "date",
               "monitored"},
    "files": {"id", "filepath", "size"},
    "issues_files": {"file_id", "issue_id"},
}


def _series(v: dict) -> MSeries:
    cv = v.get("comicvine_id")
    return MSeries(key=f"vol:{v.get('id')}", name=(v.get("title") or "").strip(), kind="comic",
                   monitored=bool(v.get("monitored")), comicvine_id=str(cv) if cv else None,
                   publisher=v.get("publisher"), year=v.get("year"))


def _issue(s: MSeries, i: dict, files: list[dict], volume_monitored: bool) -> MBook:
    number = i.get("issue_number")
    title = f"{s.name} #{number}" + (f" - {i['title']}" if i.get("title") else "")
    try:
        pos = float(i.get("calculated_issue_number"))
    except (TypeError, ValueError):
        pos = None
    cv = i.get("comicvine_id")
    return MBook(key=f"issue:{i.get('id')}", title=title, series_key=s.key, position=pos,
                 comicvine_id=str(cv) if cv else None, date=i.get("date") or None,
                 monitored=bool(i.get("monitored")) and volume_monitored, wants={"comic"},
                 files=[MFile(path=f["filepath"], fmt="comic", size=f.get("size"),
                              quality=Path(f["filepath"]).suffix.lower().lstrip(".") or None)
                        for f in files if f.get("filepath")])


def _share_files(snap: Snapshot) -> None:
    """One file can hold several issues (a TPB, a 1-3 pack): Bindarr records it
    once, on the first of them, and says so for the rest."""
    seen: set[str] = set()
    for b in snap.books:
        keep = []
        for f in b.files:
            if f.path in seen:
                snap.left_out.append({"what": tr("File"), "name": f.path,
                                      "why": tr("This file holds several issues; Bindarr records it on the first one.")})
                continue
            seen.add(f.path)
            keep.append(f)
        b.files = keep


def from_api(address: str, key: str, progress=None, transport=None) -> Snapshot:
    web = Web(APP, address, key, key_param="api_key", transport=transport)

    def call(path: str):
        body = web.get(path)
        if not isinstance(body, dict) or "result" not in body:
            raise SourceError(tr("That address answered, but not like {app} does.", app=APP))
        if body.get("error"):
            raise SourceError(tr("{app} said no: {why}", app=APP, why=str(body["error"])[:200]))
        return body["result"]

    try:
        about = call("/api/system/about")
        version = about.get("version") if isinstance(about, dict) else None
    except SourceError:
        raise
    snap = Snapshot(app=APP, hold=HOLD, source="api", version=version)
    snap.roots = [r["folder"] for r in call("/api/rootfolder") or [] if r.get("folder")]
    volumes = call("/api/volumes") or []
    for n, v in enumerate(volumes, 1):
        detail = call(f"/api/volumes/{int(v['id'])}")
        s = _series(detail)
        snap.series.append(s)
        for i in detail.get("issues") or []:
            snap.books.append(_issue(s, i, i.get("files") or [], s.monitored))
        if progress:
            progress(n, len(volumes))
    _share_files(snap)
    return snap


def from_db(path: Path) -> Snapshot:
    db = ReadOnlyDb(path, DB_TABLES, APP)
    try:
        if not db.columns("volumes") or not db.columns("issues"):
            raise SourceError(tr("That file isn't a {app} database ({name}).", app=APP, name="Kapowarr.db"))
        snap = Snapshot(app=APP, hold=HOLD, source="file", version=None)
        snap.roots = [r["folder"] for r in db.rows("SELECT id, folder FROM root_folders") if r["folder"]]
        series = {}
        for r in db.rows("SELECT id, comicvine_id, title, year, publisher, monitored, folder FROM volumes"):
            s = _series(dict(r))
            series[r["id"]] = s
            snap.series.append(s)
        files: dict[int, list[dict]] = {}
        if db.columns("files") and db.columns("issues_files"):
            for r in db.rows("SELECT issues_files.issue_id AS issue_id, files.filepath AS filepath, files.size AS size "
                             "FROM issues_files JOIN files ON files.id = issues_files.file_id"):
                files.setdefault(r["issue_id"], []).append({"filepath": r["filepath"], "size": r["size"]})
        for r in db.rows("SELECT id, volume_id, comicvine_id, issue_number, calculated_issue_number, title, date, "
                         "monitored FROM issues ORDER BY volume_id, calculated_issue_number"):
            s = series.get(r["volume_id"])
            if s is not None:
                snap.books.append(_issue(s, dict(r), files.get(r["id"], []), s.monitored))
        _share_files(snap)
        return snap
    finally:
        db.close()
