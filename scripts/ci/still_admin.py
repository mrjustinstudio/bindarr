"""After a scan (quality.yml): is the copy still up, and does the scan's API
key still open an admin page?

A scan that stopped the copy (System → Restart or Shut down: the copy has no
restart policy) or made a new API key (Settings → Security) would otherwise
pass while every later answer was a 401 or nothing, so little was really
scanned. Copied from Requestarr, which signs its scans in with a cookie;
Bindarr's scans use the key (scripts/ci/sandbox.sh).

    python3 scripts/ci/still_admin.py <scan's name> [--warn]

Waits up to 90 seconds for the copy to answer. Down: always a failure. The
key no longer an admin's: a failure, or with --warn a warning in the log and
the job's summary (ZAP's crawler may press any button, and its packaged scan
can't be kept off one). Reads the URL and key sandbox.sh start saved.
Standard library only.
"""

from __future__ import annotations

import os
import sys
import time
import urllib.error
import urllib.request

STATE = os.path.join(os.environ.get("RUNNER_TEMP", "/tmp"), "bindarr-sandbox")


def read(name: str) -> str:
    with open(os.path.join(STATE, name), encoding="utf-8") as f:
        return f.read().strip()


def status(url: str, key: str | None = None) -> int:
    req = urllib.request.Request(url, headers={"X-Api-Key": key} if key else {})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def main() -> int:
    scan = sys.argv[1]
    warn = "--warn" in sys.argv[2:]
    base = read("url").rstrip("/")
    for _ in range(90):
        try:
            if status(base + "/api/health") in (200, 503):
                break
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(1)
    else:
        print(f"::error::After {scan}, the copy no longer answers")
        return 1

    # An admin-only page: a User gets 403, a dead key 401.
    code = status(base + "/api/system/checks", read("key"))
    if code == 200:
        print(f"After {scan}: the copy is up and the key still opens admin pages")
        return 0
    note = f"{scan} ended the key's admin access partway (HTTP {code}), so what came after was scanned without it"
    if not warn:
        print(f"::error::{note}")
        return 1
    print(f"::warning::{note}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(f"**Note:** {note}.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
