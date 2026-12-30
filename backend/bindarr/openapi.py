"""The public API description, docs/openapi.json, for the API Docs page on
bindarr.app.

Only what another app would call is in it: searching, adding and following
books, the wanted list, downloads, history, the calendar and reading lists
(what Requestarr, Bookend and scripts use). Settings, maintenance, logs and
the routes only the web page uses change along with the web page and aren't
listed.

Every listed operation gets its summary and description from PUBLIC here,
not from the route's docstring (those are written for developers).
scripts/export_openapi.py writes the file, and tests/test_openapi.py fails
when it's out of date or a public route has no words here.
"""

from __future__ import annotations

import json

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi

from . import __version__

SUMMARY = "Search, add and follow books, and see what Bindarr is downloading."

DESCRIPTION = """\
Bindarr finds and downloads ebooks, audiobooks, comics, manga and magazines, the way Radarr and Sonarr
do for movies and TV. One book can want more than one format at once (the ebook and the
audiobook of the same title), and each format is grabbed and imported on its own.

This API is for other apps: request apps like Requestarr, reading apps like Bookend, dashboards
and scripts. An app can:

- search for books, authors, series and comics, and see which are already in the library,
- add a book in one or more formats, change what it wants, or remove it,
- follow authors and series, and refresh them,
- add a manga (from AniList) and want its volumes, or a magazine and want its issues,
- see the wanted list and start a search,
- follow downloads, history and the release calendar,
- read Bindarr's reading lists.

## Signing calls

Bindarr starts with no key, and every call is open. Once an admin makes a key, every call
needs it.

1. In Bindarr, open Settings, Security, and under API key press Generate API key, then Copy.
2. Send it on every call in the `X-Api-Key` header. Tools that can't set headers may add
   `?api_key=` to the address instead.

`GET /api/health` and `GET /api/system/status` never need a key, for health checks. Regenerating the key in Settings
stops the old one at once.

## Formats

The five library routes (`/api/ebooks`, `/api/audiobooks`, `/api/comics`, `/api/manga`,
`/api/magazines`) are views of the same books. A book that wants the ebook and the audiobook
shows in both, with the same id, and `PATCH` on either changes the same book. Each book has five
flags, `want_ebook`, `want_audiobook`, `want_comic`, `want_manga` and `want_magazine`, and a
`status` Bindarr works out from them (wanted, downloading, downloaded).

A manga is a series whose volumes (and, if asked, chapters not in a volume yet) are each one
book: find it with `GET /api/manga/lookup`, add it with `POST /api/manga/series`. A magazine is
a title whose dated issues are each one book: add it with `POST /api/magazines/titles`, and
want one issue with `POST /api/magazines/titles/{title_id}/issues`.

## Errors

Errors come back as JSON with a `detail` message:

```json
{"detail": "Prowlarr isn't set up. Add it in Settings > Indexers."}
```

- `401`: the key is missing or wrong.
- `404`: no such book, author, series or list.
- `400`: a needed service (Prowlarr, the download client, ComicVine) isn't set up, or the
  request doesn't make sense.
- `422`: a field is missing or has the wrong type; `detail` lists which.
- `502`: a service Bindarr asked (a metadata site, Prowlarr) failed.
"""

SERVERS = [
    {
        "url": "{address}",
        "description": "Your Bindarr",
        "variables": {
            "address": {
                "default": "http://localhost:8000",
                "description": "Your Bindarr's address, without /api at the end.",
            }
        },
    }
]

SECURITY_SCHEMES = {
    "ApiKey": {
        "type": "apiKey",
        "in": "header",
        "name": "X-Api-Key",
        "description": "The key from Settings, Security, API key. Only needed once a key has been made.",
    },
    "ApiKeyQuery": {
        "type": "apiKey",
        "in": "query",
        "name": "api_key",
        "description": "The same key in the address, for tools that can't set headers.",
    },
}
SIGNED = [{"ApiKey": []}, {"ApiKeyQuery": []}]
OPEN = {("GET", "/api/system/status"), ("GET", "/api/health")}

