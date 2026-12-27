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
Bindarr finds and downloads ebooks, audiobooks, comics and magazines, the way Radarr and Sonarr
do for movies and TV. One book can want more than one format at once (the ebook and the
audiobook of the same title), and each format is grabbed and imported on its own.

This API is for other apps: request apps like Requestarr, reading apps like Bookend, dashboards
and scripts. An app can:

- search for books, authors, series and comics, and see which are already in the library,
- add a book in one or more formats, change what it wants, or remove it,
- follow authors and series, and refresh them,
- see the wanted list and start a search,
- follow downloads, history and the release calendar,
- read Bindarr's reading lists.

## Signing calls

Bindarr starts with no key, and every call is open. Once an admin makes a key, every call
needs it.

1. In Bindarr, open Settings, Security, and under API key press Generate API key, then Copy.
2. Send it on every call in the `X-Api-Key` header. Tools that can't set headers may add
   `?api_key=` to the address instead.

`GET /api/system/status` never needs a key, for health checks. Regenerating the key in Settings
stops the old one at once.

## Formats

The four library routes (`/api/ebooks`, `/api/audiobooks`, `/api/comics`, `/api/magazines`)
are views of the same books. A book that wants the ebook and the audiobook shows in both, with
the same id, and `PATCH` on either changes the same book. Each book has four flags,
`want_ebook`, `want_audiobook`, `want_comic` and `want_magazine`, and a `status` Bindarr works
out from them (wanted, downloading, downloaded).

## Errors

Errors come back as JSON with a `detail` message:

```json
{"detail": "Prowlarr isn't set up. Add it in Settings, Connections."}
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
OPEN = {("GET", "/api/system/status")}

TAG_WORDS = {
    "system": "Is Bindarr up, and can it reach its services.",
    "search": "Look books, authors and series up in the metadata sources, with the library's copy of each.",
    "books": "One book, whatever its formats.",
    "ebooks": "The ebook view of the library.",
    "audiobooks": "The audiobook view of the library.",
    "comics": "The comic view of the library. Each issue is one book.",
    "magazines": "The magazine view of the library. Each issue is one book.",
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
}


def _library_words() -> dict[tuple[str, str], tuple[str, str]]:
    words: dict[tuple[str, str], tuple[str, str]] = {}
    for route, kind in _FORMATS.items():
        base = f"/api/{route}"
        words |= {
            ("GET", base): (
                f"List books that want the {kind}",
                f"Every book that wants the {kind} format, with its status, cover and editions.",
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
                f"Change a {kind}",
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
                f"Search releases for a {kind}",
                f"Ask Prowlarr for releases of this book in the {kind} format, scored against the "
                "quality profile, best first. Needs Prowlarr.",
            ),
            ("POST", f"{base}/{{book_id}}/grab"): (
                f"Grab a {kind} release",
                "Send one release from the releases list to the download client. Needs a download client.",
            ),
        }
    return words


PUBLIC: dict[tuple[str, str], tuple[str, str]] = {
    ("GET", "/api/system/status"): (
        "Status",
        "The app name and version. Never needs a key; use it for health checks.",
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
        "the library already has it.",
    ),
    ("GET", "/api/search/lookup"): (
        "Look one book up",
        "One book by its `provider` and `foreign_id`, with the library's copy of it if there is one.",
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
        "Monitored books still missing a format they want. Filter by format and status; paged.",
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
} | _library_words()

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
