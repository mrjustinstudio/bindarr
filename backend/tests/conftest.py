"""Shared test setup.

New installs have sign-in on (security.DEFAULT_AUTH_METHOD = "forms"). Most
tests exercise the API without signing in, so for them an unset auth method
means open, as it did before sign-in became the default. Tests of the
first-run flow set it back to "forms" (test_security.py).
"""

import shutil
from pathlib import Path

import pytest

# The tests of the served pages (test_url_base.py and others) need the built
# website, which bindarr.main mounts when it's imported. A machine that hasn't
# run `npm run build` (the checks' test job) gets a small stand-in for this
# run, made before bindarr.main is imported and removed after; a real build is
# never touched.
_STATIC = Path(__file__).resolve().parents[1] / "bindarr" / "static"
_STAND_IN = not (_STATIC / "index.html").is_file()
if _STAND_IN:
    _STATIC.mkdir(parents=True, exist_ok=True)
    (_STATIC / "index.html").write_text(
        '<!doctype html><html lang="en"><head><meta charset="utf-8" /><title>Bindarr</title>'
        '</head><body><div id="root"></div></body></html>\n',
        encoding="utf-8",
    )
    (_STATIC / "favicon.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"/>\n', encoding="utf-8"
    )
    (_STATIC / "manifest.webmanifest").write_text('{"name": "Bindarr"}\n', encoding="utf-8")

from bindarr import security  # noqa: E402


def pytest_sessionfinish(session, exitstatus):
    if _STAND_IN:
        shutil.rmtree(_STATIC, ignore_errors=True)


@pytest.fixture(autouse=True)
def _open_by_default(monkeypatch):
    monkeypatch.setattr(security, "DEFAULT_AUTH_METHOD", "none")


@pytest.fixture(autouse=True)
def _no_update_check(monkeypatch):
    """The app's background loop asks GitHub once a day; tests never do.
    test_update_check.py imports the real check before this runs."""
    from bindarr.services import update_check

    async def skip(force=False, now=None):
        return None

    monkeypatch.setattr(update_check, "check", skip)
