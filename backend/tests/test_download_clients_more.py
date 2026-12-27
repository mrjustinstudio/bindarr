"""NZBGet, rTorrent, Flood, Synology Download Station, aria2 and the two
blackhole folders: adding, listing in Bindarr's state words, removing, the
Test button, the selector and the write-only settings.

Every client talks to a fake server (httpx.MockTransport); nothing real is
reached. Indexer downloads come from a fake indexer at http://indexer.test.
"""

from __future__ import annotations

import base64
import json
import os
import time
import xmlrpc.client

import httpx
import pytest
from fastapi.testclient import TestClient

from bindarr import download, runtime_config
from bindarr.config import settings
from bindarr.db import Base, engine
from bindarr.download import (
    Aria2Client,
    DownloadClientUnavailable,
    DownloadStationClient,
    FloodClient,
    NZBGetClient,
    RTorrentClient,
    TorrentBlackholeClient,
    UsenetBlackholeClient,
    get_active_client,
)
from bindarr.download.torrentfile import torrent_info_hash, torrent_name
from bindarr.main import app

TORRENT = (
    b"d8:announce19:http://t.example/an4:infod6:lengthi1e4:name4:Dune"
    b"12:piece lengthi16384e6:pieces20:" + b"x" * 20 + b"ee"
)
HASH = torrent_info_hash(TORRENT)
MAGNET_HASH = "c" * 40
MAGNET = f"magnet:?xt=urn:btih:{MAGNET_HASH}&dn=Dune%20Messiah"
NZB = b'<?xml version="1.0"?>\n<nzb xmlns="http://www.newzbin.com/DTD/2003/nzb"></nzb>'
TORRENT_URL = "http://indexer.test/dl/1.torrent"
NZB_URL = "http://indexer.test/dl/2.nzb"
SECRET = "s3cr3t-value"

OLD_KEYS = (
    "qbittorrent_url", "deluge_url", "transmission_url", "sabnzbd_url", "sabnzbd_api_key",
    "download_client",
)


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    for key in OLD_KEYS:
        monkeypatch.setattr(settings, key, None)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def _indexer(request: httpx.Request) -> httpx.Response | None:
    if request.url.host != "indexer.test":
        return None
    if request.url.path.endswith(".torrent"):
        return httpx.Response(200, content=TORRENT)
    return httpx.Response(
        200, content=NZB, headers={"content-disposition": 'attachment; filename="Dune.Frank.Herbert.nzb"'}
    )


def _serve(monkeypatch, handler):
    """Route every httpx.AsyncClient made during the test to `handler`
    (indexer downloads first)."""
    real = httpx.AsyncClient

    def routed(request):
        return _indexer(request) or handler(request)

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(routed)
        return real(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)


def test_torrent_name_reads_the_info_name():
    assert torrent_name(TORRENT) == "Dune"
    assert torrent_name(b"not a torrent") is None


# --- NZBGet --------------------------------------------------------------------


class FakeNZBGet:
    def __init__(self):
        self.calls = []
        self.auth = None

    def __call__(self, request):
        assert request.url.path == "/jsonrpc"
        self.auth = request.headers.get("authorization")
        body = json.loads(request.content)
        method, params = body["method"], body["params"]
        self.calls.append((method, params))
        result = {
            "version": "24.3",
            "append": 42,
            "listgroups": [
                {"NZBID": 43, "NZBName": "Other", "Category": "bindarr", "Status": "DOWNLOADING",
                 "FileSizeMB": 100, "RemainingSizeMB": 25, "DestDir": "/dl/inter/Other"},
                {"NZBID": 44, "NZBName": "Paused", "Category": "bindarr", "Status": "PAUSED",
                 "FileSizeMB": 10, "RemainingSizeMB": 10},
                {"NZBID": 45, "NZBName": "Not ours", "Category": "movies", "Status": "DOWNLOADING",
                 "FileSizeMB": 10, "RemainingSizeMB": 10},
            ],
            "history": [
                {"NZBID": 42, "Name": "Dune", "Category": "bindarr", "Status": "SUCCESS/ALL",
                 "FinalDir": "/dl/done/Dune", "FileSizeMB": 2, "Kind": "NZB"},
                {"NZBID": 41, "Name": "Bad", "Category": "bindarr", "Status": "FAILURE/PAR",
                 "DestDir": "/dl/done/Bad", "Kind": "NZB"},
                {"NZBID": 40, "Name": "feed", "Kind": "URL", "Status": "SUCCESS"},
            ],
            "editqueue": True,
        }[method]
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": result})


