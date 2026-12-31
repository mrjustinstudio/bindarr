"""Saving the same new setting twice at once (a double click on Save, or a
loop and a person) must not end in a server error, and a form's keys are
saved together or not at all."""

from __future__ import annotations

import threading

import pytest

from bindarr import runtime_config
from bindarr.config import settings
from bindarr.db import Base, engine


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


def test_two_saves_of_the_same_new_key_at_once_both_succeed():
    errors: list[BaseException] = []
    for round_ in range(30):
        key = f"double_save_{round_}"
        gate = threading.Barrier(2)

        def save(value, key=key, gate=gate):
            gate.wait()
            try:
                runtime_config.set_(key, value)
            except BaseException as e:  # noqa: BLE001
                errors.append(e)

        threads = [threading.Thread(target=save, args=(v,)) for v in ("a", "b")]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert runtime_config.get(key) in ("a", "b")
    assert errors == []


def test_set_many_saves_every_key_or_none(monkeypatch):
    from sqlalchemy.orm import Session

    runtime_config.set_many({"form_a": "1", "form_b": "2"})
    assert (runtime_config.get("form_a"), runtime_config.get("form_b")) == ("1", "2")

    real = Session.execute
    calls = {"n": 0}

    def fail_second(self, *a, **k):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("disk went away halfway")
        return real(self, *a, **k)

    monkeypatch.setattr(Session, "execute", fail_second)
    with pytest.raises(RuntimeError):
        runtime_config.set_many({"form_a": "changed", "form_b": "changed"})
    monkeypatch.setattr(Session, "execute", real)
    assert (runtime_config.get("form_a"), runtime_config.get("form_b")) == ("1", "2")

    with pytest.raises(TypeError):
        runtime_config.set_many({"form_a": "x", "form_b": object()})
    assert runtime_config.get("form_a") == "1"


def test_none_clears_a_key():
    runtime_config.set_("cleared", "x")
    runtime_config.set_many({"cleared": None})
    assert runtime_config.get("cleared") is None


