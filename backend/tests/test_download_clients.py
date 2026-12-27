"""Deluge, Transmission and SABnzbd clients, the active-client selector, the
settings for them, and grabbing only what the active client can take.

The clients talk to fake servers (httpx.MockTransport); nothing real is reached.
"""

from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from bindarr import download, runtime_config
from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.download import (
    DelugeClient,
    DownloadClientUnavailable,
    DownloadJob,
    QBittorrentClient,
    SABnzbdClient,
    TransmissionClient,
    get_active_client,
)
from bindarr.download import deluge as delmod
from bindarr.download import transmission as trmod
from bindarr.download.torrentfile import torrent_info_hash
from bindarr.main import app
from bindarr.models import Author, Book, Grab, GrabStatus, MediaFormat
from bindarr.services import download_care, seeding

TORRENT = (
    b"d8:announce19:http://t.example/an4:infod6:lengthi1e4:name1:a"
    b"12:piece lengthi16384e6:pieces20:" + b"x" * 20 + b"ee"
)
HASH = torrent_info_hash(TORRENT)
MAGNET_HASH = "c" * 40
MAGNET = f"magnet:?xt=urn:btih:{MAGNET_HASH}&dn=x"
NZB = b'<?xml version="1.0"?>\n<!DOCTYPE nzb>\n<nzb xmlns="http://www.newzbin.com/DTD/2003/nzb"></nzb>'
SECRET = "s3cr3t-key-value"

CLIENT_KEYS = (
    "qbittorrent_url", "qbittorrent_username", "qbittorrent_password",
    "deluge_url", "deluge_password",
    "transmission_url", "transmission_username", "transmission_password",
    "sabnzbd_url", "sabnzbd_api_key", "download_client",
)


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    for key in CLIENT_KEYS:  # no env-var fallbacks leaking in
        monkeypatch.setattr(settings, key, None)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def _serve(monkeypatch, handler):
    """Route every httpx.AsyncClient made during the test to `handler`."""
    real = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)


# --- Deluge --------------------------------------------------------------------


class FakeDeluge:
    def __init__(self, *, connected=True, password="pw", label_plugin=True, torrents=None):
        self.connected = connected
        self.password = password
        self.label_plugin = label_plugin
        self.torrents = torrents or {}
        self.calls: list[tuple[str, list]] = []
        self.labels: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/json"
        body = json.loads(request.content)
        method, params = body["method"], body["params"]
        self.calls.append((method, params))

        def ok(result):
            return httpx.Response(200, json={"id": body["id"], "result": result, "error": None})

        def err(message):
            return httpx.Response(
                200, json={"id": body["id"], "result": None, "error": {"message": message, "code": 2}}
            )

        if method == "auth.login":
            return ok(params[0] == self.password)
        if method == "web.connected":
            return ok(self.connected)
        if method == "web.get_hosts":
            return ok([["host1", "127.0.0.1", 58846, "localclient"]])
        if method == "web.connect":
            self.connected = True
            return ok([])
        if method == "daemon.info":
            return ok("2.1.1")
        if method.startswith("label."):
            if not self.label_plugin:
                return err("Unknown method")
            if method == "label.get_labels":
                return ok(self.labels)
            if method == "label.add":
                self.labels.append(params[0])
            return ok(None)
        if method == "core.add_torrent_magnet":
            return ok(MAGNET_HASH)
        if method == "core.add_torrent_file":
            if HASH in self.torrents:
                return err("Torrent already in session")
            return ok(HASH)
        if method == "core.get_torrent_status":
            return ok(self.torrents.get(params[0], {}))
        if method == "core.get_torrents_status":
            flt = params[0]
            if "label" in flt and not self.label_plugin:
                return err("Unknown filter")
            return ok(self.torrents)
        if method == "core.remove_torrent":
            return ok(True)
        return err(f"unexpected {method}")

    def methods(self):
        return [m for m, _ in self.calls]


async def test_deluge_test_logs_in_and_reports_version(monkeypatch):
    fake = FakeDeluge()
    _serve(monkeypatch, fake)
    info = await DelugeClient("http://deluge.test:8112/", password="pw").test()
    assert info == {"version": "2.1.1"}
    assert fake.methods()[:2] == ["auth.login", "web.connected"]


