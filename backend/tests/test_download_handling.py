"""Search back-off, seeding rules, prefer private, blocklist,
download care (stalled/failed/missing, removal of finished public torrents),
recycle bin and Kavita path mapping."""

from __future__ import annotations

import csv
from datetime import datetime, timedelta

import pytest

from bindarr import runtime_config
from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.download.base import DownloadJob
from bindarr.indexers import Release
from bindarr.models import (
    Author,
    BlocklistEntry,
    Book,
    Grab,
    GrabStatus,
    MediaFormat,
    SearchState,
)
from bindarr.organize import recycle
from bindarr.services import blocklist, download_care, kavita, notifications, search_backoff, seeding
from bindarr.services.grab_sweep import pick_release
from bindarr.services.queue_watcher import _landed


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    sent = []
    monkeypatch.setattr(notifications, "emit", lambda event, **kw: sent.append((event, kw)))
    yield sent
    Base.metadata.drop_all(engine)


def _book(session, title="X") -> Book:
    author = Author(name="A")
    session.add(author)
    session.flush()
    book = Book(title=title, author_id=author.id, want_ebook=True)
    session.add(book)
    session.flush()
    return book


def _r(**kw) -> Release:
    base = dict(guid=kw.pop("guid", "g"), title=kw.pop("title", "Book [EPUB]"),
                indexer=kw.pop("indexer", "test"), protocol="torrent",
                size_bytes=5 * 1024 * 1024, seeders=kw.pop("seeders", 5))
    base.update(kw)
    return Release(**base)


def _job(h, **kw) -> DownloadJob:
    base = dict(client_id=h, name="n", progress=0.5, state="downloading", category="bindarr",
                completed=False)
    base.update(kw)
    return DownloadJob(**base)


class FakeClient:
    def __init__(self):
        self.removed = []
        self.limits = []

    async def remove(self, client_id, delete_files=False):
        self.removed.append((client_id, delete_files))

    async def set_share_limits(self, client_id, ratio, minutes, inactive=-2):
        self.limits.append((client_id, ratio, minutes, inactive))


# --- 1. search back-off -------------------------------------------------------

def test_wait_hours_steps_and_cap():
    assert [search_backoff.wait_hours(m, 24) for m in range(8)] == [0, 1, 3, 6, 12, 24, 24, 24]
    assert search_backoff.wait_hours(4, 6) == 6
    assert search_backoff.wait_hours(5, 0) == 0  # 0 turns the back-off off


def test_pick_due_rotates_never_searched_first_and_skips_waiting():
    now = datetime(2026, 12, 10, 12, 0)
    with SessionLocal() as s:
        ids = [_book(s, f"B{i}").id for i in range(4)]
        # B0 searched 30 min ago with 1 miss (waits 1 h) -> not due.
        s.add(SearchState(book_id=ids[0], format=MediaFormat.EBOOK,
                          last_searched_at=now - timedelta(minutes=30), misses=1))
        # B1 searched 10 h ago with 3 misses (waits 6 h) -> due, searched long ago.
        s.add(SearchState(book_id=ids[1], format=MediaFormat.EBOOK,
                          last_searched_at=now - timedelta(hours=10), misses=3))
        # B2 searched 2 h ago, 0 misses -> due.
        s.add(SearchState(book_id=ids[2], format=MediaFormat.EBOOK,
                          last_searched_at=now - timedelta(hours=2), misses=0))
        s.commit()
        targets = [(i, MediaFormat.EBOOK, None) for i in ids]
        picked = search_backoff.pick_due(s, targets, limit=3, now=now)
    # B3 never searched first, then oldest search (B1), then B2; B0 still waiting.
    assert [t[0] for t in picked] == [ids[3], ids[1], ids[2]]