def _race(work, rounds=20):
    """Run work(round) in two threads that start together; return errors."""
    errors: list[BaseException] = []
    for r in range(rounds):
        gate = threading.Barrier(2)

        def run(r=r, gate=gate):
            gate.wait()
            try:
                work(r)
            except BaseException as e:  # noqa: BLE001
                errors.append(e)

        threads = [threading.Thread(target=run) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    return errors


def test_two_adds_of_the_same_new_book_end_with_one_book():
    from bindarr import db
    from bindarr.api._library import CandidateIn, add_book
    from bindarr.models import Book

    def work(r):
        with db.SessionLocal() as s:
            add_book(s, "comic", CandidateIn(provider="test", foreign_id=f"fid-{r}",
                                             title=f"Made-up Comic {r}", authors=["A. Writer"]))

    assert _race(work) == []
    with db.SessionLocal() as s:
        for r in range(20):
            assert s.query(Book).filter(Book.foreign_id == f"fid-{r}").count() == 1


def test_two_refusals_from_a_new_indexer_at_once_both_count():
    from bindarr import db
    from bindarr.models import IndexerStatus
    from bindarr.services import indexer_status

    def work(r):
        with db.SessionLocal() as s:
            indexer_status.record_failure(s, f"Made-up Indexer {r}", "refused")
            s.commit()

    assert _race(work) == []
    with db.SessionLocal() as s:
        assert {row.failures for row in s.query(IndexerStatus)} <= {1, 2}
        assert s.query(IndexerStatus).count() == 20


def test_two_searches_of_the_same_book_at_once_both_note_it():
    from bindarr import db
    from bindarr.models import Author, Book, MediaFormat, SearchState
    from bindarr.services import search_backoff

    with db.SessionLocal() as s:
        a = Author(name="A. Writer")
        s.add(a)
        s.flush()
        ids = []
        for r in range(20):
            b = Book(title=f"Book {r}", author_id=a.id)
            s.add(b)
            s.flush()
            ids.append(b.id)
        s.commit()

    def work(r):
        with db.SessionLocal() as s:
            search_backoff.record(s, ids[r], MediaFormat.EBOOK, False)
            s.commit()

    assert _race(work) == []
    with db.SessionLocal() as s:
        assert s.query(SearchState).count() == 20


def test_a_list_saved_twice_at_once_keeps_each_entry_once():
    from bindarr import db
    from bindarr.models import ImportList, ImportListItem
    from bindarr.services.import_lists import ListEntry, save_entries

    with db.SessionLocal() as s:
        lst = ImportList(name="Made-up list", kind="rss")
        s.add(lst)
        s.commit()
        list_id = lst.id
    entries = [ListEntry(key=f"k{i}", title=f"T{i}") for i in range(5)]
    long_key = "x" * 300
    entries.append(ListEntry(key=long_key, title="Long"))

    def work(r):
        with db.SessionLocal() as s:
            save_entries(s, s.get(ImportList, list_id), entries)
            s.commit()

    assert _race(work, rounds=5) == []
    with db.SessionLocal() as s:
        assert s.query(ImportListItem).count() == 6
        # A key past 256 characters is found again on the next sync.
        assert save_entries(s, s.get(ImportList, list_id), entries) == 0


def test_a_user_name_added_twice_at_once_says_so(monkeypatch):
    from bindarr import db, users

    with db.SessionLocal() as s:
        users.add_user(s, users.SYSTEM, "made-up-reader", "a long made-up password 1")
    monkeypatch.setattr(users, "by_name", lambda *_a, **_k: None)  # the check ran before the other add
    with db.SessionLocal() as s, pytest.raises(users.UserError, match="already has that name"):
        users.add_user(s, users.SYSTEM, "made-up-reader", "a long made-up password 2")


def test_a_conflict_that_reaches_the_top_answers_409_and_is_logged(caplog):
    from fastapi.testclient import TestClient
    from sqlalchemy.exc import IntegrityError

    from bindarr.main import app

    def _boom():
        raise IntegrityError("INSERT", {}, Exception("UNIQUE constraint failed: settings.key"))

    app.add_api_route("/api/_test_conflict", _boom)
    app.router.routes.insert(0, app.router.routes.pop())  # ahead of the page catch-all
    try:
        with caplog.at_level("ERROR"):
            r = TestClient(app, raise_server_exceptions=False).get("/api/_test_conflict")
    finally:
        app.router.routes = [rt for rt in app.router.routes if getattr(rt, "path", "") != "/api/_test_conflict"]
    assert r.status_code == 409
    assert "saved twice" in r.json()["detail"]
    assert "UNIQUE" not in r.text
    logged = [rec.getMessage() for rec in caplog.records if rec.levelname == "ERROR"]
    assert any("/api/_test_conflict" in m and "UNIQUE constraint failed" in m for m in logged)


def test_a_failed_write_of_a_secret_keeps_it_out_of_the_logs_and_status(tmp_path):
    """hide_parameters: a database error logged with its traceback never
    prints the values it was saving ("[parameters: ...]")."""
    import logging

    from fastapi.testclient import TestClient
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError, OperationalError

    from bindarr import db
    from bindarr.main import app
    from bindarr.models import Setting
    from bindarr.services import logbuffer

    secret = "made-up-secret-value-7f3a"  # no key= in front, so only hiding keeps it out
    log = logging.getLogger("bindarr.test")
    logbuffer.uninstall()
    logbuffer.install(tmp_path)
    try:
        runtime_config.set_("prowlarr_api_key", "first")
        # 1. A unique-key failure while saving the secret.
        with db.SessionLocal() as s:
            s.add(Setting(key="prowlarr_api_key", value=secret))
            try:
                s.commit()
            except IntegrityError:
                log.exception("saving a setting failed")
        # 2. The same through a route, so the 409 handler logs it.
        def _save_twice():
            with db.SessionLocal() as s:
                s.add(Setting(key="prowlarr_api_key", value=secret))
                s.commit()

        app.add_api_route("/api/_test_secret_conflict", _save_twice)
        app.router.routes.insert(0, app.router.routes.pop())
        try:
            client = TestClient(app, raise_server_exceptions=False)
            assert client.get("/api/_test_secret_conflict").status_code == 409
        finally:
            app.router.routes = [r for r in app.router.routes
                                 if getattr(r, "path", "") != "/api/_test_secret_conflict"]
        # 3. Any other database error: the table is gone.
        with db.engine.begin() as conn:
            conn.execute(text("DROP TABLE settings"))
        try:
            runtime_config.set_("prowlarr_api_key", secret)
        except OperationalError:
            log.exception("saving a setting failed")
        with db.engine.begin() as conn:
            conn.execute(text("CREATE TABLE settings (key VARCHAR(128) PRIMARY KEY, value TEXT)"))

        for h in logging.getLogger().handlers:
            h.flush()
        file_text = (tmp_path / "logs" / logbuffer.LOG_FILE).read_text(encoding="utf-8")
        page = client.get("/api/system/logs", params={"limit": 1000}).text
        status = client.get("/api/system/status").text + client.get("/api/system/checks").text
    finally:
        logbuffer.uninstall()
    assert "parameters hidden" in file_text  # the errors were logged, with values hidden
    assert "UNIQUE constraint failed" in file_text and "no such table" in file_text
    for where in (file_text, page, status):
        assert secret not in where
