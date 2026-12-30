"""0.7.2: the three security fixes from 0.8.0 that affect 0.7.1.

1. The health check left a settings row per call; with sign-in off anyone who
   could reach the address could add rows.
2. A download client's refusal was stored in History and the blocklist and
   sent in the alert as it was, tracker passkey and all; old rows are blanked
   at startup.
3. A request body with NaN, 1e999 or deep nesting answered 500, and the 422
   repeated what was typed (passwords too).
"""

from __future__ import annotations

import asyncio
import json
import math

import pytest
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

from bindarr import runtime_config, security
from bindarr.api import system
from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.download import DownloadClientUnavailable
from bindarr.indexers import Release
from bindarr.main import _odd_input, app
from bindarr.models import Author, BlocklistEntry, Book, Grab, GrabStatus, MediaFormat, Setting
from bindarr.services import grab_sweep, notifications, old_errors, seeding

PASS = "NOT-A-REAL-PASS"


@pytest.fixture(autouse=True)
def _reset(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    runtime_config.set_("auto_backup_enabled", "false")
    sent = []
    monkeypatch.setattr(notifications, "emit", lambda event, **kw: sent.append((event, kw)))
    yield sent
    Base.metadata.drop_all(engine)


def _probe_rows() -> list[str]:
    with SessionLocal() as s:
        return [r.key for r in s.query(Setting).filter(Setting.key.like("%health%probe%"))]


# --- 1. health rows -------------------------------------------------------------

def test_health_needs_sign_in_unless_sign_in_is_off(monkeypatch):
    monkeypatch.setattr(security, "DEFAULT_AUTH_METHOD", "forms")
    runtime_config.set_("auth_method", "forms")
    with TestClient(app) as c:
        assert c.get("/api/system/health").status_code == 401
    runtime_config.set_("auth_method", "none")
    with TestClient(app) as c:
        assert c.get("/api/system/health").status_code == 200


def test_health_leaves_no_row_however_often_it_is_called(monkeypatch):
    runtime_config.set_("auth_method", "none")
    with TestClient(app) as c:
        for _ in range(5):
            assert c.get("/api/system/health").json()["db_write"] == {"ok": True}
    assert _probe_rows() == []


def test_rows_0_7_1_left_are_removed_at_startup():
    for k in ("_health_probe_ab12cd34", "_health_probe_ffff0000", "_health_probe"):
        runtime_config.set_(k, "")
    runtime_config.set_("healthXprobe_keep", "x")  # LIKE's _ is escaped: not removed
    assert system.remove_probe_rows() == 3
    assert system.remove_probe_rows() == 0
    assert _probe_rows() == ["healthXprobe_keep"]


# --- 2. passkeys in a client's refusal --------------------------------------------

class _Indexer:
    async def search(self, query, categories=None):
        return [Release(guid="g", title="Dan Simmons - Hyperion [EPUB]", indexer="PublicBooks",
                        protocol="torrent", size_bytes=5 * 1024 * 1024, seeders=5,
                        download_url="http://prowlarr.invalid/1")]


class _RefusingClient:
    name = "qbittorrent"
    label = "qBittorrent"
    protocol = "torrent"

    def __init__(self, error):
        self.error = error

    async def add(self, url, category=None):
        raise DownloadClientUnavailable(self.error)


def _book() -> int:
    with SessionLocal() as s:
        a = Author(name="Dan Simmons")
        s.add(a)
        s.flush()
        b = Book(title="Hyperion", author_id=a.id, want_ebook=True, monitored=True)
        s.add(b)
        s.commit()
        return b.id


@pytest.fixture
def no_prowlarr(monkeypatch):
    async def pmap(force=False):
        return {}
    monkeypatch.setattr(seeding, "privacy_map", pmap)


async def test_a_passkey_in_the_clients_refusal_is_never_stored_or_sent(_reset, no_prowlarr):
    sent = _reset
    err = f"Client error '404 Not Found' for url 'https://tracker.invalid/download.php?id=1&torrent_pass={PASS}'"
    await grab_sweep._grab_one(_book(), MediaFormat.EBOOK, None, _Indexer(), _RefusingClient(err))
    with SessionLocal() as s:
        failed = s.query(Grab).filter_by(status=GrabStatus.FAILED).one()
        assert PASS not in failed.error and "torrent_pass=***" in failed.error
        assert all(PASS not in (e.reason or "") for e in s.query(BlocklistEntry))
        assert s.query(BlocklistEntry).count() == 1
    assert sent and all(PASS not in str(kw) for _, kw in sent)


async def test_a_grab_limit_is_still_seen_when_the_refusal_holds_a_key(_reset, no_prowlarr):
    key = "NOTAREALPASSKEY0000"  # tracker passkeys in paths are letters and digits
    err = f"Client error '429 Too Many Requests' for url 'https://t.invalid/dl/{key}'"
    await grab_sweep._grab_one(_book(), MediaFormat.EBOOK, None, _Indexer(), _RefusingClient(err))
    with SessionLocal() as s:
        assert s.query(BlocklistEntry).count() == 0  # a limit, not the release's fault
        assert key not in s.query(Grab).one().error


def test_keys_0_7_1_stored_are_blanked_at_startup_and_a_second_run_writes_nothing():
    book_id = _book()
    with SessionLocal() as s:
        s.add(Grab(book_id=book_id, release_title="r1", format=MediaFormat.EBOOK, status=GrabStatus.FAILED,
                   error=f"refused: https://t.invalid/download.php?torrent_pass={PASS}"))
        s.add(Grab(book_id=book_id, release_title="r2", format=MediaFormat.EBOOK, status=GrabStatus.FAILED,
                   error="torrent file is invalid"))
        s.add(BlocklistEntry(book_id=book_id, format=MediaFormat.EBOOK, release_title="r1",
                             reason=f"refused: passkey={PASS}"))
        s.commit()
    assert old_errors.redact_stored_errors() == 2
    assert old_errors.redact_stored_errors() == 0
    with SessionLocal() as s:
        errors = sorted(g.error for g in s.query(Grab))
        assert errors == ["refused: https://t.invalid/download.php?torrent_pass=***", "torrent file is invalid"]
        assert s.query(BlocklistEntry).one().reason == "refused: passkey=***"


# --- 3. the 422 ----------------------------------------------------------------

@pytest.mark.parametrize("raw", [b'{"username": NaN}', b'{"username": 1e999}', b'{"username": -Infinity}',
                                 b'{"username": ' + b"[" * 50_000 + b"]" * 50_000 + b"}"])
def test_odd_bodies_are_refused_never_500(raw, monkeypatch):
    monkeypatch.setattr(security, "DEFAULT_AUTH_METHOD", "forms")
    runtime_config.set_("auth_method", "forms")
    with TestClient(app) as c:
        r = c.post("/api/auth/login", content=raw, headers={"Content-Type": "application/json"})
        # Deep nesting may already be refused by the JSON reader (400), by
        # Python version; NaN and infinity reach the 422.
        assert r.status_code in (400, 422), (raw[:30], r.status_code, r.text[:200])
        assert r.json()["detail"]


def test_a_typed_password_is_not_repeated(monkeypatch):
    monkeypatch.setattr(security, "DEFAULT_AUTH_METHOD", "forms")
    runtime_config.set_("auth_method", "forms")
    with TestClient(app) as c:
        r = c.post("/api/auth/login", json={"username": ["x"], "password": PASS})
        assert r.status_code == 422 and PASS not in r.text


def test_the_422_never_repeats_the_input_however_deep():
    """Called directly, so it doesn't depend on the Python version's recursion limit."""
    deep: list = []
    for _ in range(50_000):
        deep = [deep]
    exc = RequestValidationError([
        {"loc": ("body", "username"), "msg": "Input should be a valid string", "type": "string_type", "input": deep},
        {"loc": ("body", "a"), "msg": "bad", "type": "float_type", "input": math.nan, "ctx": {"error": ValueError("x")}},
        {"loc": ("body", "password"), "msg": "too short", "type": "string_too_short", "input": PASS},
    ])
    r = asyncio.run(_odd_input(None, exc))
    assert r.status_code == 422
    body = json.loads(r.body)
    assert body["detail"][0] == {"loc": ["body", "username"], "msg": "Input should be a valid string", "type": "string_type"}
    assert all(set(e) == {"loc", "msg", "type"} for e in body["detail"])
    assert PASS.encode() not in r.body
