"""Auto-rotated DB backups.

The manual GET /api/system/db/backup endpoint streams the live SQLite
file on demand. That covers "give me a copy right now" but leaves
disaster recovery to the operator's discipline. This service adds a
durable layer: snapshots accumulate in <data_dir>/backups/ on a daily
cadence; old snapshots prune off so we don't fill the disk. Operators
can then download or restore from any retained snapshot directly,
without re-uploading.

Toggle + retention count are operator-tunable via runtime_config:

  auto_backup_enabled       bool, default True
  auto_backup_keep_count    int,  default 7

The actual run is gated by `maybe_run_auto_backup()` which checks "has
24h elapsed since the last successful auto-backup" — so it's safe to
call from any short-cadence loop tail. We hook it into the rescan
loop, which already runs at the daily cadence we want.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from .. import runtime_config
from ..config import settings

log = logging.getLogger(__name__)

BACKUP_INTERVAL = timedelta(hours=24)
BACKUP_FILENAME_PREFIX = "bindarr-backup-"
BACKUP_FILENAME_SUFFIX = ".db"
DEFAULT_KEEP_COUNT = 7

# Backups land under data_dir/backups so they share the operator's
# `BINDARR_DATA_DIR` lifecycle (one volume, one bind mount).
def _backup_dir() -> Path:
    out = settings.data_dir / "backups"
    out.mkdir(parents=True, exist_ok=True)
    return out


# Strict filename validation — any path traversal attempt or off-pattern
# filename gets rejected. Keeps the API endpoints from accidentally
# serving / deleting arbitrary files in data_dir.
_FILENAME_RE = re.compile(
    r"^bindarr-backup-\d{8}-\d{6}(-\d{1,3})?\.db$"
)

# Why a backup was taken, shown in the list.
REASONS = ("manual", "scheduled", "before-restore", "before-upgrade")


def _meta_path(db_file: Path) -> Path:
    """Sidecar beside each backup: the Bindarr version that wrote it and why."""
    return db_file.with_suffix(".json")


def _read_meta(db_file: Path) -> dict:
    try:
        return json.loads(_meta_path(db_file).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _copy_db(src: Path, dest: Path) -> None:
    """A consistent copy of a live SQLite file (the backup API includes what is
    still in the WAL). Falls back to a plain copy for a file SQLite can't open."""
    try:
        src_conn = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
        try:
            dst_conn = sqlite3.connect(str(dest))
            try:
                with dst_conn:
                    src_conn.backup(dst_conn)
            finally:
                dst_conn.close()
        finally:
            src_conn.close()
    except sqlite3.DatabaseError:
        dest.unlink(missing_ok=True)
        shutil.copy2(src, dest)


def _is_valid_backup_name(name: str) -> bool:
    return bool(_FILENAME_RE.fullmatch(name))


def _order(name: str) -> tuple[str, int]:
    """Oldest to newest: the timestamp, then the -N of a second one that second."""
    stem = name[len(BACKUP_FILENAME_PREFIX):-len(BACKUP_FILENAME_SUFFIX)]
    parts = stem.split("-")
    return ("-".join(parts[:2]), int(parts[2]) if len(parts) > 2 else 0)


def resolve_backup(filename: str) -> Path | None:
    """Return the path for a named backup if it exists and the name is
    well-formed; None otherwise. Used by the API layer to gate
    download/restore/delete on a single source of truth."""
    if not _is_valid_backup_name(filename):
        return None
    candidate = _backup_dir() / filename
    if not candidate.exists():
        return None
    return candidate


def _enabled() -> bool:
    raw = runtime_config.get("auto_backup_enabled")
    if raw is None:
        return True  # disaster recovery is the safe default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _keep_count() -> int:
    raw = runtime_config.get("auto_backup_keep_count")
    if not raw:
        return DEFAULT_KEEP_COUNT
    try:
        n = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_KEEP_COUNT
    # Clamp: 1 backup is the floor (otherwise auto-backup is just churn);
    # 365 daily backups is more than anyone needs and bounds disk use.
    return max(1, min(n, 365))