def test_record_counts_misses_and_resets_on_find():
    with SessionLocal() as s:
        b = _book(s)
        search_backoff.record(s, b.id, MediaFormat.EBOOK, False)
        search_backoff.record(s, b.id, MediaFormat.EBOOK, False)
        s.commit()
        st = s.query(SearchState).one()
        assert st.misses == 2 and st.last_searched_at is not None
        search_backoff.record(s, b.id, MediaFormat.EBOOK, None)  # search error: no miss
        assert st.misses == 2
        search_backoff.record(s, b.id, MediaFormat.EBOOK, True)
        assert st.misses == 0
        search_backoff.reset(s, b.id, MediaFormat.EBOOK)
        assert st.last_searched_at is None


# --- 2/3. seeding rules and prefer private ------------------------------------

PMAP = {"privatebooks": "private", "publicsite": "public", "otherpublic": "public"}


def test_is_private_from_prowlarr_list():
    assert seeding.is_private("PrivateBooks", PMAP) is True
    assert seeding.is_private("PublicSite", PMAP) is False
    assert seeding.is_private("Unknown Site", PMAP) is None
    assert seeding.is_private("PrivateBooks", {}) is None  # no built-in names: unknown
    assert seeding.treat_as_private(None) is True


def test_wanted_limits_public_and_private():
    assert seeding.wanted_limits(True) == (-1.0, -1, -1)
    assert seeding.wanted_limits(False) == (0.01, 1, -2)
    runtime_config.set_("public_seed_ratio", "0.5")
    runtime_config.set_("public_seed_minutes", "60")
    assert seeding.wanted_limits(False) == (0.5, 60, -2)


def test_limits_match():
    assert seeding.limits_match(_job("a", ratio_limit=-1, seeding_time_limit=-1), True)
    assert not seeding.limits_match(_job("a", ratio_limit=-2, seeding_time_limit=-2), True)
    assert seeding.limits_match(_job("a", ratio_limit=0.01, seeding_time_limit=1), False)
    assert seeding.limits_match(_job("a"), True)  # not reported -> leave alone


def test_pick_release_prefers_private_when_asked():
    priv = _r(title="Book [EPUB]", indexer="PrivateBooks", seeders=2, guid="m")
    pub = _r(title="Book [EPUB]", indexer="PublicSite", seeders=90, guid="p")
    assert pick_release([priv, pub]).guid == "p"  # unchanged default: seeders win
    prefer = lambda r: seeding.is_private(r.indexer, PMAP) is True  # noqa: E731
    assert pick_release([priv, pub], prefer=prefer).guid == "m"


# --- 4. blocklist ---------------------------------------------------------------

def test_limit_errors_are_recognised():
    assert blocklist.is_limit_error("Client error '429 Too Many Requests'")
    assert blocklist.is_limit_error("Indexer Grab limit of 5 reached")
    assert not blocklist.is_limit_error("torrent file is invalid")


def test_skip_titles_and_migration():
    now = datetime.now()
    with SessionLocal() as s:
        b = _book(s)
        s.add(Grab(book_id=b.id, release_title="dead one", indexer="PublicSite",
                   format=MediaFormat.EBOOK, status=GrabStatus.FAILED, error="bad torrent"))
        s.add(Grab(book_id=b.id, release_title="private limited", indexer="PrivateBooks",
                   format=MediaFormat.EBOOK, status=GrabStatus.FAILED,
                   error=blocklist.LIMIT_TAG + "429", created_at=now - timedelta(hours=1)))
        s.add(Grab(book_id=b.id, release_title="old limited", indexer="PrivateBooks",
                   format=MediaFormat.EBOOK, status=GrabStatus.FAILED,
                   error=blocklist.LIMIT_TAG + "429", created_at=now - timedelta(hours=30)))
        s.commit()
        assert blocklist.migrate_failed_grabs(s) == 1
        assert blocklist.migrate_failed_grabs(s) == 0  # idempotent
        s.commit()
        skip = blocklist.skip_titles(s, b.id, MediaFormat.EBOOK, now=now)
    assert skip == {"dead one", "private limited"}


# --- 4/5. download care ---------------------------------------------------------