TAG_WORDS = {
    "system": "Is Bindarr up, and can it reach its services.",
    "search": "Look books, authors and series up in the metadata sources, with the library's copy of each.",
    "books": "One book, whatever its formats.",
    "ebooks": "The ebook view of the library.",
    "audiobooks": "The audiobook view of the library.",
    "comics": "The comic view of the library. Each issue is one book.",
    "magazines": "Magazine titles and their issues. Each issue is one book.",
    "manga": "Manga from AniList. Each volume (or chapter) is one book.",
    "comicvine": "Comic runs, issues, story arcs and creators from ComicVine (needs a ComicVine key in Bindarr).",
    "authors": "Authors in the library. A monitored author's new books are added by themselves.",
    "series": "Series in the library. A monitored series' new books are added by themselves.",
    "wanted": "Books still missing a format they want.",
    "queue": "Downloads Bindarr has sent to the download client.",
    "history": "Every grab and import, newest first.",
    "calendar": "Books by publication date.",
    "import-lists": "Reading lists Bindarr follows (Goodreads, Open Library, Hardcover, CSV exports).",
}

_FORMATS = {
    "ebooks": "ebook",
    "audiobooks": "audiobook",
    "comics": "comic",
    "magazines": "magazine",
    "manga": "manga",
}


def _library_words() -> dict[tuple[str, str], tuple[str, str]]:
    words: dict[tuple[str, str], tuple[str, str]] = {}
    for route, kind in _FORMATS.items():
        base = f"/api/{route}"
        a_kind = ("an " if kind[0] in "aeiou" else "a ") + kind  # an ebook, a comic
        words |= {
            ("GET", base): (
                f"List books that want the {kind}",
                f"Every book that wants the {kind} format, with its status, cover and editions. "
                "For a long library ask one page at a time: `limit` (1 to 500) and `offset`, with "
                "`sort` (`title`, `author`, `status`, `added`) and `dir` (`asc`, `desc`). `q` keeps "
                "titles or authors containing it; `monitored`, `has_files` and `missing_files` "
                "(true) narrow it. `X-Total-Count` is every book of this format, `X-Filtered-Count` "
                "the ones the filter keeps. Without `limit` the whole list comes back.",
            ),
            ("GET", f"{base}/ids"): (
                f"Ids of the {kind} books a filter keeps",
                "The same filter as the list (`q`, `monitored`, `has_files`, `missing_files`), "
                "answered with ids only, for acting on every match rather than one page.",
            ),
            ("POST", base): (
                f"Add a book as a wanted {kind}",
                f"Add a book from a search result (`provider` and `foreign_id` from `GET /api/search`) "
                f"wanting the {kind}. It is monitored, and the next auto-grab sweep looks for it. "
                "Adding a book that is already in the library adds the format to it instead of a "
                "second copy.",
            ),
            ("GET", f"{base}/{{book_id}}"): (
                f"Get one {kind}",
                "One book, with its editions (the files Bindarr has) and active downloads.",
            ),
            ("PATCH", f"{base}/{{book_id}}"): (
                f"Change {a_kind}",
                "Change what a book wants or whether it is monitored, for example "
                '`{"want_audiobook": true}` to want the audiobook too. Only the fields sent change.',
            ),
            ("DELETE", f"{base}/{{book_id}}"): (
                f"Stop wanting the {kind}",
                f"The book stops wanting the {kind}. If it then wants no format and has no files, "
                "it is removed from Bindarr (and a reading list won't add it again). Files on disk "
                "are never deleted here.",
            ),
            ("GET", f"{base}/{{book_id}}/releases"): (
                f"Search releases for {a_kind}",
                f"Ask Prowlarr for releases of this book in the {kind} format, scored against the "
                "quality profile, best first. Needs Prowlarr.",
            ),
            ("POST", f"{base}/{{book_id}}/grab"): (
                f"Grab {a_kind} release",
                "Send one release from the releases list to the download client. Needs a download client.",
            ),
        }
    return words


