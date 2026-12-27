# Bindarr

An *arr-style manager for ebooks, audiobooks, comics and magazines, in the spirit of Sonarr
and Radarr. Tell it which authors, series and books you want; it finds releases through
Prowlarr, sends them to your download client, and files the results into a tidy library.

What sets it apart: **one book can want several formats at once.** Ask for the ebook and the
audiobook of the same title and Bindarr grabs and imports each on its own, on one book, with
nothing to keep in sync.

> **Beta.** 0.7.0 is the first public version. It has run every day on one home server for
> months, but many integrations (see [Help](#help)) have only been tested against fakes so
> far. Reports are very welcome.

![Bindarr's ebook library: a grid of book covers with format badges](docs/screenshot.jpg)

## Features

- **Ebooks, audiobooks, comics and magazines**, end to end: search, add, monitor, find new
  books, grab, import and notify.
- **Authors and series** that add their new books by themselves; comic series follow
  ComicVine volumes issue by issue.
- **Metadata** from Google Books, Open Library, Hardcover and ComicVine.
- **Quality profiles** per format: format order, size limits and an upgrade cutoff.
- **Eleven download clients**: qBittorrent, Deluge, Transmission, rTorrent/ruTorrent, Flood,
  aria2, Synology Download Station, SABnzbd, NZBGet, and torrent and Usenet blackhole folders.
- **Seeding rules** (qBittorrent): private trackers, as Prowlarr marks them, seed with no limit
  and are never removed; public torrents stop at a goal you set.
- **Imports that hardlink** into one folder per book, upgrades replaced in place, and a
  recycle bin. Kavita and Audiobookshelf rescan after each import.
- **Reading lists** from Goodreads, Hardcover, Open Library, RSS/Atom feeds, JSON, CSV or
  another Bindarr.
- **Twenty notification channels**: Discord, Slack, email, ntfy, Pushover, Telegram, Gotify,
  Apprise, Signal, a custom script and more, each with a Test button.
- Wanted, Calendar (with an iCal feed), History, Activity, manual import, a dashboard and logs.
- An [API](docs/openapi.json) for request apps, with an API key.

## Install with Docker

Bindarr publishes a multi-arch image (`linux/amd64` and `linux/arm64`) to
`ghcr.io/mrjustinstudio/bindarr`. With Docker Compose:

```yaml
services:
  bindarr:
    image: ghcr.io/mrjustinstudio/bindarr:latest
    container_name: bindarr
    ports:
      - "8000:8000"
    volumes:
      - ./data:/data
      # - /path/to/books:/library   # optional separate library
    environment:
      PUID: "1000"   # the user and group Bindarr runs as
      PGID: "1000"
      # BINDARR_LIBRARY_DIR: /library
    restart: unless-stopped
```

```sh
docker compose up -d
```

Or with `docker run`:

```sh
docker run -d --name bindarr -p 8000:8000 \
  -e PUID=1000 -e PGID=1000 \
  -v /path/to/bindarr-data:/data \
  --restart unless-stopped \
  ghcr.io/mrjustinstudio/bindarr:latest
```

Then open `http://<host>:8000`:

1. Create your admin account (a username and a password of at least 8 characters). Nothing
   else works until this is done. Until then anyone who reaches the page can create it, so do
   this before you open the port to other networks.
2. In **Settings → Connections**, add Prowlarr (URL and API key) and your download client.
3. Add an author, a series or a book from one of the library tabs.

**PUID and PGID.** Bindarr doesn't run as root. Set `PUID`/`PGID` to the user that owns your
library, ideally the same user your download client runs as: then imports can hardlink the
downloaded files instead of copying them. On start, Bindarr hands `/data` to that user (once,
when something in it isn't theirs). A separate `/library` mount is never changed, only
checked. `PUID=0` keeps running as root.

The download client's folder must look the same to Bindarr as to the client: mount it at the
same path in both containers.

### Other ways to install

- **Synology:** step by step in [docs/INSTALL-SYNOLOGY.md](docs/INSTALL-SYNOLOGY.md).
- **Unraid:** the template is [unraid-template.xml](unraid-template.xml) (also attached to
  each release); drop it in `/boot/config/plugins/dockerMan/templates-user/`.
- **Helm** (k3s, Kubernetes, TrueNAS SCALE): chart in [deploy/helm/bindarr/](deploy/helm/bindarr/),
  published at `https://mrjustinstudio.github.io/bindarr`. Single replica (SQLite).
  ```sh
  helm repo add bindarr https://mrjustinstudio.github.io/bindarr
  helm install bindarr bindarr/bindarr --namespace bindarr --create-namespace
  ```
- **CasaOS and Umbrel:** manifests in [packaging/](packaging/).
- **Homebrew** (macOS, Linux): `brew tap mrjustinstudio/tap && brew install bindarr`, then
  `brew services start bindarr`.
- **Python** (advanced): each release attaches an sdist.
  `pipx install ./bindarr-0.7.0.tar.gz`, then `BINDARR_DATA_DIR=/var/lib/bindarr bindarr`.

## Configuration

Most settings live in the web UI (**Settings**), which overrides environment variables. The
environment is for the container and for bootstrapping:

| Variable | Default | What it does |
|---|---|---|
| `PUID` / `PGID` | `1000` / `1000` | User and group the container runs Bindarr as. `0` = root. |
| `UMASK` | `022` | Permissions of new files. |
| `BINDARR_DATA_DIR` | `/data` (Docker), `./data` | Database, logs, backups; the library nests here unless set below. |
| `BINDARR_LIBRARY_DIR` | _(unset)_ | A separate library folder, e.g. on another share. |
| `BINDARR_HOST` / `BINDARR_PORT` | `0.0.0.0` / `8000` | Where the server listens. |
| `BINDARR_TRUSTED_PROXIES` | `127.0.0.1` | Reverse proxies whose `X-Forwarded-*` headers are believed (comma-separated, or `*`). Behind Docker's bridge this is usually `172.17.0.1`. |
| `BINDARR_FRAME_ANCESTORS` | `'self'` | Sites allowed to show Bindarr in a frame (CSP `frame-ancestors`), for dashboards such as Organizr or Homarr: e.g. `'self' https://home.example`. |
| `BINDARR_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING` or `ERROR`. |
| `BINDARR_DOWNLOAD_CLIENT` | _(unset)_ | Which client to use; unset = the first one set up. |
| `BINDARR_PROWLARR_URL`, `BINDARR_PROWLARR_API_KEY`, `BINDARR_QBITTORRENT_*`, `BINDARR_*_API_KEY` | _(unset)_ | Optional bootstrap values; easier to set in Settings. |

### Sign-in and the API key

- **Sign-in is on from the first run.** You can change the password, or turn sign-in off if
  Bindarr only runs on a network you trust, in **Settings → Security**.
- **Forgot the password?** Run `bindarr reset-auth` (in Docker:
  `docker exec bindarr bindarr reset-auth`), restart, and create a new account on the first
  page.
- **Changing the password signs out every other browser**, so it also ends a session someone
  else may have.
- **Other apps** (request apps, scripts) use an API key: **Settings → Security → Generate API
  key**, then send it as `X-Api-Key: <key>` or `?api_key=<key>`. The key is never written into
  the web page while sign-in is on. With sign-in off, the page carries the key, so a key alone
  doesn't keep people out of the web UI.
- `/api/system/status` stays open for health checks. The API docs (`/docs`, `/openapi.json`)
  need sign-in when it's on.
- Keys and passwords saved in Settings are write-only: the API never sends them back.

### Command line

```sh
bindarr                                  # start the server
bindarr backup                           # snapshot the database to <data>/backups/
bindarr backup --out /backups/today.db   # snapshot to a path
bindarr restore /backups/today.db        # load a snapshot on the next start
bindarr reset-auth                       # clear the sign-in; the first page asks for a new account
```

Backups use SQLite's online backup, so they're safe while Bindarr runs. Bindarr also takes a
daily snapshot by itself (Settings → Maintenance).

## Help

- **Questions and bugs:** [GitHub issues](https://github.com/mrjustinstudio/bindarr/issues).
  Please include the version (bottom of the sidebar) and what the Logs page shows.
- **Security problems:** please don't open an issue; see [SECURITY.md](SECURITY.md).
- **Tested only against fakes so far:** NZBGet, rTorrent, Download Station, Flood, aria2, the
  two blackholes, most notification channels, the Audiobookshelf rescan, and Hardcover and Open
  Library lists. If you use one of them, a report that it works (or doesn't) helps a lot.
- Known limits: one download client at a time; seeding rules are qBittorrent only; audiobooks
  that can't be hardlinked are copied. Ideas parked for later are in [BACKLOG.md](BACKLOG.md),
  and plans for more platforms in [docs/PLATFORMS.md](docs/PLATFORMS.md).

## Development

```sh
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -e '.[dev]'
BINDARR_DEV_MODE=1 bindarr   # http://localhost:8000
pytest
ruff check bindarr tests
```

```sh
cd frontend
npm install
npm run dev     # http://localhost:5173, proxies /api to :8000
npm test
npm run lint
npm run build   # writes the UI into backend/bindarr/static
```

`BINDARR_DEV_MODE=1` lets the Vite dev server at `http://localhost:5173` in without a key or
sign-in. Never set it on a server others can reach. See [CONTRIBUTING.md](CONTRIBUTING.md)
before opening a pull request; it also describes the code's layout and rules.

## License

Bindarr is free software under the [GNU General Public License v3.0 or later](LICENSE).
Third-party components and their licenses are listed in [THIRD_PARTY.md](THIRD_PARTY.md).
