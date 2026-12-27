"""Single-file audiobooks go inside their book folder
(plus a startup repair for ones filed as a bare file), and page routes fall
back to index.html so a reload or a link to /settings/... works."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.main import SpaStaticFiles, _is_page_route
from bindarr.models import Author, Book, Edition, MediaFormat
from bindarr.services import import_pipeline
from bindarr.services.import_pipeline import _replace_tree, repair_single_file_audiobooks


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


# --- single-file audiobook import -------------------------------------------

def test_single_file_audiobook_goes_inside_its_folder(tmp_path):
    src = tmp_path / "dl" / "Armada audiobook by Ernest Cline [EarReaders].MP3"
    src.parent.mkdir()
    src.write_bytes(b"ID3" + b"x" * 100)
    folder = tmp_path / "library" / "Audiobooks" / "Ernest Cline" / "Armada"

    _replace_tree(None, src, folder)

    assert folder.is_dir()
    assert (folder / "Armada.mp3").read_bytes() == src.read_bytes()
    assert [p.name for p in folder.iterdir()] == ["Armada.mp3"]


def test_folder_audiobook_unchanged(tmp_path):
    src = tmp_path / "dl" / "PHM"
    src.mkdir(parents=True)
    (src / "Project Hail Mary.m4b").write_bytes(b"a" * 10)
    (src / "Project Hail Mary.cue").write_text("cue")
    folder = tmp_path / "library" / "Audiobooks" / "Andy Weir" / "Project Hail Mary"

    _replace_tree(None, src, folder)

    assert sorted(p.name for p in folder.iterdir()) == ["Project Hail Mary.cue", "Project Hail Mary.m4b"]


def test_upgrade_over_a_bare_file_import(tmp_path):
    """A book filed the old (broken) way gets a proper folder on its next import."""
    folder = tmp_path / "library" / "Ernest Cline" / "Armada"
    folder.parent.mkdir(parents=True)
    folder.write_bytes(b"old")  # bare file where the folder should be
    src = tmp_path / "new.m4b"
    src.write_bytes(b"new")

    _replace_tree(folder, src, folder)

    assert (folder / "Armada.m4b").read_bytes() == b"new"


# --- startup repair ----------------------------------------------------------

def _edition(session, path: Path, quality: str | None) -> Edition:
    author = Author(name="Ernest Cline")
    session.add(author)
    session.flush()
    book = Book(title="Armada", author_id=author.id, want_audiobook=True)
    session.add(book)
    session.flush()
    ed = Edition(book_id=book.id, format=MediaFormat.AUDIOBOOK, file_path=str(path), quality=quality)
    session.add(ed)
    session.flush()
    return ed


def test_repair_moves_bare_file_into_folder(tmp_path, monkeypatch):
    emitted = []
    monkeypatch.setattr(import_pipeline, "_maybe_emit_folder_metadata",
                        lambda book, dest, is_folder: emitted.append((book.title, dest, is_folder)))
    bare = tmp_path / "Ernest Cline" / "Armada"
    bare.parent.mkdir()
    bare.write_bytes(b"ID3 audio")
    with SessionLocal() as s:
        ed = _edition(s, bare, "mp3")
        assert repair_single_file_audiobooks(s) == 1
        s.commit()
        assert ed.file_path == str(bare)  # still the folder path
    assert bare.is_dir()
    assert (bare / "Armada.mp3").read_bytes() == b"ID3 audio"
    assert not (bare.parent / "Armada.bindarr-repair").exists()
    assert emitted == [("Armada", bare, True)]
    # Second run: nothing left to do.
    with SessionLocal() as s:
        assert repair_single_file_audiobooks(s) == 0


def test_repair_leaves_unknown_type_and_folders_alone(tmp_path, monkeypatch):
    monkeypatch.setattr(import_pipeline, "_maybe_emit_folder_metadata", lambda *a, **k: None)
    bare = tmp_path / "Unknown"
    bare.write_bytes(b"?")
    ok_folder = tmp_path / "Fine"
    ok_folder.mkdir()
    with SessionLocal() as s:
        _edition(s, bare, None)
        _edition(s, ok_folder, "m4b")
        assert repair_single_file_audiobooks(s) == 0
    assert bare.is_file() and ok_folder.is_dir()


def test_repair_puts_file_back_when_the_move_fails(tmp_path, monkeypatch):
    bare = tmp_path / "Armada"
    bare.write_bytes(b"audio")
    real_rename = Path.rename

    def flaky_rename(self, target):
        if str(target).endswith(".mp3"):
            raise OSError("simulated")
        return real_rename(self, target)

    monkeypatch.setattr(Path, "rename", flaky_rename)
    with SessionLocal() as s:
        _edition(s, bare, "mp3")
        assert repair_single_file_audiobooks(s) == 0
    assert bare.is_file() and bare.read_bytes() == b"audio"


# --- page routes fall back to index.html ------------------------------------

@pytest.mark.parametrize("path,page", [
    ("settings/schedules", True), ("books/12", True), ("activity", True), ("", True),
    ("api/nope", False), ("api", False), ("assets/index-abc.js", False), ("favicon.ico", False),
])
def test_is_page_route(path, page):
    assert _is_page_route(path) is page


def test_spa_fallback_serves_index_for_page_routes(tmp_path, monkeypatch):
    monkeypatch.setattr("bindarr.main.get_api_key", lambda: "")
    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<html><head></head><body>UI</body></html>")
    (static / "assets" / "app.js").write_text("console.log(1)")
    app = FastAPI()

    @app.get("/api/ping")
    def ping():
        return {"ok": True}

    app.mount("/", SpaStaticFiles(directory=static, html=True), name="static")
    c = TestClient(app)

    for page in ("/", "/settings/schedules", "/books/12", "/activity"):
        r = c.get(page)
        assert r.status_code == 200, page
        assert "UI" in r.text and 'name="bindarr-api-key"' in r.text
    assert c.get("/assets/app.js").text == "console.log(1)"
    assert c.get("/assets/missing.js").status_code == 404
    assert c.get("/api/ping").json() == {"ok": True}
    r = c.get("/api/nope")
    assert r.status_code == 404 and r.json() == {"detail": "Not Found"}
