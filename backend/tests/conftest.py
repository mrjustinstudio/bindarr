"""Shared test setup.

New installs have sign-in on (security.DEFAULT_AUTH_METHOD = "forms"). Most
tests exercise the API without signing in, so for them an unset auth method
means open, as it did before sign-in became the default. Tests of the
first-run flow set it back to "forms" (test_security.py).
"""

import pytest

from bindarr import security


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
