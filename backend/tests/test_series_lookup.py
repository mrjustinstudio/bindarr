"""Series for a request app's series cards (Requestarr): which series a search
is about, which books count, and going easy on Hardcover's limits. Every
title and name here is made up."""

from __future__ import annotations

import asyncio
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient

from bindarr import metadata
from bindarr.config import settings
from bindarr.db import Base, engine
from bindarr.main import app
from bindarr.metadata import hardcover as hc
from bindarr.services import series_lookup as sl

TODAY = date(2026, 12, 16)


@pytest.fixture(autouse=True)
def _reset(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    monkeypatch.setattr(hc.HardcoverProvider, "_left", (None, None, 0.0))
    sl.clear_cache()
    yield
    sl.clear_cache()
    Base.metadata.drop_all(engine)


def row(
    book_id,
    title,
    place=None,
    *,
    details=None,
    box=False,
    readers=100,
    released="2015-03-02",
    isbn=True,
    language="en",
    series=(7, "Lantern Coast"),
):
    """A book_series row as Hardcover answers it. ``series`` is the book's
    main one, wherever else it's listed."""
    edition = {"isbn_13": f"9780000000{book_id:03d}" if isbn else None, "language": language and {"code2": language}}
    return {
        "position": place,
        "details": details if details is not None else (None if place is None else f"{place:g}"),
        "compilation": box,
        "book": {
            "id": book_id,
            "title": title,
            "users_count": readers,
            "description": f"About {title}.",
            "release_date": released,
            "release_year": int(released[:4]) if released else None,
            "image": {"url": f"https://img.test/{book_id}.jpg"},
            "contributions": [{"author": {"name": "Mira Holt"}}],
            "featured_book_series": {"position": place, "series": {"id": series[0], "name": series[1]}},
            "default_physical_edition": edition if isbn or language else None,
            "default_ebook_edition": None,
        },
    }


def merged(canonical_id, place):
    """A place in a series that still points at a copy merged into another book."""
    return {
        "position": place,
        "details": f"{place:g}",
        "compilation": False,
        "book": {"canonical_id": canonical_id},
    }


LANTERN = {
    "id": 7,
    "name": "Lantern Coast",
    "author": {"name": "Mira Holt"},
    "book_series": [
        row(11, "The Keeper's Daughter", 1, readers=900),
        # The same book for another country, and a box set that starts with it.
        row(12, "The Lightkeeper's Daughter", 1, readers=40),
        row(13, "Lantern Coast: Books 1-3", 1, details="1-3", box=True, readers=60),
        row(14, "The First Lamp", 0.5, readers=80),
        row(15, "Salt and Cinder", 2, readers=700),
        row(16, "Three Lamps Burning", 2.5, readers=50),
        row(17, "The Drowned Bell", 3, readers=600),
        row(18, "The Lantern Coast Box Set", 3, readers=5),
        row(19, "A Quiet Harbour", 4, readers=30, released="2027-05-01"),
        row(20, "The Last Tide", 5, readers=20, released=None, isbn=False),
        row(21, "A Guide to the Lantern Coast", readers=25),
        row(22, "The Drowned Bell: Illustrated Edition", readers=15),
        row(23, "מגדלור", 6, readers=3),
    ],
}


def series_hit(series_id, name, author="Mira Holt", readers=1000):
    return {"document": {"id": str(series_id), "name": name, "author_name": author, "readers_count": readers}}


def book_hit(title, series_id, series, place=1, author="Mira Holt", readers=100):
    featured = {"position": place, "series": {"id": series_id, "name": series}} if series_id else None
    return {
        "document": {
            "id": f"b-{title}",
            "title": title,
            "author_names": [author],
            "users_count": readers,
            "featured_series": featured,
        }
    }


def two_books(series_id, name, *, readers=500, first=1000):
    return {
        "id": series_id,
        "name": name,
        "author": {"name": "Mira Holt"},
        "book_series": [
            row(first + n, f"{name} {word}", n, readers=readers, series=(series_id, name))
            for n, word in ((1, "Rising"), (2, "Falling"))
        ],
    }


class FakeHardcover:
    """Answers _post, and counts what was asked."""

    def __init__(self, by_name=(), by_book=(), rows=(), books=(), editions=()):
        self.by_name, self.by_book = list(by_name), list(by_book)
        self.rows = {r["id"]: r for r in rows}
        self.books = {b["book"]["id"]: b["book"] for b in books}
        self.editions = {e["book_id"]: e for e in editions}
        self.when = {}  # search words -> what it finds by name, instead of by_name
        self.asked = []
        self.fail = None
        self.fail_books = None
        self.fail_editions = None

    def install(self, monkeypatch):
        async def post(provider, query, variables):
            self.asked.append("find" if "FindSeries" in query else variables["ids"])
            if self.fail:
                raise self.fail
            if "FindSeries" in query:
                by_name = self.when.get(variables["q"], self.by_name)
                return {"by_name": {"results": {"hits": by_name}}, "by_book": {"results": {"hits": self.by_book}}}
            if "BooksById" in query:
                if self.fail_books:
                    raise self.fail_books
                return {"books": [self.books[i] for i in variables["ids"] if i in self.books]}
            if "EditionsIn" in query:
                if self.fail_editions:
                    raise self.fail_editions
                assert variables["languages"] == ["en"]
                return {"editions": [self.editions[i] for i in variables["ids"] if i in self.editions]}
            return {"series": [self.rows[i] for i in variables["ids"] if i in self.rows]}

        monkeypatch.setattr(hc.HardcoverProvider, "_post", post)
        monkeypatch.setattr(
            metadata, "_resolve_provider", lambda n: hc.HardcoverProvider("t") if n == "hardcover" else None
        )
        return self


def ask(q):
    with TestClient(app) as client:
        r = client.get("/api/search/series", params={"q": q})
    assert r.status_code == 200, r.text
    return r.json()["results"]


def names(results):
    return [s["name"] for s in results]


# -- which books count -----------------------------------------------------------


def test_main_books_in_order_once_each_and_the_rest_apart(monkeypatch):
    FakeHardcover(rows=[LANTERN]).install(monkeypatch)
    with TestClient(app) as client:
        r = client.get("/api/search/series/7")
    assert r.status_code == 200, r.text
    found = r.json()
    assert (found["id"], found["name"], found["author"]) == (7, "Lantern Coast", "Mira Holt")
    assert [(e["position"], e["book"]["title"]) for e in found["books"]] == [
        (1, "The Keeper's Daughter"),
        (2, "Salt and Cinder"),
        (3, "The Drowned Bell"),
        (4, "A Quiet Harbour"),
        (5, "The Last Tide"),
    ]
    # Not out yet: a later date, or the last of them and no date.
    assert [e["out"] for e in found["books"]] == [True, True, True, False, False]
    assert [(e["kind"], e["position"], e["holds"], e["book"]["title"]) for e in found["extras"]] == [
        ("story", 0.5, None, "The First Lamp"),
        ("box", 1, "1-3", "Lantern Coast: Books 1-3"),
        ("story", 2.5, None, "Three Lamps Burning"),
        ("box", 3, None, "The Lantern Coast Box Set"),
        ("companion", None, None, "A Guide to the Lantern Coast"),
    ]
    first = found["books"][0]["book"]
    assert (first["provider"], first["foreign_id"], first["isbn13"]) == ("hardcover", "11", "9780000000011")
    assert first["description"] == "About The Keeper's Daughter."
    assert (first["series"], first["series_position"], first["series_foreign_id"]) == ("Lantern Coast", 1.0, "7")


def test_every_answer_says_why(monkeypatch):
    FakeHardcover(rows=[LANTERN]).install(monkeypatch)
    with TestClient(app) as client:
        found = client.get("/api/search/series/7").json()
    why = {e["book"]["title"]: e["why"] for e in found["books"] + found["extras"]}
    assert why["Salt and Cinder"] == "its place is 2"
    assert why["The First Lamp"] == "its place is 0.5, not a whole number from 1"
    assert why["Lantern Coast: Books 1-3"] == "Hardcover marks it as a box set"
    assert why["The Lantern Coast Box Set"] == "its title says so: Box Set"
    assert why["A Guide to the Lantern Coast"] == "it has no place in the series"
    assert {b["title"]: b["why"] for b in found["left_out"]} == {
        "The Lightkeeper's Daughter": "same place as The Keeper's Daughter, which more people read",
        "The Drowned Bell: Illustrated Edition": "same title as the main book The Drowned Bell",
        "מגדלור": "another language",
    }
    assert found["extras"][1]["facts"] == {
        "position": 1,
        "details": "1-3",
        "compilation": True,
        "released": "2015-03-02",
        "isbn": True,
        "languages": ["en"],
        "pages": None,
        "readers": 60,
        "main_series": "Lantern Coast",
        "merged": False,
    }
    # Nothing Hardcover sent goes missing without a word.
    assert len(found["books"] + found["extras"] + found["left_out"]) == len(LANTERN["book_series"])


def test_a_search_says_why_a_series_shows_or_not(monkeypatch):
    FakeHardcover(
        by_name=[
            series_hit(2, "Emberfall", readers=50000),
            series_hit(1, "Emberfall Tales", readers=40000),
            series_hit(5, "Emberfall Scrapbook", readers=3),
            series_hit(6, "Emberfall Alone", readers=99),
            series_hit(8, "Emberfall Gone", readers=98),
            series_hit(9, "Coastal Gardens", "Ida Brand"),
        ],
        by_book=[book_hit("Emberfall", 7, "Lantern Coast", readers=10)],
        rows=[
            LANTERN,
            two_books(2, "Emberfall", readers=5000, first=200),
            two_books(1, "Emberfall Tales", readers=4000, first=100),
            two_books(5, "Emberfall Scrapbook", readers=1, first=500),
            {"id": 6, "name": "Emberfall Alone", "author": None, "book_series": [row(600, "Alone", 1)]},
        ],
    ).install(monkeypatch)
    monkeypatch.setattr(sl, "MAX_LOOKED_UP", 6)
    monkeypatch.setattr(sl, "MAX_CARDS", 2)
    with TestClient(app) as client:
        found = client.get("/api/search/series", params={"q": "emberfall"}).json()
    assert names(found["results"]) == ["Emberfall", "Lantern Coast"]
    assert [(c["name"], c["shown"], c["match"], c["why_not"]) for c in found["considered"]] == [
        ("Emberfall", True, "its name is what was searched for", None),
        ("Lantern Coast", True, "it holds the book that was searched for", None),
        ("Emberfall Tales", False, "the words are in its name", "only the best 2 show"),
        ("Emberfall Alone", False, "the words are in its name", "it has fewer than two main books"),
        (
            "Emberfall Gone",
            False,
            "the words are in its name",
            "Hardcover doesn't list its books (merged into another, or gone)",
        ),
        (
            "Emberfall Scrapbook",
            False,
            "the words are in its name",
            "hardly anybody reads its books, next to the others",
        ),
        ("Coastal Gardens", False, None, "it doesn't have the words searched for"),
    ]


def series(*books, merged=(), name="Emberfall", series_id=2):
    return {
        "id": series_id,
        "name": name,
        "author": {"name": "Mira Holt"},
        "book_series": list(books),
        "merged": list(merged),
    }


def one(monkeypatch, found, books=()):
    fake = FakeHardcover(rows=[found], books=books).install(monkeypatch)
    with TestClient(app) as client:
        r = client.get(f"/api/search/series/{found['id']}")
    assert r.status_code == 200, r.text
    return r.json(), fake


def test_a_book_without_a_date_is_out_only_when_a_later_one_is(monkeypatch):
    found, _ = one(
        monkeypatch,
        series(
            row(1, "Emberfall", 1),
            row(2, "Ash Road", 2, released=None),
            row(3, "Cold Hearth", 3),
            # Announced for years: an ISBN, and many who want to read it.
            row(4, "The Last Ember", 4, released=None, readers=9000),
            row(5, "Emberfall Box", 1, details="1-3", released=None, isbn=False),
        ),
    )
    assert [e["out"] for e in found["books"]] == [True, True, True, False]
    assert found["extras"][0]["out"] is True


def test_a_merged_copy_shows_as_the_book_it_became(monkeypatch):
    ash = row(20, "Ash Road", 2, readers=800)
    found, fake = one(
        monkeypatch,
        series(
            row(1, "Emberfall", 1),
            row(3, "Cold Hearth", 3),
            # 1 is listed already, and 99 isn't a whole book any more.
            merged=[merged(1, 1), merged(20, 2), merged(20, 2), merged(99, 4)],
        ),
        books=[ash],
    )
    assert fake.asked == [[2], [20, 99]]
    assert [(e["position"], e["book"]["title"], e["facts"]["merged"]) for e in found["books"]] == [
        (1, "Emberfall", False),
        (2, "Ash Road", True),
        (3, "Cold Hearth", False),
    ]


def test_merged_copies_that_cant_be_asked_for_are_tried_again_soon(monkeypatch):
    fake = FakeHardcover(
        rows=[series(row(1, "Emberfall", 1), row(3, "Cold Hearth", 3), merged=[merged(20, 2)])],
        books=[row(20, "Ash Road", 2)],
    ).install(monkeypatch)
    fake.fail_books = httpx.ConnectError("down")
    clock = [1000.0]
    monkeypatch.setattr(sl.time, "monotonic", lambda: clock[0])

    def titles():
        with TestClient(app) as client:
            return [e["book"]["title"] for e in client.get("/api/search/series/2").json()["books"]]

    assert titles() == ["Emberfall", "Cold Hearth"]
    fake.fail_books = None
    assert titles() == ["Emberfall", "Cold Hearth"]
    clock[0] += sl.EMPTY_TTL + 1
    assert titles() == ["Emberfall", "Ash Road", "Cold Hearth"]


def english(book_id, title):
    """A book's most read English edition."""
    return {
        "book_id": book_id,
        "title": title,
        "isbn_13": f"9781111111{book_id:03d}",
        "image": {"url": f"https://img.test/en-{book_id}.jpg"},
        "language": {"code2": "en"},
    }


def test_a_foreign_title_becomes_the_english_one(monkeypatch):
    found, fake = one(
        monkeypatch,
        series(
            row(1, "Emberfall", 1),
            row(2, "La route des cendres, T2", 2, readers=900, language="fr"),
            row(3, "Cold Hearth", 3, language=None),  # nobody wrote its language down
            row(4, "Das letzte Feuer", 4, readers=500, language="de"),  # no English edition,
            row(5, "The Last Fire", 4, readers=50),  # but another entry has one
        ),
    )
    assert fake.asked == [[2], [2, 3, 4]]
    assert [e["book"]["title"] for e in found["books"]] == [
        "Emberfall",
        "La route des cendres, T2",
        "Cold Hearth",
        "The Last Fire",
    ]
    assert found["left_out"][0]["why"] == "same place as The Last Fire, which is in the library's language"

    sl.clear_cache()
    fake.editions = {2: english(2, "Ash Road"), 3: english(3, "Cold Hearth (Emberfall, Book 3)")}
    with TestClient(app) as client:
        books = {e["position"]: e["book"] for e in client.get("/api/search/series/2").json()["books"]}
    assert (books[2]["title"], books[2]["foreign_id"], books[2]["isbn13"], books[2]["cover_url"]) == (
        "Ash Road",
        "2",
        "9781111111002",
        "https://img.test/en-2.jpg",
    )
    # The same title with more words: nothing to put right.
    assert (books[3]["title"], books[3]["isbn13"]) == ("Cold Hearth", "9780000000003")


def test_without_the_english_titles_the_series_still_shows(monkeypatch):
    fake = FakeHardcover(
        rows=[series(row(1, "Emberfall", 1), row(2, "La route des cendres", 2, language="fr"))],
        editions=[english(2, "Ash Road")],
    ).install(monkeypatch)
    fake.fail_editions = httpx.ConnectError("down")
    clock = [1000.0]
    monkeypatch.setattr(sl.time, "monotonic", lambda: clock[0])

    def titles():
        with TestClient(app) as client:
            return [e["book"]["title"] for e in client.get("/api/search/series/2").json()["books"]]

    assert titles() == ["Emberfall", "La route des cendres"]
    fake.fail_editions = None
    clock[0] += sl.EMPTY_TTL + 1
    assert titles() == ["Emberfall", "Ash Road"]


def test_extras_in_other_languages_or_under_a_longer_title_dont_show(monkeypatch):
    found, _ = one(
        monkeypatch,
        series(
            row(1, "Emberfall", 1, language="de"),  # the only one at its place: it stays
            row(2, "Ash Road", 2, language="en"),
            row(3, "La chute des braises", language="fr"),
            row(4, "Emberfall: Book One of the Emberfall Chronicles"),
            row(5, "The Emberfall Cookbook", language="en"),
            row(6, "Mira Holt's Emberfall Saga Collection"),
        ),
    )
    assert [e["book"]["title"] for e in found["books"]] == ["Emberfall", "Ash Road"]
    assert [(e["kind"], e["book"]["title"]) for e in found["extras"]] == [
        ("box", "Mira Holt's Emberfall Saga Collection"),
        ("companion", "The Emberfall Cookbook"),
    ]
    assert {b["title"]: b["why"] for b in found["left_out"]} == {
        "La chute des braises": "another language: fr",
        "Emberfall: Book One of the Emberfall Chronicles": "same title as the main book Emberfall",
    }


def test_box_sets_by_their_title():
    def is_box(title, **extra):
        book = metadata.BookCandidate(provider="hardcover", foreign_id="1", title=title)
        return bool(sl._box_reason(hc.SeriesBook(candidate=book, position=1, **extra)))

    for title in (
        "Lantern Coast Boxed Set",
        "The Lantern Coast Trilogy",
        "Lantern Coast Omnibus",
        "The Complete Lantern Coast Series: The Complete Collection",
        "Lantern Coast, Books 1 to 3",
        "Lantern Coast 3-Book Collection",
    ):
        assert is_box(title), title
    for title in ("The Glass Collection", "Book 3", "The Box", "Seven Books", "Salt and Cinder"):
        assert not is_box(title), title
    assert is_box("Salt and Cinder", compilation=True)
    assert is_box("Salt and Cinder", details="1-2")
    assert not is_box("Salt and Cinder", details="2")


def test_a_series_nobody_knows(monkeypatch):
    FakeHardcover().install(monkeypatch)
    with TestClient(app) as client:
        assert client.get("/api/search/series/99").status_code == 404
        assert client.get("/api/search/series/0").status_code == 422
        assert client.get("/api/search/series", params={"q": "x"}).status_code == 422


# -- which series a search is about -------------------------------------------------


def test_by_its_own_name_even_with_a_typo(monkeypatch):
    FakeHardcover(
        by_name=[series_hit(7, "Lantern Coast"), series_hit(8, "Coastal Gardens", "Ida Brand")], rows=[LANTERN]
    ).install(monkeypatch)
    assert names(ask("the lantern coast series")) == ["Lantern Coast"]
    assert names(ask("lantren coast")) == ["Lantern Coast"]
    assert names(ask("lantern coast mira holt")) == ["Lantern Coast"]
    assert names(ask("lantern coast 2")) == ["Lantern Coast"]


def test_through_a_book_whose_series_has_another_name(monkeypatch):
    FakeHardcover(
        by_name=[series_hit(9, "The Keeper's Garden", "Ida Brand", readers=9000)],
        by_book=[book_hit("The Keeper's Daughter", 7, "Lantern Coast", readers=900), book_hit("Keeper", None, None)],
        rows=[LANTERN, two_books(9, "The Keeper's Garden")],
    ).install(monkeypatch)
    for q in ("the keeper's daughter", "The Keeper\u2019s Daughter", "keepers daughter"):
        assert names(ask(q)) == ["Lantern Coast"], q
    # Every word has to fit: the other series only has "keeper".
    assert names(ask("the keeper's lighthouse")) == []


def test_typing_slips_are_put_right_when_they_find_little(monkeypatch):
    # With the slip, only a series that copies the name; it spells it right.
    fan = series_hit(4, "Lantern Coast Retold by the Sea", "Somebody", readers=4)
    fake = FakeHardcover(by_name=[fan], rows=[LANTERN, two_books(4, "Retold", readers=2)]).install(monkeypatch)
    fake.when["lantern coast"] = [series_hit(7, "Lantern Coast"), fan]
    assert names(ask("lantren coats")) == ["Lantern Coast"]
    assert fake.asked[:2] == ["find", "find"]
    # Spelled right, there's no second search; and hardly read is no card.
    fake.asked.clear()
    fake.when.clear()
    assert names(ask("lantern coast sea")) == []
    assert fake.asked == ["find"]


def test_the_closest_word_puts_a_slip_right_not_the_most_common(monkeypatch):
    # "coats" is nearer to "coast" than to "coach", however many of those.
    fake = FakeHardcover(
        by_name=[series_hit(4, "Lantern Coast Retold", "Somebody", readers=4)]
        + [series_hit(50 + n, f"Coach Driver {n}", "Somebody") for n in range(5)],
        rows=[LANTERN],
    ).install(monkeypatch)
    fake.when["lantern coast"] = [series_hit(7, "Lantern Coast")]
    assert names(ask("lantern coats")) == ["Lantern Coast"]


def test_lists_dont_take_the_place_of_series_when_looking_up(monkeypatch):
    lists = [series_hit(60 + n, f"Emberfall Universe {n}", readers=90000) for n in range(6)]
    fake = FakeHardcover(
        by_name=[*lists, series_hit(8, "Emberfall Legacy")],
        rows=[two_books(8, "Emberfall Legacy")],
    ).install(monkeypatch)
    assert names(ask("emberfall")) == ["Emberfall Legacy"]
    assert fake.asked[1][0] == 8


def test_a_long_series_with_a_book_of_that_name_is_no_match(monkeypatch):
    shelf = series(*(row(1000 + n, f"Shelf {n}", n, readers=70) for n in range(1, 60)), name="The Shelf", series_id=3)
    FakeHardcover(
        by_name=[series_hit(2, "Emberfall")],
        by_book=[book_hit("Emberfall", 3, "The Shelf", author="Ida Brand")],
        rows=[two_books(2, "Emberfall", readers=2800), shelf],
    ).install(monkeypatch)
    # More readers in all than some, but few for each book.
    assert names(ask("emberfall")) == ["Emberfall"]


# The same four books as "Emberfall" has, between others.
UNIVERSE = {
    "id": 3,
    "name": "Greater Emberfall",
    "author": {"name": "Mira Holt"},
    "book_series": [
        row(30, "Before the Fire", 1, readers=9000, series=(4, "First Fires")),
        row(31, "The First Spark", 2, readers=9000, series=(4, "First Fires")),
        *(row(n, f"Emberfall {n}", n + 2, readers=2000, series=(2, "Emberfall")) for n in (1, 2, 3)),
    ],
}
EMBERFALL = series(*(row(n, f"Emberfall {n}", n, readers=2000, series=(2, "Emberfall")) for n in (1, 2, 3, 4)))
FIRST_FIRES = {
    "id": 4,
    "name": "First Fires",
    "author": {"name": "Mira Holt"},
    "book_series": [
        row(30, "Before the Fire", 1, readers=9000, series=(4, "First Fires")),
        row(31, "The First Spark", 2, readers=9000, series=(4, "First Fires")),
    ],
}


def test_a_universe_list_that_repeats_a_series_gets_no_card(monkeypatch):
    FakeHardcover(
        by_name=[series_hit(3, "Greater Emberfall", readers=90000), series_hit(2, "Emberfall")],
        rows=[UNIVERSE, EMBERFALL],
    ).install(monkeypatch)
    assert names(ask("emberfall")) == ["Emberfall"]
    with TestClient(app) as client:
        considered = client.get("/api/search/series", params={"q": "emberfall"}).json()["considered"]
    assert {c["name"]: c["why_not"] for c in considered} == {
        "Emberfall": None,
        "Greater Emberfall": "3 of its 5 books are in better matches",
    }
    # Asked for by name, it's the one that shows.
    assert names(ask("greater emberfall")) == ["Greater Emberfall"]


def test_a_universe_that_adds_mostly_other_books_shows_last(monkeypatch):
    others = [row(300 + n, f"Ash Prequel {n}", n, readers=3000, series=(5, "Ash Prequels")) for n in range(1, 9)]
    wide = {**UNIVERSE, "name": "Emberfall Universe (Chronological)"}
    wide["book_series"] = [*others, *(row(n, f"Emberfall {n}", n + 8, readers=2000) for n in (1, 2, 3, 4))]
    again = {**wide, "id": 6, "name": "Emberfall Universe (Publication Order)"}
    FakeHardcover(
        by_name=[
            series_hit(3, wide["name"], readers=90000),
            series_hit(6, again["name"], readers=80000),
            series_hit(2, "Emberfall"),
        ],
        rows=[wide, again, EMBERFALL],
    ).install(monkeypatch)
    assert names(ask("emberfall")) == ["Emberfall", "Emberfall Universe (Chronological)"]


def test_an_authors_own_series_come_before_a_list_of_them(monkeypatch):
    FakeHardcover(
        by_book=[
            book_hit("Emberfall 1", 2, "Emberfall"),
            book_hit("Before the Fire", 4, "First Fires"),
            book_hit("Emberfall 2", 3, "Greater Emberfall"),
        ],
        rows=[UNIVERSE, EMBERFALL, FIRST_FIRES],
    ).install(monkeypatch)
    # The list has the most readers of all, because it holds both.
    assert names(ask("mira holt")) == ["First Fires", "Emberfall"]


def test_a_part_of_a_long_series_gets_no_card_of_its_own(monkeypatch):
    part = {**FIRST_FIRES, "name": "Emberfall: Hearths", "book_series": EMBERFALL["book_series"][:2]}
    FakeHardcover(
        by_book=[book_hit("Emberfall 1", 2, "Emberfall"), book_hit("Emberfall 2", 4, "Emberfall: Hearths")],
        rows=[EMBERFALL, part],
    ).install(monkeypatch)
    assert names(ask("mira holt")) == ["Emberfall"]


def test_an_author_search_shows_their_series(monkeypatch):
    FakeHardcover(
        by_book=[book_hit("The Keeper's Daughter", 7, "Lantern Coast"), book_hit("Emberfall Rising", 9, "Emberfall")],
        rows=[LANTERN, two_books(9, "Emberfall", readers=5000)],
    ).install(monkeypatch)
    assert names(ask("mira holt")) == ["Emberfall", "Lantern Coast"]


def test_three_at_most_best_first_and_no_noise(monkeypatch):
    fake = FakeHardcover(
        by_name=[
            series_hit(1, "Emberfall Tales", readers=90000),
            series_hit(2, "Emberfall", readers=50000),
            series_hit(3, "Emberfall Chronicles", readers=40000),
            series_hit(4, "Emberfall Legacy", readers=30000),
            series_hit(5, "Emberfall Scrapbook", readers=3),
            series_hit(6, "Emberfall Alone", readers=99999),
        ],
        rows=[
            two_books(1, "Emberfall Tales", readers=9000, first=100),
            two_books(2, "Emberfall", readers=5000, first=200),
            two_books(3, "Emberfall Chronicles", readers=4000, first=300),
            two_books(4, "Emberfall Legacy", readers=3000, first=400),
            two_books(5, "Emberfall Scrapbook", readers=1, first=500),
            # One book is no series to ask for.
            {"id": 6, "name": "Emberfall Alone", "author": None, "book_series": [row(600, "Alone", 1)]},
        ],
    ).install(monkeypatch)
    assert names(ask("emberfall")) == ["Emberfall", "Emberfall Tales", "Emberfall Chronicles"]
    # Two questions: the search, and the five likeliest in one go.
    assert fake.asked == ["find", [2, 6, 1, 3, 4]]

    sl.clear_cache()
    fake.by_name = [series_hit(2, "Emberfall"), series_hit(5, "Emberfall Scrapbook")]
    assert names(ask("emberfall")) == ["Emberfall"]


def test_the_same_books_under_two_names_show_once(monkeypatch):
    twin = two_books(2, "Emberfall", first=100) | {"id": 3, "name": "Emberfall Saga Books"}
    FakeHardcover(
        by_name=[series_hit(2, "Emberfall"), series_hit(3, "Emberfall Saga Books")],
        rows=[two_books(2, "Emberfall", first=100), twin],
    ).install(monkeypatch)
    assert len(ask("emberfall")) == 1


def test_no_series_and_no_hardcover_key(monkeypatch):
    fake = FakeHardcover(by_book=[book_hit("Harbor of Glass", None, None)]).install(monkeypatch)
    assert ask("harbor of glass") == []
    assert ask("מגדלור") == []
    assert fake.asked == ["find", "find"]
    monkeypatch.setattr(metadata, "_resolve_provider", lambda n: None)
    with TestClient(app) as client:
        assert client.get("/api/search/series", params={"q": "lantern"}).json()["provider"] is None
        assert client.get("/api/search/series/7").status_code == 404


# -- going easy on Hardcover ---------------------------------------------------------


def test_answers_are_kept(monkeypatch):
    fake = FakeHardcover(by_name=[series_hit(7, "Lantern Coast")], rows=[LANTERN]).install(monkeypatch)
    ask("lantern coast")
    ask("  Lantern   COAST ")
    with TestClient(app) as client:
        assert client.get("/api/search/series/7").status_code == 200
    assert fake.asked == ["find", [7]]
    ask("lantern coast mira")
    assert fake.asked == ["find", [7], "find"]


def test_a_failure_is_said_and_not_kept(monkeypatch):
    fake = FakeHardcover(by_name=[series_hit(7, "Lantern Coast")], rows=[LANTERN]).install(monkeypatch)
    fake.fail = httpx.ConnectError("down")
    with TestClient(app) as client:
        assert client.get("/api/search/series", params={"q": "lantern coast"}).status_code == 503
        assert client.get("/api/search/series/7").status_code == 503
    fake.fail = None
    assert names(ask("lantern coast")) == ["Lantern Coast"]


def test_two_at_once_ask_once(monkeypatch):
    fake = FakeHardcover(by_name=[series_hit(7, "Lantern Coast")], rows=[LANTERN]).install(monkeypatch)

    async def both():
        return await asyncio.gather(sl.search("lantern coast"), sl.search("Lantern Coast"))

    one, two = asyncio.run(both())
    assert one == two and names(one[1]) == ["Lantern Coast"]
    assert fake.asked == ["find", [7]]


def test_it_waits_for_room_and_leaves_book_searches_some(monkeypatch):
    slept = []

    async def sleep(seconds):
        slept.append(round(seconds))

    monkeypatch.setattr(hc.asyncio, "sleep", sleep)
    monkeypatch.setattr(hc.time, "monotonic", lambda: 1000.0)
    provider = hc.HardcoverProvider("t")

    def room(now, today, at=1000.0):
        slept.clear()
        hc.HardcoverProvider._left = (now, today, at)
        asyncio.run(provider._room(2))
        return slept

    assert room(9, 4000) == []
    assert room(1, 4000) == [4]  # two for this, three to spare
    assert room(1, 4000, at=990.0) == []  # they come back, one a second
    assert room(None, None) == []
    with pytest.raises(hc.HardcoverBusy):
        room(9, 499)


def test_what_hardcover_says_is_left_is_remembered(monkeypatch):
    def answer(request):
        return httpx.Response(
            200,
            json={"data": {"books": []}},
            headers={"X-RateLimit-Remaining": "4", "X-RateLimit-Daily-Remaining": "4711"},
        )

    real = httpx.AsyncClient
    monkeypatch.setattr(hc.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(answer), **kw))
    asyncio.run(hc.HardcoverProvider("t").get("1"))
    assert hc.HardcoverProvider._left[:2] == (4.0, 4711.0)
