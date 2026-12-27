"""pick_release / detect_format / QualityProfile unit tests."""

from __future__ import annotations

from bindarr.indexers import Release
from bindarr.services.grab_sweep import detect_format, pick_release
from bindarr.services.quality import (
    DEFAULT_AUDIOBOOK_PROFILE,
    DEFAULT_EBOOK_PROFILE,
    QualityProfile,
)


def _r(**kw) -> Release:
    base = dict(
        guid=kw.pop("guid", "g"),
        title=kw.pop("title", "x"),
        indexer=kw.pop("indexer", "test"),
        protocol=kw.pop("protocol", "torrent"),
        size_bytes=kw.pop("size_bytes", 5 * 1024 * 1024),  # 5 MB — fits both profiles' bounds
        seeders=kw.pop("seeders", 5),
    )
    base.update(kw)
    return Release(**base)


def test_detect_format_brackets_and_parens():
    assert detect_format("Hyperion (1989) [EPUB]") == "epub"
    assert detect_format("Hyperion (mobi)") == "mobi"
    assert detect_format("Author - Title.epub") == "epub"


def test_detect_format_returns_none_when_absent():
    assert detect_format("Hyperion 1989") is None


def test_pick_prefers_epub_over_pdf():
    releases = [
        _r(guid="a", title="Hyperion (1989) [PDF]", seeders=10),
        _r(guid="b", title="Hyperion (1989) [EPUB]", seeders=2),
    ]
    chosen = pick_release(releases, profile=DEFAULT_EBOOK_PROFILE)
    assert chosen.guid == "b"


def test_pick_breaks_format_tie_by_seeders():
    releases = [
        _r(guid="a", title="Hyperion [EPUB]", seeders=2),
        _r(guid="b", title="Hyperion [EPUB]", seeders=20),
    ]
    chosen = pick_release(releases, profile=DEFAULT_EBOOK_PROFILE)
    assert chosen.guid == "b"


def test_pick_rejects_zero_seeder_torrents():
    releases = [_r(guid="a", title="Hyperion [EPUB]", seeders=0, protocol="torrent")]
    assert pick_release(releases, profile=DEFAULT_EBOOK_PROFILE) is None


def test_pick_keeps_usenet_with_no_seeder_concept():
    releases = [_r(guid="a", title="Hyperion [EPUB]", seeders=None, protocol="usenet")]
    assert pick_release(releases, profile=DEFAULT_EBOOK_PROFILE).guid == "a"


def test_pick_rejects_oversize_via_profile():
    # ebook profile defaults to 200 MB max
    releases = [_r(guid="a", title="Hyperion [EPUB]", size_bytes=500 * 1024 * 1024)]
    assert pick_release(releases, profile=DEFAULT_EBOOK_PROFILE) is None


def test_pick_rejects_undersize_via_profile():
    # audiobook profile defaults to 5 MB min
    releases = [_r(guid="a", title="Hyperion [MP3]", size_bytes=1 * 1024 * 1024)]
    assert pick_release(releases, profile=DEFAULT_AUDIOBOOK_PROFILE) is None


def test_pick_rejects_zero_size():
    releases = [_r(guid="a", title="Hyperion [EPUB]", size_bytes=0)]
    assert pick_release(releases, profile=DEFAULT_EBOOK_PROFILE) is None


def test_pick_returns_none_on_empty():
    assert pick_release([], profile=DEFAULT_EBOOK_PROFILE) is None


def test_pick_falls_back_to_unknown_format_when_nothing_better():
    releases = [_r(guid="a", title="Some Random Release", seeders=10)]
    # Unknown format scores -1 but is still eligible (lenient).
    assert pick_release(releases, profile=DEFAULT_EBOOK_PROFILE).guid == "a"


def test_pick_prefers_torrent_over_usenet_at_same_format():
    releases = [
        _r(guid="a", title="Hyperion [EPUB]", protocol="usenet", seeders=None),
        _r(guid="b", title="Hyperion [EPUB]", protocol="torrent", seeders=5),
    ]
    assert pick_release(releases, profile=DEFAULT_EBOOK_PROFILE).guid == "b"


def test_custom_profile_excludes_format():
    """User narrows the profile to just epub — pdf releases are rejected."""
    profile = QualityProfile(format_order=["epub"], min_size_mb=0, max_size_mb=200)
    releases = [
        _r(guid="a", title="Hyperion [PDF]", seeders=20),
        _r(guid="b", title="Hyperion [EPUB]", seeders=2),
    ]
    assert pick_release(releases, profile=profile).guid == "b"


def test_custom_profile_reorders_priority():
    """User prefers mobi over epub — picker honors the order."""
    profile = QualityProfile(format_order=["mobi", "epub"], min_size_mb=0, max_size_mb=200)
    releases = [
        _r(guid="a", title="Hyperion [EPUB]", seeders=20),
        _r(guid="b", title="Hyperion [MOBI]", seeders=2),
    ]
    assert pick_release(releases, profile=profile).guid == "b"


def test_profile_score_format_unknown_returns_negative():
    p = QualityProfile(format_order=["epub", "mobi"])
    assert p.score_format("epub") == 2
    assert p.score_format("mobi") == 1
    assert p.score_format("pdf") == -1
    assert p.score_format(None) == -1


def test_profile_size_ok_bounds():
    p = QualityProfile(format_order=["epub"], min_size_mb=1.0, max_size_mb=10.0)
    assert not p.size_ok(0)
    assert not p.size_ok(500 * 1024)        # 0.5 MB — under
    assert p.size_ok(2 * 1024 * 1024)        # 2 MB — fits
    assert not p.size_ok(20 * 1024 * 1024)   # 20 MB — over