async def test_deluge_wrong_password_is_unavailable(monkeypatch):
    _serve(monkeypatch, FakeDeluge(password="right"))
    with pytest.raises(DownloadClientUnavailable, match="authentication failed"):
        await DelugeClient("http://deluge.test", password="wrong").test()


async def test_deluge_connects_web_ui_to_daemon_when_needed(monkeypatch):
    fake = FakeDeluge(connected=False)
    _serve(monkeypatch, fake)
    await DelugeClient("http://deluge.test", password="pw").test()
    assert ("web.connect", ["host1"]) in fake.calls


async def test_deluge_add_magnet_returns_hash_and_labels_it(monkeypatch):
    fake = FakeDeluge()
    _serve(monkeypatch, fake)
    got = await DelugeClient("http://deluge.test", password="pw").add(
        MAGNET, save_path="/dl", category="bindarr"
    )
    assert got == MAGNET_HASH
    assert ("core.add_torrent_magnet", [MAGNET, {"download_location": "/dl"}]) in fake.calls
    assert ("label.add", ["bindarr"]) in fake.calls
    assert ("label.set_torrent", [MAGNET_HASH, "bindarr"]) in fake.calls


async def test_deluge_add_without_label_plugin_still_adds(monkeypatch):
    _serve(monkeypatch, FakeDeluge(label_plugin=False))
    got = await DelugeClient("http://deluge.test", password="pw").add(MAGNET, category="bindarr")
    assert got == MAGNET_HASH


async def test_deluge_torrent_url_is_fetched_and_uploaded(monkeypatch):
    fake = FakeDeluge()
    _serve(monkeypatch, fake)

    async def fetch(url):
        return "torrent", TORRENT

    monkeypatch.setattr(delmod._qb, "fetch_torrent", fetch)
    got = await DelugeClient("http://deluge.test", password="pw").add("https://prowlarr.test/dl/1")
    assert got == HASH
    upload = next(p for m, p in fake.calls if m == "core.add_torrent_file")
    assert base64.b64decode(upload[1]) == TORRENT


async def test_deluge_torrent_already_there_counts_as_added(monkeypatch):
    _serve(monkeypatch, FakeDeluge(torrents={HASH: {"name": "a"}}))

    async def fetch(url):
        return "torrent", TORRENT

    monkeypatch.setattr(delmod._qb, "fetch_torrent", fetch)
    assert await DelugeClient("http://deluge.test", password="pw").add("https://x.test/1") == HASH


async def test_deluge_list_maps_states_and_paths(monkeypatch):
    torrents = {
        "aa": {"hash": "AA", "name": "Book", "progress": 100.0, "state": "Seeding",
               "save_path": "/dl/", "total_wanted": 1000, "eta": 0, "label": "bindarr",
               "seeding_time": 60, "is_finished": True},
        "bb": {"hash": "bb", "name": "Other", "progress": 40.0, "state": "Paused",
               "save_path": "/dl", "total_wanted": 2000, "eta": 30,
               "download_payload_rate": 512, "is_finished": False},
        "cc": {"hash": "cc", "name": "Err", "progress": 10.0, "state": "Error", "save_path": "/dl"},
    }
    _serve(monkeypatch, FakeDeluge(torrents=torrents, label_plugin=False))
    jobs = {j.client_id: j for j in await DelugeClient("http://d.test", password="pw").list("bindarr")}
    assert jobs["aa"].state == "uploading" and jobs["aa"].completed
    assert jobs["aa"].content_path == "/dl/Book"
    assert jobs["aa"].size_bytes == 1000 and jobs["aa"].seeding_time_seconds == 60
    assert jobs["aa"].ratio_limit is None  # share limits aren't reported
    assert jobs["bb"].state == "pausedDL" and not jobs["bb"].completed
    assert jobs["bb"].progress == pytest.approx(0.4)
    assert jobs["bb"].eta_seconds == 30 and jobs["bb"].download_speed_bytes_sec == 512
    assert jobs["cc"].state == "error"


