"""Indexer back-off: an indexer that refuses grabs (429 or 5xx) is paused as a
whole, for longer after each refusal in a row; a good grab resets it.

Everything here is mocked: no request leaves the test (never Prowlarr, never a
tracker)."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.download import DownloadClientUnavailable
from bindarr.indexers import Release
from bindarr.main import app
from bindarr.models import Author, BlocklistEntry, Book, Grab, GrabStatus, IndexerStatus, MediaFormat
from bindarr.services import grab_sweep, indexer_status, notifications, seeding


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    sent = []
    monkeypatch.setattr(notifications, "emit", lambda event, **kw: sent.append((event, kw)))

    async def pmap(force=False):
        return {}

    async def apply(client, info_hash, private):
        return None

    monkeypatch.setattr(seeding, "privacy_map", pmap)
    monkeypatch.setattr(seeding, "apply", apply)
    yield sent
    Base.metadata.drop_all(engine)


def _book(title="Hyperion") -> int:
    with SessionLocal() as s:
        author = s.query(Author).filter_by(name="Dan Simmons").first()
        if author is None:
            author = Author(name="Dan Simmons")
            s.add(author)
            s.flush()
        book = Book(title=title, author_id=author.id, want_ebook=True, monitored=True)
        s.add(book)
        s.commit()
        return book.id


def _r(title, indexer, seeders=5, guid=None) -> Release:
    return Release(
        guid=guid or f"{indexer}-{title}",
        title=title,
        indexer=indexer,
        protocol="torrent",
        size_bytes=5 * 1024 * 1024,
        seeders=seeders,
        download_url=f"http://prowlarr.invalid/{indexer}/{title}",
    )


class FakeIndexer:
    def __init__(self, releases):
        self.releases = releases

    async def search(self, query, categories=None):
        return [r for r in self.releases if query.split()[-1] in r.title]


class FakeClient:
    name = "qbittorrent"
    label = "qBittorrent"
    protocol = "torrent"

    def __init__(self, refuse=None):
        self.refuse = refuse or {}  # indexer -> error text
        self.added = []

    async def add(self, url, category=None):
        for ix, err in self.refuse.items():
            if f"/{ix}/" in url:
                raise DownloadClientUnavailable(err)
        self.added.append(url)
        return "a" * 40


REFUSED_429 = "Download refused (HTTP 429): no details"
REFUSED_500 = "Download refused (HTTP 500): no details"


# --- rules ----------------------------------------------------------------------

def test_what_counts_as_a_refusal():
    assert indexer_status.is_refusal(REFUSED_429)
    assert indexer_status.is_refusal(REFUSED_500)
    assert indexer_status.is_refusal("[limit] Download refused (HTTP 503): busy")
    assert indexer_status.is_refusal("Indexer Grab limit of 5 reached")
    # The download client's own trouble or a bad file is not the indexer's refusal.
    assert not indexer_status.is_refusal("qBittorrent returned HTTP 503")
    assert not indexer_status.is_refusal("Download refused (HTTP 404): gone")
    assert not indexer_status.is_refusal("qBittorrent rejected the torrent")


def test_pause_grows_and_caps_at_a_day_then_resets():
    t0 = datetime(2026, 12, 28, 12, 0)
    steps = []
    with SessionLocal() as s:
        for _ in range(9):
            row = indexer_status.record_failure(s, "PrivateBooks", REFUSED_429, now=t0)
            steps.append(row.paused_until - t0)
        assert steps[:7] == [
            timedelta(minutes=5), timedelta(minutes=15), timedelta(hours=1),
            timedelta(hours=3), timedelta(hours=6), timedelta(hours=12), timedelta(hours=24),
        ]
        assert steps[7] == steps[8] == timedelta(hours=24)
        assert set(indexer_status.paused(s, now=t0)) == {"PrivateBooks"}
        assert indexer_status.paused(s, now=t0 + timedelta(hours=25)) == {}

        indexer_status.record_success(s, "PrivateBooks", now=t0)
        row = s.get(IndexerStatus, "PrivateBooks")
        assert row.failures == 0 and row.paused_until is None
        # The next refusal starts from 5 minutes again.
        row = indexer_status.record_failure(s, "PrivateBooks", REFUSED_429, now=t0)
        assert row.paused_until - t0 == timedelta(minutes=5)


# --- the grab sweep ------------------------------------------------------------

async def test_a_refusal_pauses_the_indexer_and_the_sweep_moves_on(_reset_db):
    sent = _reset_db
    first = _book("Hyperion")
    second = _book("Endymion")
    ix = FakeIndexer([
        _r("Dan Simmons - Hyperion [EPUB]", "PrivateBooks", seeders=50),
        _r("Dan Simmons - Hyperion [EPUB]", "PublicBooks", seeders=5, guid="pub-h"),
        _r("Dan Simmons - Endymion [EPUB]", "PrivateBooks", seeders=50),
        _r("Dan Simmons - Endymion [EPUB]", "PublicBooks", seeders=5, guid="pub-e"),
    ])
    client = FakeClient(refuse={"PrivateBooks": REFUSED_429})

    assert await grab_sweep._grab_one(first, MediaFormat.EBOOK, None, ix, client) is False
    with SessionLocal() as s:
        row = s.get(IndexerStatus, "PrivateBooks")
        assert row.failures == 1 and row.paused_until is not None
        # Not the release's fault: nothing goes on the blocklist.
        assert s.query(BlocklistEntry).count() == 0
        failed = s.query(Grab).filter_by(status=GrabStatus.FAILED).one()
        assert failed.indexer == "PrivateBooks"
    events = [e for e, _ in sent]
    assert events == ["indexer_paused"]  # one alert, no grab_failed
    assert sent[0][1]["indexer"] == "PrivateBooks"

    # The next book doesn't ask the paused indexer again: it takes the other one.
    assert await grab_sweep._grab_one(second, MediaFormat.EBOOK, None, ix, client) is True
    assert client.added == ["http://prowlarr.invalid/PublicBooks/Dan Simmons - Endymion [EPUB]"]
    with SessionLocal() as s:
        assert s.get(IndexerStatus, "PrivateBooks").failures == 1  # not asked, not counted
    assert [e for e, _ in sent] == ["indexer_paused"]


async def test_a_server_error_never_blocklists_the_release(_reset_db):
    book = _book()
    ix = FakeIndexer([_r("Dan Simmons - Hyperion [EPUB]", "PrivateBooks")])
    client = FakeClient(refuse={"PrivateBooks": REFUSED_500})
    await grab_sweep._grab_one(book, MediaFormat.EBOOK, None, ix, client)
    with SessionLocal() as s:
        assert s.query(BlocklistEntry).count() == 0
        assert s.get(IndexerStatus, "PrivateBooks").paused_until is not None


async def test_only_paused_indexers_left_counts_no_miss(_reset_db):
    book = _book()
    with SessionLocal() as s:
        indexer_status.record_failure(s, "PrivateBooks", REFUSED_429)
        s.commit()
    ix = FakeIndexer([_r("Dan Simmons - Hyperion [EPUB]", "PrivateBooks")])
    client = FakeClient()
    assert await grab_sweep._grab_one(book, MediaFormat.EBOOK, None, ix, client) is False
    assert client.added == []
    with SessionLocal() as s:
        assert s.query(Grab).count() == 0


async def test_another_failure_still_blocklists_and_alerts(_reset_db):
    sent = _reset_db
    book = _book()
    ix = FakeIndexer([_r("Dan Simmons - Hyperion [EPUB]", "PublicBooks")])
    client = FakeClient(refuse={"PublicBooks": "qBittorrent rejected the torrent"})
    await grab_sweep._grab_one(book, MediaFormat.EBOOK, None, ix, client)
    with SessionLocal() as s:
        assert s.query(BlocklistEntry).count() == 1
        assert s.query(IndexerStatus).count() == 0
    assert [e for e, _ in sent] == ["grab_failed"]


async def test_a_good_grab_ends_the_count(_reset_db):
    book = _book()
    with SessionLocal() as s:
        row = indexer_status.record_failure(s, "PublicBooks", REFUSED_429)
        row.paused_until = datetime(2000, 1, 1)  # the pause has run out
        s.commit()
    ix = FakeIndexer([_r("Dan Simmons - Hyperion [EPUB]", "PublicBooks")])
    assert await grab_sweep._grab_one(book, MediaFormat.EBOOK, None, ix, FakeClient()) is True
    with SessionLocal() as s:
        row = s.get(IndexerStatus, "PublicBooks")
        assert row.failures == 0 and row.last_success_at is not None


# --- API and health --------------------------------------------------------------

def test_status_resume_and_health(monkeypatch):
    with SessionLocal() as s:
        indexer_status.record_failure(s, "PrivateBooks", REFUSED_429)
        s.commit()

    from bindarr.api import system

    async def probe():
        return {"configured": False, "ok": False}

    monkeypatch.setattr(system, "_probe_prowlarr", probe)
    monkeypatch.setattr(system, "_probe_download_client", probe)

    with TestClient(app) as c:
        body = c.get("/api/indexers/status").json()
        assert body["indexers"][0]["name"] == "PrivateBooks"
        assert body["indexers"][0]["paused"] is True
        assert body["indexers"][0]["paused_until"].endswith("+00:00")

        health = c.get("/api/system/health").json()
        assert health["indexers"]["ok"] is False
        assert [p["name"] for p in health["indexers"]["paused"]] == ["PrivateBooks"]

        r = c.post("/api/indexers/status/PrivateBooks/resume")
        assert r.status_code == 200
        assert r.json()["indexers"][0]["paused"] is False
        assert c.get("/api/system/health").json()["indexers"]["ok"] is True
        assert c.post("/api/indexers/status/PrivateBooks/resume").status_code == 404


def test_the_alert_reads_well():
    embed = notifications.build_embed("indexer_paused", {
        "indexer": "PrivateBooks", "failures": 3, "reason": REFUSED_429,
        "paused_until": "2026-12-28T15:00:00+00:00", "book_title": "Hyperion",
    })
    assert embed["title"] == "⏸️ Indexer paused: PrivateBooks"
    assert "2026-12-28 15:00 UTC" in embed["description"] or "15:00 UTC" in embed["description"]
    assert "refusal 3 in a row" in embed["description"]


async def test_a_manual_grab_refusal_pauses_too_and_says_until_when(monkeypatch, _reset_db):
    from fastapi import HTTPException

    from bindarr.api import _library

    book = _book()
    monkeypatch.setattr(_library, "get_active_client", lambda: FakeClient(refuse={"PrivateBooks": REFUSED_429}))
    payload = _library.GrabIn(
        title="Dan Simmons - Hyperion [EPUB]",
        download_url="http://prowlarr.invalid/PrivateBooks/x",
        indexer="PrivateBooks",
        protocol="torrent",
    )
    with SessionLocal() as s, pytest.raises(HTTPException) as err:
        await _library.grab_release(s, book, "ebook", payload)
    assert err.value.status_code == 502
    assert "PrivateBooks is paused until" in err.value.detail
    with SessionLocal() as s:
        assert s.get(IndexerStatus, "PrivateBooks").failures == 1
    assert [e for e, _ in _reset_db] == ["indexer_paused"]


async def test_a_passkey_in_the_clients_error_is_never_stored_or_sent(_reset_db):
    """History shows Grab.error to Users too, and alerts carry it: a tracker's
    download address in the client's error must lose its key."""
    sent = _reset_db
    book = _book()
    ix = FakeIndexer([_r("Dan Simmons - Hyperion [EPUB]", "PublicBooks")])
    err = "Client error '404 Not Found' for url 'https://tracker.invalid/download.php?id=1&torrent_pass=NOT-A-REAL-PASS'"
    client = FakeClient(refuse={"PublicBooks": err})
    await grab_sweep._grab_one(book, MediaFormat.EBOOK, None, ix, client)
    with SessionLocal() as s:
        failed = s.query(Grab).filter_by(status=GrabStatus.FAILED).one()
        assert "NOT-A-REAL-PASS" not in failed.error and "torrent_pass=***" in failed.error
    assert sent and all("NOT-A-REAL-PASS" not in str(ctx) for _, ctx in sent)


