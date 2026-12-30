"""Odd input to every route in docs/openapi.json, signed in with the admin's
API key, never answers 500 (copied from The Vault, 90d0686).

quality.yml's Schemathesis run does this against a running copy. Here each
route gets its own fresh database. For every route: each path and query
parameter, then each body field, gets every value in ODD with the rest left
plausible, and then the body as a whole is replaced by odd bytes. Nothing
reaches the internet: every outside call fails as it would on a copy with no
way out. The sign-in, key and user routes aren't in docs/openapi.json; they
get odd input in tests/test_left_out_routes.py.
"""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import quote

import httpx
import pytest
from fastapi.testclient import TestClient

from bindarr import db, runtime_config, security
from bindarr.config import settings
from bindarr.db import Base, engine
from bindarr.main import app
from bindarr.models import Author, Book, Series

API = json.loads((Path(__file__).parents[2] / "docs" / "openapi.json").read_text(encoding="utf-8"))
COMPONENTS = API.get("components", {}).get("schemas", {})
METHODS = ("get", "post", "put", "patch", "delete")
LEFT_OUT: set[tuple[str, str]] = set()
KEY = "odd-input-key-" + "x" * 18

LONG = "x" * 100_000
ODD = [
    "",
    " ",
    "\x00",
    "a\x00b",
    LONG,
    "😀" * 2000,
    "../../../etc/passwd",
    "%00",
    "<script>alert(1)</script>",
    "'; DROP TABLE users; --",
    -1,
    0,
    2**31,
    2**63,
    10**40,
    -(10**40),
    1.5,
    True,
    None,
    [],
    {},
    ["x"],
    {"a": "b"},
]
# Raw bodies, sent as JSON whatever the route takes.
ODD_BODIES = [
    b"",
    b"not json",
    b"null",
    b"[]",
    b'"x"',
    b"1e999999",
    b"{",
    b'{"a": NaN}',
    b"\xff\xfe\xfd",
    b"[" * 50_000 + b"]" * 50_000,
    b'{"a":' * 20_000 + b"1" + b"}" * 20_000,
]
# Ids that exist in the made-up library (_world).
KNOWN = {"author_id": 1, "book_id": 1, "series_id": 1, "title_id": 3, "list_id": 1,
         "volume_id": 1, "issue_id": 1, "arc_id": 1, "person_id": 1}


def _resolve(schema):
    while isinstance(schema, dict) and "$ref" in schema:
        schema = COMPONENTS[schema["$ref"].rsplit("/", 1)[-1]]
    return schema or {}


def plausible(schema, depth=0):
    """A value the route would likely take, so the odd one in its place gets
    past everything else."""
    schema = _resolve(schema)
    if depth > 6:
        return None
    if "enum" in schema:
        return schema["enum"][0]
    if "const" in schema:
        return schema["const"]
    for key in ("anyOf", "oneOf"):
        if key in schema:
            options = [_resolve(s) for s in schema[key]]
            real = [s for s in options if s.get("type") != "null"] or options
            return plausible(real[0], depth + 1)
    if "allOf" in schema:
        return plausible(schema["allOf"][0], depth + 1)
    kind = schema.get("type")
    if kind == "object" or "properties" in schema:
        return {name: plausible(sub, depth + 1) for name, sub in schema.get("properties", {}).items()}
    if kind == "array":
        return []
    if kind == "integer":
        return max(int(schema.get("minimum", 1)), 1) if "maximum" not in schema else int(schema.get("minimum", 0))
    if kind == "number":
        return 1.0
    if kind == "boolean":
        return True
    if kind == "string":
        if schema.get("format") == "date":
            return "2001-01-01"
        if schema.get("format") == "date-time":
            return "2001-01-01T00:00:00Z"
        return "a" * max(int(schema.get("minLength", 1)), 1)
    return None


def _operations():
    for path, ops in API["paths"].items():
        for method in METHODS:
            if method in ops and (method, path) not in LEFT_OUT:
                yield pytest.param(method, path, ops[method], id=f"{method.upper()} {path}")


