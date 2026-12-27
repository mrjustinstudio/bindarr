"""loop_status helpers + /api/system/loops endpoint."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from bindarr.config import settings
from bindarr.db import Base, engine
from bindarr.main import app
from bindarr.services import intervals, loop_status


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def test_get_status_empty_when_no_run_recorded():
    out = loop_status.get_status("watcher")
    assert out["last_run_at"] is None
    assert out["last_result"] is None
    assert out["next_run_at"] is None
    assert out["interval_seconds"] == intervals.INTERVALS["watcher"].default


def test_record_run_round_trips():
    loop_status.record_run("watcher", {"checked": 5, "imported": 1})
    out = loop_status.get_status("watcher")
    assert out["last_run_at"] is not None
    assert out["last_result"] == {"checked": 5, "imported": 1}
    assert out["next_run_at"] is not None


def test_history_keeps_last_n_runs():
    """record_run pushes onto a ringbuffer; oldest entries fall off
    after HISTORY_MAX. Newest entry is at index 0."""
    for i in range(loop_status.HISTORY_MAX + 5):
        loop_status.record_run("watcher", {"i": i})
    out = loop_status.get_status("watcher")
    history = out["history"]
    assert len(history) == loop_status.HISTORY_MAX
    # Newest first: i=14 (last record) sits at index 0; oldest retained
    # is i=5 (since i=0..4 fell off).
    indices = [entry["result"]["i"] for entry in history]
    assert indices[0] == loop_status.HISTORY_MAX + 4
    assert indices[-1] == 5


def test_history_entries_carry_timestamp():
    loop_status.record_run("watcher", {"checked": 1})
    history = loop_status.get_status("watcher")["history"]
    assert history[0]["at"]  # iso string
    assert history[0]["result"] == {"checked": 1}


def test_pause_round_trips_through_status():
    """is_paused defaults False; set_paused(True) flips it; get_status
    surfaces the flag so the Schedules panel can render a Paused badge
    without a second roundtrip."""
    assert loop_status.is_paused("grab") is False
    assert loop_status.get_status("grab")["paused"] is False

    loop_status.set_paused("grab", True)
    assert loop_status.is_paused("grab") is True
    assert loop_status.get_status("grab")["paused"] is True

    loop_status.set_paused("grab", False)
    assert loop_status.is_paused("grab") is False


def test_pause_endpoints_toggle_state():
    from fastapi.testclient import TestClient
    from bindarr.main import app

    with TestClient(app) as c:
        r = c.post("/api/system/loops/discovery/pause")
        assert r.status_code == 200
        assert r.json() == {"name": "discovery", "paused": True}
        assert c.get("/api/system/loops").json()["discovery"]["paused"] is True

        r = c.post("/api/system/loops/discovery/resume")
        assert r.status_code == 200
        assert r.json() == {"name": "discovery", "paused": False}
        assert c.get("/api/system/loops").json()["discovery"]["paused"] is False

    # Unknown loop → 400.
    with TestClient(app) as c:
        assert c.post("/api/system/loops/podcast/pause").status_code == 400


def test_pause_all_and_resume_all_endpoints():
    from fastapi.testclient import TestClient
    from bindarr.main import app

    with TestClient(app) as c:
        r = c.post("/api/system/loops/pause-all")
        assert r.status_code == 200
        assert set(r.json()["paused"]) == {"watcher", "grab", "discovery", "rescan", "lists"}
        loops = c.get("/api/system/loops").json()
        assert all(loop["paused"] for loop in loops.values())

        r = c.post("/api/system/loops/resume-all")
        assert r.status_code == 200
        assert set(r.json()["resumed"]) == {"watcher", "grab", "discovery", "rescan", "lists"}
        loops = c.get("/api/system/loops").json()
        assert all(not loop["paused"] for loop in loops.values())


def test_next_run_at_uses_current_interval(monkeypatch):
    # Pin the clock by recording a run, then change the interval — the
    # derived next_run_at must reflect the new interval, not whatever
    # was in effect at write time.
    loop_status.record_run("rescan", {"scanned": 0})
    out_before = loop_status.get_status("rescan")
    last_at = datetime.fromisoformat(out_before["last_run_at"])
    # Default rescan interval = 24h
    assert datetime.fromisoformat(out_before["next_run_at"]) == last_at + timedelta(
        seconds=intervals.INTERVALS["rescan"].default
    )

    # Change interval (clamped to bounds) → next_run_at shifts.
    intervals.set_interval("rescan", 7200)
    out_after = loop_status.get_status("rescan")
    assert datetime.fromisoformat(out_after["last_run_at"]) == last_at  # unchanged
    assert datetime.fromisoformat(out_after["next_run_at"]) == last_at + timedelta(seconds=7200)


def test_record_run_with_no_result_writes_empty_dict():
    loop_status.record_run("grab")  # None default
    out = loop_status.get_status("grab")
    assert out["last_result"] == {}


def test_all_status_includes_every_loop():
    out = loop_status.all_status()
    assert set(out.keys()) == {"watcher", "grab", "discovery", "rescan", "lists"}


def test_record_run_swallows_errors(monkeypatch):
    """Tracking failures must never crash the loop they're attached to."""
    from bindarr import runtime_config

    def boom(*args, **kwargs):
        raise RuntimeError("db blew up")

    monkeypatch.setattr(runtime_config, "set_", boom)
    # Should not raise.
    loop_status.record_run("watcher", {"x": 1})


def test_run_loop_dispatches_by_name():
    """POST /system/loops/{name}/run hits the underlying runner and records."""
    with TestClient(app) as c:
        r = c.post("/api/system/loops/grab/run")
        assert r.status_code == 200
        body = r.json()
        # grab_sweep_once returns {"checked": 0, "grabbed": 0} on empty library.
        assert "checked" in body
        assert "grabbed" in body

        # And status reflects the just-completed run.
        status = c.get("/api/system/loops").json()
        assert status["grab"]["last_run_at"] is not None


def test_run_loop_400_on_unknown():
    with TestClient(app) as c:
        r = c.post("/api/system/loops/podcast/run")
        assert r.status_code == 400
        assert "unknown loop" in r.json()["detail"]


def test_api_system_loops_returns_every_loop():
    """Endpoint shape: keys for all four loops, each with the expected fields.

    Don't assert specific values — TestClient runs the lifespan which kicks
    off the background loops; whatever we'd pre-record gets overwritten by
    real iterations. Shape-only is what matters.
    """
    with TestClient(app) as c:
        r = c.get("/api/system/loops")
        assert r.status_code == 200
        body = r.json()
        assert set(body.keys()) == {"watcher", "grab", "discovery", "rescan", "lists"}
        for entry in body.values():
            assert set(entry.keys()) == {
                "last_run_at",
                "last_result",
                "next_run_at",
                "interval_seconds",
                "paused",
                "history",
            }
