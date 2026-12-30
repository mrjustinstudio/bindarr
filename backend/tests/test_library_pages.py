"""Library lists one page at a time (finding 7 of the security pass: 50,000
books took 9 s). The toolbar's filter and sort run on the server; with no
limit the whole list comes back as before, for other apps that read it."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from bindarr.config import settings
from bindarr.db import Base, SessionLocal, engine
from bindarr.main import app
from bindarr.models import Author, Book, BookStatus, Edition, MediaFormat


@pytest.fixture(autouse=True)
def _reset_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with SessionLocal() as s:
        simmons = Author(name="Dan Simmons")
        le_guin = Author(name="Ursula K. Le Guin")
        s.add_all([simmons, le_guin])
        s.flush()
        start = datetime(2026, 1, 1)
        rows = [
            ("Hyperion", simmons, True, True),
            ("the Fall of Hyperion", simmons, False, False),
            ("Endymion", simmons, True, False),
            ("A Wizard of Earthsea", le_guin, True, True),
            ("100% Pure_Fiction", le_guin, False, False),
        ]
        for i, (title, author, monitored, has_file) in enumerate(rows):
            b = Book(title=title, author_id=author.id, monitored=monitored, status=BookStatus.WANTED,
                     want_ebook=True, created_at=start + timedelta(days=i))
            s.add(b)
            s.flush()
            if has_file:
                s.add(Edition(book_id=b.id, format=MediaFormat.EBOOK, file_path=f"/lib/{i}.epub"))
        s.add(Book(title="Audio only", author_id=simmons.id, want_ebook=False, want_audiobook=True))
        s.commit()
    yield
    Base.metadata.drop_all(engine)


def _titles(r):
    return [b["title"] for b in r.json()]


def test_no_limit_answers_the_whole_list_as_before():
    r = TestClient(app).get("/api/ebooks")
    assert r.status_code == 200
    assert len(r.json()) == 5
    assert r.headers["X-Total-Count"] == "5" and r.headers["X-Filtered-Count"] == "5"


def test_pages_in_order_with_counts():
    c = TestClient(app)
    a = c.get("/api/ebooks?sort=title&dir=asc&limit=2")
    b = c.get("/api/ebooks?sort=title&dir=asc&limit=2&offset=2")
    rest = c.get("/api/ebooks?sort=title&dir=asc&limit=2&offset=4")
    # Title order ignores case ("the Fall" sorts under t).
    assert _titles(a) + _titles(b) + _titles(rest) == [
        "100% Pure_Fiction", "A Wizard of Earthsea", "Endymion", "Hyperion", "the Fall of Hyperion",
    ]
    assert a.headers["X-Total-Count"] == "5" and a.headers["X-Filtered-Count"] == "5"


def test_the_toolbar_filters_on_the_server():
    c = TestClient(app)
    r = c.get("/api/ebooks?q=hyperion&limit=50")
    assert sorted(_titles(r)) == ["Hyperion", "the Fall of Hyperion"]
    assert r.headers["X-Filtered-Count"] == "2" and r.headers["X-Total-Count"] == "5"
    assert len(c.get("/api/ebooks?q=le%20guin&limit=50").json()) == 2  # author name
    assert _titles(c.get("/api/ebooks?q=100%25&limit=50")) == ["100% Pure_Fiction"]  # % is a letter
    assert _titles(c.get("/api/ebooks?q=e_f&limit=50")) == ["100% Pure_Fiction"]  # so is _
    assert _titles(c.get("/api/ebooks?q=_&limit=50")) == ["100% Pure_Fiction"]  # not "any letter"
    assert sorted(_titles(c.get("/api/ebooks?monitored=true&limit=50"))) == [
        "A Wizard of Earthsea", "Endymion", "Hyperion"]
    assert sorted(_titles(c.get("/api/ebooks?has_files=true&limit=50"))) == ["A Wizard of Earthsea", "Hyperion"]
    assert len(c.get("/api/ebooks?missing_files=true&limit=50").json()) == 3


def test_sorts_by_added_author_and_status():
    c = TestClient(app)
    assert _titles(c.get("/api/ebooks?sort=added&dir=desc&limit=1")) == ["100% Pure_Fiction"]
    first = c.get("/api/ebooks?sort=author&dir=desc&limit=1").json()[0]
    assert first["author"] == "Ursula K. Le Guin"
    assert c.get("/api/ebooks?sort=status&limit=50").status_code == 200


def test_ids_are_every_match_not_one_page():
    c = TestClient(app)
    ids = c.get("/api/ebooks/ids?missing_files=true").json()
    assert len(ids) == 3 and all(isinstance(i, int) for i in ids)
    page_ids = [b["id"] for b in c.get("/api/ebooks?missing_files=true&limit=1").json()]
    assert set(page_ids) <= set(ids)


def test_other_formats_page_the_same_way():
    c = TestClient(app)
    for path in ("/api/audiobooks", "/api/comics", "/api/magazines", "/api/manga"):
        r = c.get(f"{path}?limit=10")
        assert r.status_code == 200, path
        assert "X-Total-Count" in r.headers
        assert c.get(f"{path}/ids").status_code == 200, path
    assert _titles(c.get("/api/audiobooks?limit=10")) == ["Audio only"]


def test_a_page_is_at_most_500():
    assert TestClient(app).get("/api/ebooks?limit=501").status_code == 422


def test_settings_are_read_once_inside_a_sweep():
    from bindarr import runtime_config

    runtime_config.set_("made_up_knob", "1")
    with runtime_config.cached():
        assert runtime_config.get("made_up_knob") == "1"
        with SessionLocal() as s:  # changed behind the cache's back
            s.get(__import__("bindarr.models", fromlist=["Setting"]).Setting, "made_up_knob").value = "2"
            s.commit()
        assert runtime_config.get("made_up_knob") == "1"
        runtime_config.set_("made_up_knob", "3")  # a change made here is seen at once
        assert runtime_config.get("made_up_knob") == "3"
    with SessionLocal() as s:
        s.get(__import__("bindarr.models", fromlist=["Setting"]).Setting, "made_up_knob").value = "4"
        s.commit()
    assert runtime_config.get("made_up_knob") == "4"  # outside a sweep, always fresh


def test_discovery_gives_the_web_pages_a_turn_between_authors(monkeypatch):
    """With every provider failing at once nothing in the sweep waits, so it
    must yield itself, or 1,700 authors hold the server for a minute."""
    import asyncio

    from bindarr.services import sweep

    order = []

    async def refresh(session, author):
        order.append(author.name)
        return []

    monkeypatch.setattr(sweep, "refresh_author_books", refresh)
    with SessionLocal() as s:
        for a in s.query(Author).all():
            a.monitored = True
        s.commit()

    async def main():
        async def page():
            order.append("page")

        task = asyncio.create_task(sweep.sweep_once())
        await asyncio.sleep(0)  # the sweep starts
        await page()
        await task

    asyncio.run(main())
    assert order.index("page") < len(order) - 1, order