def run_backup(reason: str = "manual") -> dict:
    """Take an immediate snapshot, prune to keep_count, return summary.

    A backup is the database, which also holds every setting (API keys,
    passwords, the sign-in secret), so it must be kept private. Media files
    are never included. A sidecar JSON records the version and the reason.
    """
    from .. import __version__

    src = settings.db_path
    if not src.exists():
        raise FileNotFoundError(f"database not found: {src}")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    folder = _backup_dir()
    dest = folder / f"{BACKUP_FILENAME_PREFIX}{stamp}{BACKUP_FILENAME_SUFFIX}"
    n = 1
    while dest.exists():  # two in the same second (a restore right after Back up now)
        dest = folder / f"{BACKUP_FILENAME_PREFIX}{stamp}-{n}{BACKUP_FILENAME_SUFFIX}"
        n += 1
    _copy_db(src, dest)
    meta = {
        "version": __version__,
        "reason": reason if reason in REASONS else "manual",
        "created_at": datetime.now().replace(microsecond=0).isoformat(),
    }
    try:
        _meta_path(dest).write_text(json.dumps(meta), encoding="utf-8")
    except OSError:
        log.exception("backup: could not write %s", _meta_path(dest).name)
    pruned = prune_backups(_keep_count(), keep_name=dest.name)
    if reason == "scheduled":
        runtime_config.set_("auto_backup_last_run_at", meta["created_at"])
    runtime_config.set_("backup_last_run_at", meta["created_at"])
    log.info("backup: wrote %s (%s, pruned %d older)", dest.name, meta["reason"], pruned)
    return {
        "filename": dest.name,
        "path": str(dest),
        "size_bytes": dest.stat().st_size,
        "pruned": pruned,
        **meta,
    }


def delete_backup(path: Path) -> None:
    path.unlink()
    _meta_path(path).unlink(missing_ok=True)


def list_backups() -> list[dict]:
    """Newest-first listing of snapshot files in the backup directory."""
    out: list[dict] = []
    for p in _backup_dir().iterdir():
        if not _is_valid_backup_name(p.name):
            continue
        st = p.stat()
        meta = _read_meta(p)
        out.append(
            {
                "filename": p.name,
                "size_bytes": st.st_size,
                "created_at": meta.get("created_at")
                or datetime.fromtimestamp(st.st_mtime).replace(microsecond=0).isoformat(),
                "version": meta.get("version"),
                "reason": meta.get("reason"),
            }
        )
    out.sort(key=lambda r: _order(r["filename"]), reverse=True)
    return out


def prune_backups(keep: int, keep_name: str | None = None) -> int:
    """Remove the oldest snapshots beyond the `keep` retention.

    Sorts by filename (which is timestamped, lexicographic == chronologic);
    keeps the newest `keep` and unlinks the rest. Returns count removed.
    Failures during unlink are logged but don't propagate — a stuck file
    shouldn't block a successful backup that just finished.
    """
    snapshots = sorted(
        (p for p in _backup_dir().iterdir() if _is_valid_backup_name(p.name)),
        key=lambda p: _order(p.name),
        reverse=True,
    )
    removed = 0
    for stale in snapshots[keep:]:
        if stale.name == keep_name:
            continue
        try:
            delete_backup(stale)
            removed += 1
        except OSError:
            log.exception("backup: failed to prune %s", stale)
    return removed


def maybe_run_auto_backup() -> dict | None:
    """Run a backup if the operator hasn't disabled it AND >=24h has
    passed since the last successful auto-backup.

    Designed to be called from a loop tail. Returns the same shape as
    run_backup() when a backup actually fires; None otherwise (so the
    caller can fold the result into its loop_status entry only when
    something happened).
    """
    if not _enabled():
        return None
    last_at = runtime_config.get("auto_backup_last_run_at")
    if last_at:
        try:
            last = datetime.fromisoformat(last_at)
        except ValueError:
            last = None
        if last is not None and datetime.now() - last < BACKUP_INTERVAL:
            return None
    try:
        return run_backup("scheduled")
    except Exception:
        log.exception("backup: auto-backup failed")
        return None