async def test_nzbget_uploads_the_nzb_and_lists_in_bindarr_words(monkeypatch):
    fake = FakeNZBGet()
    _serve(monkeypatch, fake)
    client = NZBGetClient("http://nzbget.test:6789", "nzbget", SECRET)

    assert (await client.test())["version"] == "24.3"
    assert fake.auth.startswith("Basic ")

    assert await client.add(NZB_URL, category="bindarr") == "42"
    method, params = fake.calls[-1]
    assert method == "append"
    assert params[0] == "Dune.Frank.Herbert.nzb"
    assert base64.b64decode(params[1]) == NZB
    assert params[2] == "bindarr"

    jobs = {j.client_id: j for j in await client.list(category="bindarr")}
    assert set(jobs) == {"42", "41", "43", "44"}  # other category and URL fetches left out
    assert jobs["43"].state == "downloading" and jobs["43"].progress == pytest.approx(0.75)
    assert jobs["44"].state == "pausedDL"
    assert jobs["42"].completed and jobs["42"].content_path == "/dl/done/Dune"
    assert jobs["41"].state == "error" and not jobs["41"].completed

    await client.remove("42", delete_files=True)
    assert fake.calls[-1] == ("editqueue", ["HistoryFinalDelete", "", [42]])
    await client.remove("43")
    assert fake.calls[-1] == ("editqueue", ["GroupDelete", "", [43]])


async def test_nzbget_refuses_magnets_and_reports_a_bad_password(monkeypatch):
    client = NZBGetClient("http://nzbget.test:6789", "nzbget", SECRET)
    with pytest.raises(DownloadClientUnavailable, match="NZB"):
        await client.add(MAGNET)
    _serve(monkeypatch, lambda r: httpx.Response(401))
    with pytest.raises(DownloadClientUnavailable, match="refused") as e:
        await client.test()
    assert SECRET not in str(e.value)


# --- rTorrent ------------------------------------------------------------------


class FakeRTorrent:
    def __init__(self):
        self.calls = []

    def __call__(self, request):
        params, method = xmlrpc.client.loads(request.content)
        self.calls.append((method, params))
        if method == "system.client_version":
            result = "0.9.8"
        elif method == "d.multicall2":
            #       hash  name  size done complete state directory base_path custom1 hashing down.rate
            result = [
                [HASH.upper(), "Dune", 100, 100, 1, 1, "/dl/Dune", "/dl/Dune", "bindarr", 0, 0],
                ["A" * 40, "Half", 100, 40, 0, 1, "/dl", "/dl/Half", "bindarr", 0, 512],
                ["B" * 40, "Stopped", 100, 0, 0, 0, "/dl", "", "bindarr", 0, 0],
                ["C" * 40, "Theirs", 100, 100, 1, 1, "/dl", "/dl/Theirs", "sonarr", 0, 0],
            ]
        else:
            result = 0
        return httpx.Response(200, content=xmlrpc.client.dumps((result,), methodresponse=True).encode())


async def test_rtorrent_loads_the_file_labels_it_and_lists_its_own(monkeypatch):
    fake = FakeRTorrent()
    _serve(monkeypatch, fake)
    client = RTorrentClient("http://rtorrent.test", directory="/dl")
    assert client.url == "http://rtorrent.test/RPC2"
    assert (await client.test())["version"] == "0.9.8"

    assert await client.add(TORRENT_URL, category="bindarr") == HASH
    method, params = fake.calls[-1]
    assert method == "load.raw_start"
    assert params[1].data == TORRENT
    assert params[2:] == ("d.custom1.set=bindarr", "d.directory.set=/dl")

    assert await client.add(MAGNET, category="bindarr") == MAGNET_HASH
    assert fake.calls[-1][0] == "load.start"

    jobs = {j.name: j for j in await client.list(category="bindarr")}
    assert set(jobs) == {"Dune", "Half", "Stopped"}
    assert jobs["Dune"].client_id == HASH and jobs["Dune"].state == "uploading" and jobs["Dune"].completed
    assert jobs["Half"].state == "downloading" and jobs["Half"].progress == pytest.approx(0.4)
    assert jobs["Stopped"].state == "pausedDL" and jobs["Stopped"].content_path is None

    await client.remove(HASH)
    assert fake.calls[-1] == ("d.erase", (HASH.upper(),))


async def test_rtorrent_says_when_the_address_is_wrong(monkeypatch):
    _serve(monkeypatch, lambda r: httpx.Response(200, text="<html>ruTorrent</html>"))
    with pytest.raises(DownloadClientUnavailable, match="XML-RPC"):
        await RTorrentClient("http://rtorrent.test/RPC2").test()


