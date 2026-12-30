# Third-party code and licenses

Bindarr itself is GPL-3.0-or-later ([LICENSE](LICENSE)). It is built on the work of others under
their own licenses, all compatible with the GPL. Nothing third-party is copied into this
repository; the logo and icons are Bindarr's own, and no fonts are bundled (the UI uses the
system's fonts).

## Built into the web UI

The UI's build (`frontend/package.json`, exact versions in `package-lock.json`) bundles React,
React DOM, React Router and their helpers (scheduler, cookie-es, @remix-run/route-pattern), all
MIT. Its icons come from Lucide (`lucide-react` 1.96.0, ISC); each icon is imported on its own,
so only the icons Bindarr uses are in the build. The built stylesheet includes Tailwind CSS's base styles ("preflight", MIT). The tools that
only build and test it (Vite, the rest of Tailwind CSS, Vitest, ESLint and their dependencies)
aren't part of what's shipped.

## Installed into the Docker image

The server's Python packages (`backend/pyproject.toml`) and what they bring along:

| Package | License |
| --- | --- |
| FastAPI, Pydantic, pydantic-core, pydantic-settings, SQLAlchemy, anyio, h11, PyYAML, watchfiles, httptools, typing-inspection, annotated-types, annotated-doc, greenlet | MIT |
| Starlette, uvicorn, httpx, httpcore, websockets, click, idna, python-dotenv | BSD-3-Clause |
| python-multipart, opentelemetry-api | Apache-2.0 |
| uvloop (Linux only) | MIT or Apache-2.0 |
| certifi | MPL-2.0 |
| typing_extensions | PSF-2.0 |

The image is built on the official `python:3.15-slim` image (Debian and Python, under their own
licenses); `node:26-alpine` is used only to build the UI and isn't in the final image.

## Fetched while running

Book details and covers from Google Books, Open Library, Hardcover and ComicVine are looked up
with your own keys where needed and kept in your server's database. None of it is part of this
repository or the image.
