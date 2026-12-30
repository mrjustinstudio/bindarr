"""Scanning a library folder in place: it finds books without following links
or entering other folders, matches them, and confirming records each file
where it is. Nothing is moved, renamed or deleted. Made-up data only."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bindarr import db
from bindarr.config import settings
from bindarr.db import Base, engine
from bindarr.main import app
from bindarr.metadata.base import BookCandidate
from bindarr.models import Author, Book, Edition, LibraryFolder, MediaFormat, ScanItem
from bindarr.services import folder_scan as fs
from bindarr.services import library_folders as lf


@pytest.fixture
def nas(tmp_path, monkeypatch):
    main = tmp_path / "library"
    main.mkdir()
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(settings.__class__, "library_dir", property(lambda self: main))
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    monkeypatch.setattr(fs, "STABLE_SECONDS", 0)
    monkeypatch.setattr(fs, "LOOKUP_PAUSE", 0)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    root = tmp_path / "archive"
    files = {
        "Ada Quill/Salt.epub": b"not really an epub",
        "Ada Quill/Tides (2019) [retail].mobi": b"m",
        "Bo Reed - Lantern.pdf": b"p",
        "Comics/Night Owl 01.cbz": b"c",
        "Manga/Moon Garden v01.cbz": b"m",
        "Magazines/Coast Monthly 2024-05.pdf": b"z",
        "Cy Moss/Harbour/CD 1/01.mp3": b"a" * 10,
        "Cy Moss/Harbour/CD 2/01.mp3": b"a" * 10,
        "Cy Moss/Harbour/cover.jpg": b"j",
        "@eaDir/Salt.epub": b"thumbnail junk",
        ".hidden/x.epub": b"x",
    }
    for rel, data in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    with db.SessionLocal() as s:
        lf.ensure_main(s)
        f = LibraryFolder(name="Archive", path=str(root), read_only=True)
        s.add(f)
        a = Author(name="Ada Quill")
        s.add(a)
        s.flush()
        s.add(Book(title="Salt", author_id=a.id))
        s.add(Book(title="Tides", author_id=a.id))
        s.commit()
        yield {"root": root, "folder_id": f.id, "author_id": a.id}
    Base.metadata.drop_all(engine)


def _scan(folder_id: int) -> fs.Job:
    j = fs.Job(folder_id=folder_id, kind="scan")
    fs._scan(j)
    return j


def _items(folder_id):
    with db.SessionLocal() as s:
        return {i.rel_path: (i.status, i.format, i.book_id) for i in s.query(ScanItem).filter_by(folder_id=folder_id)}


def test_it_finds_each_book_once_and_skips_nas_junk(nas):
    j = _scan(nas["folder_id"])
    items = _items(nas["folder_id"])
    assert set(items) == {
        "Ada Quill/Salt.epub", "Ada Quill/Tides (2019) [retail].mobi", "Bo Reed - Lantern.pdf",
        "Comics/Night Owl 01.cbz", "Manga/Moon Garden v01.cbz", "Magazines/Coast Monthly 2024-05.pdf",
        "Cy Moss/Harbour",  # one audiobook, with its CD folders
    }
    assert items["Cy Moss/Harbour"][1] == "audiobook"
    assert items["Manga/Moon Garden v01.cbz"][1] == "manga"
    assert items["Magazines/Coast Monthly 2024-05.pdf"][1] == "magazine"
    assert items["Bo Reed - Lantern.pdf"][1] == "ebook"
    assert j.found == 7
    with db.SessionLocal() as s:
        assert s.get(LibraryFolder, nas["folder_id"]).last_scan_items == 7
        lantern = s.query(ScanItem).filter_by(rel_path="Bo Reed - Lantern.pdf").one()
        assert (lantern.guess_title, lantern.guess_author) == ("Lantern", "Bo Reed")


def test_matches_sure_and_unsure(nas):
    _scan(nas["folder_id"])
    items = _items(nas["folder_id"])
    assert items["Ada Quill/Salt.epub"][0] == "matched"  # title and author
    assert items["Ada Quill/Tides (2019) [retail].mobi"][0] == "matched"
    assert items["Bo Reed - Lantern.pdf"][0] == "unmatched"


def test_links_and_other_folders_are_never_entered(nas, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "Secret.epub").write_bytes(b"s")
    try:
        os.symlink(outside, nas["root"] / "link-out", target_is_directory=True)
        os.symlink(nas["root"], nas["root"] / "Ada Quill" / "loop", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("this system can't make symlinks")
    inner = nas["root"] / "Inner"
    (inner / "Z").mkdir(parents=True)
    (inner / "Z" / "Inside.epub").write_bytes(b"i")
    with db.SessionLocal() as s:
        s.add(LibraryFolder(name="Inner", path=str(inner)))
        s.commit()
    j = _scan(nas["folder_id"])
    paths = set(_items(nas["folder_id"]))
    assert not any("Secret" in p or "loop" in p or "Inside" in p for p in paths)
    assert j.links_skipped == 2


def test_files_still_being_copied_wait_for_the_next_scan(nas, monkeypatch):
    monkeypatch.setattr(fs, "STABLE_SECONDS", 3600)
    j = _scan(nas["folder_id"])
    assert _items(nas["folder_id"]) == {} and j.settling == 7


def test_confirm_records_files_where_they_are(nas):
    _scan(nas["folder_id"])
    salt = nas["root"] / "Ada Quill" / "Salt.epub"
    before = (salt.stat().st_mtime, salt.read_bytes())
    j = fs.Job(folder_id=nas["folder_id"], kind="confirm")
    fs._confirm(j, None, "matched", False)
    assert j.done == 2
    with db.SessionLocal() as s:
        eds = {e.file_path: e for e in s.query(Edition)}
        assert str(salt) in eds and eds[str(salt)].quality == "epub" and eds[str(salt)].format == MediaFormat.EBOOK
        assert s.query(Book).filter_by(title="Salt").one().want_ebook is True
    assert (salt.stat().st_mtime, salt.read_bytes()) == before
    assert set(os.listdir(nas["root"] / "Ada Quill")) == {"Salt.epub", "Tides (2019) [retail].mobi"}
    # Scanning again: those are known now, nothing new.
    j2 = _scan(nas["folder_id"])
    assert j2.new == 0
    assert _items(nas["folder_id"])["Ada Quill/Salt.epub"][0] == "confirmed"


def test_the_same_book_in_two_folders_is_a_second_copy(nas, tmp_path):
    with db.SessionLocal() as s:
        salt = s.query(Book).filter_by(title="Salt").one()
        recorded = tmp_path / "library" / "Ada Quill" / "Salt.epub"
        recorded.parent.mkdir(parents=True)
        recorded.write_bytes(b"main copy")
        s.add(Edition(book_id=salt.id, format=MediaFormat.EBOOK, file_path=str(recorded), quality="epub"))
        s.commit()
    _scan(nas["folder_id"])
    assert _items(nas["folder_id"])["Ada Quill/Salt.epub"][0] == "second_copy"
    # Even picked by id, it isn't put in place of the recorded file.
    with db.SessionLocal() as s:
        item = s.query(ScanItem).filter_by(rel_path="Ada Quill/Salt.epub").one()
        item.status = "matched"
        s.commit()
        assert fs.confirm_one(s, item, nas["root"], False) is False
        assert item.status == "second_copy"
        s.commit()
        assert [e.file_path for e in s.query(Edition)] == [str(recorded)]


def test_look_up_then_confirm_adds_the_book_not_monitored(nas, monkeypatch):
    async def fake(entry, fmt):
        if entry.title == "Lantern":
            return BookCandidate(provider="made_up", foreign_id="L1", title="Lantern", authors=["Bo Reed"])
        return None

    monkeypatch.setattr("bindarr.services.import_lists.find_candidate", fake)
    _scan(nas["folder_id"])
    j = fs.Job(folder_id=nas["folder_id"], kind="lookup")
    fs._lookup(j)
    assert _items(nas["folder_id"])["Bo Reed - Lantern.pdf"][0] == "unsure"
    with db.SessionLocal() as s:
        lantern_id = s.query(ScanItem).filter_by(rel_path="Bo Reed - Lantern.pdf").one().id
    fs._confirm(fs.Job(folder_id=nas["folder_id"], kind="confirm"), [lantern_id], None, False)
    with db.SessionLocal() as s:
        book = s.query(Book).filter_by(title="Lantern").one()
        assert book.monitored is False and book.editions[0].file_path.endswith("Lantern.pdf")


def test_confirm_can_monitor_new_books_when_asked(nas, monkeypatch):
    async def fake(entry, fmt):
        return BookCandidate(provider="made_up", foreign_id="L1", title="Lantern", authors=["Bo Reed"])

    monkeypatch.setattr("bindarr.services.import_lists.find_candidate", fake)
    _scan(nas["folder_id"])
    with db.SessionLocal() as s:
        item = s.query(ScanItem).filter_by(rel_path="Bo Reed - Lantern.pdf").one()
        fs._lookup(fs.Job(folder_id=nas["folder_id"], kind="lookup"))
        s.refresh(item)
        assert fs.confirm_one(s, item, nas["root"], True)
        s.commit()
        assert s.query(Book).filter_by(title="Lantern").one().monitored is True


def test_ignore_and_this_is(nas):
    _scan(nas["folder_id"])
    with db.SessionLocal() as s:
        lantern = s.query(ScanItem).filter_by(rel_path="Bo Reed - Lantern.pdf").one()
        tides_id = s.query(Book).filter_by(title="Tides").one().id
        assert fs.assign(s, nas["folder_id"], [lantern.id], tides_id) == 1
        s.refresh(lantern)
        assert (lantern.status, lantern.book_id) == ("matched", tides_id)
        assert fs.ignore(s, nas["folder_id"], None, "unmatched") >= 1
        assert fs.counts(s, nas["folder_id"])["ignored"] >= 1


def test_a_removed_file_is_forgotten_on_rescan(nas):
    _scan(nas["folder_id"])
    (nas["root"] / "Bo Reed - Lantern.pdf").unlink()
    _scan(nas["folder_id"])
    assert "Bo Reed - Lantern.pdf" not in _items(nas["folder_id"])


def test_a_share_that_stops_answering_ends_the_scan_with_a_note(nas, monkeypatch):
    release = threading.Event()
    real = os.scandir

    def slow(path):
        if "Comics" in str(path):
            release.wait(5)
        return real(path)

    monkeypatch.setattr(fs.os, "scandir", slow)
    monkeypatch.setattr(fs, "LIST_SECONDS", 0.2)
    j = fs.Job(folder_id=nas["folder_id"], kind="scan")
    try:
        with pytest.raises(fs.ShareTimeout):
            fs._scan(j)
    finally:
        release.set()


def test_the_scan_api_runs_in_the_background(nas):
    with TestClient(app) as c:
        r = c.post(f"/api/library-folders/{nas['folder_id']}/scan")
        assert r.status_code == 202, r.text
        for _ in range(100):
            st = c.get(f"/api/library-folders/{nas['folder_id']}/scan").json()
            if st["job"]["state"] != "running":
                break
            time.sleep(0.05)
        assert st["job"]["state"] == "done" and st["counts"]["matched"] == 2
        page = c.get(f"/api/library-folders/{nas['folder_id']}/scan/items", params={"status": "matched"}).json()
        assert page["total"] == 2 and page["items"][0]["book"]["author"] == "Ada Quill"
        r = c.post(f"/api/library-folders/{nas['folder_id']}/scan/confirm", json={"status": "matched"})
        assert r.status_code == 202
        for _ in range(100):
            st = c.get(f"/api/library-folders/{nas['folder_id']}/scan").json()
            if st["job"]["state"] != "running":
                break
            time.sleep(0.05)
        assert st["counts"]["confirmed"] == 2
        assert c.post(f"/api/library-folders/{nas['folder_id']}/scan/confirm",
                      json={"status": "unmatched"}).status_code == 409


def test_an_offline_folder_cant_be_scanned(nas):
    import shutil

    with db.SessionLocal() as s:
        f = s.get(LibraryFolder, nas["folder_id"])
        f.last_scan_items = 7
        s.commit()
    shutil.rmtree(nas["root"])
    with TestClient(app) as c:
        r = c.post(f"/api/library-folders/{nas['folder_id']}/scan")
    assert r.status_code == 409 and "reached" in r.json()["detail"]
    assert not Path(nas["root"]).exists()


def test_a_user_can_list_folders_but_never_see_a_scan():
    from bindarr import users

    assert users.allowed(users.USER, "GET", "/api/library-folders")
    for path in ("/api/library-folders/2/scan", "/api/library-folders/2/scan/items"):
        assert not users.allowed(users.USER, "GET", path)
    assert not users.allowed(users.USER, "POST", "/api/library-folders/2/scan")


def test_scanning_again_matches_books_added_since(nas):
    _scan(nas["folder_id"])
    assert _items(nas["folder_id"])["Bo Reed - Lantern.pdf"][0] == "unmatched"
    with db.SessionLocal() as s:
        a = Author(name="Bo Reed")
        s.add(a)
        s.flush()
        s.add(Book(title="Lantern", author_id=a.id))
        s.commit()
    _scan(nas["folder_id"])  # nothing changed on disk
    assert _items(nas["folder_id"])["Bo Reed - Lantern.pdf"][0] == "matched"


def test_confirming_a_look_up_never_unmonitors_a_book_already_there(nas):
    _scan(nas["folder_id"])
    with db.SessionLocal() as s:
        salt = s.query(Book).filter_by(title="Salt").one()
        salt.monitored = True
        item = s.query(ScanItem).filter_by(rel_path="Ada Quill/Salt.epub").one()
        # As if a look-up had found it: add_book will find the book already there.
        item.book_id, item.status = None, "unsure"
        item.candidate = BookCandidate(provider="made_up", foreign_id="S1", title="Salt",
                                       authors=["Ada Quill"]).model_dump_json()
        s.commit()
        assert fs.confirm_one(s, item, nas["root"], False)
        s.commit()
        assert s.query(Book).filter_by(title="Salt").count() == 1
        assert s.query(Book).filter_by(title="Salt").one().monitored is True


def test_a_stuck_share_stops_only_its_own_scans(nas, tmp_path, monkeypatch):
    release = threading.Event()
    real = os.scandir

    def slow(path):
        if "archive" in str(path) and "Comics" in str(path):
            release.wait(5)
        return real(path)

    monkeypatch.setattr(fs.os, "scandir", slow)
    monkeypatch.setattr(fs, "LIST_SECONDS", 0.2)
    try:
        with pytest.raises(fs.ShareTimeout):
            fs._scan(fs.Job(folder_id=nas["folder_id"], kind="scan"))
        t = time.monotonic()
        with pytest.raises(fs.ShareTimeout):  # still stuck: stops at once
            fs._scan(fs.Job(folder_id=nas["folder_id"], kind="scan"))
        assert time.monotonic() - t < 0.2
        # Another folder scans as usual meanwhile.
        other = tmp_path / "other"
        (other / "Ada Quill").mkdir(parents=True)
        (other / "Ada Quill" / "Salt.epub").write_bytes(b"x")
        with db.SessionLocal() as s:
            f = LibraryFolder(name="Other", path=str(other))
            s.add(f)
            s.commit()
            other_id = f.id
        assert _scan(other_id).found == 1
    finally:
        release.set()


def test_kind_folders_are_not_taken_for_the_author(tmp_path):
    for rel, fmt, want in [
        ("Ebooks/Ada Quill/Salt.pdf", "ebook", ("Salt", "Ada Quill")),
        ("Unsorted/Audiobooks/Bo Reed/Lantern", "audiobook", ("Lantern", "Bo Reed")),
        ("Ada Quill/Salt.pdf", "ebook", ("Salt", "Ada Quill")),
        ("Ebooks/Bo Reed - Lantern.pdf", "ebook", ("Lantern", "Bo Reed")),
    ]:
        assert fs.guess(rel, fmt, tmp_path)[:2] == want, rel
