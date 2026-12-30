"""Metadata keys a site refuses (services/key_health.py): told apart from no
answer, said on System > Status and under the key (admins only), not asked
with again until the key changes, Test is pressed or a day has passed, and
never written into a log or an answer. Every site is a fake (MockTransport)."""

from __future__ import annotations

import json
from unittest.mock import ANY
import logging

import httpx
import pytest
from fastapi.testclient import TestClient

from bindarr import db, runtime_config, users
from bindarr.config import settings
from bindarr.db import Base, engine
from bindarr.main import app
from bindarr.metadata.comicvine import ComicVineProvider, ComicVineUnavailable
from bindarr.metadata.google_books import GoogleBooksProvider
from bindarr.metadata.hardcover import HardcoverProvider
from bindarr.models import Author, Book, ImportList
from bindarr.security import AUTH_METHOD_RC_KEY, ensure_session_secret
from bindarr.services import import_lists, key_health, logbuffer, rescan

KEY = "hc-secret-key-123"
GKEY = "g-secret-key-456"
CKEY = "cv-secret-key-789"
PW = "correct-horse-1"
_REAL = httpx.AsyncClient
REFUSED = "Hardcover refused the API key. Paste a new one in Settings > Metadata."


@pytest.fixture(autouse=True)
def _reset(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    runtime_config.set_("api_key", "")
    app.state.login_throttle = None
    app.state.name_throttle = None
    HardcoverProvider._left = (None, None, 0.0)
    yield
    Base.metadata.drop_all(engine)


class Web:
    """A fake internet: answers from `reply`, and counts what was asked."""

    def __init__(self, monkeypatch, reply):
        self.asked: list[httpx.Request] = []
        self.reply = reply

        def handler(request):
            self.asked.append(request)
            return self.reply(request)

        monkeypatch.setattr(
            httpx, "AsyncClient", lambda **kw: _REAL(transport=httpx.MockTransport(handler), **kw)
        )


def _clock(monkeypatch, at: float):
    monkeypatch.setattr(key_health.time, "time", lambda: at)


def _hits(n: int = 1) -> dict:
    hits = [{"document": {"id": i, "title": f"Book {i}", "author_names": ["A"]}} for i in range(n)]
    return {"data": {"search": {"results": {"hits": hits}}}}


def _logged(caplog) -> str:
    """What the Logs page, the log file and Copy diagnostics keep: every line,
    redacted as logbuffer does. (httpx's own request line has Google's key in
    its address; only the redacted line is ever kept or shown.)"""
    return "\n".join(logbuffer.redact(r.getMessage()) for r in caplog.records)


def _ours(caplog) -> str:
    """Lines Bindarr itself wrote, unredacted: never a key, even before redaction."""
    return "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("bindarr"))


def _checks() -> dict:
    with TestClient(app) as c:
        r = c.get("/api/system/checks")
        assert r.status_code == 200
        return {x["id"]: x for x in r.json()["checks"]}


# ---- told apart from no answer ---------------------------------------------


async def test_a_401_is_a_refused_key_and_status_says_so(monkeypatch, caplog):
    runtime_config.set_("hardcover_api_key", KEY)
    Web(monkeypatch, lambda r: httpx.Response(401, json={"error": "Unable to verify token"}))
    caplog.set_level(logging.DEBUG)

    assert await HardcoverProvider(KEY).search("dune") == []

    check = _checks()["metadata_keys"]
    assert check["ok"] is False and check["level"] == "warn"
    assert check["detail"] == REFUSED
    assert check["link"] == "/settings/metadata"
    assert REFUSED in caplog.text
    assert KEY not in _ours(caplog) and KEY not in _logged(caplog)


@pytest.mark.parametrize("answer", ["timeout", 429, 503])
async def test_no_answer_or_too_many_is_not_a_refused_key(monkeypatch, answer):
    runtime_config.set_("hardcover_api_key", KEY)

    def reply(request):
        if answer == "timeout":
            raise httpx.ReadTimeout("slow", request=request)
        return httpx.Response(answer)

    web = Web(monkeypatch, reply)
    for _ in range(2):
        assert await HardcoverProvider(KEY).search("dune") == []
    assert len(web.asked) == 2  # asked again: only a refused key waits
    assert key_health.refused("hardcover") is None
    assert _checks()["metadata_keys"]["ok"] is True


async def test_the_rescan_says_refused_not_didnt_answer(monkeypatch, caplog):
    runtime_config.set_("hardcover_api_key", KEY)
    Web(monkeypatch, lambda r: httpx.Response(401))
    caplog.set_level(logging.DEBUG)
    with db.SessionLocal() as s:
        author = Author(name="Frank Herbert")
        s.add(author)
        s.flush()
        book = Book(title="Dune", author_id=author.id, metadata_provider="hardcover", foreign_id="12")
        s.add(book)
        s.commit()
        assert await rescan.rescan_book(s, book) is False
    assert "didn't answer" not in caplog.text
    assert "refused the API key" in caplog.text
    assert KEY not in _ours(caplog) and KEY not in _logged(caplog)


# ---- not asked again while refused -------------------------------------------


async def test_a_refused_key_is_not_sent_again_for_a_day(monkeypatch):
    runtime_config.set_("hardcover_api_key", KEY)
    _clock(monkeypatch, 1_000_000.0)
    web = Web(monkeypatch, lambda r: httpx.Response(401))
    await HardcoverProvider(KEY).search("dune")
    assert len(web.asked) == 1

    for _ in range(5):
        assert await HardcoverProvider(KEY).search("dune") == []
        assert await HardcoverProvider(KEY).get("12") is None
    assert len(web.asked) == 1

    # A day later one call goes through. Still refused: one more day off.
    _clock(monkeypatch, 1_000_000.0 + key_health.RETRY_SECONDS + 1)
    await HardcoverProvider(KEY).search("dune")
    await HardcoverProvider(KEY).search("dune")
    assert len(web.asked) == 2

    # The next day Hardcover takes it again: the warning goes by itself.
    _clock(monkeypatch, 1_000_000.0 + 2 * key_health.RETRY_SECONDS + 2)
    web.reply = lambda r: httpx.Response(200, json=_hits(2))
    assert len(await HardcoverProvider(KEY).search("dune")) == 2
    assert key_health.refused("hardcover") is None
    assert len(await HardcoverProvider(KEY).search("dune")) == 2


async def test_a_new_key_clears_the_warning_and_is_asked_at_once(monkeypatch):
    runtime_config.set_("hardcover_api_key", KEY)
    web = Web(monkeypatch, lambda r: httpx.Response(401))
    await HardcoverProvider(KEY).search("dune")
    assert key_health.refused("hardcover")

    with TestClient(app) as c:
        r = c.put("/api/settings", json={"hardcover_api_key": "a-brand-new-key"})
        assert r.status_code == 200
        assert r.json()["metadata_keys_refused"] == {}
    assert _checks()["metadata_keys"]["ok"] is True

    web.reply = lambda r: httpx.Response(200, json=_hits(1))
    assert len(await HardcoverProvider("a-brand-new-key").search("dune")) == 1
    assert web.asked[-1].headers["Authorization"] == "Bearer a-brand-new-key"


async def test_the_lists_use_the_same_state(monkeypatch):
    runtime_config.set_("hardcover_api_key", KEY)
    web = Web(monkeypatch, lambda r: httpx.Response(401))
    lst = ImportList(name="t", kind="hardcover", source="", shelf="want-to-read")
    with pytest.raises(import_lists.ListSourceError, match="refused the API key"):
        await import_lists.fetch_entries(lst)
    assert key_health.refused("hardcover")
    # The next list check, and the provider, don't ask with it.
    with pytest.raises(import_lists.ListSourceError, match="Settings > Metadata"):
        await import_lists.fetch_entries(lst)
    await HardcoverProvider(KEY).search("dune")
    assert len(web.asked) == 1


# ---- Test, and the settings answer -----------------------------------------------


def test_test_asks_even_while_refused_and_its_answer_decides(monkeypatch):
    runtime_config.set_("hardcover_api_key", KEY)
    web = Web(monkeypatch, lambda r: httpx.Response(401))
    with TestClient(app) as c:
        r = c.post("/api/settings/metadata/hardcover/test")
        assert r.json()["ok"] is False and r.json()["refused"] is True
        assert r.json()["error"] == REFUSED
        assert "hardcover" in c.get("/api/settings").json()["metadata_keys_refused"]
        # Asked again although refused: Test always asks.
        r = c.post("/api/settings/metadata/hardcover/test")
        assert len(web.asked) == 2

        web.reply = lambda r: httpx.Response(200, json={"data": {"me": [{"id": 1}]}})
        r = c.post("/api/settings/metadata/hardcover/test")
        assert r.json()["ok"] is True
        assert c.get("/api/settings").json()["metadata_keys_refused"] == {}
        stored = c.get("/api/system/connection-tests").json()["hardcover"]
        assert stored["ok"] is True
        assert KEY not in json.dumps(stored)

        assert c.post("/api/settings/metadata/nope/test").status_code == 404


def test_test_without_a_key_or_an_answer_says_which(monkeypatch):
    with TestClient(app) as c:
        assert c.post("/api/settings/metadata/comicvine/test").json()["error"] == "No ComicVine API key is saved."

    runtime_config.set_("comicvine_api_key", CKEY)

    def slow(request):
        raise httpx.ConnectTimeout(f"timed out for {request.url}", request=request)

    Web(monkeypatch, slow)
    with TestClient(app) as c:
        body = c.post("/api/settings/metadata/comicvine/test").json()
    assert body == {"ok": False, "error": "ComicVine didn't answer. Try again in a minute.",
                    "tested_at": body["tested_at"]}
    assert CKEY not in json.dumps(body)
    assert key_health.refused("comicvine") is None


# ---- Google Books and ComicVine ------------------------------------------------


def _google_error(status: int, reason: str) -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": status, "errors": [{"reason": reason}],
                                                  "details": [{"reason": reason}]}})