PUBLIC: dict[tuple[str, str], tuple[str, str]] = {
    ("GET", "/api/library-folders"): (
        "Library folders",
        "The folders books are kept in: `folders` is a list of `{id, name, online}`; with an "
        "admin's key each also has `path`, `read_only`, `free_bytes`, `total_bytes` and "
        "`default_for` (the kinds that go there), plus `defaults` (kind to folder id). To choose "
        "where a new book's files go, send `library_folder_id` with the add call; an unknown or "
        "read-only folder is answered 400.",
    ),
    ("GET", "/api/system/status"): (
        "Status",
        "The app name and version. Never needs a key; use it for health checks.",
    ),
    ("GET", "/api/health"): (
        "Health check",
        "Only `{\"status\": \"ok\"}` or `\"fail\"` (HTTP 503) and the version, for uptime "
        "monitors and container health checks. Never needs a key. Fails when the database can't "
        "be written, the library disk is nearly full, or the database is from a newer build.",
    ),
    ("GET", "/api/system/health"): (
        "Health",
        "Whether Bindarr can reach Prowlarr and the download client, write its database, and has "
        "free disk space in the library.",
    ),
    ("GET", "/api/search"): (
        "Search for books",
        "Search the metadata sources for a book by title, author or ISBN. `format` picks the "
        "sources (comics ask ComicVine first). With `with_library=true` each result says whether "
        "the library already has it. Every result has `adult`: for manga, AniList's mark (true for "
        "adult titles, false when AniList says not, null when it didn't say); null for books.",
    ),
    ("GET", "/api/search/lookup"): (
        "Look one book up",
        "One book by its `provider` and `foreign_id`, with the library's copy of it if there is one. "
        "`candidate.adult` is as in `GET /api/search`.",
    ),
    ("POST", "/api/search/match"): (
        "Find the library's copy of many books",
        "Send up to 100 books (title, author, ISBN or provider id); get back, in the same order, "
        "the library's copy of each, or null.",
    ),
    ("GET", "/api/search/author"): (
        "An author's books",
        "Every book by one author from the metadata sources, each marked with the library's copy, "
        "for an author page in a request app.",
    ),
    ("GET", "/api/search/series"): (
        "Find series",
        "The series a search is about, at most three, best match first.",
    ),
    ("GET", "/api/search/series/{series_id}"): (
        "One series",
        "One series by its id from `GET /api/search/series`, with its books in order and the "
        "library's copy of each.",
    ),
    ("GET", "/api/covers"): (
        "A cover, through Bindarr",
        "The picture at `url` (a book's `cover_url`), fetched by Bindarr so the viewer's browser "
        "never visits the metadata site. Only http and https on their usual ports, only from the "
        "public internet (every redirect checked too, at most 3), only JPEG, PNG, WebP, GIF or AVIF "
        "judged by its bytes, at most 10 MB. 400 when Bindarr won't fetch the address, 502 when no "
        "picture came; both say only \"No picture.\"",
    ),
    ("GET", "/api/books/{book_id}"): (
        "Get a book",
        "One book with every format it wants and has.",
    ),
    ("GET", "/api/books/{book_id}/files"): (
        "A book's files",
        "The copies Bindarr has of a book, one per format, with their paths and sizes.",
    ),
    ("POST", "/api/books/{book_id}/search-again"): (
        "Report a bad copy and search again",
        "For when someone reports a copy as bad: the release it came from is blocklisted, the "
        "file is deleted (to the recycle bin when one is set), the format stays wanted, and "
        "Bindarr searches for another copy right after answering.",
    ),
    ("GET", "/api/authors"): (
        "List authors",
        "Every author in the library, with how many books they have and whether they're monitored.",
    ),
    ("GET", "/api/authors/{author_id}"): ("Get an author", "One author."),
    ("GET", "/api/authors/{author_id}/books"): (
        "An author's books in the library",
        "The author's books in the library, with formats and status.",
    ),
    ("POST", "/api/authors/{author_id}/refresh"): (
        "Refresh an author",
        "Check the metadata sources for the author's books now, and add new ones as wanted if the "
        "author is monitored.",
    ),
    ("GET", "/api/series"): (
        "List series",
        "Every series in the library, with how many books it has and whether it's monitored.",
    ),
    ("GET", "/api/series/{series_id}"): ("Get a series", "One series."),
    ("GET", "/api/series/{series_id}/books"): (
        "A series' books",
        "The series' books in the library, in series order.",
    ),
    ("POST", "/api/series/{series_id}/refresh"): (
        "Refresh a series",
        "Look for the series' books now, and add the missing ones as wanted if it's monitored.",
    ),
    ("GET", "/api/comicvine/search"): (
        "Search comic runs",
        "Search ComicVine for comic runs (volumes). Needs a ComicVine key in Bindarr.",
    ),
    ("GET", "/api/comicvine/volume/{volume_id}"): (
        "A comic run",
        "One run with its issues, each marked with the library's copy.",
    ),
    ("GET", "/api/comicvine/issue/{issue_id}"): ("A comic issue", "One issue, with the library's copy."),
    ("GET", "/api/comicvine/arc/{arc_id}"): (
        "A story arc",
        "One story arc with its issues in reading order, each marked with the library's copy.",
    ),
    ("GET", "/api/comicvine/person/{person_id}"): (
        "A comic creator",
        "One writer or artist, with the runs they worked on.",
    ),
    ("POST", "/api/comicvine/want"): (
        "Want a run, arc or issue",
        "Want a whole run (and follow it for new issues), a story arc's issues, or one issue. "
        "`target` is ComicVine's own id: `4050-<id>` for a run, `4045-<id>` for a story arc, "
        "`4000-<id>` for an issue.",
    ),
    ("POST", "/api/comicvine/progress"): (
        "How far along a comic is",
        "For a series or a list of books: how many issues there are, how many are wanted, "
        "downloading and in the library.",
    ),
    ("GET", "/api/wanted"): (
        "The wanted list",
        "Monitored books still missing a format they want. Filter by format and status; `q` "
        "keeps titles or authors containing it. One page at a time with `limit` (1 to 500) and "
        "`offset`; `X-Total-Count` and `X-Filtered-Count` (after `q`) say how many there are.",
    ),
    ("GET", "/api/wanted/counts"): (
        "Wanted, per format",
        "How many wanted books still lack each format (`ebook`, `audiobook`, `comic`, "
        "`magazine`, `manga`), for the same format and status filter as the wanted list.",
    ),
    ("POST", "/api/wanted/bulk/search"): (
        "Search now",
        "Run the auto-grab for these books now instead of waiting for the next sweep. With "
        "`background=true` the call returns at once.",
    ),
    ("GET", "/api/queue"): (
        "List downloads",
        "Grabs Bindarr has made, newest first, with their status (grabbed, importing, imported, "
        "failed). Filter by status.",
    ),
    ("GET", "/api/queue/active"): (
        "Downloads in progress",
        "Downloads still in the download client, with progress, speed and time left.",
    ),
    ("GET", "/api/history"): (
        "History",
        "Every grab and import, newest first, with the release, indexer and outcome. Paged.",
    ),
    ("GET", "/api/calendar"): (
        "Release calendar",
        "Books with a publication date between `from` and `to` (YYYY-MM-DD).",
    ),
    ("GET", "/api/calendar/feed.ics"): (
        "Calendar feed",
        "The same dates as an iCalendar feed, for a calendar app to subscribe to.",
    ),
    ("GET", "/api/import-lists"): (
        "List reading lists",
        "The reading lists Bindarr follows, with their kind, shelf, formats and last check.",
    ),
    ("GET", "/api/import-lists/{list_id}/items"): (
        "A reading list's books",
        "The books on one reading list and what happened to each: added, already in the library, "
        "waiting, not found, or skipped because it was deleted.",
    ),
} | _library_words() | {
    ("POST", "/api/manga"): (
        "Add a manga from a search result",
        "The same as `POST /api/manga/series`: a manga search result adds the whole manga.",
    ),
    ("GET", "/api/manga/lookup"): (
        "Look a manga up",
        "Search AniList for a manga by name (no key needed). Each result has `library`: the "
        "Bindarr manga it already is (`series_id`, how many volumes are wanted and here), or null. "
        "Light novels aren't listed; they are ebooks. Each result has `adult`: true when AniList "
        "marks it adult, false when AniList says not, null when it didn't say, never guessed. A "
        "request app that leaves adult titles out shows only `false`.",
    ),
    ("GET", "/api/manga/series"): (
        "List manga",
        "Every manga in Bindarr, with how many volumes and chapters are listed, wanted and here.",
    ),
    ("POST", "/api/manga/series"): (
        "Add a manga",
        "Add a manga from a lookup result (send the result back, with `provider` `anilist`). "
        "`monitor` says which volumes to want: `all`, `future` (only ones that come out from now "
        "on) or `none`. `include_chapters` also wants chapters not in a volume yet. Its volumes are "
        "listed from AniList and MangaDex, and the next auto-grab sweep looks for the wanted ones. "
        "Adding a manga that is already here returns it.",
    ),
    ("GET", "/api/manga/series/{series_id}"): (
        "Get one manga",
        "One manga with its volumes and chapters (`items`), each a book.",
    ),
    ("PATCH", "/api/manga/series/{series_id}"): (
        "Change a manga",
        "`monitor_new` (`all` or `none`) says whether new volumes are wanted; `include_chapters` "
        "and `monitored` (look for new volumes at all) can be changed too.",
    ),
    ("POST", "/api/manga/series/{series_id}/refresh"): (
        "Refresh a manga",
        "List the volumes (and chapters) AniList and MangaDex know that aren't listed yet.",
    ),
    ("POST", "/api/manga/series/{series_id}/volumes"): (
        "List volumes by hand",
        "List volumes 1 to `up_to`, for a manga neither AniList nor MangaDex counts yet.",
    ),
    ("POST", "/api/manga/series/{series_id}/search"): (
        "Search for a manga's volumes",
        "Search now for every wanted volume that isn't here. Needs Prowlarr and a download client.",
    ),
    ("DELETE", "/api/manga/series/{series_id}"): (
        "Remove a manga",
        "Volumes with a file stay in the library; the others are removed. Files are never deleted.",
    ),
    ("GET", "/api/magazines/titles"): (
        "List magazines",
        "Every magazine title, with its issue counts and newest issue.",
    ),
    ("POST", "/api/magazines/titles"): (
        "Add a magazine",
        "Add a magazine by name. `monitor_new` `all` wants every issue from today on; `none` only "
        "lists the issues found. Issues are found by searching Prowlarr for the name and reading "
        "the date in each release (\"Wired - January 2027\"), right away with `search_now` and "
        "again on each discovery sweep. Older issues found are listed unwanted.",
    ),
    ("GET", "/api/magazines/titles/{title_id}"): (
        "Get one magazine",
        "One magazine with its issues (`items`), newest first.",
    ),
    ("PATCH", "/api/magazines/titles/{title_id}"): (
        "Change a magazine",
        "Change its name, cover, `monitor_new` (`all` or `none`), or `monitored` (look for issues at all).",
    ),
    ("POST", "/api/magazines/titles/{title_id}/refresh"): (
        "Look for a magazine's issues",
        "Search Prowlarr for the magazine now and list the issues found. Needs Prowlarr.",
    ),
    ("POST", "/api/magazines/titles/{title_id}/issues"): (
        "Want one issue",
        "Want the issue of a date: `2027-01` for a monthly, `2027-01-03` for a weekly. It is listed "
        "if it wasn't.",
    ),
    ("POST", "/api/magazines/titles/{title_id}/search"): (
        "Search for a magazine's issues",
        "Search now for every wanted issue that isn't here. Needs Prowlarr and a download client.",
    ),
    ("DELETE", "/api/magazines/titles/{title_id}"): (
        "Remove a magazine",
        "Issues with a file stay in the library; the others are removed. Files are never deleted.",
    ),
}