async def test_deluge_remove(monkeypatch):
    fake = FakeDeluge()
    _serve(monkeypatch, fake)
    await DelugeClient("http://d.test", password="pw").remove("aa", delete_files=True)
    assert ("core.remove_torrent", ["aa", True]) in fake.calls


def test_deluge_has_no_share_limits():
    assert not hasattr(DelugeClient, "set_share_limits")


# --- Transmission --------------------------------------------------------------


class FakeTransmission:
    def __init__(self, *, auth=None, torrents=None):
        self.auth = auth
        self.torrents = torrents or []
        self.calls: list[tuple[str, dict]] = []
        self.paths: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.paths.append(request.url.path)
        if self.auth and request.headers.get("authorization") != self.auth:
            return httpx.Response(401)
        if request.headers.get("x-transmission-session-id") != "tok":
            return httpx.Response(409, headers={"X-Transmission-Session-Id": "tok"})
        body = json.loads(request.content)
        method, args = body["method"], body.get("arguments") or {}
        self.calls.append((method, args))
        if method == "session-get":
            out = {"version": "4.0.6 (38c164933e)"}
        elif method == "torrent-add":
            out = {"torrent-added": {"hashString": HASH if "metainfo" in args else MAGNET_HASH}}
        elif method == "torrent-get":
            out = {"torrents": self.torrents}
        else:
            out = {}
        return httpx.Response(200, json={"result": "success", "arguments": out})


async def test_transmission_retries_with_session_id_and_reports_version(monkeypatch):
    fake = FakeTransmission()
    _serve(monkeypatch, fake)
    info = await TransmissionClient("http://tr.test:9091").test()
    assert info == {"version": "4.0.6"}
    assert fake.paths == ["/transmission/rpc", "/transmission/rpc"]


@pytest.mark.parametrize("url", ["http://tr.test:9091/transmission/rpc", "http://tr.test:9091/transmission/"])
async def test_transmission_accepts_full_rpc_address(monkeypatch, url):
    fake = FakeTransmission()
    _serve(monkeypatch, fake)
    await TransmissionClient(url).test()
    assert fake.paths[-1] == "/transmission/rpc"


async def test_transmission_bad_login_is_unavailable(monkeypatch):
    _serve(monkeypatch, FakeTransmission(auth="Basic nope"))
    with pytest.raises(DownloadClientUnavailable, match="authentication failed"):
        await TransmissionClient("http://tr.test", username="u", password="p").test()


async def test_transmission_add_magnet_with_label_and_dir(monkeypatch):
    fake = FakeTransmission()
    _serve(monkeypatch, fake)
    got = await TransmissionClient("http://tr.test").add(MAGNET, save_path="/dl", category="bindarr")
    assert got == MAGNET_HASH
    assert fake.calls[-1] == (
        "torrent-add", {"filename": MAGNET, "download-dir": "/dl", "labels": ["bindarr"]}
    )


async def test_transmission_torrent_url_sent_as_metainfo(monkeypatch):
    fake = FakeTransmission()
    _serve(monkeypatch, fake)

    async def fetch(url):
        return "torrent", TORRENT

    monkeypatch.setattr(trmod._qb, "fetch_torrent", fetch)
    got = await TransmissionClient("http://tr.test").add("https://prowlarr.test/dl/1")
    assert got == HASH
    assert base64.b64decode(fake.calls[-1][1]["metainfo"]) == TORRENT