async def test_google_books_refused_key_falls_back_to_no_key(monkeypatch, caplog):
    runtime_config.set_("google_books_api_key", GKEY)
    caplog.set_level(logging.DEBUG)

    def reply(request):
        if "key" in request.url.params:
            return _google_error(400, "API_KEY_INVALID")
        return httpx.Response(200, json={"items": [{"id": "g1", "volumeInfo": {"title": "Dune"}}]})

    web = Web(monkeypatch, reply)
    found = await GoogleBooksProvider().search("dune")
    assert [b.title for b in found] == ["Dune"]
    assert [("key" in r.url.params) for r in web.asked] == [True, False]
    assert _checks()["metadata_keys"]["detail"] == (
        "Google Books refused the API key. Paste a new one in Settings > Metadata.")

    # While refused the key isn't sent: Google is asked without one.
    await GoogleBooksProvider().search("dune")
    assert [("key" in r.url.params) for r in web.asked] == [True, False, False]
    assert GKEY not in _ours(caplog) and GKEY not in _logged(caplog)


async def test_google_books_quota_is_not_a_refused_key(monkeypatch):
    runtime_config.set_("google_books_api_key", GKEY)
    Web(monkeypatch, lambda r: _google_error(403, "rateLimitExceeded"))
    with pytest.raises(httpx.HTTPStatusError) as e:
        await GoogleBooksProvider().search("dune")
    assert GKEY not in str(e.value)  # the error's text has no address
    assert key_health.refused("google_books") is None


