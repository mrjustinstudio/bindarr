"""Discovery diff_candidates unit tests.

Network calls are skipped — we exercise the pure dedup/match logic with
synthetic candidates and existing rows.
"""

from __future__ import annotations

from bindarr.metadata import BookCandidate
from bindarr.models import Book
from bindarr.services.discovery import diff_candidates


def _book(title, *, foreign_id=None, provider="google_books"):
    b = Book(title=title, author_id=1, foreign_id=foreign_id, metadata_provider=provider)
    return b


def _cand(title, *, foreign_id, provider="google_books", authors=None):
    return BookCandidate(
        provider=provider,
        foreign_id=foreign_id,
        title=title,
        authors=authors or ["Dan Simmons"],
    )


def test_dedupes_by_provider_and_foreign_id():
    existing = [_book("Hyperion", foreign_id="abc")]
    candidates = [_cand("Hyperion", foreign_id="abc")]
    assert diff_candidates(candidates, existing, "Dan Simmons") == []


def test_dedupes_by_title_across_providers():
    existing = [_book("Hyperion", foreign_id="ol_xyz", provider="open_library")]
    candidates = [_cand("hyperion", foreign_id="gb_abc", provider="google_books")]
    assert diff_candidates(candidates, existing, "Dan Simmons") == []


def test_skips_candidates_by_other_authors():
    candidates = [
        _cand("The Worlds of Dan Simmons", foreign_id="x", authors=["Some Editor"]),
        _cand("Endymion", foreign_id="y", authors=["Dan Simmons"]),
    ]
    keep = diff_candidates(candidates, [], "Dan Simmons")
    titles = [c.title for c in keep]
    assert titles == ["Endymion"]


def test_keeps_candidate_when_authors_omitted():
    # Some search responses don't include authors — we trust the upstream filter.
    candidates = [_cand("Carrion Comfort", foreign_id="z", authors=[])]
    keep = diff_candidates(candidates, [], "Dan Simmons")
    assert len(keep) == 1


def test_dedupes_within_a_single_call():
    candidates = [
        _cand("Hyperion", foreign_id="abc"),
        _cand("Hyperion", foreign_id="def"),  # same title different id
    ]
    keep = diff_candidates(candidates, [], "Dan Simmons")
    assert [c.foreign_id for c in keep] == ["abc"]


def test_normalizes_whitespace_and_case_in_author_match():
    candidates = [_cand("Drood", foreign_id="x", authors=["  DAN   simmons "])]
    keep = diff_candidates(candidates, [], "Dan Simmons")
    assert len(keep) == 1