async def test_transmission_list_filters_labels_and_maps_states(monkeypatch):
    torrents = [
        {"hashString": "AA", "name": "Book", "percentDone": 1.0, "status": 6,
         "downloadDir": "/dl", "sizeWhenDone": 10, "eta": -1, "labels": ["bindarr"],
         "error": 0, "secondsSeeding": 5},
        {"hashString": "bb", "name": "Mine", "percentDone": 0.5, "status": 4,
         "downloadDir": "/dl", "eta": 20, "rateDownload": 100, "labels": [], "error": 2},
        {"hashString": "cc", "name": "Stopped", "percentDone": 1.0, "status": 0,
         "downloadDir": "/dl", "labels": ["bindarr"], "error": 0},
        {"hashString": "dd", "name": "Broken", "percentDone": 0.2, "status": 4,
         "downloadDir": "/dl", "labels": ["bindarr"], "error": 3},
        {"hashString": "ee", "name": "Sonarr's", "percentDone": 0.1, "status": 4,
         "labels": ["tv"], "error": 0},
    ]
    _serve(monkeypatch, FakeTransmission(torrents=torrents))
    jobs = {j.client_id: j for j in await TransmissionClient("http://tr.test").list("bindarr")}
    assert set(jobs) == {"aa", "bb", "cc", "dd"}  # "tv"-labelled one left out
    assert jobs["aa"].state == "uploading" and jobs["aa"].completed
    assert jobs["aa"].content_path == "/dl/Book" and jobs["aa"].eta_seconds is None
    assert jobs["bb"].state == "downloading"  # tracker error (2) isn't a failure
    assert jobs["bb"].download_speed_bytes_sec == 100 and jobs["bb"].eta_seconds == 20
    assert jobs["cc"].state == "stoppedUP" and jobs["cc"].completed
    assert jobs["dd"].state == "error" and not jobs["dd"].completed


async def test_transmission_remove(monkeypatch):
    fake = FakeTransmission()
    _serve(monkeypatch, fake)
    await TransmissionClient("http://tr.test").remove("aa", delete_files=True)
    assert fake.calls[-1] == ("torrent-remove", {"ids": ["aa"], "delete-local-data": True})


# --- SABnzbd -------------------------------------------------------------------


class FakeSab:
    def __init__(self, *, key=SECRET, queue=None, history=None, nzb=NZB, nzb_status=200):
        self.key = key
        self.queue = queue or []
        self.history = history or []
        self.nzb = nzb
        self.nzb_status = nzb_status
        self.calls: list[dict] = []
        self.uploads: list[bytes] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "prowlarr.test":
            return httpx.Response(
                self.nzb_status, content=self.nzb,
                headers={"content-disposition": 'attachment; filename="The Book.nzb"'},
            )
        assert request.url.path.endswith("/api")
        if request.method == "POST":
            body = request.content
            fields = {"mode": "addfile"} if b'name="mode"\r\n\r\naddfile' in body else {}
            if b'name="cat"\r\n\r\nbindarr' in body:
                fields["cat"] = "bindarr"
            fields["apikey"] = SECRET if SECRET.encode() in body else ""
            self.uploads.append(body)
        else:
            fields = dict(request.url.params)
        self.calls.append(fields)
        if fields.get("apikey") != self.key and fields.get("mode") != "version":
            return httpx.Response(200, json={"status": False, "error": "API Key Incorrect"})
        mode = fields.get("mode")
        if mode == "version":
            return httpx.Response(200, json={"version": "4.4.1"})
        if mode == "addfile":
            return httpx.Response(200, json={"status": True, "nzo_ids": ["SABnzbd_nzo_abc"]})
        if mode == "queue" and fields.get("name") == "delete":
            return httpx.Response(200, json={"status": True})
        if mode == "history" and fields.get("name") == "delete":
            return httpx.Response(200, json={"status": True})
        if mode == "queue":
            return httpx.Response(200, json={"queue": {"slots": self.queue}})
        if mode == "history":
            return httpx.Response(200, json={"history": {"slots": self.history}})
        return httpx.Response(200, json={"status": False, "error": "unknown"})


async def test_sabnzbd_test_checks_key_and_version(monkeypatch):
    _serve(monkeypatch, FakeSab())
    assert await SABnzbdClient("http://sab.test:8080/sabnzbd", api_key=SECRET).test() == {"version": "4.4.1"}


async def test_sabnzbd_wrong_key_is_unavailable_without_leaking_it(monkeypatch):
    _serve(monkeypatch, FakeSab(key="other"))
    with pytest.raises(DownloadClientUnavailable) as e:
        await SABnzbdClient("http://sab.test:8080", api_key=SECRET).test()
    assert "API Key Incorrect" in str(e.value)
    assert SECRET not in str(e.value)