# --- Flood ---------------------------------------------------------------------


class FakeFlood:
    def __init__(self, password=SECRET):
        self.password = password
        self.calls = []

    def __call__(self, request):
        path = request.url.path
        body = json.loads(request.content) if request.content else None
        self.calls.append((request.method, path, body))
        if path == "/api/auth/authenticate":
            if body["password"] != self.password:
                return httpx.Response(401)
            return httpx.Response(200, json={"success": True}, headers={"set-cookie": "jwt=x; Path=/"})
        if path == "/api/client/connection-test":
            return httpx.Response(200, json={"isConnected": True})
        if path == "/api/torrents":
            return httpx.Response(200, json={"torrents": {
                HASH.upper(): {"hash": HASH.upper(), "name": "Dune", "status": ["seeding", "complete"],
                               "percentComplete": 100, "directory": "/dl", "sizeBytes": 10,
                               "tags": ["bindarr"]},
                "D" * 40: {"hash": "D" * 40, "name": "Half", "status": ["downloading"],
                           "percentComplete": 50, "directory": "/dl", "tags": ["bindarr"], "eta": 60},
                "E" * 40: {"hash": "E" * 40, "name": "Theirs", "status": ["seeding"],
                           "percentComplete": 100, "tags": ["radarr"]},
            }})
        return httpx.Response(200, json={})


async def test_flood_signs_in_adds_with_the_tag_and_lists_tagged(monkeypatch):
    fake = FakeFlood()
    _serve(monkeypatch, fake)
    client = FloodClient("http://flood.test:3000", "me", SECRET)
    await client.test()

    assert await client.add(TORRENT_URL, category="bindarr") == HASH
    method, path, body = fake.calls[-1]
    assert path == "/api/torrents/add-files"
    assert base64.b64decode(body["files"][0]) == TORRENT and body["tags"] == ["bindarr"]

    assert await client.add(MAGNET, category="bindarr") == MAGNET_HASH
    assert fake.calls[-1][1] == "/api/torrents/add-urls"

    jobs = {j.name: j for j in await client.list(category="bindarr")}
    assert set(jobs) == {"Dune", "Half"}
    assert jobs["Dune"].completed and jobs["Dune"].content_path == "/dl/Dune"
    assert jobs["Half"].state == "downloading" and jobs["Half"].eta_seconds == 60

    await client.remove(HASH, delete_files=True)
    assert fake.calls[-1][2] == {"hashes": [HASH.upper()], "deleteData": True}


async def test_flood_wrong_password(monkeypatch):
    _serve(monkeypatch, FakeFlood(password="other"))
    with pytest.raises(DownloadClientUnavailable, match="refused"):
        await FloodClient("http://flood.test", "me", SECRET).test()


# --- Download Station ----------------------------------------------------------


class FakeSynology:
    def __init__(self):
        self.tasks = [
            {"id": "dbid_1", "title": "Old", "size": 10, "status": "finished",
             "additional": {"detail": {"destination": "downloads/bindarr"}, "transfer": {"size_downloaded": 10}}},
        ]
        self.calls = []
        self.sid_expired_once = True

    def __call__(self, request):
        fields = dict(httpx.QueryParams(request.content.decode())) if request.method == "POST" else dict(request.url.params)
        self.calls.append((request.url.path, fields))
        if request.url.path.endswith("auth.cgi"):
            if fields.get("passwd") != SECRET:
                return httpx.Response(200, json={"success": False, "error": {"code": 400}})
            return httpx.Response(200, json={"success": True, "data": {"sid": "SID"}})
        method = fields["method"]
        if method == "list" and self.sid_expired_once:
            self.sid_expired_once = False
            return httpx.Response(200, json={"success": False, "error": {"code": 106}})
        if method == "list":
            return httpx.Response(200, json={"success": True, "data": {"total": len(self.tasks), "tasks": self.tasks}})
        if method == "create":
            self.tasks.append({"id": "dbid_2", "title": "Dune", "size": 100, "status": "downloading",
                               "additional": {"detail": {"destination": fields.get("destination", "")},
                                              "transfer": {"size_downloaded": 25, "speed_download": 99}}})
            return httpx.Response(200, json={"success": True})
        return httpx.Response(200, json={"success": True})


