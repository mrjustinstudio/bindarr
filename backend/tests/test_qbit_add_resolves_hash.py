"""QBittorrentClient.add: how the info_hash of a new download is found.

- .torrent URLs are downloaded by Bindarr itself (fetch_torrent), the hash is
  read from the file and the file is uploaded to qBittorrent.
- Magnet links (including a .torrent URL that redirects to one) are posted as
  URLs; the hash comes from the category snapshot/diff, or from the magnet's
  own btih when the diff is ambiguous.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from bindarr.download import DownloadClientUnavailable
from bindarr.download import qbittorrent as qbmod
from bindarr.download.qbittorrent import QBittorrentClient, fetch_torrent
from bindarr.download.torrentfile import torrent_info_hash

TORRENT = (
    b"d8:announce19:http://t.example/an4:infod6:lengthi1e4:name1:a"
    b"12:piece lengthi16384e6:pieces20:" + b"x" * 20 + b"ee"
)
HASH = torrent_info_hash(TORRENT)
MAGNET_HASH = "c" * 40
MAGNET = f"magnet:?xt=urn:btih:{MAGNET_HASH}&dn=x"


@pytest.fixture
def client(monkeypatch):
    """A QBittorrentClient with _session() stubbed to a MagicMock so tests can
    steer qBittorrent's answers and check the calls."""
    client = QBittorrentClient(url="http://qb.example", username=None, password=None)
    mock_session = MagicMock()
    mock_session.get = AsyncMock()
    mock_session.post = AsyncMock()

    class _AsyncCM:
        async def __aenter__(self):
            return mock_session

        async def __aexit__(self, *args):
            return None

    monkeypatch.setattr(client, "_session", lambda: _AsyncCM())
    return client, mock_session


def _resp(status=200, json_data=None, text=""):
    r = MagicMock()
    r.status_code = status
    r.json = MagicMock(return_value=json_data or [])
    r.text = text
    r.raise_for_status = MagicMock()
    return r


def _fetch_returns(monkeypatch, kind, payload):
    calls = []

    async def fake(url):
        calls.append(url)
        return kind, payload

    monkeypatch.setattr(qbmod, "fetch_torrent", fake)
    return calls


# -- .torrent URLs --------------------------------------------------------


async def test_torrent_url_is_uploaded_and_hash_read_from_file(client, monkeypatch):
    qb, session = client
    calls = _fetch_returns(monkeypatch, "torrent", TORRENT)
    session.post.return_value = _resp(text="Ok.")

    result = await qb.add("https://prowlarr.example/1/download?link=x", category="bindarr")

    assert result == HASH
    assert calls == ["https://prowlarr.example/1/download?link=x"]
    kwargs = session.post.call_args.kwargs
    assert kwargs["data"] == {"category": "bindarr"}
    assert kwargs["files"]["torrents"][1] == TORRENT
    session.get.assert_not_called()


async def test_torrent_already_in_qbittorrent_counts_as_added(client, monkeypatch):
    qb, session = client
    _fetch_returns(monkeypatch, "torrent", TORRENT)
    session.post.return_value = _resp(text="Fails.")
    session.get.return_value = _resp(json_data=[{"hash": HASH}])

    assert await qb.add("https://prowlarr.example/x.torrent", category="bindarr") == HASH


async def test_torrent_refused_by_qbittorrent_raises(client, monkeypatch):
    qb, session = client
    _fetch_returns(monkeypatch, "torrent", TORRENT)
    session.post.return_value = _resp(text="Fails.")
    session.get.return_value = _resp(json_data=[])

    with pytest.raises(DownloadClientUnavailable):
        await qb.add("https://prowlarr.example/x.torrent", category="bindarr")


async def test_indexer_refusal_is_raised(client, monkeypatch):
    qb, session = client

    async def refused(url):
        raise DownloadClientUnavailable("Download refused (HTTP 406): VIP torrent")

    monkeypatch.setattr(qbmod, "fetch_torrent", refused)
    with pytest.raises(DownloadClientUnavailable, match="406"):
        await qb.add("https://prowlarr.example/x.torrent", category="bindarr")
    session.post.assert_not_called()


# -- magnet links ---------------------------------------------------------


async def test_magnet_hash_from_category_diff(client):
    qb, session = client
    session.get.side_effect = [
        _resp(json_data=[{"hash": "A" * 40}]),
        _resp(json_data=[{"hash": "A" * 40}, {"hash": "B" * 40}]),
    ]
    session.post.return_value = _resp(text="Ok.")

    assert await qb.add(MAGNET, category="bindarr") == "b" * 40
    assert session.post.call_args.kwargs["data"]["urls"] == MAGNET


async def test_redirect_to_magnet_is_posted_as_url(client, monkeypatch):
    qb, session = client
    _fetch_returns(monkeypatch, "magnet", MAGNET)
    session.get.side_effect = [_resp(json_data=[]), _resp(json_data=[{"hash": MAGNET_HASH}])]
    session.post.return_value = _resp(text="Ok.")

    assert await qb.add("https://prowlarr.example/x", category="bindarr") == MAGNET_HASH
    assert session.post.call_args.kwargs["data"]["urls"] == MAGNET


@pytest.mark.parametrize(
    "before, after",
    [
        ([{"hash": "A" * 40}], [{"hash": "A" * 40}]),  # nothing new yet
        ([], [{"hash": "B" * 40}, {"hash": "D" * 40}]),  # two new: ambiguous
    ],
)
async def test_magnet_falls_back_to_its_own_hash(client, before, after):
    qb, session = client
    session.get.side_effect = [_resp(json_data=before), _resp(json_data=after)]
    session.post.return_value = _resp(text="Ok.")

    assert await qb.add(MAGNET, category="bindarr") == MAGNET_HASH


async def test_magnet_without_category_skips_the_diff(client):
    qb, session = client
    session.post.return_value = _resp(text="Ok.")

    assert await qb.add(MAGNET) == MAGNET_HASH
    session.get.assert_not_called()


async def test_magnet_refused_raises(client):
    qb, session = client
    session.get.return_value = _resp(json_data=[])
    session.post.return_value = _resp(text="Fails.")

    with pytest.raises(DownloadClientUnavailable):
        await qb.add(MAGNET, category="bindarr")


# -- fetch_torrent --------------------------------------------------------


def _mock_http(monkeypatch, handler):
    real = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real(*args, **kwargs)

    monkeypatch.setattr(qbmod.httpx, "AsyncClient", factory)


async def test_fetch_torrent_returns_file(monkeypatch):
    _mock_http(monkeypatch, lambda req: httpx.Response(200, content=TORRENT))
    assert await fetch_torrent("https://prowlarr.example/x") == ("torrent", TORRENT)


async def test_fetch_torrent_follows_redirect_to_magnet(monkeypatch):
    _mock_http(monkeypatch, lambda req: httpx.Response(302, headers={"location": MAGNET}))
    assert await fetch_torrent("https://prowlarr.example/x") == ("magnet", MAGNET)


async def test_fetch_torrent_raises_indexer_reason(monkeypatch):
    _mock_http(
        monkeypatch,
        lambda req: httpx.Response(406, text="This is a VIP torrent and you are not VIP"),
    )
    with pytest.raises(DownloadClientUnavailable, match="406"):
        await fetch_torrent("https://prowlarr.example/x")


async def test_fetch_torrent_rejects_html(monkeypatch):
    _mock_http(monkeypatch, lambda req: httpx.Response(200, text="<html>Login</html>"))
    with pytest.raises(DownloadClientUnavailable, match="not a torrent"):
        await fetch_torrent("https://prowlarr.example/x")
