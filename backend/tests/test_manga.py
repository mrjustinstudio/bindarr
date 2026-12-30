"""Manga: AniList search, volumes from AniList and MangaDex, matching packs,
filing a pack's volumes. Every HTTP call is answered by a fake
(httpx.MockTransport); no request leaves the test."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text

from bindarr import migrations
from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.indexers import Release, categories_for
from bindarr.main import app
from bindarr.metadata import anilist, mangadex
from bindarr.models import Author, Book, Grab, GrabStatus, MediaFormat, Series
from bindarr.services import grab_sweep, manga, notifications, seeding, serial_names
from bindarr.services.import_pipeline import import_grab


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.delenv("BINDARR_LIBRARY_DIR", raising=False)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    anilist.clear_cache()
    monkeypatch.setattr(notifications, "emit", lambda event, **kw: None)

    async def pmap(force=False):
        return {}

    async def apply(client, info_hash, private):
        return None

    monkeypatch.setattr(seeding, "privacy_map", pmap)
    monkeypatch.setattr(seeding, "apply", apply)
    yield
    Base.metadata.drop_all(engine)


MEDIA = {
    "id": 30013,
    "title": {"romaji": "ONE PIECE", "english": "One Piece", "native": "ワンピース"},
    "synonyms": ["OP"],
    "format": "MANGA",
    "status": "RELEASING",
    "volumes": None,
    "chapters": None,
    "countryOfOrigin": "JP",
    "startDate": {"year": 1997, "month": 7, "day": 22},
    "coverImage": {"extraLarge": "https://img.invalid/op.jpg"},
    "description": "Gol D. Roger<br>was the King of the Pirates.",
    "staff": {"edges": [
        {"role": "Story & Art", "node": {"name": {"full": "Eiichiro Oda"}}},
    ]},
}
NOVEL = dict(MEDIA, id=99, format="NOVEL", title={"romaji": "One Piece Novel", "english": None, "native": None})


_REAL_CLIENT = httpx.AsyncClient


def _serve(monkeypatch, aggregate=None, al_volumes=None):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.host == "graphql.anilist.co":
            body = json.loads(request.content)
            media = dict(MEDIA, volumes=al_volumes)
            if "Page" in body["query"]:
                return httpx.Response(200, json={"data": {"Page": {"media": [media, NOVEL]}}})
            return httpx.Response(200, json={"data": {"Media": media}})
        if request.url.host == "api.mangadex.org":
            if request.url.path == "/manga":
                return httpx.Response(200, json={"data": [
                    {"id": "md-other", "attributes": {"links": {"al": "1"}}},
                    {"id": "md-op", "attributes": {"links": {"al": "30013"}}},
                ]})
            if request.url.path == "/manga/md-op/aggregate":
                return httpx.Response(200, json=aggregate or {"volumes": []})
        return httpx.Response(404)

    real = _REAL_CLIENT

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)
    return calls


AGG = {"volumes": {
    "1": {"volume": "1", "chapters": {"1": {}}},
    "2": {"volume": "2", "chapters": {"9": {}}},
    "4": {"volume": "4", "chapters": {"30": {}}},
    "none": {"volume": "none", "chapters": {"1100": {}, "1101": {}}},
}}


# ---- names ---------------------------------------------------------------


@pytest.mark.parametrize("title,vols,chs", [
    ("[Group] One Piece v01-v10 (Digital)", (1, 10), None),
    ("One.Piece.Vol.105.(2023).(Digital)", (105, 105), None),
    ("One Piece Volumes 1 to 3", (1, 3), None),
    ("Chainsaw Man c150-160 (2024)", None, (150, 160)),
    ("Chainsaw Man Ch. 151", None, (151, 151)),
    ("Saga (c2c) (2012)", None, None),
])
def test_volume_and_chapter_ranges(title, vols, chs):
    assert serial_names.volumes(title) == (tuple(map(float, vols)) if vols else None)
    assert serial_names.chapters(title) == (tuple(map(float, chs)) if chs else None)


def test_name_match_needs_the_name_then_a_number():
    names = ["One Piece", "ONE PIECE"]
    assert serial_names.manga_name_matches("[Nyaa] One Piece v01 (Digital)", names)
    assert serial_names.manga_name_matches("One.Piece.Vol.03", names)
    assert serial_names.manga_name_matches("One Piece (Complete) [v01-v100]", names)
    assert not serial_names.manga_name_matches("One Piece Film Red Artbook v01", names)
    assert not serial_names.manga_name_matches("Two Piece v01", names)


# ---- providers -----------------------------------------------------------


async def test_anilist_search_leaves_out_light_novels(monkeypatch):
    _serve(monkeypatch)
    results = await anilist.AniListProvider().search("one piece")
    assert [r.foreign_id for r in results] == ["30013"]
    r = results[0]
    assert r.title == "One Piece" and r.authors == ["Eiichiro Oda"]
    assert "ONE PIECE" in r.alt_titles and r.language == "ja"
    assert r.description.startswith("Gol D. Roger\nwas")


def test_mangadex_aggregate():
    got = mangadex.parse_aggregate(AGG)
    assert got.volumes == [1.0, 2.0, 4.0]
    assert got.loose_chapters == [1100.0, 1101.0]
    assert mangadex.parse_aggregate({"volumes": []}).volumes == []


# ---- adding ----------------------------------------------------------------


def _items(series_id):
    with SessionLocal() as s:
        return sorted(
            ((manga.item_of(b), b.monitored, b.title) for b in s.query(Book).filter_by(series_id=series_id)),
            key=lambda x: (x[0][0], x[0][1]),
        )


def test_add_lists_volumes_from_mangadex_and_fills_gaps(monkeypatch):
    _serve(monkeypatch, aggregate=AGG)
    with TestClient(app) as c:
        found = c.get("/api/manga/lookup", params={"q": "one piece"}).json()["results"]
        assert found[0]["library"] is None
        out = c.post("/api/manga/series", json=found[0] | {"monitor": "all", "include_chapters": True}).json()
        assert out["volumes"] == 4 and out["chapters"] == 2 and out["wanted"] == 6
        assert out["mangadex_id"] == "md-op"
        # Adding again returns the same manga.
        again = c.post("/api/manga/series", json=found[0]).json()
        assert again["id"] == out["id"]
        assert c.get("/api/manga/lookup", params={"q": "one piece"}).json()["results"][0]["library"]["series_id"] == out["id"]
        tab = c.get("/api/manga").json()
        assert {b["title"] for b in tab} >= {"One Piece Vol. 01", "One Piece Vol. 03", "One Piece Ch. 1100"}
        assert all(b["want_manga"] and not b["want_ebook"] for b in tab)
    items = _items(out["id"])
    # Volume 3 isn't on MangaDex but comes before volume 4: listed too.
    assert [i[0] for i in items] == [("c", 1100.0), ("c", 1101.0), ("v", 1.0), ("v", 2.0), ("v", 3.0), ("v", 4.0)]


def test_future_wants_only_new_volumes(monkeypatch):
    _serve(monkeypatch, al_volumes=3)
    with TestClient(app) as c:
        cand = c.get("/api/manga/lookup", params={"q": "one piece"}).json()["results"][0]
        cand["volumes"] = 3
        out = c.post("/api/manga/series", json=cand | {"monitor": "future"}).json()
        assert out["volumes"] == 3 and out["wanted"] == 0
        # Volume 4 comes out: the next refresh lists it wanted.
        _serve(monkeypatch, aggregate={"volumes": {"4": {"chapters": {}}}}, al_volumes=4)
        anilist.clear_cache()
        after = c.post(f"/api/manga/series/{out['id']}/refresh").json()
        assert after["volumes"] == 4 and after["wanted"] == 1
        # By hand, for a manga nobody counts.
        more = c.post(f"/api/manga/series/{out['id']}/volumes", json={"up_to": 6}).json()
        assert more["volumes"] == 6 and more["wanted"] == 3


def test_add_rejects_other_providers(monkeypatch):
    with TestClient(app) as c:
        r = c.post("/api/manga/series", json={"provider": "google_books", "foreign_id": "x", "title": "T"})
        assert r.status_code == 422


# ---- grabbing --------------------------------------------------------------


def _series_with(vols, wanted=True) -> int:
    with SessionLocal() as s:
        a = Author(name="Eiichiro Oda")
        s.add(a)
        s.flush()
        series = Series(name="One Piece", author_id=a.id, kind="manga", metadata_provider="anilist",
                        foreign_id="30013", monitored=True, monitor_new="all",
                        alt_names=json.dumps(["ONE PIECE"]))
        s.add(series)
        s.flush()
        manga.add_items(s, series, [float(v) for v in vols], [], wanted)
        s.commit()
        return series.id


def _book_id(series_id, n):
    with SessionLocal() as s:
        for b in s.query(Book).filter_by(series_id=series_id):
            if manga.item_of(b) == ("v", float(n)):
                return b.id


def _r(title, size_mb=200, seeders=10) -> Release:
    return Release(guid=title, title=title, indexer="Nyaa", protocol="torrent",
                   size_bytes=size_mb * 1024 * 1024, seeders=seeders,
                   download_url=f"http://prowlarr.invalid/{title}")


class FakeIndexer:
    def __init__(self, releases):
        self.releases = releases
        self.queries = []

    async def search(self, query, categories=None):
        self.queries.append((query, categories))
        return list(self.releases)


class FakeClient:
    name = "qbittorrent"
    label = "qBittorrent"
    protocol = "torrent"

    def __init__(self):
        self.added = []

    async def add(self, url, category=None):
        self.added.append(url)
        return f"{len(self.added):040d}"


RELEASES = [
    _r("[Group] One Piece v02 (Digital)"),
    _r("[Group] One Piece v01-v03 (Digital)", size_mb=600),
    _r("One Piece Film Red Artbook v01"),
    _r("[Group] Two Piece v01"),
]


async def test_the_pack_covering_most_wanted_volumes_wins_and_covers_the_rest():
    sid = _series_with([1, 2, 3])
    ix, client = FakeIndexer(RELEASES), FakeClient()
    assert await grab_sweep._grab_one(_book_id(sid, 2), MediaFormat.MANGA, None, ix, client) is True
    assert ix.queries == [("One Piece", categories_for("manga"))]
    with SessionLocal() as s:
        grab = s.query(Grab).one()
        assert grab.release_title == "[Group] One Piece v01-v03 (Digital)"
        # Volumes 1 and 3 are in that pack: not grabbed again.
        for n in (1, 3):
            assert manga.covered_by_active_grab(s, s.get(Book, _book_id(sid, n)))
        targets = grab_sweep._collect_targets(s, s.query(Book).all())
    assert targets == []
    assert len(client.added) == 1


async def test_one_volume_wanted_takes_the_single_volume():
    sid = _series_with([1, 2, 3], wanted=False)
    with SessionLocal() as s:
        b = s.get(Book, _book_id(sid, 2))
        b.monitored = True
        s.commit()
    ix, client = FakeIndexer(RELEASES), FakeClient()
    assert await grab_sweep._grab_one(_book_id(sid, 2), MediaFormat.MANGA, None, ix, client) is True
    with SessionLocal() as s:
        assert s.query(Grab).one().release_title == "[Group] One Piece v02 (Digital)"


async def test_one_search_per_manga_per_sweep(monkeypatch):
    sid = _series_with([1, 2])
    ix = FakeIndexer([_r("One Piece v01"), _r("One Piece v02")])
    monkeypatch.setattr(grab_sweep.ProwlarrIndexer, "from_config", classmethod(lambda cls: ix))
    monkeypatch.setattr(grab_sweep, "get_active_client", lambda: FakeClient())
    monkeypatch.setattr(grab_sweep, "PER_BOOK_DELAY_SECONDS", 0)
    out = await grab_sweep.grab_for_books([_book_id(sid, 1), _book_id(sid, 2)])
    assert out["grabbed"] == 2
    assert len(ix.queries) == 1


# ---- importing -------------------------------------------------------------


def test_a_pack_files_every_wanted_volume(tmp_path):
    sid = _series_with([1, 2, 3])
    pack = tmp_path / "dl" / "One Piece v01-v03"
    pack.mkdir(parents=True)
    for n in (1, 2, 3):
        (pack / f"One Piece v{n:02d} (Digital).cbz").write_bytes(b"x" * (100 + n))
    (pack / "cover.jpg").write_bytes(b"j")
    with SessionLocal() as s:
        grab = Grab(book_id=_book_id(sid, 1), release_title="[Group] One Piece v01-v03",
                    format=MediaFormat.MANGA, status=GrabStatus.GRABBED, indexer="Nyaa")
        s.add(grab)
        s.commit()
        assert import_grab(s, grab, pack) is True
    lib = settings.library_dir / "Manga" / "One Piece"
    assert sorted(p.name for p in lib.iterdir()) == [
        "One Piece Vol. 01.cbz", "One Piece Vol. 02.cbz", "One Piece Vol. 03.cbz",
    ]
    assert (lib / "One Piece Vol. 02.cbz").stat().st_size == 102
    with SessionLocal() as s:
        assert all(b.status.value == "downloaded" for b in s.query(Book).filter_by(series_id=sid))


def test_a_pack_without_the_volume_fails(tmp_path):
    sid = _series_with([5])
    pack = tmp_path / "dl" / "x"
    pack.mkdir(parents=True)
    for n in (1, 2):
        (pack / f"One Piece v{n:02d}.cbz").write_bytes(b"x")
    with SessionLocal() as s:
        grab = Grab(book_id=_book_id(sid, 5), release_title="One Piece v01-02",
                    format=MediaFormat.MANGA, status=GrabStatus.GRABBED)
        s.add(grab)
        s.commit()
        assert import_grab(s, grab, pack) is False
        assert "Vol. 05" in s.get(Grab, grab.id).error


# ---- schema ----------------------------------------------------------------


def test_migration_adds_want_manga(tmp_path):
    old = create_engine(f"sqlite:///{Path(tmp_path) / 'old.db'}")
    with old.begin() as conn:
        conn.execute(text("CREATE TABLE books (id INTEGER PRIMARY KEY, title TEXT)"))
        conn.execute(text("INSERT INTO books (title) VALUES ('Dune')"))
    with old.begin() as conn:
        migrations._want_manga(conn)
        migrations._want_manga(conn)  # twice is fine
    assert "want_manga" in {c["name"] for c in inspect(old).get_columns("books")}
    with old.connect() as conn:
        assert conn.execute(text("SELECT want_manga FROM books")).scalar() == 0


# ---- adult titles (AniList's isAdult), for request apps that leave them out ----


@pytest.mark.parametrize("said, adult", [(True, True), (False, False), ("missing", None), (None, None), ("yes", None)])
def test_every_manga_answer_says_adult_as_anilist_said_it(monkeypatch, said, adult):
    media = dict(MEDIA)
    if said != "missing":
        media["isAdult"] = said
    asked = []

    def handler(request):
        body = json.loads(request.content)
        asked.append((body["query"], request.headers["User-Agent"]))
        if "Page(" in body["query"]:
            return httpx.Response(200, json={"data": {"Page": {"media": [media]}}})
        return httpx.Response(200, json={"data": {"Media": media}})

    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: _REAL_CLIENT(*a, **{**kw, "transport": httpx.MockTransport(handler)}))
    assert anilist.to_candidate(media).adult is adult
    with TestClient(app) as c:
        found = c.get("/api/manga/lookup", params={"q": "one piece"}).json()["results"]
        assert found[0]["adult"] is adult
        anilist.clear_cache()
        found = c.get("/api/search", params={"q": "one piece", "format": "manga"}).json()["results"]
        assert found[0]["adult"] is adult
        anilist.clear_cache()
        one = c.get("/api/search/lookup", params={"provider": "anilist", "foreign_id": "30013"}).json()
        assert one["candidate"]["adult"] is adult
    assert all("isAdult" in q for q, _ in asked)
    assert "isAdult" in anilist.GET_QUERY
    from bindarr import __version__

    assert {ua for _, ua in asked} == {f"Bindarr/{__version__}"}


def test_other_providers_never_guess_adult():
    from bindarr.metadata.base import BookCandidate

    assert BookCandidate(provider="google_books", foreign_id="x", title="Dune").model_dump()["adult"] is None


def test_the_cache_keys_on_the_whole_query(monkeypatch):
    seen = []

    def handler(request):
        seen.append(json.loads(request.content)["query"])
        return httpx.Response(200, json={"data": {"Page": {"media": []}}})

    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: _REAL_CLIENT(*a, **{**kw, "transport": httpx.MockTransport(handler)}))
    import asyncio

    provider = anilist.AniListProvider()
    old = anilist.SEARCH_QUERY.replace("  isAdult\n", "")
    asyncio.run(provider._post(old, {"search": "x"}))
    asyncio.run(provider._post(anilist.SEARCH_QUERY, {"search": "x"}))
    assert len(seen) == 2  # an answer saved for the old field list isn't served
