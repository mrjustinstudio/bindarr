"""docs/openapi.json, the public API description, matches the code and lists
only what another app would call, each with its own words and the key."""

import json
from pathlib import Path

from bindarr.main import app
from bindarr.openapi import OPEN, PUBLIC, build_spec

DOCS = Path(__file__).resolve().parents[2] / "docs" / "openapi.json"
STALE = "docs/openapi.json is out of date. From backend/, run: python scripts/export_openapi.py"


def _ops(spec):
    for path, operations in spec["paths"].items():
        for method, op in operations.items():
            yield method.upper(), path, op


def test_the_published_file_matches_the_code():
    assert DOCS.is_file(), STALE
    assert json.loads(DOCS.read_text(encoding="utf-8")) == build_spec(app), STALE


def test_every_public_route_still_exists():
    listed = {(m, p) for m, p, _ in _ops(build_spec(app))}
    missing = set(PUBLIC) - listed
    assert not missing, f"PUBLIC names routes the app no longer has: {sorted(missing)}"


def test_settings_and_maintenance_are_left_out():
    paths = set(build_spec(app)["paths"])
    for private in ("/api/settings", "/api/logs", "/api/security", "/api/import/scan"):
        assert not any(p.startswith(private) for p in paths), private


def test_each_operation_has_words_and_says_how_to_sign():
    spec = build_spec(app)
    schemes = spec["components"]["securitySchemes"]
    assert (schemes["ApiKey"]["in"], schemes["ApiKey"]["name"]) == ("header", "X-Api-Key")
    assert (schemes["ApiKeyQuery"]["in"], schemes["ApiKeyQuery"]["name"]) == ("query", "api_key")
    for method, path, op in _ops(spec):
        where = f"{method} {path}"
        assert (op["summary"], op["description"]) == PUBLIC[(method, path)], where
        if (method, path) in OPEN:
            assert "security" not in op, where
        else:
            assert op["security"] == [{"ApiKey": []}, {"ApiKeyQuery": []}], where
            assert "401" in op["responses"], where


def test_no_developer_notes_leak():
    text = json.dumps(build_spec(app)).lower()
    for word in ("local change", "local patch"):
        assert word not in text, word