async def test_comicvine_invalid_key_is_refused_and_not_asked_again(monkeypatch):
    runtime_config.set_("comicvine_api_key", CKEY)
    web = Web(monkeypatch, lambda r: httpx.Response(200, json={"status_code": 100, "error": "Invalid API Key"}))
    cv = ComicVineProvider(CKEY)
    assert await cv.search("saga") == []
    async with cv._client() as client:
        with pytest.raises(ComicVineUnavailable, match="ComicVine refused the API key"):
            await cv._call(client, "/volume/4050-1/", cache=False)
    assert await cv.get("4000-1") is None
    assert len(web.asked) == 1
    assert key_health.refused("comicvine")


# ---- admins only ----------------------------------------------------------------


async def test_a_user_sees_neither_the_warning_nor_the_test(monkeypatch):
    with db.SessionLocal() as s:
        users.add_user(s, users.SYSTEM, "Ada", PW, users.ADMIN)
        users.add_user(s, users.SYSTEM, "Bo", PW, users.USER)
    ensure_session_secret()
    runtime_config.set_(AUTH_METHOD_RC_KEY, "forms")
    runtime_config.set_("hardcover_api_key", KEY)
    web = Web(monkeypatch, lambda r: httpx.Response(401))
    await HardcoverProvider(KEY).search("dune")

    with TestClient(app) as c:
        assert c.post("/api/auth/login", json={"username": "Bo", "password": PW}).status_code == 200
        for path in ("/api/system/checks", "/api/settings"):
            assert c.get(path).status_code == 403, path
        assert c.post("/api/settings/metadata/hardcover/test").status_code == 403
        status = c.get("/api/system/status").text
        assert "refused" not in status and KEY not in status
    assert len(web.asked) == 1

    with TestClient(app) as c:
        assert c.post("/api/auth/login", json={"username": "Ada", "password": PW}).status_code == 200
        assert c.get("/api/system/checks").json()["checks"][-1]["detail"] == REFUSED