async def test_download_station_adds_finds_the_new_task_and_lists(monkeypatch):
    fake = FakeSynology()
    _serve(monkeypatch, fake)
    client = DownloadStationClient("http://nas.test:5000", "me", SECRET, "downloads/bindarr")
    assert (await client.test())["tasks"] == 1  # survived one expired session

    assert await client.add(MAGNET, category="bindarr") == "dbid_2"
    create = [f for _, f in fake.calls if f.get("method") == "create"][0]
    assert create["uri"] == MAGNET and create["destination"] == "downloads/bindarr"

    jobs = {j.client_id: j for j in await client.list()}
    assert jobs["dbid_1"].completed and jobs["dbid_1"].content_path == "/downloads/bindarr/Old"
    assert jobs["dbid_2"].state == "downloading" and jobs["dbid_2"].progress == pytest.approx(0.25)

    await client.remove("dbid_2")
    assert fake.calls[-1][1]["method"] == "delete" and fake.calls[-1][1]["id"] == "dbid_2"


async def test_download_station_wrong_password(monkeypatch):
    _serve(monkeypatch, FakeSynology())
    with pytest.raises(DownloadClientUnavailable, match="wrong password"):
        await DownloadStationClient("http://nas.test:5000", "me", "nope").test()


# --- aria2 ---------------------------------------------------------------------


class FakeAria2:
    def __init__(self):
        self.calls = []

    def __call__(self, request):
        body = json.loads(request.content)
        method, params = body["method"], body["params"]
        self.calls.append((method, params))
        if params[:1] != [f"token:{SECRET}"]:
            return httpx.Response(400, json={"id": "bindarr", "error": {"code": 1, "message": "Unauthorized"}})
        torrent = {"name": "Dune"}
        result = {
            "aria2.getVersion": {"version": "1.37.0"},
            "aria2.addTorrent": "gid1",
            "aria2.addUri": "gid2",
            "aria2.tellActive": [
                {"gid": "gid1", "status": "active", "totalLength": "10", "completedLength": "10",
                 "dir": "/dl", "infoHash": HASH, "bittorrent": {"info": torrent}},
                {"gid": "gid2", "status": "active", "totalLength": "0", "completedLength": "0",
                 "infoHash": MAGNET_HASH, "bittorrent": {}},
            ],
            "aria2.tellWaiting": [],
            "aria2.tellStopped": [
                {"gid": "gid0", "status": "complete", "infoHash": MAGNET_HASH, "followedBy": ["gid9"]},
                {"gid": "gid8", "status": "complete", "totalLength": "5", "completedLength": "5",
                 "dir": "/dl", "files": [{"path": "/dl/file.bin"}]},
            ],
            "aria2.forceRemove": "gid1",
        }[method]
        return httpx.Response(200, json={"id": "bindarr", "result": result})


async def test_aria2_adds_and_lists_torrents_by_hash(monkeypatch):
    fake = FakeAria2()
    _serve(monkeypatch, fake)
    client = Aria2Client("http://aria2.test:6800", SECRET, "/dl")
    assert client.url.endswith("/jsonrpc")
    assert (await client.test())["version"] == "1.37.0"

    assert await client.add(TORRENT_URL) == HASH
    method, params = fake.calls[-1]
    assert method == "aria2.addTorrent" and base64.b64decode(params[1]) == TORRENT
    assert params[3] == {"dir": "/dl"}
    assert await client.add(MAGNET) == MAGNET_HASH

    jobs = await client.list()
    # metadata task, magnet still fetching, and plain HTTP download left out
    assert [j.client_id for j in jobs] == [HASH]
    assert jobs[0].state == "uploading" and jobs[0].completed and jobs[0].content_path == "/dl/Dune"

    await client.remove(HASH)
    assert fake.calls[-1] == ("aria2.forceRemove", [f"token:{SECRET}", "gid1"])


async def test_aria2_wrong_secret(monkeypatch):
    _serve(monkeypatch, FakeAria2())
    with pytest.raises(DownloadClientUnavailable, match="secret"):
        await Aria2Client("http://aria2.test:6800", "nope").test()


# --- Blackholes ----------------------------------------------------------------


