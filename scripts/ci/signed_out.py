"""Signed out, every route in docs/openapi.json that needs sign-in answers
401 (quality.yml). Each path is asked once per method, its {ids} filled with
1, with no key and no cookie. Only the routes Bindarr keeps open (health,
status, the sign-in routes) may answer anything else.

    SANDBOX_URL=http://... python3 scripts/ci/signed_out.py docs/openapi.json
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.request

OPEN = ("/api/health", "/api/system/status", "/api/auth/login", "/api/auth/status", "/api/auth/setup")


def url_base() -> str:
    base = os.environ.get("SANDBOX_URL", "")
    state = os.path.join(os.environ.get("RUNNER_TEMP", "/tmp"), "bindarr-sandbox", "url")
    if os.path.isfile(state):
        base = open(state, encoding="utf-8").read().strip()
    return base.rstrip("/")


def status(method: str, url: str) -> int:
    body = b"{}" if method in ("POST", "PUT", "PATCH") else None
    req = urllib.request.Request(url, data=body, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def main(spec_path: str) -> int:
    spec = json.load(open(spec_path, encoding="utf-8"))
    base = url_base()
    bad = []
    asked = 0
    for path, ops in spec["paths"].items():
        if any(path == p or path.startswith(p + "/") for p in OPEN):
            continue
        concrete = re.sub(r"\{[^}]+\}", "1", path)
        for method in ops:
            if method.upper() not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
                continue
            asked += 1
            code = status(method.upper(), base + concrete)
            if code != 401:
                bad.append(f"{method.upper()} {path}: {code}")
    print(f"Asked {asked} routes signed out.")
    for line in bad:
        print("NOT 401:", line)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