# ---- a key pasted with "Bearer ", quotes or spaces -------------------------------


@pytest.mark.parametrize("pasted", [
    KEY, f"  {KEY}\n", f"Bearer {KEY}", f"bearer   {KEY}", f"BEARER {KEY}\r\n", f'"{KEY}"',
    f"'Bearer {KEY}'", f"\u201cBearer {KEY}\u201d", f"Bearer Bearer {KEY}",
])
def test_a_hardcover_key_is_saved_and_sent_clean(monkeypatch, pasted):
    web = Web(monkeypatch, lambda r: httpx.Response(200, json={"data": {"me": [{"id": 1}]}}))
    with TestClient(app) as c:
        assert c.put("/api/settings", json={"hardcover_api_key": pasted}).status_code == 200
        assert runtime_config.get("hardcover_api_key") == KEY
        assert c.post("/api/settings/metadata/hardcover/test").json()["ok"] is True
    assert web.asked[-1].headers["Authorization"] == f"Bearer {KEY}"


@pytest.mark.parametrize("site, setting", [("google_books", "google_books_api_key"), ("comicvine", "comicvine_api_key")])
def test_other_keys_lose_spaces_and_quotes_but_keep_the_word(site, setting):
    with TestClient(app) as c:
        c.put("/api/settings", json={setting: '  "abc123"\n'})
        assert runtime_config.get(setting) == "abc123"
        # Only Hardcover's page puts "Bearer" in front; elsewhere it's left as typed.
        c.put("/api/settings", json={setting: "Bearer abc123"})
        assert runtime_config.get(setting) == "Bearer abc123"


@pytest.mark.parametrize("pasted", ["Bearer", " bearer ", '"Bearer "', "   ", '""'])
def test_only_the_word_or_nothing_saves_nothing_and_says_so(pasted):
    runtime_config.set_("hardcover_api_key", KEY)
    with TestClient(app) as c:
        r = c.put("/api/settings", json={"hardcover_api_key": pasted})
        assert r.status_code == 422
        assert r.json()["detail"] == "That isn't a Hardcover key: paste the key itself. Nothing was saved."
        # Clearing on purpose is still an empty value.
        assert runtime_config.get("hardcover_api_key") == KEY
        assert c.put("/api/settings", json={"hardcover_api_key": ""}).status_code == 200
    assert not runtime_config.get("hardcover_api_key")


async def test_a_key_saved_with_bearer_before_works_as_it_is(monkeypatch):
    # Saved by an older Bindarr, as pasted: read clean, no pasting again.
    runtime_config.set_("hardcover_api_key", f" Bearer {KEY}\n")
    web = Web(monkeypatch, lambda r: httpx.Response(401))
    provider = HardcoverProvider.from_config()
    await provider.search("dune")
    assert web.asked[-1].headers["Authorization"] == f"Bearer {KEY}"
    # The refusal is about the cleaned key: one saved either way is the same key.
    assert key_health.refused("hardcover")
    runtime_config.set_("hardcover_api_key", KEY)
    assert key_health.refused("hardcover")
    lst = ImportList(name="t", kind="hardcover", source="", shelf="read")
    runtime_config.set_("hardcover_api_key", f"Bearer {KEY}")
    with pytest.raises(import_lists.ListSourceError, match="refused"):
        await import_lists.fetch_entries(lst)
    assert len(web.asked) == 1  # still refused: the list didn't ask
    with TestClient(app) as c:
        assert c.get("/api/settings").json()["hardcover_api_key_set"] is True


# ---- a Hardcover key with some permissions, not all ------------------------------
# Hardcover's docs list the permissions but not how a missing one is answered,
# so both likely shapes are faked: a 403, and a GraphQL error as Hasura gives it.

