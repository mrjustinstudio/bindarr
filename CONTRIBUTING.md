# Contributing

Thanks for helping. Bindarr is a small project, so a short note first saves everyone time.

## Before you start

- **Bugs**: open an issue with the bug form: what you did, what you saw, your Bindarr version
  and which download client and indexer setup you use.
- **Ideas**: open an issue with the idea form before writing code, so we can agree it fits.
  [BACKLOG.md](BACKLOG.md) lists ideas already parked.
- **Security problems**: report them privately (the Security tab's **Report a vulnerability**, or email), don't open an issue. See [SECURITY.md](SECURITY.md).

## Working on the code

The server is Python (FastAPI, SQLAlchemy, SQLite) in `backend/`; the web UI is React (Vite,
Tailwind) in `frontend/`. You need Python 3.11 or newer and a current Node.

The rules the code keeps:

- **One book row for every format.** A `Book` has `want_ebook`, `want_audiobook`, `want_comic`
  and `want_magazine` flags and one `Edition` per format it has. The four library tabs are views
  of the same table.
- **Status is derived.** `services/book_status.recompute()` rebuilds `Book.status` from grabs and
  editions; call it after changing either, in the same transaction.
- **Pluggable layers.** Metadata providers (`metadata/`), indexers (`indexers/`), download
  clients (`download/`) and notification channels (`notifications/`) each have a small interface
  and a registry, and read their settings with `<Class>.from_config()`. Bindarr must keep
  working when any of them isn't set up: say "set it up in Settings", or skip to the next one.
- **Background loops** (`main.py` starts them) read their interval on every tick, so changes in
  Settings apply without a restart.
- **Schema changes**: a new nullable column is added to existing databases on start
  (`db._add_missing_columns`). Renames and NOT NULL columns need their own step.

```sh
cd backend && pip install -e '.[dev]'
BINDARR_DEV_MODE=1 BINDARR_DATA_DIR=./dev-data bindarr
cd frontend && npm ci && npm run dev
```

- `npm run dev` serves the UI on http://localhost:5173 and sends `/api` to a Bindarr on port 8000.
  `BINDARR_DEV_MODE=1` lets that origin in without signing in; never set it anywhere else.
- The tests never reach a real service: every HTTP call is faked. Keep it that way.
- The tests share one SQLite database, so run one `pytest` at a time.

## Before you send a pull request

Run the same checks as CI:

```sh
cd backend
ruff check bindarr tests
pytest

cd ../frontend
npm run lint
npm audit --omit=dev --audit-level=high
npm test
npm run build
```

- Add tests for what you change, and always for anything about sign-in, keys, seeding or
  deleting files.
- If you change a route that `docs/openapi.json` describes, run `python scripts/export_openapi.py`
  from `backend/`.
- Keep the words on screen plain and short, like the rest of the app.
- Add a line under `## [Unreleased]` in [CHANGELOG.md](CHANGELOG.md).
- Never put your own server addresses, keys, tracker names or library titles in the code, tests
  or screenshots. Settings belong in `.env`, which git ignores; screenshots come from a fresh
  instance with made-up books.

How a version is tagged and released: [docs/RELEASING.md](docs/RELEASING.md).

## License

Bindarr is GPL-3.0-or-later. By sending a change you agree it's released under the same license.
