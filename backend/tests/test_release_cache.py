"""TTL cache for Prowlarr release lookups."""

from __future__ import annotations

import time

import pytest

from bindarr import runtime_config
from bindarr.config import settings
from bindarr.db import Base, engine
from bindarr.services import release_cache


@pytest.fixture(autouse=True)
def _reset_db_and_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    release_cache.clear_all()
    yield
    Base.metadata.drop_all(engine)


def test_get_returns_none_when_empty():
    assert release_cache.get(1, "ebook") is None


def test_put_then_get_round_trip():
    release_cache.put(1, "ebook", ["a", "b"])
    assert release_cache.get(1, "ebook") == ["a", "b"]


def test_get_returns_none_after_ttl():
    """Stored entry past TTL is treated as missing."""
    runtime_config.set_("search_cache_ttl_seconds", "1")
    release_cache.put(1, "ebook", ["a"])
    time.sleep(1.1)
    assert release_cache.get(1, "ebook") is None


def test_ttl_zero_disables_cache():
    runtime_config.set_("search_cache_ttl_seconds", "0")
    release_cache.put(1, "ebook", ["a"])
    # Both put and get short-circuit when TTL is zero.
    assert release_cache.get(1, "ebook") is None


def test_invalidate_drops_only_one_book():
    release_cache.put(1, "ebook", ["a"])
    release_cache.put(1, "audiobook", ["b"])
    release_cache.put(2, "ebook", ["c"])
    release_cache.invalidate(1)
    assert release_cache.get(1, "ebook") is None
    assert release_cache.get(1, "audiobook") is None
    assert release_cache.get(2, "ebook") == ["c"]


def test_clear_all_wipes_everything():
    release_cache.put(1, "ebook", ["a"])
    release_cache.put(2, "audiobook", ["b"])
    release_cache.clear_all()
    assert release_cache.get(1, "ebook") is None
    assert release_cache.get(2, "audiobook") is None


def test_stats_reports_size_and_ttl():
    runtime_config.set_("search_cache_ttl_seconds", "120")
    release_cache.put(1, "ebook", ["a"])
    assert release_cache.stats() == {"entries": 1, "ttl_seconds": 120}


def test_corrupt_ttl_falls_back_to_default():
    runtime_config.set_("search_cache_ttl_seconds", "not a number")
    release_cache.put(1, "ebook", ["a"])
    assert release_cache.get(1, "ebook") == ["a"]