def _grab(s, book, h, private, status=GrabStatus.GRABBED, **kw):
    g = Grab(book_id=book.id, release_title=f"rel {h}", info_hash=h, indexer="x",
             format=MediaFormat.EBOOK, status=status, private=private, **kw)
    s.add(g)
    s.flush()
    return g


@pytest.fixture
def no_prowlarr(monkeypatch):
    async def pmap(force=False):
        return {}
    monkeypatch.setattr(seeding, "privacy_map", pmap)


async def test_stalled_public_download_fails_blocklists_and_is_removed(no_prowlarr, _reset_db):
    now = datetime(2026, 12, 10, 12, 0)
    client = FakeClient()
    with SessionLocal() as s:
        b = _book(s)
        g = _grab(s, b, "aa", False, progress_seen=0.4,
                  progress_changed_at=now - timedelta(hours=7))
        s.commit()
        out = await download_care.run(s, client, {"aa": _job("aa", progress=0.4)}, now=now)
        assert out["failed"] == 1
        assert g.status == GrabStatus.FAILED
        assert s.query(BlocklistEntry).one().release_title == "rel aa"
    assert ("aa", True) in client.removed
    assert _reset_db and _reset_db[-1][0] == "grab_failed"


async def test_stalled_private_download_is_only_flagged(no_prowlarr):
    now = datetime(2026, 12, 10, 12, 0)
    client = FakeClient()
    with SessionLocal() as s:
        b = _book(s)
        g = _grab(s, b, "bb", True, progress_seen=0.4,
                  progress_changed_at=now - timedelta(hours=7))
        s.commit()
        out = await download_care.run(s, client, {"bb": _job("bb", progress=0.4)}, now=now)
        assert out["flagged"] == 1
        assert g.status == GrabStatus.GRABBED
        assert g.error.startswith(download_care.FLAG_PREFIX)
        assert s.query(BlocklistEntry).count() == 0
        # Flag only once.
        out2 = await download_care.run(s, client, {"bb": _job("bb", progress=0.4)}, now=now)
        assert out2["flagged"] == 0
    assert client.removed == []


async def test_progress_or_pause_restarts_the_clock(no_prowlarr):
    now = datetime(2026, 12, 10, 12, 0)
    client = FakeClient()
    with SessionLocal() as s:
        b = _book(s)
        g = _grab(s, b, "cc", False, progress_seen=0.4,
                  progress_changed_at=now - timedelta(hours=7))
        h = _grab(s, b, "dd", False, progress_seen=0.4,
                  progress_changed_at=now - timedelta(hours=7))
        s.commit()
        jobs = {"cc": _job("cc", progress=0.5), "dd": _job("dd", progress=0.4, state="stoppedDL")}
        out = await download_care.run(s, client, jobs, now=now)
        assert out["failed"] == 0
        assert g.progress_changed_at == now and h.progress_changed_at == now


async def test_missing_download_is_dropped_after_grace(no_prowlarr):
    now = datetime(2026, 12, 10, 12, 0)
    client = FakeClient()
    with SessionLocal() as s:
        b = _book(s)
        g = _grab(s, b, "ee", True)
        s.commit()
        await download_care.run(s, client, {}, now=now)
        assert g.status == GrabStatus.GRABBED  # first sighting: grace period
        await download_care.run(s, client, {}, now=now + timedelta(minutes=11))
        assert g.status == GrabStatus.FAILED
        assert s.query(BlocklistEntry).count() == 0  # not the release's fault


async def test_seeding_limits_reconciled(monkeypatch):
    async def pmap(force=False):
        return PMAP
    monkeypatch.setattr(seeding, "privacy_map", pmap)
    client = FakeClient()
    with SessionLocal() as s:
        b = _book(s)
        g = Grab(book_id=b.id, release_title="private one", info_hash="ff", indexer="PrivateBooks",
                 format=MediaFormat.EBOOK, status=GrabStatus.IMPORTED)
        s.add(g)
        s.commit()
        job = _job("ff", progress=1.0, state="stalledUP", completed=True,
                   ratio_limit=-2, seeding_time_limit=-2)
        out = await download_care.run(s, client, {"ff": job})
        assert g.private is True
    assert out["limits_set"] == 1
    assert client.limits == [("ff", -1.0, -1, -1)]
    assert client.removed == []  # private never removed


