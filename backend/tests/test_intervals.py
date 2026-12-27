"""Interval helper + API integration tests."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from bindarr.config import settings
from bindarr.db import Base, engine
from bindarr.main import app
from bindarr.services import intervals


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


# ---- get_interval ---------------------------------------------------------

def test_get_interval_returns_default_when_unset():
    assert intervals.get_interval("watcher") == intervals.INTERVALS["watcher"].default


def test_get_interval_honors_user_value_in_bounds():
    intervals.set_interval("watcher", 60)
    assert intervals.get_interval("watcher") == 60


def test_get_interval_clamps_below_min():
    intervals.set_interval("watcher", 1)  # below min=5
    assert intervals.get_interval("watcher") == intervals.INTERVALS["watcher"].min


def test_get_interval_clamps_above_max():
    intervals.set_interval("rescan", 10**9)
    assert intervals.get_interval("rescan") == intervals.INTERVALS["rescan"].max


def test_get_interval_falls_back_on_garbage():
    from bindarr import runtime_config

    runtime_config.set_("watcher_interval_seconds", "not a number")
    assert intervals.get_interval("watcher") == intervals.INTERVALS["watcher"].default


def test_all_intervals_returns_full_snapshot():
    snap = intervals.all_intervals()
    assert set(snap.keys()) == {"watcher", "grab", "discovery", "rescan", "lists"}
    for name, value in snap.items():
        spec = intervals.INTERVALS[name]
        assert spec.min <= value <= spec.max


# ---- /api/settings PUT validation -----------------------------------------

def test_put_rejects_below_minimum():
    with TestClient(app) as c:
        r = c.put("/api/settings", json={"watcher_interval_seconds": 1})
        assert r.status_code == 422
        assert "watcher_interval_seconds" in r.text


def test_put_rejects_above_maximum():
    with TestClient(app) as c:
        r = c.put("/api/settings", json={"rescan_interval_seconds": 999_999_999})
        assert r.status_code == 422


def test_put_persists_valid_interval():
    with TestClient(app) as c:
        r = c.put("/api/settings", json={"watcher_interval_seconds": 90})
        assert r.status_code == 200
        body = r.json()
        assert body["watcher_interval_seconds"] == 90


def test_settings_view_exposes_bounds_catalog():
    with TestClient(app) as c:
        r = c.get("/api/settings")
        assert r.status_code == 200
        body = r.json()
        assert set(body["interval_bounds"].keys()) == {
            "watcher",
            "grab",
            "discovery",
            "rescan",
            "lists",
        }
        assert body["interval_bounds"]["watcher"]["min"] == 5
        assert body["interval_bounds"]["rescan"]["max"] == 7 * 24 * 60 * 60