async def test_sabnzbd_http_error_message_hides_the_key(monkeypatch):
    _serve(monkeypatch, lambda request: httpx.Response(500))
    with pytest.raises(DownloadClientUnavailable) as e:
        await SABnzbdClient("http://sab.test", api_key=SECRET).list()
    assert "HTTP 500" in str(e.value) and SECRET not in str(e.value)


async def test_sabnzbd_add_fetches_nzb_and_uploads_it(monkeypatch):
    fake = FakeSab()
    _serve(monkeypatch, fake)
    got = await SABnzbdClient("http://sab.test:8080", api_key=SECRET).add(
        "https://prowlarr.test/1/download?link=x", category="bindarr"
    )
    assert got == "SABnzbd_nzo_abc"
    assert fake.calls[-1] == {"mode": "addfile", "cat": "bindarr", "apikey": SECRET}
    assert NZB in fake.uploads[-1] and b'filename="The Book.nzb"' in fake.uploads[-1]


async def test_sabnzbd_rejects_magnets():
    with pytest.raises(DownloadClientUnavailable, match="not magnet"):
        await SABnzbdClient("http://sab.test", api_key=SECRET).add(MAGNET)


async def test_sabnzbd_refused_download_raises_with_reason(monkeypatch):
    _serve(monkeypatch, FakeSab(nzb=b"<html>VIP only</html>", nzb_status=403))
    with pytest.raises(DownloadClientUnavailable, match="HTTP 403.*VIP only"):
        await SABnzbdClient("http://sab.test", api_key=SECRET).add("https://prowlarr.test/1")


async def test_sabnzbd_non_nzb_download_raises(monkeypatch):
    _serve(monkeypatch, FakeSab(nzb=b"<html>login page</html>"))
    with pytest.raises(DownloadClientUnavailable, match="not an NZB"):
        await SABnzbdClient("http://sab.test", api_key=SECRET).add("https://prowlarr.test/1")


async def test_sabnzbd_list_maps_queue_and_history(monkeypatch):
    queue = [
        {"nzo_id": "q1", "filename": "Book A", "percentage": "42", "status": "Downloading",
         "mb": "100.0", "timeleft": "0:01:30", "cat": "bindarr"},
        {"nzo_id": "q2", "filename": "Book B", "percentage": "0", "status": "Paused",
         "mb": "10", "cat": "*"},
        {"nzo_id": "q3", "filename": "TV", "percentage": "5", "status": "Downloading", "cat": "tv"},
    ]
    history = [
        {"nzo_id": "h1", "name": "Book C", "status": "Completed", "storage": "/done/Book C",
         "bytes": 5000, "category": "bindarr"},
        {"nzo_id": "h2", "name": "Book D", "status": "Failed", "category": "bindarr"},
        {"nzo_id": "h3", "name": "Book E", "status": "Extracting", "category": "bindarr"},
    ]
    _serve(monkeypatch, FakeSab(queue=queue, history=history))
    jobs = {j.client_id: j for j in await SABnzbdClient("http://sab.test", api_key=SECRET).list("bindarr")}
    assert set(jobs) == {"q1", "q2", "h1", "h2", "h3"}
    assert jobs["q1"].state == "downloading" and jobs["q1"].progress == pytest.approx(0.42)
    assert jobs["q1"].eta_seconds == 90 and jobs["q1"].size_bytes == 100 * 1024 * 1024
    assert jobs["q2"].state == "pausedDL"
    assert jobs["h1"].completed and jobs["h1"].content_path == "/done/Book C"
    assert jobs["h2"].state == "error" and not jobs["h2"].completed
    assert jobs["h3"].state == "processing" and not jobs["h3"].completed


async def test_sabnzbd_remove_clears_queue_and_history(monkeypatch):
    fake = FakeSab()
    _serve(monkeypatch, fake)
    await SABnzbdClient("http://sab.test", api_key=SECRET).remove("h1", delete_files=True)
    modes = [(c["mode"], c["value"], c["del_files"]) for c in fake.calls]
    assert modes == [("queue", "h1", "1"), ("history", "h1", "1")]


# --- the active client ----------------------------------------------------------