async def test_finished_public_torrent_removed_once_seeding_done(no_prowlarr):
    client = FakeClient()
    with SessionLocal() as s:
        b = _book(s)
        g = _grab(s, b, "gg", False, status=GrabStatus.IMPORTED)
        s.commit()
        seeding_job = _job("gg", progress=1.0, state="stalledUP", completed=True,
                           ratio_limit=0.01, seeding_time_limit=1)
        await download_care.run(s, client, {"gg": seeding_job})
        assert client.removed == []
        done_job = seeding_job.model_copy(update={"state": "stoppedUP"})
        out = await download_care.run(s, client, {"gg": done_job})
        assert out["removed"] == 1 and g.removed_from_client_at is not None
        await download_care.run(s, client, {"gg": done_job})
    assert client.removed == [("gg", True)]


# --- 6. recycle bin -------------------------------------------------------------

def test_recycle_moves_and_logs(tmp_path, monkeypatch):
    lib = tmp_path / "library"
    monkeypatch.setenv("BINDARR_LIBRARY_DIR", str(lib))
    f = lib / "Author" / "Book" / "book.epub"
    f.parent.mkdir(parents=True)
    f.write_text("x")
    bin_dir = tmp_path / "To Delete"
    runtime_config.set_("recycle_bin_path", str(bin_dir))
    assert recycle.remove(f, "test") == "recycled"
    assert not f.exists()
    moved = list(bin_dir.rglob("book.epub"))
    assert len(moved) == 1 and "Author" in str(moved[0])
    rows = list(csv.reader(open(bin_dir / "_moves_log.csv", encoding="utf-8")))
    assert rows[0] == recycle.LOG_HEADER and rows[1][1] == "moved"
    # A second file with the same name is kept apart.
    f.write_text("y")
    recycle.remove(f, "test")
    assert len(list(bin_dir.rglob("book*.epub"))) == 2


def test_recycle_off_deletes(tmp_path):
    f = tmp_path / "library" / "a.epub"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("x")
    assert recycle.remove(f, "t") == "deleted" and not f.exists()
    assert recycle.remove(f, "t") == "missing"


# --- 7. Kavita ------------------------------------------------------------------

def test_kavita_path_mapping():
    pairs = kavita.parse_map(kavita.DEFAULT_PATH_MAP)
    assert kavita.map_path("/library/Comics/Saga/Saga 01.cbz", pairs) == "/comics/Saga/Saga 01.cbz"
    assert kavita.map_path("/library/Ebooks/x.epub", pairs) is None
    assert kavita.folders_for(
        ["/library/Comics/Saga/Saga 01.cbz", "/library/Comics/Saga/Saga 02.cbz",
         "/library/Magazines/Wired/Wired 2026-01.pdf", "/library/Audiobooks/A/B"],
        pairs,
    ) == ["/comics/Saga", "/magazines/Wired"]


async def test_kavita_scan_skipped_when_not_configured():
    assert await kavita.scan_after_import(["/library/Comics/x/y.cbz"]) == 0


# --- copy-job partial folders ---------------------------------------------------

def test_landed_ignores_rsync_partial(tmp_path):
    d = tmp_path / "t"
    (d / ".rsync-partial").mkdir(parents=True)
    (d / ".rsync-partial" / "a.m4b").write_bytes(b"x" * 100)
    job = _job("hh", content_path=str(d), size_bytes=100, completed=True)
    assert _landed(job) is False
    (d / "a.m4b").write_bytes(b"x" * 100)
    assert _landed(job) is True
