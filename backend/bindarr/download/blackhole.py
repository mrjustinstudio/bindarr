"""Torrent Blackhole and Usenet Blackhole "clients".

For download programs Bindarr can't talk to: Bindarr writes each release into
a watch folder the program picks up (``.torrent`` or ``.magnet`` for
torrents, ``.nzb`` for Usenet), then waits for the finished download to
appear in a completed folder under the same name, as Sonarr's and Radarr's
blackhole clients do.

What was sent is remembered in ``<data dir>/blackhole/<client>.json``
(id -> name), so the queue watcher can match a finished download to its
grab. A download counts as finished once its file or folder exists and
hasn't changed for ``SETTLE_SECONDS``; until then it's "queuedDL", which
download care never counts as stalled (the program may take its time).
Ported from Arcadarr's blackhole clients.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import os
import time
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from .base import DownloadClientUnavailable, DownloadJob, SettingField, setting
from .sabnzbd import fetch_nzb
from .torrentfile import resolve, torrent_name
from ..words import keep

SETTLE_SECONDS = 60

TORRENT_WATCH_KEY = "torrent_blackhole_watch_folder"
TORRENT_DONE_KEY = "torrent_blackhole_completed_folder"
TORRENT_MAGNET_KEY = "torrent_blackhole_save_magnet_files"
USENET_WATCH_KEY = "usenet_blackhole_watch_folder"
USENET_DONE_KEY = "usenet_blackhole_completed_folder"

_UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _safe(name: str) -> str:
    name = _UNSAFE.sub("_", name).strip(" .")
    return name[:200] or "download"


def _data_dir() -> Path:
    from ..config import settings

    return Path(settings.data_dir)


class _Blackhole:
    name = ""
    label = ""
    protocol = ""

    def __init__(self, watch_folder: str, completed_folder: str) -> None:
        self.watch = Path(watch_folder)
        self.completed = Path(completed_folder)

    # ---- what was sent ----

    def _state_file(self) -> Path:
        return _data_dir() / "blackhole" / f"{self.name}.json"

    def _load(self) -> dict[str, dict]:
        try:
            return json.loads(self._state_file().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save(self, entries: dict[str, dict]) -> None:
        f = self._state_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(entries, indent=1), encoding="utf-8")
        tmp.replace(f)

    def _remember(self, job_id: str, name: str, watch_file: Path) -> None:
        entries = self._load()
        entries[job_id] = {"name": name, "file": watch_file.name, "added": int(time.time())}
        self._save(entries)

    def _write(self, filename: str, data: bytes) -> Path:
        try:
            self.watch.mkdir(parents=True, exist_ok=True)
            target = self.watch / filename
            tmp = self.watch / f".{filename}.part"
            tmp.write_bytes(data)
            tmp.replace(target)  # appear whole, so the program never reads half a file
        except OSError as e:
            raise DownloadClientUnavailable(f"Can't write to the watch folder: {e.strerror or e}") from None
        return target

    # ---- client surface ----

    async def test(self) -> dict:
        for label, folder in (("Watch", self.watch), ("Completed", self.completed)):
            if not folder.is_dir():
                raise DownloadClientUnavailable(f"{label} folder not found: {folder}")
        probe = self.watch / ".bindarr-write-test"
        try:
            probe.write_text("ok")
            probe.unlink()
        except OSError as e:
            raise DownloadClientUnavailable(f"Can't write to the watch folder: {e.strerror or e}") from None
        return {"version": ""}

    def _inside_completed(self, name: str) -> Path | None:
        """Where the program saves a release called `name`, or None when the
        name (the release's own, from a stranger) would point outside the
        completed folder: "/etc", "../../media", a NUL."""
        if not name or "\x00" in name or Path(name).is_absolute() or ".." in Path(name).parts:
            return None
        root = os.path.abspath(self.completed)
        path = os.path.abspath(os.path.join(root, name))
        try:
            inside = os.path.commonpath([root, path]) == root and path != root
        except ValueError:
            inside = False
        return Path(path) if inside else None

    async def list(self, category: str | None = None) -> list[DownloadJob]:
        now = time.time()
        jobs: list[DownloadJob] = []
        for job_id, e in self._load().items():
            path = self._inside_completed(e["name"])
            state, progress, size, done = "queuedDL", 0.0, None, False
            if path is not None and path.exists():
                newest, size = _newest_and_size(path)
                if now - newest >= SETTLE_SECONDS:
                    state, progress, done = "completed", 1.0, True
                else:
                    state = "downloading"
            jobs.append(
                DownloadJob(
                    client_id=job_id,
                    name=e["name"],
                    progress=progress,
                    state=state,
                    content_path=str(path) if done else None,
                    save_path=str(self.completed),
                    completed=done,
                    size_bytes=size or None,
                )
            )
        return jobs

    async def remove(self, client_id: str, delete_files: bool = False) -> None:
        entries = self._load()
        e = entries.pop(client_id, None)
        if e is None:
            return
        self._save(entries)
        try:
            (self.watch / e.get("file", "")).unlink(missing_ok=True)
        except (OSError, ValueError):
            pass
        if delete_files:
            target = (self.completed / e["name"]).resolve()
            root = self.completed.resolve()
            if target != root and root in target.parents:
                if target.is_dir():
                    shutil.rmtree(target, ignore_errors=True)
                elif target.exists():
                    target.unlink()


def _newest_and_size(path: Path) -> tuple[float, int]:
    if path.is_file():
        st = path.stat()
        return st.st_mtime, st.st_size
    newest, total = path.stat().st_mtime, 0
    for f in path.rglob("*"):
        try:
            st = f.stat()
        except OSError:
            continue
        newest = max(newest, st.st_mtime)
        if f.is_file():
            total += st.st_size
    return newest, total


class TorrentBlackholeClient(_Blackhole):
    """Writes .torrent (or .magnet) files to a folder a torrent program watches."""

    name = "torrent_blackhole"
    label = "Torrent Blackhole"
    protocol = "torrent"
    fields = (
        SettingField(
            key=TORRENT_WATCH_KEY,
            label=keep("Watch folder"),
            placeholder="/downloads/watch",
            help=keep("Bindarr puts .torrent files here for your torrent program to pick up."),
        ),
        SettingField(
            key=TORRENT_DONE_KEY,
            label=keep("Completed folder"),
            placeholder="/downloads/complete",
            help=keep("Where your torrent program puts finished downloads, as Bindarr sees it."),
        ),
        SettingField(
            key=TORRENT_MAGNET_KEY,
            label=keep("Save magnet links as .magnet files"),
            kind="bool",
            default="true",
            help=keep("Off: releases that are only a magnet link are skipped."),
        ),
    )
    note = keep("Seeding is up to your torrent program. A download is imported once it has stopped changing for a minute.")

    def __init__(self, watch_folder: str, completed_folder: str, save_magnet_files: bool = True) -> None:
        super().__init__(watch_folder, completed_folder)
        self.save_magnet_files = save_magnet_files

    @staticmethod
    def is_configured() -> bool:
        return bool(setting(TORRENT_WATCH_KEY) and setting(TORRENT_DONE_KEY))

    @classmethod
    def from_config(cls) -> TorrentBlackholeClient:
        watch, done = setting(TORRENT_WATCH_KEY), setting(TORRENT_DONE_KEY)
        if not watch or not done:
            raise DownloadClientUnavailable("Torrent Blackhole needs a watch folder and a completed folder.")
        magnets = (setting(TORRENT_MAGNET_KEY) or "true").lower() not in ("false", "0", "no", "off")
        return cls(watch, done, save_magnet_files=magnets)

    async def add(
        self, magnet_or_url: str, save_path: str | None = None, category: str | None = None
    ) -> str | None:
        kind, payload, info_hash = await resolve(magnet_or_url)
        if kind == "torrent":
            data = bytes(payload)
            name = torrent_name(data) or info_hash
            f = self._write(f"{_safe(name)}.torrent", data)
        else:
            if not self.save_magnet_files:
                raise DownloadClientUnavailable(
                    "The release is a magnet link and saving .magnet files is turned off"
                )
            uri = str(payload)
            name = parse_qs(urlparse(uri).query).get("dn", [""])[0] or info_hash
            f = self._write(f"{_safe(name)}.magnet", uri.encode("utf-8"))
        self._remember(info_hash, name, f)
        return info_hash


class UsenetBlackholeClient(_Blackhole):
    """Writes .nzb files to a folder a Usenet program watches."""

    name = "usenet_blackhole"
    label = "Usenet Blackhole"
    protocol = "usenet"
    fields = (
        SettingField(
            key=USENET_WATCH_KEY,
            label=keep("Watch folder"),
            placeholder="/downloads/nzb-watch",
            help=keep("Bindarr puts .nzb files here for your Usenet program to pick up."),
        ),
        SettingField(
            key=USENET_DONE_KEY,
            label=keep("Completed folder"),
            placeholder="/downloads/complete",
            help=keep("Where your Usenet program puts finished downloads (named after the .nzb), as Bindarr sees it."),
        ),
    )
    note = keep("A download is imported once it has stopped changing for a minute.")

    @staticmethod
    def is_configured() -> bool:
        return bool(setting(USENET_WATCH_KEY) and setting(USENET_DONE_KEY))

    @classmethod
    def from_config(cls) -> UsenetBlackholeClient:
        watch, done = setting(USENET_WATCH_KEY), setting(USENET_DONE_KEY)
        if not watch or not done:
            raise DownloadClientUnavailable("Usenet Blackhole needs a watch folder and a completed folder.")
        return cls(watch, done)

    async def add(
        self, magnet_or_url: str, save_path: str | None = None, category: str | None = None
    ) -> str | None:
        if not magnet_or_url.lower().startswith(("http://", "https://")):
            raise DownloadClientUnavailable("Usenet Blackhole needs an NZB download link")
        filename, nzb = await fetch_nzb(magnet_or_url)
        name = _nzb_name(magnet_or_url, filename)
        # A name for the job, not a protection: sha1 is fine here.
        # nosemgrep: python.lang.security.insecure-hash-algorithms.insecure-hash-algorithm-sha1
        job_id = "nzb-" + hashlib.sha1(magnet_or_url.encode("utf-8"), usedforsecurity=False).hexdigest()[:16]
        f = self._write(f"{name}.nzb", nzb)
        # Usenet programs name the finished folder after the .nzb file.
        self._remember(job_id, name, f)
        return job_id


def _nzb_name(url: str, filename: str) -> str:
    name = filename if filename and filename != "bindarr.nzb" else ""
    if not name:
        q = parse_qs(urlparse(url).query)
        name = (q.get("file") or q.get("title") or [""])[0] or Path(urlparse(url).path).name
    name = re.sub(r"\.nzb$", "", unquote(name).strip(), flags=re.I)
    # A file name, not a protection: sha1 is fine here.
    # nosemgrep: python.lang.security.insecure-hash-algorithms.insecure-hash-algorithm-sha1
    return _safe(name or hashlib.sha1(url.encode("utf-8"), usedforsecurity=False).hexdigest()[:16])
