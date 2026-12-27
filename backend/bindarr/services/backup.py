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

import logging
import re
import shutil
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
    r"^bindarr-backup-\d{8}-\d{6}\.db$"
)


def _is_valid_backup_name(name: str) -> bool:
    return bool(_FILENAME_RE.fullmatch(name))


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


def run_backup() -> dict:
    """Take an immediate snapshot, prune to keep_count, return summary.

    Uses shutil.copy2 to preserve mtime — the on-disk timestamp matches
    the filename's timestamp, which keeps `ls -lat` and the UI list
    in agreement. Doesn't checkpoint WAL: SQLite's filesystem-level
    copy is consistent enough for backup purposes (the WAL is along
    for the ride if it exists, since we just copy the .db; restoring
    rolls forward through it).
    """
    src = settings.db_path
    if not src.exists():
        raise FileNotFoundError(f"database not found: {src}")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = _backup_dir() / f"{BACKUP_FILENAME_PREFIX}{stamp}{BACKUP_FILENAME_SUFFIX}"
    # shutil.copy2 preserves mtime and falls back to a streaming copy
    # for cross-filesystem moves; still a single file even when the
    # source DB has companion WAL/SHM files.
    shutil.copy2(src, dest)
    pruned = prune_backups(_keep_count())
    runtime_config.set_(
        "auto_backup_last_run_at",
        datetime.now().replace(microsecond=0).isoformat(),
    )
    log.info("backup: wrote %s (pruned %d older)", dest.name, pruned)
    return {
        "filename": dest.name,
        "path": str(dest),
        "size_bytes": dest.stat().st_size,
        "pruned": pruned,
    }


def list_backups() -> list[dict]:
    """Newest-first listing of snapshot files in the backup directory."""
    out: list[dict] = []
    for p in _backup_dir().iterdir():
        if not _is_valid_backup_name(p.name):
            continue
        st = p.stat()
        out.append(
            {
                "filename": p.name,
                "size_bytes": st.st_size,
                "created_at": datetime.fromtimestamp(st.st_mtime).replace(microsecond=0).isoformat(),
            }
        )
    out.sort(key=lambda r: r["filename"], reverse=True)
    return out


def prune_backups(keep: int) -> int:
    """Remove the oldest snapshots beyond the `keep` retention.

    Sorts by filename (which is timestamped, lexicographic == chronologic);
    keeps the newest `keep` and unlinks the rest. Returns count removed.
    Failures during unlink are logged but don't propagate — a stuck file
    shouldn't block a successful backup that just finished.
    """
    snapshots = sorted(
        (p for p in _backup_dir().iterdir() if _is_valid_backup_name(p.name)),
        key=lambda p: p.name,
        reverse=True,
    )
    removed = 0
    for stale in snapshots[keep:]:
        try:
            stale.unlink()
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
        return run_backup()
    except Exception:
        log.exception("backup: auto-backup failed")
        return None