NOT_IN_TYPE = {"errors": [{"message": "field 'lists' not found in type: 'query_root'",
                           "extensions": {"path": "$.selectionSet.lists", "code": "validation-failed"}}]}


def _narrow(allowed: set[str], denied=lambda: httpx.Response(403)):
    """A fake Hardcover for a key that only has `allowed` (by root field)."""
    def reply(request):
        query = json.loads(request.content)["query"]
        field = ("user_books" if "user_books" in query else "lists" if "lists" in query
                 else "me" if "me {" in query else "books")
        if field in allowed:
            return httpx.Response(200, json={"data": {field: [{"id": 1}]}})
        return denied()
    return reply


@pytest.mark.parametrize("denied", [lambda: httpx.Response(403), lambda: httpx.Response(200, json=NOT_IN_TYPE)],
                         ids=["403", "graphql-error"])
def test_a_narrow_key_passes_test_and_says_what_it_cant_read(monkeypatch, denied):
    runtime_config.set_("hardcover_api_key", KEY)
    web = Web(monkeypatch, _narrow({"books", "me"}, denied))
    with TestClient(app) as c:
        body = c.post("/api/settings/metadata/hardcover/test").json()
    assert body["ok"] is True and "refused" not in body
    assert body["missing"] == ["read:library", "read:lists"]
    assert body["notes"] == [
        "This Hardcover key can't read your shelves. Give it read:library on Hardcover's API page.",
        "This Hardcover key can't read lists. Give it read:lists on Hardcover's API page.",
    ]
    assert len(web.asked) == 4  # one call per permission
    assert key_health.refused("hardcover") is None
    assert _checks()["metadata_keys"]["ok"] is True


def test_a_key_that_cant_search_fails_test_but_isnt_refused(monkeypatch):
    runtime_config.set_("hardcover_api_key", KEY)
    Web(monkeypatch, _narrow({"me"}))
    with TestClient(app) as c:
        body = c.post("/api/settings/metadata/hardcover/test").json()
    assert body["ok"] is False and body["missing"][0] == "read:catalog"
    assert body["error"].startswith("This Hardcover key can't search for books")
    assert key_health.refused("hardcover") is None


def test_a_key_with_all_four_passes_with_no_notes(monkeypatch):
    runtime_config.set_("hardcover_api_key", KEY)
    Web(monkeypatch, _narrow({"books", "me", "user_books", "lists"}))
    with TestClient(app) as c:
        assert c.post("/api/settings/metadata/hardcover/test").json() == {"ok": True, "tested_at": ANY}


async def test_a_narrow_key_still_searches_and_lists_say_which_permission(monkeypatch, caplog):
    runtime_config.set_("hardcover_api_key", KEY)
    web = Web(monkeypatch, _narrow({"books"}))
    caplog.set_level(logging.DEBUG)
    # A 403 on lists is not a refused key: searches keep asking.
    lst = ImportList(name="t", kind="hardcover_list", source="99")
    with pytest.raises(import_lists.ListSourceError, match="can't read lists. Give it read:lists"):
        await import_lists.fetch_entries(lst)
    shelf = ImportList(name="s", kind="hardcover", source="", shelf="read")
    with pytest.raises(import_lists.ListSourceError, match=r"Give it read:me:content \+ read:library"):
        await import_lists.fetch_entries(shelf)
    assert key_health.refused("hardcover") is None
    web.reply = _narrow(set())  # now not even the catalog
    assert await HardcoverProvider(KEY).search("dune") == []
    assert "can't search for books, authors and series. Give it read:catalog" in caplog.text
    assert key_health.refused("hardcover") is None
    await HardcoverProvider(KEY).search("dune")
    assert len(web.asked) == 4  # never held back: only a 401 is


def test_hardcover_403_alone_is_never_refused():
    r = httpx.Response(403, request=httpx.Request("POST", "https://api.hardcover.app/v1/graphql"))
    key_health.check("hardcover", KEY, r)  # no KeyRefused
    assert key_health.refused("hardcover") is None
    assert key_health.missing_permission(r)
    ok = httpx.Response(200, json={"errors": [{"message": "invalid input syntax for type integer"}]})
    assert not key_health.missing_permission(ok)  # an ordinary error, not a permission
