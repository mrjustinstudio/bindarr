"""Exception text stays in the log: what the page gets is a set message, or a
connection error's reason with any key in it blanked out (CodeQL
py/stack-trace-exposure, 2026-12-30)."""

import asyncio
import shutil

import httpx
import pytest

from bindarr.api import download_clients, system
from bindarr.download import CLIENTS

LEAK = "C:/private/bindarr.db apikey=abcdef1234567890"


def _boom(*_a, **_k):
    raise RuntimeError(LEAK)


def test_database_write_failure_sends_a_set_message(monkeypatch):
    from bindarr import db

    monkeypatch.setattr(db, "SessionLocal", _boom)
    out = system._probe_db_write()
    assert out["ok"] is False
    assert "private" not in out["error"] and "abcdef" not in out["error"]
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
            raise httpx.ConnectError("refused for http://nas:8080/api?apikey=abcdef1234567890")

    monkeypatch.setattr(CLIENTS[name], "from_config", classmethod(lambda cls: Client()))
    out = asyncio.run(download_clients.run_test(name))
    assert out["ok"] is False
    assert "refused" in out["error"]
    assert "abcdef1234567890" not in out["error"]


@pytest.mark.parametrize("finder", ["_probe_db_write", "_probe_disk_space"])
def test_the_details_go_to_the_log(monkeypatch, caplog, finder):
    from bindarr import db

    monkeypatch.setattr(db, "SessionLocal", _boom)
    monkeypatch.setattr(shutil, "disk_usage", _boom)
    with caplog.at_level("WARNING", logger="bindarr.api.system"):
        getattr(system, finder)()
    assert any(r.exc_info for r in caplog.records)