async def test_a_refusal_is_still_seen_when_the_error_holds_a_key(_reset_db):
    book = _book()
    ix = FakeIndexer([_r("Dan Simmons - Hyperion [EPUB]", "PrivateBooks")])
    client = FakeClient(refuse={"PrivateBooks": REFUSED_429 + " apikey=NOT-A-REAL-KEY"})
    await grab_sweep._grab_one(book, MediaFormat.EBOOK, None, ix, client)
    with SessionLocal() as s:
        assert s.get(IndexerStatus, "PrivateBooks").paused_until is not None
        assert "NOT-A-REAL-KEY" not in s.query(Grab).one().error


async def test_a_manual_grab_refusal_keeps_and_sends_no_passkey(monkeypatch, _reset_db):
    from fastapi import HTTPException

    from bindarr.api import _library

    book = _book()
    err = REFUSED_429 + " for url 'https://tracker.invalid/download.php?torrent_pass=NOT-A-REAL-PASS'"
    monkeypatch.setattr(_library, "get_active_client", lambda: FakeClient(refuse={"PrivateBooks": err}))
    payload = _library.GrabIn(
        title="Dan Simmons - Hyperion [EPUB]",
        download_url="http://prowlarr.invalid/PrivateBooks/x",
        indexer="PrivateBooks",
        protocol="torrent",
    )
    with SessionLocal() as s, pytest.raises(HTTPException) as raised:
        await _library.grab_release(s, book, "ebook", payload)
    assert "NOT-A-REAL-PASS" not in raised.value.detail
    with SessionLocal() as s:
        row = s.get(IndexerStatus, "PrivateBooks")
        assert row.paused_until is not None and "NOT-A-REAL-PASS" not in row.last_error
    assert _reset_db and all("NOT-A-REAL-PASS" not in str(ctx) for _, ctx in _reset_db)