PUBLIC_PATHS = frozenset(path for _method, path in PUBLIC)


def build_spec(app: FastAPI | None = None) -> dict:
    """The OpenAPI description of the public routes.

    FastAPI describes every route first; then only the operations in
    PUBLIC are kept, with their own words, the schemas they use and the
    key both ways it can be sent."""
    if app is None:
        from .main import app as main_app

        app = main_app
    full = get_openapi(
        title="Bindarr API",
        version=__version__,
        summary=SUMMARY,
        description=DESCRIPTION,
        routes=app.routes,
        servers=SERVERS,
    )
    paths: dict[str, dict] = {}
    tags_used: list[str] = []
    for path, ops in full.get("paths", {}).items():
        for method, op in ops.items():
            key = (method.upper(), path)
            if key not in PUBLIC:
                continue
            summary, description = PUBLIC[key]
            op = dict(op, summary=summary, description=description)
            if key not in OPEN:
                op["security"] = SIGNED
                op.setdefault("responses", {})["401"] = {
                    "description": "The key is missing or wrong.",
                    "content": {"application/json": {"example": {"detail": "Invalid or missing API key"}}},
                }
            for tag in op.get("tags", []):
                if tag not in tags_used:
                    tags_used.append(tag)
            paths.setdefault(path, {})[method] = op
    spec = full | {"paths": paths}
    spec["tags"] = [{"name": t, "description": TAG_WORDS.get(t, "")} for t in tags_used]
    schemas = full.get("components", {}).get("schemas", {})
    used = _schema_refs(paths)
    todo = list(used)
    while todo:
        for name in _schema_refs(schemas.get(todo.pop(), {})) - used:
            used.add(name)
            todo.append(name)
    kept = {}
    for name in sorted(used):
        schema = dict(schemas[name])
        # A model's docstring is written for developers; field words stay.
        schema.pop("description", None)
        kept[name] = schema
    spec["components"] = {"schemas": kept, "securitySchemes": SECURITY_SCHEMES}
    return spec


def _schema_refs(node: object) -> set[str]:
    """The names of the component schemas that ``node`` points to."""
    found: set[str] = set()
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/components/schemas/"):
            found.add(ref.rsplit("/", 1)[1])
        for value in node.values():
            found |= _schema_refs(value)
    elif isinstance(node, list):
        for value in node:
            found |= _schema_refs(value)
    return found


def dump(spec: dict) -> str:
    return json.dumps(spec, indent=2, ensure_ascii=False) + "\n"