@pytest.fixture
def client(tmp_path, monkeypatch):
    """A fresh made-up library, the API key, and no way out to the internet."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    runtime_config.set_("auto_backup_enabled", "false")
    runtime_config.set_("api_key", KEY)
    monkeypatch.setattr(security, "DEFAULT_AUTH_METHOD", "forms")
    runtime_config.set_("auth_method", "forms")

    def no_way_out(req):
        if req.url.host not in ("testserver", "127.0.0.1", "localhost"):
            raise httpx.ConnectError("no way out to the internet", request=req)

    real_async, real_sync = httpx.AsyncClient.send, httpx.Client.send

    async def async_send(self, req, *a, **kw):
        no_way_out(req)
        return await real_async(self, req, *a, **kw)

    def sync_send(self, req, *a, **kw):
        no_way_out(req)
        return real_sync(self, req, *a, **kw)

    monkeypatch.setattr(httpx.AsyncClient, "send", async_send)
    monkeypatch.setattr(httpx.Client, "send", sync_send)
    with db.SessionLocal() as s:
        a = Author(name="A")
        s.add(a)
        s.flush()
        s.add(Series(name="S", author_id=a.id))
        s.add(Series(name="M", kind="manga", author_id=a.id))
        s.add(Series(name="Mag", kind="magazine", author_id=a.id))
        for k in ("want_ebook", "want_audiobook", "want_comic", "want_magazine", "want_manga"):
            s.add(Book(title="T", author_id=a.id, **{k: True}))
        s.commit()
    with TestClient(app) as c:
        c.headers.update({"X-Api-Key": KEY, "X-Requested-With": "bindarr"})
        yield c
    Base.metadata.drop_all(engine)


def _params(op, where):
    return [p for p in op.get("parameters", []) if p.get("in") == where]


def _url(path, values):
    for name, value in values.items():
        path = path.replace("{" + name + "}", quote(str(value), safe=""))
    return path


def _body_schema(op):
    content = op.get("requestBody", {}).get("content", {})
    if "application/json" in content:
        return "json", _resolve(content["application/json"].get("schema", {}))
    if content:
        return next(iter(content)), {}
    return None, {}


def _as_text(value) -> str:
    return value if isinstance(value, str) else json.dumps(value)


@pytest.mark.parametrize(("method", "path", "op"), list(_operations()))
def test_odd_input_never_answers_500(client, method, path, op):
    path_values = {p["name"]: KNOWN.get(p["name"], plausible(p.get("schema", {}))) for p in _params(op, "path")}
    query = {p["name"]: plausible(p.get("schema", {})) for p in _params(op, "query")}
    kind, schema = _body_schema(op)
    body = plausible(schema) if kind == "json" else None
    crashes, answers = [], []

    def send(what, path_vals=path_values, params=query, json_body=body, raw=None, content_type=None):
        url = _url(path, path_vals)
        # httpx itself refuses a URL part over 64 KB.
        clean = {k: _as_text(v)[:8000] for k, v in params.items() if v is not None}
        try:
            if raw is not None:
                r = client.request(method, url, params=clean, content=raw,
                                   headers={"Content-Type": content_type or "application/json"})
            elif kind == "json" and method != "get":
                r = client.request(method, url, params=clean, json=json_body)
            elif kind:
                r = client.request(method, url, params=clean, content=b"odd", headers={"Content-Type": kind})
            else:
                r = client.request(method, url, params=clean)
        except Exception as e:  # noqa: BLE001 - the app raised instead of answering
            crashes.append(f"{what}: {type(e).__name__}: {str(e)[:200]}")
            return
        answers.append(r.status_code)
        if r.status_code >= 500:
            crashes.append(f"{what}: {r.status_code} {r.text[:200]}")

    send("plausible input")
    for name in path_values:
        for value in ODD:
            if value is None or value == "":
                continue  # an empty path part is another route
            send(f"path {name}={value!r:.40}", path_vals={**path_values, name: _as_text(value)[:8000]})
    for name in query:
        for value in ODD:
            send(f"query {name}={value!r:.40}", params={**query, name: value})
    if isinstance(body, dict):
        for name in body:
            for value in ODD:
                send(f"body {name}={value!r:.40}", json_body={**body, name: value})
    if kind or method != "get":
        for raw in ODD_BODIES:
            send(f"raw body {raw[:20]!r}", raw=raw, content_type=kind if kind not in (None, "json") else None)
    assert not crashes, "\n".join(crashes[:40])
    # Really tried, not turned away at the door.
    assert set(answers) - {401, 403}, f"every answer was {sorted(set(answers))}"


@pytest.mark.parametrize("raw", [b'{"username": NaN}', b'{"username": 1e999}', b'{"username": -Infinity}'])
def test_nan_and_infinity_in_a_body_answer_422(client, raw):
    # Python reads both from JSON, and FastAPI's 422 repeats the input: JSON
    # can't hold NaN or infinity, so the answer couldn't be written (a 500).
    for path in ("/api/auth/login", "/api/users"):
        r = client.post(path, content=raw, headers={"Content-Type": "application/json"})
        assert r.status_code == 422, (path, raw, r.status_code, r.text)
        assert r.json()["detail"], raw


def test_the_422_never_repeats_the_input_however_deep():
    """Called directly, so it doesn't depend on the Python version's recursion
    limit: an input nested 50,000 deep, NaN, and a password."""
    import asyncio
    import math

    from fastapi.exceptions import RequestValidationError

    from bindarr.main import _odd_input

    deep: list = []
    for _ in range(50_000):
        deep = [deep]
    exc = RequestValidationError([
        {"loc": ("body", "username"), "msg": "Input should be a valid string", "type": "string_type", "input": deep},
        {"loc": ("body", "a"), "msg": "bad", "type": "float_type", "input": math.nan, "ctx": {"error": ValueError("x")}},
        {"loc": ("body", "password"), "msg": "too short", "type": "string_too_short", "input": "NOT-A-REAL-PASS"},
    ])
    r = asyncio.run(_odd_input(None, exc))
    assert r.status_code == 422
    body = json.loads(r.body)
    assert body["detail"][0] == {"loc": ["body", "username"], "msg": "Input should be a valid string", "type": "string_type"}
    assert all(set(e) == {"loc", "msg", "type"} for e in body["detail"])
    assert b"NOT-A-REAL-PASS" not in r.body


def test_a_typed_password_is_not_repeated_in_the_422(client):
    r = client.post("/api/users", json={"username": "sam", "password": "NOTREAL"})
    assert r.status_code == 422 and "NOTREAL" not in r.text
