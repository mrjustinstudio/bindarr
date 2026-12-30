"""Mylar3: comic runs and their issues.

Checked against Mylar3 v0.8.3 (commit cdc94a4, 2025-08-17): mylar/api.py
and the tables in mylar/__init__.py dbcheck().

Two ways in:
- Its API (address + key). Mylar reads the key only from the address
  (?apikey=), so safety.Web keeps it out of logs, redirects and errors. The
  API gives no file paths, so files only come with the database copy.
- A copy of mylar.db. Only these tables and columns are read (ReadOnlyDb
  refuses the rest): comics (ComicID, ComicName, ComicYear, Status,
  ComicPublisher, ComicLocation), issues and annuals (IssueID, ComicID,
  Issue_Number, IssueName, IssueDate, ReleaseDate, Status, Location,
  ComicSize, plus annuals.Deleted), storyarcs (StoryArcID, StoryArc,
  ReadingOrder, ComicName, IssueNumber, IssueID, IssueDate). Mylar keeps its
  keys in config.ini, which Bindarr never asks for; rssdb, ddl_info and
  snatched (links with passkeys, download history) are never read.

Story arcs aren't brought (the owner's choice): the CSV of what didn't come
across lists each arc with its issues in reading order.
"""

from __future__ import annotations

import os
from pathlib import Path

from ...words import tr
from .core import MBook, MFile, MSeries, Snapshot
from .safety import ReadOnlyDb, SourceError, Web

APP = "Mylar3"
HOLD = "mylar"
CHECKED = "Mylar3 v0.8.3"
DB_TABLES = {
    "comics": {"ComicID", "ComicName", "ComicYear", "Status", "ComicPublisher", "ComicLocation"},
    "issues": {"IssueID", "ComicID", "Issue_Number", "IssueName", "IssueDate", "ReleaseDate", "Status",
               "Location", "ComicSize"},
    "annuals": {"IssueID", "ComicID", "Issue_Number", "IssueName", "IssueDate", "ReleaseDate", "Status",
                "Location", "ComicSize", "Deleted"},
    "storyarcs": {"StoryArcID", "StoryArc", "ReadingOrder", "ComicName", "IssueNumber", "IssueID", "IssueDate"},
}
HAVE = {"Downloaded", "Archived"}
MONITORED = {"Wanted", "Snatched", "Failed"}


def _num(text) -> float | None:
    try:
        return float(str(text).strip().lstrip("#"))
    except (TypeError, ValueError):
        return None


def _year(v) -> int | None:
    try:
        return int(str(v)[:4])
    except (TypeError, ValueError):
        return None


def _cv(comic_id) -> str | None:
    s = str(comic_id or "").strip()
    return s if s.isdigit() else None  # old Grand Comics Database ids start with G


def _series(cid, name, year, status, publisher) -> MSeries:
    return MSeries(key=f"comic:{cid}", name=(name or "").strip(), kind="comic",
                   monitored=status in ("Active", "Loading"), comicvine_id=_cv(cid),
                   publisher=publisher, year=_year(year))


def _issue(series_key, comic_name, iid, number, name, issue_date, release, status, annual=False) -> MBook:
    num = _num(number)
    title = f"{comic_name} #{number}" + (f" - {name}" if name else "")
    if annual:
        title = f"{comic_name} Annual #{number}" + (f" - {name}" if name else "")
    date = release if release and release != "0000-00-00" else issue_date
    return MBook(key=f"issue:{iid}", title=title, series_key=series_key,
                 position=None if annual else num, comicvine_id=_cv(iid) if not annual else None,
                 date=date if date and date != "0000-00-00" else None,
                 monitored=status in MONITORED, wants={"comic"})