async def test_torrent_blackhole_writes_files_and_finds_the_finished_download(monkeypatch, tmp_path):
    _serve(monkeypatch, lambda r: httpx.Response(404))
    watch, done = tmp_path / "watch", tmp_path / "done"
    watch.mkdir()
    done.mkdir()
    client = TorrentBlackholeClient(str(watch), str(done))
    await client.test()

    assert await client.add(TORRENT_URL) == HASH
    assert (watch / "Dune.torrent").read_bytes() == TORRENT
    assert await client.add(MAGNET) == MAGNET_HASH
    assert (watch / "Dune Messiah.magnet").read_text() == MAGNET

    jobs = {j.client_id: j for j in await client.list()}
    assert jobs[HASH].state == "queuedDL" and not jobs[HASH].completed

    (done / "Dune").mkdir()
    (done / "Dune" / "Dune.epub").write_bytes(b"book")
    jobs = {j.client_id: j for j in await client.list()}
    assert jobs[HASH].state == "downloading"  # still settling

    old = time.time() - 120
    for p in (done / "Dune", done / "Dune" / "Dune.epub"):
        os.utime(p, (old, old))
    jobs = {j.client_id: j for j in await client.list()}
    assert jobs[HASH].completed and jobs[HASH].content_path == str(done / "Dune")

    await client.remove(HASH, delete_files=True)
    assert not (done / "Dune").exists()
    assert HASH not in {j.client_id for j in await client.list()}


async def test_torrent_blackhole_can_skip_magnets(tmp_path):
    client = TorrentBlackholeClient(str(tmp_path), str(tmp_path), save_magnet_files=False)
    with pytest.raises(DownloadClientUnavailable, match="magnet"):
        await client.add(MAGNET)


async def test_usenet_blackhole_writes_the_nzb(monkeypatch, tmp_path):
    _serve(monkeypatch, lambda r: httpx.Response(404))
    client = UsenetBlackholeClient(str(tmp_path / "watch"), str(tmp_path / "done"))
    with pytest.raises(DownloadClientUnavailable, match="not found"):
        await client.test()
    job = await client.add(NZB_URL)
    assert job.startswith("nzb-")
    assert (tmp_path / "watch" / "Dune.Frank.Herbert.nzb").read_bytes() == NZB
    assert [j.name for j in await client.list()] == ["Dune.Frank.Herbert"]


# --- Selector, settings, Test button ------------------------------------------


def test_new_clients_are_picked_after_the_old_four_and_by_choice():
    runtime_config.set_("nzbget_url", "http://nzbget.test")
    runtime_config.set_("aria2_url", "http://aria2.test")
    assert download.configured_names() == ["aria2", "nzbget"]
    assert download.active_name() == "aria2"
    runtime_config.set_("download_client", "nzbget")
    client = get_active_client()
    assert isinstance(client, NZBGetClient) and client.protocol == "usenet"
    runtime_config.set_("sabnzbd_url", "http://sab.test")
    runtime_config.set_("download_client", None)
    assert download.active_name() == "sabnzbd"  # old clients keep their place


def test_settings_keep_new_client_secrets_write_only():
    with TestClient(app) as http:
        r = http.put("/api/settings", json={
            "download_client": "flood",
            "flood_url": "http://flood.test",
            "flood_username": "me",
            "flood_password": SECRET,
            "torrent_blackhole_save_magnet_files": False,
            "not_a_setting": "x",
        })
        assert r.status_code == 200, r.text
        body = r.json()
        assert SECRET not in r.text
        assert body["flood_url"] == "http://flood.test"
        assert body["flood_password_set"] is True
        assert "flood_password" not in body
        assert body["torrent_blackhole_save_magnet_files"] is False
        assert body["download_client"] == "flood" and body["download_client_active"] == "flood"
        assert runtime_config.get("not_a_setting") is None
        assert runtime_config.get("flood_password") == SECRET

        assert http.put("/api/settings", json={"download_client": "nope"}).status_code == 422

        listing = http.get("/api/download-clients").json()
        by_name = {c["name"]: c for c in listing["clients"]}
        assert len(by_name) == 11
        assert [f["key"] for f in by_name["flood"]["fields"]] == [
            "flood_url", "flood_username", "flood_password", "flood_directory",
        ]
        assert by_name["qbittorrent"]["fields"] == []
        assert by_name["usenet_blackhole"]["protocol"] == "usenet"


def test_test_button_reports_and_remembers(monkeypatch):
    _serve(monkeypatch, FakeAria2())
    runtime_config.set_("aria2_url", "http://aria2.test:6800")
    runtime_config.set_("aria2_secret", SECRET)
    with TestClient(app) as http:
        r = http.post("/api/download-clients/aria2/test")
        assert r.json()["ok"] is True and r.json()["version"] == "1.37.0"
        assert "aria2" in http.get("/api/system/connection-tests").json()
        runtime_config.set_("aria2_secret", "wrong")
        r = http.post("/api/download-clients/aria2/test")
        assert r.json() == {**r.json(), "ok": False}
        assert "secret" in r.json()["error"]
