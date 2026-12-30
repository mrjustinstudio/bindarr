"""The server's words in the page's language (bindarr/words.py): replies
come translated with Accept-Language, keep their English, and the keys the
translators get are found in the code."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from bindarr import words
from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.main import app
from bindarr.models import Author, Book

GERMAN = {
    "author not found": "Autor nicht gefunden",
    "monitor option must be one of {options}": "Die Option muss eine von {options} sein",
    "No download client is set up. Add one (qBittorrent, SABnzbd, ...) in Settings > Download clients.":
        "Kein Download-Client eingerichtet. Füge einen unter Einstellungen > Download-Clients hinzu.",
    "{n} book|{n} books": {"one": "{n} Buch", "other": "{n} Bücher"},
}
FRENCH = {"{n} book|{n} books": {"one": "{n} livre", "other": "{n} livres"}}


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


@pytest.fixture
def made_up_locales(monkeypatch):
    """A German and a French file, without writing to bindarr/locales."""
    tables = {"de": GERMAN, "fr": FRENCH}
    def file_for(language):
        base = (language or "").split("-")[0]
        return base if base in tables else None

    monkeypatch.setattr(words, "_table", lambda code: tables.get(code, {}))
    monkeypatch.setattr(words, "file_for", file_for)


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def test_a_404_comes_back_in_german(client, made_up_locales):
    r = client.get("/api/authors/999999", headers={"Accept-Language": "de-DE,de;q=0.9"})
    assert r.status_code == 404
    assert r.json() == {"detail": "Autor nicht gefunden"}
    # Without Accept-Language it stays English.
    assert client.get("/api/authors/999999").json() == {"detail": "author not found"}


def test_a_422_with_a_value_comes_back_in_german(client, made_up_locales):
    r = client.post("/api/authors", json={"name": "Someone", "monitor": "bogus"},
                    headers={"Accept-Language": "de"})
    assert r.status_code == 422
    assert r.json()["detail"] == "Die Option muss eine von all, future, missing, none sein"


def test_not_set_up_keeps_its_kind_in_german(client, made_up_locales):
    with SessionLocal() as s:
        author = Author(name="Someone")
        s.add(author)
        s.flush()
        book = Book(title="A Book", author_id=author.id, want_ebook=True)
        s.add(book)
        s.commit()
        book_id = book.id
    r = client.post(f"/api/ebooks/{book_id}/grab", json={"magnet_url": "magnet:?xt=urn:btih:" + "a" * 40},
                    headers={"Accept-Language": "de"})
    assert r.status_code == 400
    body = r.json()
    assert body["detail"].startswith("Kein Download-Client eingerichtet")
    assert body["kind"] == "not_set_up"


def test_english_of_translated_words(made_up_locales):
    token = words.LANGUAGE.set("de")
    try:
        shown = words.tr("monitor option must be one of {options}", options="a, b")
        many = words.tr_n(3, "{n} book", "{n} books")
    finally:
        words.LANGUAGE.reset(token)
    assert shown == "Die Option muss eine von a, b sein"
    assert words.english(shown) == "monitor option must be one of a, b"
    assert many == "3 Bücher" and words.english(many) == "3 books"
    assert words.english("plain") == "plain"


def test_keys_in_code_finds_every_kind(tmp_path):
    (tmp_path / "mod.py").write_text(
        "from fastapi import HTTPException\n"
        "from bindarr.words import keep, tr, tr_n\n"
        "WRONG = keep('Wrong name.')\n"
        "def f(n):\n"
        "    tr('Hello {name}.', name='x')\n"
        "    tr_n(n, '{n} book', '{n} books')\n"
        "    raise HTTPException(status_code=404, detail='Not here.')\n"
        "def g():\n"
        "    raise HTTPException(status_code=400, detail=f'no {1}')\n",
        encoding="utf-8",
    )
    assert words.keys_in_code(tmp_path) == {"Wrong name.", "Hello {name}.", "{n} book|{n} books", "Not here."}


def test_keys_in_code_finds_the_servers_words():
    keys = words.keys_in_code()
    assert "author not found" in keys  # HTTPException(detail="…")
    assert "Wrong name or password." in keys  # keep() in api/security.py
    assert "Too many wrong tries. Try again in {n} minute.|Too many wrong tries. Try again in {n} minutes." in keys
    assert "No download client is set up. Add one (qBittorrent, SABnzbd, ...) in Settings > Download clients." in keys


def test_tr_n_picks_one_or_other_and_french_counts_zero_as_one(made_up_locales):
    def say(lang, n):
        token = words.LANGUAGE.set(lang)
        try:
            return words.tr_n(n, "{n} book", "{n} books")
        finally:
            words.LANGUAGE.reset(token)

    assert say(None, 1) == "1 book"
    assert say(None, 0) == "0 books"
    assert say(None, 2) == "2 books"
    assert say("de", 1) == "1 Buch"
    assert say("de", 0) == "0 Bücher"
    assert say("fr", 0) == "0 livre"
    assert say("fr", 1) == "1 livre"
    assert say("fr", 2) == "2 livres"
    assert words.plural_form("fr", 0) == "one" and words.plural_form("de", 0) == "other"


def test_events_show_actions_in_the_readers_language(monkeypatch):
    """Stored in English; System > Events answers in the asker's language."""
    import json

    from fastapi.testclient import TestClient

    from bindarr import db, users, words
    from bindarr.api.users import EVENT_ACTIONS
    from bindarr.main import app

    assert EVENT_ACTIONS <= words.keys_in_code()
    de = json.loads((words.LOCALES / "de.json").read_text(encoding="utf-8"))
    with db.SessionLocal() as s:
        users.record(s, users.SYSTEM, "user added", "pat", "role user")
        users.record(s, users.SYSTEM, "moved books over from", "Calibre", "searches on hold")
        s.commit()
    with TestClient(app) as c:
        rows = c.get("/api/system/events", headers={"Accept-Language": "de"}).json()["events"]
    mine = [r for r in rows if r["target"] in ("pat", "Calibre")]
    assert {r["action"] for r in mine} == {de["user added"], de["moved books over from"]}
    assert de["searches on hold"] in {r["detail"] for r in mine}
    assert "role user" in {r["detail"] for r in mine}