def test_keys_older_builds_stored_are_blanked_and_a_second_run_writes_nothing():
    from bindarr.services import old_errors

    book_id = _book()
    with SessionLocal() as s:
        s.add(Grab(book_id=book_id, release_title="r1", format=MediaFormat.EBOOK, status=GrabStatus.FAILED,
                   error="refused: https://t.invalid/download.php?torrent_pass=NOT-A-REAL-PASS"))
        s.add(Grab(book_id=book_id, release_title="r2", format=MediaFormat.EBOOK, status=GrabStatus.FAILED,
                   error="torrent file is invalid"))
        s.add(BlocklistEntry(book_id=book_id, format=MediaFormat.EBOOK, release_title="r1",
                             reason="refused: passkey=NOT-A-REAL-PASS"))
        s.add(IndexerStatus(name="PrivateBooks", failures=1, last_error="429 apikey=NOT-A-REAL-KEY"))
        s.commit()
    assert old_errors.redact_stored_errors() == 3
    assert old_errors.redact_stored_errors() == 0
    with SessionLocal() as s:
        assert sorted(g.error for g in s.query(Grab)) == [
            "refused: https://t.invalid/download.php?torrent_pass=***", "torrent file is invalid"]
        assert s.query(BlocklistEntry).one().reason == "refused: passkey=***"
        assert s.get(IndexerStatus, "PrivateBooks").last_error == "429 apikey=***"