def from_api(address: str, key: str, progress=None, transport=None) -> Snapshot:
    web = Web(APP, address, key, key_param="apikey", transport=transport)

    def call(cmd: str, **params):
        body = web.get("/api", cmd=cmd, **params)
        if isinstance(body, dict) and body.get("success") is False:
            raise SourceError(tr("{app} said no: {why}", app=APP,
                                 why=str((body.get("error") or {}).get("message") or "?")[:200]))
        return body.get("data") if isinstance(body, dict) and "data" in body else body

    version = None
    try:
        v = call("getVersion")
        version = (v or {}).get("current_version") if isinstance(v, dict) else None
    except SourceError:
        raise
    index = call("getIndex")
    if not isinstance(index, list):
        raise SourceError(tr("That address answered, but not like {app} does.", app=APP))
    snap = Snapshot(app=APP, hold=HOLD, source="api", version=version)
    for n, c in enumerate(index, 1):
        s = _series(c.get("id"), c.get("name"), c.get("year"), c.get("status"), c.get("publisher"))
        snap.series.append(s)
        detail = call("getComic", id=c.get("id")) or {}
        for i in detail.get("issues") or []:
            snap.books.append(_issue(s.key, s.name, i.get("id"), i.get("number"), i.get("name"),
                                     i.get("issueDate"), i.get("releaseDate"), i.get("status")))
        for i in detail.get("annuals") or []:
            snap.books.append(_issue(s.key, s.name, i.get("id"), i.get("number"), i.get("name"),
                                     i.get("issueDate"), i.get("releaseDate"), i.get("status"), annual=True))
        if progress:
            progress(n, len(index))
    if any(b.monitored is False for b in snap.books):
        pass
    snap.left_out.append({"what": tr("Files"), "name": APP,
                          "why": tr("Mylar3's API doesn't give file paths. To bring the files too, use a copy of mylar.db.")})
    return snap


def from_db(path: Path) -> Snapshot:
    db = ReadOnlyDb(path, DB_TABLES, APP)
    try:
        if not db.columns("comics") or not db.columns("issues"):
            raise SourceError(tr("That file isn't a {app} database ({name}).", app=APP, name="mylar.db"))
        snap = Snapshot(app=APP, hold=HOLD, source="file", version=None)
        where: dict[str, str] = {}
        names: dict[str, str] = {}
        for r in db.rows("SELECT ComicID, ComicName, ComicYear, Status, ComicPublisher, ComicLocation FROM comics"):
            s = _series(r["ComicID"], r["ComicName"], r["ComicYear"], r["Status"], r["ComicPublisher"])
            snap.series.append(s)
            where[str(r["ComicID"])] = r["ComicLocation"] or ""
            names[str(r["ComicID"])] = s.name
        roots = {str(Path(p).parent) for p in where.values() if p}
        snap.roots = sorted(roots)

        def add(rows, annual: bool) -> None:
            for r in rows:
                cid = str(r["ComicID"])
                if cid not in names:
                    continue
                b = _issue(f"comic:{cid}", names[cid], r["IssueID"], r["Issue_Number"], r["IssueName"],
                           r["IssueDate"], r["ReleaseDate"], r["Status"], annual=annual)
                if r["Status"] in HAVE and r["Location"] and where.get(cid):
                    loc = str(r["Location"])
                    if os.path.basename(loc.replace("\\", "/")) != loc:
                        snap.left_out.append({"what": tr("File"), "name": loc,
                                              "why": tr("Its name in the database has folders in it, so it wasn't opened.")})
                    else:
                        size = int(r["ComicSize"]) if str(r["ComicSize"] or "").isdigit() else None
                        ext = Path(loc).suffix.lower().lstrip(".") or None
                        b.files.append(MFile(path=os.path.join(where[cid], loc), fmt="comic", size=size, quality=ext))
                snap.books.append(b)

        add(db.rows("SELECT IssueID, ComicID, Issue_Number, IssueName, IssueDate, ReleaseDate, Status, Location, "
                    "ComicSize FROM issues"), annual=False)
        if db.columns("annuals"):
            deleted = "Deleted" in db.columns("annuals")
            add(db.rows("SELECT IssueID, ComicID, Issue_Number, IssueName, IssueDate, ReleaseDate, Status, Location, "
                        "ComicSize FROM annuals" + (" WHERE NOT COALESCE(Deleted, 0)" if deleted else "")), annual=True)
        if db.columns("storyarcs"):
            for r in db.rows("SELECT StoryArcID, StoryArc, ReadingOrder, ComicName, IssueNumber, IssueID, IssueDate "
                             "FROM storyarcs ORDER BY StoryArc, ReadingOrder"):
                snap.extra_csv.append({"what": tr("Story arc"), "name": f"{r['StoryArc']} {r['ReadingOrder'] or ''}".strip(),
                                       "why": tr("Not brought (story arcs): {comic} #{number}",
                                                 comic=r["ComicName"] or "?", number=r["IssueNumber"] or "?")})
        return snap
    finally:
        db.close()
