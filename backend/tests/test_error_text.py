"""Exception text stays in the log: what the page gets is a set message, or a
connection error's reason with any key in it blanked out (CodeQL
py/stack-trace-exposure, 2026-12-30)."""

import asyncio
import shutil

import httpx
import pytest

from bindarr.api import download_clients, system
from bindarr.download import CLIENTS

LEAK = "C:/private/bindarr.db apikey=NOT-A-REAL-KEY"


def _boom(*_a, **_k):
    raise RuntimeError(LEAK)


def test_database_write_failure_sends_a_set_message(monkeypatch):
    from bindarr import db

    monkeypatch.setattr(db, "SessionLocal", _boom)
    out = system._probe_db_write()
    assert out["ok"] is False
    assert "private" not in out["error"] and "NOT-A-REAL" not in out["error"]
    assert "log" in out["error"]


def test_disk_failure_sends_a_set_message(monkeypatch):
    monkeypatch.setattr(shutil, "disk_usage", _boom)
    out = system._probe_disk_space()
    assert out["ok"] is False
    assert "private" not in out["error"]


def test_a_connection_reason_has_its_key_blanked(monkeypatch):
    name = next(iter(CLIENTS))

    class Client:
        async def test(self):
            raise httpx.ConnectError("refused for http://nas:8080/api?apikey=NOT-A-REAL-KEY")

    monkeypatch.setattr(CLIENTS[name], "from_config", classmethod(lambda cls: Client()))
    out = asyncio.run(download_clients.run_test(name))
    assert out["ok"] is False
    assert "refused" in out["error"]
    assert "NOT-A-REAL-KEY" not in out["error"]


@pytest.mark.parametrize("finder", ["_probe_db_write", "_probe_disk_space"])
def test_the_details_go_to_the_log(monkeypatch, caplog, finder):
    from bindarr import db

    monkeypatch.setattr(db, "SessionLocal", _boom)
    monkeypatch.setattr(shutil, "disk_usage", _boom)
    with caplog.at_level("WARNING", logger="bindarr.api.system"):
        getattr(system, finder)()
    assert any(r.exc_info for r in caplog.records)


# --- addresses in connection errors (0.8.0-beta.2) ----------------------------------

SECRET_URL = "https://user:NOT-A-REAL-PASS@hooks.invalid/api/webhooks/1/NOT-A-REAL-SECRET?key=NOT-A-REAL-KEY"


def test_error_text_keeps_the_host_and_drops_the_rest():
    from bindarr.services.logbuffer import error_text

    out = error_text(f"Client error '401 Unauthorized' for url '{SECRET_URL}'")
    assert "hooks.invalid" in out and "401 Unauthorized" in out
    assert "NOT-A-REAL" not in out
    assert error_text("All connection attempts failed") == "All connection attempts failed"
    assert "NOT-A-REAL" not in error_text("apikey=NOT-A-REAL-KEY")


def test_a_prowlarr_test_failure_keeps_no_secret(monkeypatch):
    from bindarr.api import indexers

    class Prowlarr:
        async def test(self):
            raise httpx.ConnectError(f"refused for {SECRET_URL}")

        async def list_indexers(self):
            raise httpx.ConnectError(f"refused for {SECRET_URL}")

    monkeypatch.setattr(indexers.ProwlarrIndexer, "from_config", classmethod(lambda cls: Prowlarr()))
    for out in (asyncio.run(indexers.test_prowlarr()), asyncio.run(indexers.prowlarr_indexers())):
        assert out["error"] and "refused" in out["error"] and "NOT-A-REAL" not in out["error"]


def test_a_webhook_test_failure_keeps_no_secret():
    from bindarr.api import notifications

    async def send():
        raise httpx.ConnectError(f"refused for {SECRET_URL}")

    out = asyncio.run(notifications._result(send(), "Discord"))
    assert out["ok"] is False and "NOT-A-REAL" not in out["error"]
