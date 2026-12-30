"""Start Bindarr in its container as PUID:PGID, the way the *arr images do.

- ``PUID`` / ``PGID``: the user and group that own the data folder (default 1000:1000).
  ``PUID=0`` keeps running as root, like the images before 0.7.
- ``UMASK`` (default 022): the permissions of new files.
- Started with ``docker run --user``, there's nothing to switch.

Images before 0.7 ran as root, so an existing data folder belongs to root.
Only Bindarr's own files are handed to PUID:PGID: the data folder itself, the
database, logs, backups, covers and the blackhole state (``OWN``). Anything
else in the data folder (a downloads mount, another app's folder) is never
changed.

The library inside the data folder (the default, ``/data/library``) is shared
with the download client: imports are hardlinks, and a hardlink is the
client's own file under another name. So only what root owns there (what the
images before 0.7 made) is handed over; files owned by anyone else are left
alone. A library mounted elsewhere (``BINDARR_LIBRARY_DIR``) is never changed:
Bindarr only warns when PUID:PGID can't write to it. Set PUID/PGID to the user
your download client runs as, so imports can still hardlink its files
(otherwise they're copied).

The Dockerfile runs ``python -m bindarr.container bindarr``; this needs nothing
the Python image doesn't already have.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def _number(name: str, default: str) -> int:
    raw = os.environ.get(name, "").strip() or default
    try:
        value = int(raw)
    except ValueError:
        raise SystemExit(f"bindarr: {name} must be a number, not {raw!r}") from None
    if value < 0:
        raise SystemExit(f"bindarr: {name} can't be below 0")
    return value


def _umask() -> int:
    raw = os.environ.get("UMASK", "").strip() or "022"
    try:
        value = int(raw, 8)
    except ValueError:
        raise SystemExit(f"bindarr: UMASK must be three octal digits such as 022, not {raw!r}") from None
    if not 0 <= value <= 0o777:
        raise SystemExit(f"bindarr: UMASK must be three octal digits such as 022, not {raw!r}")
    return value


def _owner(path: str) -> tuple[int, int]:
    st = os.lstat(path)
    return st.st_uid, st.st_gid


def _everything_in(folder: Path):
    for root, dirs, files in os.walk(folder):
        yield root
        for name in dirs + files:
            yield os.path.join(root, name)


# Bindarr's own entries at the top of the data folder. Database files start
# with "bindarr.db" (the -wal/-shm files, restore-pending, backups made by hand).
OWN = ("logs", "backups", "covers", "blackhole")
_DB_PREFIX = "bindarr.db"


def _library_inside(data: Path) -> Path | None:
    raw = os.environ.get("BINDARR_LIBRARY_DIR", "").strip()
    lib = Path(raw) if raw else data / "library"
    try:
        lib.resolve().relative_to(data.resolve())
    except ValueError:
        return None
    return lib


def _own_paths(data: Path, library: Path | None):
    """Bindarr's own files: the data folder, then everything in OWN."""
    yield str(data)
    for entry in sorted(os.listdir(data)):
        path = data / entry
        if library is not None and path.resolve() == library.resolve():
            continue
        if entry in OWN or entry.startswith(_DB_PREFIX):
            if path.is_dir() and not path.is_symlink():
                yield from _everything_in(path)
            else:
                yield str(path)


def _root_owned_in(library: Path):
    if not library.is_dir():
        return
    for p in _everything_in(library):
        if _owner(p)[0] == 0:
            yield p


def _to_hand_over(data: Path, uid: int, gid: int) -> list[str]:
    library = _library_inside(data)
    paths = [p for p in _own_paths(data, library) if _owner(p) != (uid, gid)]
    if library is not None:
        paths += [p for p in _root_owned_in(library) if _owner(p) != (uid, gid)]
    return paths


def _give(paths: list[str], uid: int, gid: int) -> None:
    for p in paths:
        os.lchown(p, uid, gid)


def _warn_if_library_not_writable(data: Path, uid: int, gid: int) -> None:
    """Run after switching user: can PUID:PGID write to an outside library?"""
    raw = os.environ.get("BINDARR_LIBRARY_DIR", "").strip()
    if not raw:
        return
    lib = Path(raw)
    try:
        lib.resolve().relative_to(data.resolve())
        return  # inside the data folder: already handed over
    except ValueError:
        pass
    if lib.is_dir() and not os.access(lib, os.W_OK):
        sys.stderr.write(
            f"bindarr: warning: {uid}:{gid} can't write to {lib}; "
            "set PUID/PGID to the folder's owner\n"
        )


def main(argv: list[str] | None = None) -> None:
    command = list(sys.argv[1:] if argv is None else argv) or ["bindarr"]
    os.umask(_umask())
    if os.geteuid() != 0:
        os.execvp(command[0], command)  # noqa: S606 (the container's own command, no shell)
        return
    uid = _number("PUID", "1000")
    gid = _number("PGID", "1000")
    if uid == 0:
        os.execvp(command[0], command)  # noqa: S606 (the container's own command, no shell)
        return
    data = Path(os.environ.get("BINDARR_DATA_DIR") or "/data")
    data.mkdir(parents=True, exist_ok=True)
    paths = _to_hand_over(data, uid, gid)
    if paths:
        sys.stderr.write(f"bindarr: giving {len(paths)} of Bindarr's files in {data} to {uid}:{gid}\n")
        _give(paths, uid, gid)
    os.environ["HOME"] = str(data)
    # Groups first: once the user changes, the group can't.
    os.setgroups([])
    os.setgid(gid)
    os.setuid(uid)
    _warn_if_library_not_writable(data, uid, gid)
    # Reviewed: the container's own command (the Dockerfile's CMD, or one given to docker run
    # by whoever runs the container), run without a shell. Nothing from the website reaches it.
    # nosemgrep: python.lang.security.audit.dangerous-os-exec-tainted-env-args.dangerous-os-exec-tainted-env-args
    os.execvp(command[0], command)  # noqa: S606 (the container's own command, no shell)


if __name__ == "__main__":
    main()
