"""Read a .torrent file's info hash without any third-party library.

Bindarr now downloads .torrent
files itself (see download/qbittorrent.py), so it needs the info hash that
qBittorrent will use as the torrent's id. For a v1 or hybrid torrent that is
the SHA-1 of the bencoded "info" dictionary, byte for byte as it appears in
the file. A pure v2 torrent (no "pieces" key, "meta version" 2) is identified
by the first 40 hex digits of the SHA-256 instead, as qBittorrent does.
"""

from __future__ import annotations

import hashlib


def _skip(data: bytes, i: int) -> int:
    """Return the index just past the bencoded value that starts at i."""
    c = data[i : i + 1]
    if c == b"i":
        return data.index(b"e", i) + 1
    if c in (b"l", b"d"):
        i += 1
        while data[i : i + 1] != b"e":
            if i >= len(data):
                raise ValueError("unterminated list or dictionary")
            i = _skip(data, i)
        return i + 1
    if c.isdigit():
        colon = data.index(b":", i)
        end = colon + 1 + int(data[i:colon])
        if end > len(data):
            raise ValueError("string runs past the end")
        return end
    raise ValueError(f"not bencode at byte {i}")


def _info_span(data: bytes) -> tuple[int, int]:
    if data[:1] != b"d":
        raise ValueError("not a bencoded dictionary")
    i = 1
    while data[i : i + 1] != b"e":
        if i >= len(data):
            raise ValueError("unterminated top-level dictionary")
        colon = data.index(b":", i)
        key_end = colon + 1 + int(data[i:colon])
        key = data[colon + 1 : key_end]
        start = key_end
        i = _skip(data, start)
        if key == b"info":
            return start, i
    raise ValueError("no info dictionary")


def torrent_info_hash(data: bytes) -> str:
    """Info hash (lower-case hex) of a .torrent file. Raises ValueError if the
    bytes are not a torrent file."""
    start, end = _info_span(data)
    info = data[start:end]
    is_pure_v2 = b"6:pieces" not in info and b"12:meta versioni2e" in info
    if is_pure_v2:
        return hashlib.sha256(info).hexdigest()[:40]
    # BitTorrent v1 names a torrent by the sha1 of its info part: an id the
    # client and tracker share, not a protection. The torrent format itself.
    # nosemgrep: python.lang.security.insecure-hash-algorithms.insecure-hash-algorithm-sha1
    return hashlib.sha1(info, usedforsecurity=False).hexdigest()


def looks_like_torrent(data: bytes) -> bool:
    try:
        torrent_info_hash(data)
        return True
    except (ValueError, IndexError):
        return False


def torrent_name(data: bytes) -> str | None:
    """The torrent's "name" (its top folder or single file), or None."""
    import re

    try:
        start, end = _info_span(data)
    except (ValueError, IndexError):
        return None
    m = re.search(rb"4:name(\d+):", data[start:end])
    if not m:
        return None
    at = start + m.end()
    raw = data[at : at + int(m.group(1))]
    return raw.decode("utf-8", errors="replace") or None


async def resolve(magnet_or_url: str) -> tuple[str, bytes | str, str]:
    """What a release link is, for clients that take a .torrent file or a magnet.

    Returns ("torrent", file bytes, info hash) for a download link (Bindarr
    fetches the file itself, so the indexer's refusal surfaces), or
    ("magnet", uri, info hash). Raises DownloadClientUnavailable when it is
    neither or the magnet has no info hash."""
    from . import qbittorrent as _qb
    from .base import DownloadClientUnavailable

    link = magnet_or_url
    if link.lower().startswith(("http://", "https://")):
        kind, payload = await _qb.fetch_torrent(link)
        if kind == "torrent":
            data = bytes(payload)
            return "torrent", data, torrent_info_hash(data)
        link = str(payload)
    info_hash = _qb._magnet_btih(link)
    if not info_hash:
        raise DownloadClientUnavailable("Not a magnet link or torrent download")
    return "magnet", link, info_hash