def test_no_client_set_up_raises():
    assert download.active_name() is None
    with pytest.raises(DownloadClientUnavailable, match="No download client"):
        get_active_client()


def test_only_qbittorrent_set_up_uses_it():
    runtime_config.set_("qbittorrent_url", "http://qb.test")
    client = get_active_client()
    assert isinstance(client, QBittorrentClient)
    assert client.protocol == "torrent"


def test_auto_prefers_torrent_clients_in_order():
    runtime_config.set_("sabnzbd_url", "http://sab.test")
    runtime_config.set_("sabnzbd_api_key", "k")
    runtime_config.set_("transmission_url", "http://tr.test")
    runtime_config.set_("deluge_url", "http://de.test")
    assert download.configured_names() == ["deluge", "transmission", "sabnzbd"]
    assert isinstance(get_active_client(), DelugeClient)


def test_chosen_client_wins():
    runtime_config.set_("qbittorrent_url", "http://qb.test")
    runtime_config.set_("sabnzbd_url", "http://sab.test")
    runtime_config.set_("sabnzbd_api_key", "k")
    runtime_config.set_("download_client", "sabnzbd")
    client = get_active_client()
    assert isinstance(client, SABnzbdClient) and client.protocol == "usenet"


def test_chosen_client_not_set_up_says_so():
    runtime_config.set_("qbittorrent_url", "http://qb.test")
    runtime_config.set_("download_client", "transmission")
    with pytest.raises(DownloadClientUnavailable, match="Transmission URL is required"):
        get_active_client()


def test_sabnzbd_needs_its_api_key():
    runtime_config.set_("sabnzbd_url", "http://sab.test")
    with pytest.raises(DownloadClientUnavailable, match="API key is required"):
        get_active_client()


# --- settings + endpoints ------------------------------------------------------


def test_settings_keep_new_secrets_write_only():
    with TestClient(app) as c:
        r = c.put("/api/settings", json={
            "deluge_url": "http://de.test", "deluge_password": SECRET,
            "transmission_url": "http://tr.test", "transmission_username": "me",
            "transmission_password": SECRET,
            "sabnzbd_url": "http://sab.test", "sabnzbd_api_key": SECRET,
            "download_client": "sabnzbd",
        })
        assert r.status_code == 200
        body = r.json()
        assert SECRET not in r.text
        assert body["deluge_password_set"] and body["transmission_password_set"]
        assert body["sabnzbd_api_key_set"]
        assert body["transmission_username"] == "me"
        assert body["download_client"] == "sabnzbd"
        assert body["download_client_active"] == "sabnzbd"
        assert SECRET not in c.get("/api/settings").text

        body = c.put("/api/settings", json={"download_client": "auto"}).json()
        assert body["download_client"] == "auto"
        assert body["download_client_active"] == "deluge"
    assert runtime_config.get("download_client") is None


def test_download_clients_endpoint_lists_every_client():
    runtime_config.set_("transmission_url", "http://tr.test")
    with TestClient(app) as c:
        body = c.get("/api/download-clients").json()
    assert body["choice"] == "auto" and body["active"] == "transmission"
    by_name = {x["name"]: x for x in body["clients"]}
    assert {"qbittorrent", "deluge", "transmission", "sabnzbd"} <= set(by_name)
    assert set(by_name) == set(download.CLIENTS)
    assert by_name["transmission"]["configured"] and by_name["transmission"]["active"]
    assert by_name["sabnzbd"]["protocol"] == "usenet"


def test_test_endpoint_reports_missing_setup_and_unknown_client():
    with TestClient(app) as c:
        r = c.post("/api/download-clients/deluge/test")
        assert r.status_code == 200
        assert r.json()["ok"] is False and "Deluge URL is required" in r.json()["error"]
        assert c.post("/api/download-clients/nope/test").status_code == 404


def test_health_names_the_active_client():
    runtime_config.set_("deluge_url", "http://127.0.0.1:9")  # nothing listens there
    with TestClient(app) as c:
        body = c.get("/api/system/health").json()
    probe = body["download_client"]
    assert probe["name"] == "deluge" and probe["label"] == "Deluge"
    assert probe["configured"] is True and probe["ok"] is False
    assert body["qbittorrent"] == probe  # older name kept


