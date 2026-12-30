"""Several library folders: folder 1 is today's folder, choices decide where
new files go, read-only folders are never changed, and an offline folder's
books are out of reach, not missing."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from bindarr import db, migrations, runtime_config
from bindarr.config import settings
from bindarr.db import Base, engine
from bindarr.main import app
from bindarr.models import Author, Book, Edition, Grab, GrabStatus, LibraryFolder, MediaFormat, Series
from bindarr.organize import recycle
from bindarr.organize.importer import render_path
from bindarr.services import import_pipeline
from bindarr.services import library_folders as lf

FIXTURE = Path(__file__).parent / "fixtures" / "schema-0.7.0.sql"


@pytest.fixture
def lib(tmp_path, monkeypatch):
    """A fresh database and folder 1 at tmp/library."""
    main = tmp_path / "library"
    main.mkdir()
    monkeypatch.setattr(settings.__class__, "library_dir", property(lambda self: main))
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    (tmp_path / "data").mkdir()
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield main
    Base.metadata.drop_all(engine)


def _book(s, title="Salt", series=None, author_folder=None, book_folder=None):
    a = Author(name="Ada Quill", library_folder_id=author_folder)
    s.add(a)
    s.flush()
    b = Book(title=title, author_id=a.id, want_ebook=True, series_id=series.id if series else None,
             library_folder_id=book_folder)
    s.add(b)
    s.flush()
    return b


def _folder(s, path, name="Second", read_only=False):
    lf.ensure_main(s)  # folder 1 first, as every API path does
    path.mkdir(parents=True, exist_ok=True)
    f = LibraryFolder(name=name, path=str(path), read_only=read_only)
    s.add(f)
    s.flush()
    return f


# ---- migration ----------------------------------------------------------------


def test_upgrade_makes_folder_1_follow_the_old_setting(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    path = tmp_path / "bindarr.db"
    con = sqlite3.connect(path)
    con.executescript(FIXTURE.read_text(encoding="utf-8"))
    con.close()
    eng = create_engine(f"sqlite:///{path}", future=True)
    monkeypatch.setattr(db, "engine", eng)
    db.init_db()
    with eng.connect() as conn:
        rows = conn.execute(text("SELECT id, path, read_only FROM library_folders")).all()
        assert rows == [(1, None, 0)]  # path NULL: keeps following BINDARR_LIBRARY_DIR
        assert conn.execute(text("SELECT library_folder_id FROM books")).scalar() is None
    assert migrations.current_version(eng) == migrations.LATEST
    db.init_db()  # again: nothing changes
    with eng.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM library_folders")).scalar() == 1


# ---- where new files go ---------------------------------------------------------


def test_book_then_series_then_author_then_kind_then_folder_1(lib, tmp_path):
    with db.SessionLocal() as s:
        two = _folder(s, tmp_path / "two", "Two")
        three = _folder(s, tmp_path / "three", "Three")
        four = _folder(s, tmp_path / "four", "Four")
        locked = _folder(s, tmp_path / "ro", "Archive", read_only=True)
        series = Series(name="Salt Saga", author_id=_book(s, "x").author_id, library_folder_id=three.id)
        s.add(series)
        s.flush()
        b = _book(s, series=series, author_folder=four.id, book_folder=two.id)
        assert lf.target_for(s, b, MediaFormat.EBOOK).id == two.id
        b.library_folder_id = None
        assert lf.target_for(s, b, MediaFormat.EBOOK).id == three.id
        series.library_folder_id = locked.id  # read-only choices are skipped
        assert lf.target_for(s, b, MediaFormat.EBOOK).id == four.id
        b.author.library_folder_id = None
        s.commit()  # runtime_config writes on its own connection
        runtime_config.set_("library_folder_ebook", str(two.id))
        assert lf.target_for(s, b, MediaFormat.EBOOK).id == two.id
        assert lf.target_for(s, b, MediaFormat.AUDIOBOOK).id == lf.MAIN_ID
        # render_path puts the file under that folder.
        e = Edition(book_id=b.id, format=MediaFormat.EBOOK)
        assert str(render_path(b, e, ".epub")).startswith(str(tmp_path / "two"))


def test_an_install_without_folders_works_as_before(lib):
    with db.SessionLocal() as s:
        b = _book(s)
        e = Edition(book_id=b.id, format=MediaFormat.EBOOK)
        assert str(render_path(b, e, ".epub")).startswith(str(lib))
        assert lf.all_folders(s)[0].id == 1


# ---- read-only ----------------------------------------------------------------


def test_read_only_files_are_never_recycled_or_renamed(lib, tmp_path):
    with db.SessionLocal() as s:
        ro = _folder(s, tmp_path / "archive", "Archive", read_only=True)
        b = _book(s)
        f = Path(ro.path) / "Ada Quill" / "Salt.epub"
        f.parent.mkdir(parents=True)
        f.write_text("x")
        s.add(Edition(book_id=b.id, format=MediaFormat.EBOOK, file_path=str(f), quality="epub"))
        s.commit()
        book_id = b.id
    assert recycle.remove(f, "test") == "kept"
    assert f.exists()
    with TestClient(app) as c:
        eid = c.get(f"/api/books/{book_id}/editions").json()[0]["id"]
        assert c.get(f"/api/books/{book_id}/editions/{eid}/rename-preview").json()["would_rename"] is False
        r = c.post(f"/api/books/{book_id}/editions/{eid}/rename")
        assert r.status_code == 400 and "read-only" in r.json()["detail"]
        r = c.delete(f"/api/books/{book_id}?delete_files=true")
    assert f.exists()


def test_a_read_only_folder_cant_be_chosen(lib, tmp_path):
    with db.SessionLocal() as s:
        ro = _folder(s, tmp_path / "archive", "Archive", read_only=True)
        b = _book(s)
        s.commit()
        ids = (ro.id, b.id)
    with TestClient(app) as c:
        r = c.patch(f"/api/ebooks/{ids[1]}", json={"library_folder_id": ids[0]})
        assert r.status_code == 400 and "read-only" in r.json()["detail"]
        r = c.put("/api/library-folders/defaults", json={"ebook": ids[0]})
        assert r.status_code == 400
        r = c.patch(f"/api/ebooks/{ids[1]}", json={"library_folder_id": 999})
        assert r.status_code == 400


# ---- offline -------------------------------------------------------------------


def _offline_setup(tmp_path):
    with db.SessionLocal() as s:
        nas = _folder(s, tmp_path / "nas", "Other NAS")
        b = _book(s)
        f = Path(nas.path) / "Ada Quill" / "Salt.epub"
        f.parent.mkdir(parents=True)
        f.write_text("x")
        s.add(Edition(book_id=b.id, format=MediaFormat.EBOOK, file_path=str(f), quality="epub"))
        s.commit()
        return nas.id, b.id, f


def test_an_offline_folder_is_not_missing(lib, tmp_path):
    import shutil

    nas_id, book_id, f = _offline_setup(tmp_path)
    shutil.rmtree(tmp_path / "nas")  # the share is gone
    with db.SessionLocal() as s:
        st = lf.state(s)
        assert nas_id in st.offline_ids and st.offline_path(f)
    with TestClient(app) as c:
        audit = c.get("/api/system/library/audit").json()
        assert audit["missing_count"] == 0 and audit["offline_count"] == 1
        c.post("/api/system/library/audit/cleanup")
        checks = c.get("/api/system/checks").json()["checks"]
    with db.SessionLocal() as s:
        assert s.query(Edition).filter(Edition.book_id == book_id).count() == 1  # kept
    warn = next(x for x in checks if x["id"] == "library_folders")
    assert warn["ok"] is False and "Other NAS" in warn["detail"]


def test_an_empty_mount_point_counts_as_offline(lib, tmp_path):
    import shutil

    nas_id, _book_id, _f = _offline_setup(tmp_path)
    shutil.rmtree(tmp_path / "nas")
    (tmp_path / "nas").mkdir()  # an unmounted share often shows as an empty folder
    with db.SessionLocal() as s:
        assert nas_id in lf.state(s).offline_ids


def test_a_new_empty_folder_is_online(lib, tmp_path):
    with db.SessionLocal() as s:
        f = _folder(s, tmp_path / "fresh", "Fresh")
        assert lf.online(f, s)
        shutil_target = tmp_path / "not-made-yet"
        g = LibraryFolder(name="Later", path=str(shutil_target))
        s.add(g)
        s.flush()
        assert lf.online(g, s)  # nothing recorded there yet; the import makes it


def test_an_import_to_an_offline_folder_waits(lib, tmp_path):
    import shutil

    nas_id, book_id, _f = _offline_setup(tmp_path)
    shutil.rmtree(tmp_path / "nas")
    dl = tmp_path / "dl" / "New.epub"
    dl.parent.mkdir()
    dl.write_text("y")
    with db.SessionLocal() as s:
        b = s.get(Book, book_id)
        b.library_folder_id = nas_id
        g = Grab(book_id=book_id, release_title="New", format=MediaFormat.EBOOK, status=GrabStatus.GRABBED)
        s.add(g)
        s.commit()
        assert import_pipeline.import_grab(s, g, dl.parent) is False
        s.refresh(g)
        assert g.status == GrabStatus.GRABBED and "offline" in g.error
    assert not (tmp_path / "nas").exists()  # nothing was written anywhere


# ---- the API --------------------------------------------------------------------


def test_add_change_remove_a_folder(lib, tmp_path):
    (tmp_path / "two").mkdir()
    with TestClient(app) as c:
        r = c.post("/api/library-folders", json={"name": "Two", "path": "relative/path"})
        assert r.status_code == 400
        r = c.post("/api/library-folders", json={"name": "Two", "path": str(tmp_path / "missing")})
        assert r.status_code == 400
        r = c.post("/api/library-folders", json={"name": "Inside", "path": str(lib)})
        assert r.status_code == 400  # overlaps folder 1
        r = c.post("/api/library-folders", json={"name": "Two", "path": str(tmp_path / "two")})
        assert r.status_code == 201, r.text
        two = r.json()
        assert two["path"] == str(tmp_path / "two") and two["free_bytes"] > 0 and two["online"] is True
        body = c.get("/api/library-folders").json()
        assert [f["id"] for f in body["folders"]] == [1, two["id"]]
        assert body["folders"][0]["path"] == str(lib) and body["folders"][0]["from_env"] is True
        assert body["defaults"] == {k: 1 for k in lf.KINDS}
        assert c.put("/api/library-folders/defaults", json={"audiobook": two["id"]}).json()["defaults"]["audiobook"] == two["id"]
        # Folder 1 can't move, go read-only or be removed.
        assert c.patch("/api/library-folders/1", json={"path": str(tmp_path / "two")}).status_code == 400
        assert c.patch("/api/library-folders/1", json={"read_only": True}).status_code == 400
        assert c.delete("/api/library-folders/1").status_code == 400
        assert c.patch(f"/api/library-folders/{two['id']}", json={"read_only": True}).json()["read_only"] is True
        # A read-only default stops counting: audiobooks go to folder 1 again.
        assert c.get("/api/library-folders").json()["defaults"]["audiobook"] == 1
        assert c.delete(f"/api/library-folders/{two['id']}").status_code == 204
        events = [e["action"] for e in c.get("/api/system/events").json()["events"]]
    assert "added the library folder" in events and "removed the library folder" in events


def test_a_folder_with_books_cant_be_removed(lib, tmp_path):
    nas_id, _book_id, _f = _offline_setup(tmp_path)
    with TestClient(app) as c:
        r = c.delete(f"/api/library-folders/{nas_id}")
    assert r.status_code == 400 and "never deleted" in r.json()["detail"]


def test_choices_on_books_series_and_add(lib, tmp_path):
    with db.SessionLocal() as s:
        two = _folder(s, tmp_path / "two", "Two")
        b = _book(s)
        s.commit()
        ids = (two.id, b.id, b.author_id)
    with TestClient(app) as c:
        out = c.patch(f"/api/ebooks/{ids[1]}", json={"library_folder_id": ids[0]}).json()
        assert out["library_folder_id"] == ids[0]
        one = c.get(f"/api/ebooks/{ids[1]}").json()
        assert one["library_folder"] == {"ebook": ids[0]}
        assert c.patch(f"/api/ebooks/{ids[1]}", json={"library_folder_id": None}).json()["library_folder_id"] is None
        assert c.patch(f"/api/authors/{ids[2]}", json={"library_folder_id": ids[0]}).json()["library_folder_id"] == ids[0]
        assert c.get(f"/api/ebooks/{ids[1]}").json()["library_folder"] == {"ebook": ids[0]}


def test_a_folder_with_books_keeps_its_path(lib, tmp_path):
    nas_id, _book_id, _f = _offline_setup(tmp_path)
    (tmp_path / "nas2").mkdir()
    with TestClient(app) as c:
        r = c.patch(f"/api/library-folders/{nas_id}", json={"path": str(tmp_path / "nas2")})
    assert r.status_code == 400 and "path stays" in r.json()["detail"]


def test_a_share_that_hangs_counts_as_offline(lib, tmp_path, monkeypatch):
    import threading

    nas_id, _book_id, _f = _offline_setup(tmp_path)
    release = threading.Event()
    real = lf._lists_something

    def hang(root):
        if "nas" in str(root):
            release.wait(10)
        return real(root)

    hang.__name__ = "_lists_something"
    monkeypatch.setattr(lf, "_lists_something", hang)
    monkeypatch.setattr(lf, "PROBE_SECONDS", 0.2)
    try:
        with db.SessionLocal() as s:
            assert nas_id in lf.state(s).offline_ids  # timed out
            assert nas_id in lf.state(s).offline_ids  # still stuck: no second wait
            assert lf.MAIN_ID not in lf.state(s).offline_ids
    finally:
        release.set()


def test_a_manual_import_to_an_offline_folder_is_refused(lib, tmp_path):
    import shutil

    nas_id, book_id, _f = _offline_setup(tmp_path)
    shutil.rmtree(tmp_path / "nas")
    src = tmp_path / "incoming" / "Salt.epub"
    src.parent.mkdir()
    src.write_text("y")
    with db.SessionLocal() as s:
        s.get(Book, book_id).library_folder_id = nas_id
        s.commit()
    with TestClient(app) as c:
        r = c.post("/api/import/run", json={"path": str(src), "book_id": book_id, "format": "ebook"})
    assert r.status_code == 409 and "offline" in r.json()["detail"]
    with db.SessionLocal() as s:
        assert s.query(Grab).filter(Grab.book_id == book_id).count() == 0  # nothing left waiting


def test_a_schema_4_database_with_files_upgrades_without_moving_anything(tmp_path, monkeypatch):
    """Migration 5 from a real schema 4 install: a backup first, folder 1 keeps
    following BINDARR_LIBRARY_DIR, the recorded file stays where it is."""
    from bindarr.services import backup

    main = tmp_path / "library"
    book = main / "Test Author" / "Test Book.epub"
    book.parent.mkdir(parents=True)
    book.write_bytes(b"made-up epub")
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings.__class__, "library_dir", property(lambda self: main))
    path = tmp_path / "bindarr.db"
    con = sqlite3.connect(path)
    con.executescript(FIXTURE.read_text(encoding="utf-8"))
    con.execute("INSERT INTO editions (id, book_id, format, file_path, quality) VALUES (1, 1, 'EBOOK', ?, 'epub')",
                (str(book),))
    con.commit()
    con.close()
    eng = create_engine(f"sqlite:///{path}", future=True)
    monkeypatch.setattr(db, "engine", eng)
    # Bring it to schema 4 exactly as 0.8.x left it.
    monkeypatch.setattr(migrations, "MIGRATIONS", migrations.MIGRATIONS[:4])
    migrations.run_pending(eng)
    assert migrations.current_version(eng) == 4
    monkeypatch.undo()
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings.__class__, "library_dir", property(lambda self: main))
    monkeypatch.setattr(db, "engine", eng)

    db.init_db()

    assert migrations.current_version(eng) == migrations.LATEST
    assert [r["reason"] for r in backup.list_backups()] == ["before-upgrade"]
    old = sqlite3.connect(tmp_path / "backups" / backup.list_backups()[0]["filename"])
    assert "library_folders" not in {r[0] for r in old.execute("SELECT name FROM sqlite_master")}
    old.close()
    with eng.connect() as conn:
        assert conn.execute(text("SELECT id, path FROM library_folders")).all() == [(1, None)]
        assert conn.execute(text("SELECT file_path FROM editions")).scalar() == str(book)
    assert book.read_bytes() == b"made-up epub"
    with Session(eng) as s:
        f1 = s.get(LibraryFolder, 1)
        assert lf.path_of(f1) == main and lf.has_files(s, f1) and lf.online(f1, s)
        assert lf.folder_of(book, lf.all_folders(s)).id == 1


def test_two_hung_shares_cost_one_short_wait_not_two(lib, tmp_path, monkeypatch):
    import threading
    import time

    release = threading.Event()
    real_list, real_usage = lf._lists_something, lf._usage

    def hang_list(root):
        if "zz-stalls" in str(root):
            release.wait(10)
        return real_list(root)

    def hang_usage(root):
        if "zz-stalls" in str(root):
            release.wait(10)
        return real_usage(root)

    hang_list.__name__, hang_usage.__name__ = "_lists_something", "_usage"
    monkeypatch.setattr(lf, "_lists_something", hang_list)
    monkeypatch.setattr(lf, "_usage", hang_usage)
    monkeypatch.setattr(lf, "PROBE_SECONDS", 0.5)
    try:
        with db.SessionLocal() as s:
            _folder(s, tmp_path / "zz-stalls-a", "A")
            _folder(s, tmp_path / "zz-stalls-b", "B")
            s.commit()
        with TestClient(app) as c:
            t = time.monotonic()
            body = c.get("/api/library-folders").json()
            took = time.monotonic() - t
        states = {f["name"]: f["online"] for f in body["folders"]}
        assert states == {"Library": True, "A": False, "B": False}
        assert took < 1.5  # one shared wait, not 0.5 s per probe per folder
    finally:
        release.set()
