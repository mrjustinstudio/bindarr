"""Custom reject_regex / prefer_regex on QualityProfile."""

from __future__ import annotations

from bindarr.indexers import Release
from bindarr.services.grab_sweep import pick_release
from bindarr.services.quality import QualityProfile


def _release(title, *, size=10 * 1024 * 1024, seeders=10, protocol="torrent"):
    return Release(
        guid=title,
        title=title,
        download_url="http://e/x",
        magnet_url=None,
        protocol=protocol,
        size_bytes=size,
        seeders=seeders,
        publish_date=None,
        indexer="test",
    )


def test_reject_regex_filters_release():
    """A release matching any reject_regex pattern is removed from
    consideration entirely."""
    p = QualityProfile(
        format_order=["epub"],
        min_size_mb=0,
        max_size_mb=100,
        reject_regex=[r"\bDRM\b"],
    )
    releases = [
        _release("Hyperion (DRM-free) [epub]"),  # "DRM" boundary matches
        _release("Hyperion [epub]"),
    ]
    pick = pick_release(releases, profile=p)
    assert pick is not None
    assert pick.title == "Hyperion [epub]"


def test_reject_regex_drops_all_when_all_match():
    p = QualityProfile(format_order=["epub"], min_size_mb=0, max_size_mb=100, reject_regex=[r"epub"])
    releases = [_release("Hyperion [epub]"), _release("Hyperion (epub)")]
    assert pick_release(releases, profile=p) is None


def test_prefer_regex_boosts_score_above_format():
    """A preferred release at the same format priority outranks a
    non-preferred one. Operator-defined priority within format
    ('Library Edition', 'V0', etc)."""
    p = QualityProfile(
        format_order=["epub"],
        min_size_mb=0,
        max_size_mb=100,
        prefer_regex=[r"Library\s+Edition"],
    )
    releases = [
        _release("Hyperion [epub]", seeders=50),  # high seeders
        _release("Hyperion Library Edition [epub]", seeders=1),  # low seeders but preferred
    ]
    pick = pick_release(releases, profile=p)
    assert pick.title == "Hyperion Library Edition [epub]"


def test_invalid_regex_does_not_break_picker():
    """Operator typos a pattern. We treat the bad pattern as
    non-matching rather than rejecting every release or crashing."""
    p = QualityProfile(
        format_order=["epub"],
        min_size_mb=0,
        max_size_mb=100,
        reject_regex=["[unclosed"],  # invalid regex
    )
    pick = pick_release([_release("Hyperion [epub]")], profile=p)
    assert pick is not None  # picker didn't crash, release wasn't rejected


def test_default_profile_unchanged_for_no_regex():
    """Profiles with empty reject/prefer behave exactly like before
    those fields existed — back-compat for existing operator data."""
    p = QualityProfile(format_order=["epub"], min_size_mb=0, max_size_mb=100)
    pick = pick_release([_release("Hyperion [epub]")], profile=p)
    assert pick is not None