def _book_id() -> int:
    with SessionLocal() as s:
        author = Author(name="A")
        s.add(author)
        s.flush()
        book = Book(title="T", author_id=author.id, want_ebook=True)
        s.add(book)
        s.commit()
        return book.id


def test_manual_grab_refuses_usenet_release_for_torrent_client():
    runtime_config.set_("qbittorrent_url", "http://qb.test")
    book_id = _book_id()
    with TestClient(app) as c:
        r = c.post(f"/api/ebooks/{book_id}/grab", json={
            "title": "T [EPUB]", "download_url": "https://prowlarr.test/1", "protocol": "usenet",
        })
    assert r.status_code == 400
    assert "Usenet" in r.json()["detail"] and "qBittorrent" in r.json()["detail"]


def test_manual_grab_refuses_magnet_for_sabnzbd():
    runtime_config.set_("sabnzbd_url", "http://sab.test")
    runtime_config.set_("sabnzbd_api_key", "k")
    book_id = _book_id()
    with TestClient(app) as c:
        r = c.post(f"/api/ebooks/{book_id}/grab", json={"title": "T", "magnet_url": MAGNET})
    assert r.status_code == 400
    assert "SABnzbd" in r.json()["detail"]


async def test_manual_grab_sends_nzb_to_sabnzbd_and_records_client(monkeypatch):
    runtime_config.set_("sabnzbd_url", "http://sab.test")
    runtime_config.set_("sabnzbd_api_key", SECRET)
    book_id = _book_id()
    _serve(monkeypatch, FakeSab())

    async def pmap(force=False):
        return {}

    monkeypatch.setattr(seeding, "privacy_map", pmap)
    from bindarr.api import _library
    from bindarr.api._library import GrabIn

    with SessionLocal() as s:
        out = await _library.grab_release(s, book_id, "ebook", GrabIn(
            title="T [EPUB]", download_url="https://prowlarr.test/1", protocol="usenet",
            indexer="NZBGeek",
        ))
        assert out["info_hash"] == "SABnzbd_nzo_abc"
        grab = s.get(Grab, out["grab_id"])
        assert grab.download_client == "sabnzbd"


# --- the rest of the pipeline with a client that has no share limits --------------


async def test_seeding_rules_skip_clients_without_share_limits(monkeypatch):
    monkeypatch.setattr(seeding, "rules_enabled", lambda: True)
    assert await seeding.apply(DelugeClient("http://d.test"), "aa", False) is False


class _OtherClient:
    name = "deluge"
    label = "Deluge"
    protocol = "torrent"

    def __init__(self):
        self.removed = []

    async def remove(self, client_id, delete_files=False):
        self.removed.append(client_id)


async def test_download_care_leaves_other_clients_grabs_alone(monkeypatch):
    async def pmap(force=False):
        return {}

    monkeypatch.setattr(seeding, "privacy_map", pmap)
    now = datetime(2026, 12, 26, 12, 0)
    book_id = _book_id()
    with SessionLocal() as s:
        old = Grab(book_id=book_id, release_title="q", info_hash="q" * 40, indexer="x",
                   format=MediaFormat.EBOOK, status=GrabStatus.GRABBED, private=False,
                   download_client="qbittorrent")
        mine = Grab(book_id=book_id, release_title="d", info_hash="d" * 40, indexer="x",
                    format=MediaFormat.AUDIOBOOK, status=GrabStatus.GRABBED, private=False,
                    download_client="deluge")
        s.add_all([old, mine])
        s.commit()
        client = _OtherClient()
        await download_care.run(s, client, {}, now=now)
        out = await download_care.run(s, client, {}, now=now + timedelta(minutes=11))
        assert out["failed"] == 1
        assert mine.status == GrabStatus.FAILED
        assert old.status == GrabStatus.GRABBED  # qBittorrent's grab isn't "missing"


def test_job_model_still_accepts_qbittorrent_shape():
    job = DownloadJob(client_id="x", name="n", progress=1.0, state="uploading", completed=True)
    assert job.ratio_limit is None
