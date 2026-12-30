# Bindarr

An *arr-style manager for ebooks, audiobooks, comics, manga and magazines, in the spirit of Sonarr
and Radarr. Tell it which authors, series and books you want; it finds releases through
Prowlarr, sends them to your download client, and files the results into a tidy library.

What sets it apart: **one book can want several formats at once.** Ask for the ebook and the
audiobook of the same title and Bindarr grabs and imports each on its own, on one book, with
nothing to keep in sync.

> **Beta.** 0.7.1 is the current release, and 0.8.0-beta.1 is the next one to try (the
> `:beta` image tag). Bindarr has run every day on one home server for
> months, but many integrations (see [Help](#help)) have only been tested against fakes so
> far. Reports are very welcome.

![Bindarr's ebook library: a grid of book covers with format badges](docs/screenshot.jpg)

## Features

- **Ebooks, audiobooks, comics, manga and magazines**, end to end: search, add, monitor, find
  new books, grab, import and notify.
- **Manga** from AniList, each volume a wanted item (chapters not in a volume yet too, if you
  ask). Volumes are listed from AniList and MangaDex (no keys); a pack (`v01-v10`) counts for
  every volume in it, and each wanted volume in it is filed. Saved as
  `Manga/<Series>/<Series> Vol. 01.cbz`, the way Kavita reads manga.
- **Magazines** as titles with dated issues: want all new issues, or one issue by its date.
  Issues are found by searching Prowlarr for the name and reading the date in each release
  (`Wired - January 2027`), and saved as PDF in `Magazines/<Title>/`.
- **Authors and series** that add their new books by themselves; comic series follow
  ComicVine volumes issue by issue. Each author can be monitored for all books, future books,
  missing books or none.
- **Metadata** from Google Books, Open Library, Hardcover and ComicVine. A key a site refuses
  shows on System > Status and under the key, with a Test button, and isn't sent again until
  it's changed, tested or a day has passed. A Hardcover key needs four read permissions:
  `read:catalog` (searches), `read:me:content` and `read:library` (your shelves) and
  `read:lists` (lists); no write ones.
- **Quality profiles** per format: format order, size limits and an upgrade cutoff. Wanted →
  Cutoff Unmet lists the books waiting for a better copy.
- **Eleven download clients**: qBittorrent, Deluge, Transmission, rTorrent/ruTorrent, Flood,
  aria2, Synology Download Station, SABnzbd, NZBGet, and torrent and Usenet blackhole folders.
- **Remote path mappings** for a download client that sees its folders under other paths
  (another container, a seedbox): Settings → Download clients.
- **Seeding rules** (qBittorrent): private trackers, as Prowlarr marks them, seed with no limit
  and are never removed; public torrents stop at a goal you set.
- **Indexer back-off**: an indexer that refuses a download (too many requests, or a server
  error) is paused, for 5 minutes and then longer after each refusal in a row, up to a day.
  The release isn't blocklisted, you get one "indexer paused" alert, and the dashboard says
  until when. A good grab ends the pause; Settings → Indexers can lift it early.
- **Imports that hardlink** into one folder per book, upgrades replaced in place, and a
  recycle bin. Kavita and Audiobookshelf rescan after each import.
- **Reading lists** from Goodreads, Hardcover, Open Library, RSS/Atom feeds, JSON, CSV or
  another Bindarr.
- **Twenty notification channels**: Discord, Slack, email, ntfy, Pushover, Telegram, Gotify,
  Apprise, Signal, a custom script and more, each with a Test button.
- Wanted, Calendar (with an iCal feed), History, Activity, manual import, a dashboard and logs.
- **Five languages**: English, Spanish, French, German and Portuguese (Brazil), pages and the
  server's messages both. Bindarr follows the browser's language; the user menu and My account
  change it (kept on the account when signed in). The four translations were made by machine;
  [TRANSLATING.md](TRANSLATING.md) says how to fix a word or add a language.
- An [API](docs/openapi.json) for request apps, with an API key.

## Install with Docker

Bindarr publishes a multi-arch image (`linux/amd64` and `linux/arm64`) to
`ghcr.io/mrjustinstudio/bindarr`. With Docker Compose:

```yaml
services:
  bindarr:
    image: ghcr.io/mrjustinstudio/bindarr:latest   # or :beta for the newest beta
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
2. Bindarr opens the **setup checklist**: Library folder, Indexers (Prowlarr URL and API key),
   Download client, then the optional Metadata keys, Notifications and Your books. Each step opens
   its settings page and turns Done by itself; Skip any you don't need.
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
  `pipx install ./bindarr-<version>.tar.gz`, then `BINDARR_DATA_DIR=/var/lib/bindarr bindarr`.

## Configuration

Most settings live in the web UI (**Settings**), which overrides environment variables. The
environment is for the container and for bootstrapping:

| Variable | Default | What it does |
|---|---|---|
| `PUID` / `PGID` | `1000` / `1000` | User and group the container runs Bindarr as. `0` = root. |
| `UMASK` | `022` | Permissions of new files. |
| `BINDARR_DATA_DIR` | `/data` (Docker), `./data` | Database, logs, backups; the library nests here unless set below. |
| `BINDARR_LIBRARY_DIR` | _(unset)_ | The main library folder, e.g. on another share. More folders are added in Settings → Library folders. |
| `BINDARR_HOST` / `BINDARR_PORT` | `0.0.0.0` / `8000` | Where the server listens. |
| `BINDARR_URL_BASE` | _(unset)_ | Serve under a sub-path behind a reverse proxy, e.g. `/bindarr`. Settings → Host → URL base wins over it. See below. |
| `BINDARR_TRUSTED_PROXIES` | `127.0.0.1` | Reverse proxies whose `X-Forwarded-*` headers are believed (comma-separated, or `*`). Behind Docker's bridge this is usually `172.17.0.1`. |
| `BINDARR_FRAME_ANCESTORS` | `'self'` | Sites allowed to show Bindarr in a frame (CSP `frame-ancestors`), for dashboards such as Organizr or Homarr: e.g. `'self' https://home.example`. |
| `BINDARR_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING` or `ERROR`. |
| `BINDARR_DOWNLOAD_CLIENT` | _(unset)_ | Which client to use; unset = the first one set up. |
| `BINDARR_PROWLARR_URL`, `BINDARR_PROWLARR_API_KEY`, `BINDARR_QBITTORRENT_*`, `BINDARR_*_API_KEY` | _(unset)_ | Optional bootstrap values; easier to set in Settings. |

### Library folders

Bindarr can keep books in more than one folder, like Radarr's root folders. The main one is
`BINDARR_LIBRARY_DIR` (or `<data>/library`). Add more in **Settings → Library folders**: each
shows its free space and whether Bindarr can reach it.

- **Where new books go:** the folder chosen on the book, else on its series or magazine, else on
  its author, else the folder for its kind (set under "Where new books go"). Changing a choice
  never moves files that are already there.
- **Read-only:** Bindarr reads the folder but never writes, renames, deletes or recycles anything
  in it. An upgrade of a book there goes to a writable folder and the old copy stays.
- **Offline:** when a folder can't be reached (say, another NAS is switched off), System → Status
  warns. Its books aren't treated as missing, nothing is cleaned up or downloaded again for them,
  and an import aimed at it waits until it's back.
- In Docker, mount each extra folder as a volume first and give the path inside the container.
  Folders on different disks are copied into rather than hardlinked.
- **Scan a folder** (the folder's **Scan** link) to add the books already in it. The scan only
  reads: it never moves, renames or deletes anything, follows no links out of the folder, and
  leaves files still being copied for the next scan. It has no size limit and runs in the
  background with Stop; a rescan only looks at new or changed files. On the review page, confirm
  sure matches in bulk, check the unsure ones, use **Look up the rest** for books Bindarr doesn't
  have yet, or say **This is…** for one. Confirming records each file where it is. Books a scan
  adds are **Not monitored** unless you choose otherwise, so a big archive starts no searches.
  A book already recorded in another folder shows as a second copy and is never swapped in.

### Moving over from Readarr

**Settings → Moving over** brings a Readarr's authors, books, book files, a quality profile and
root folders into Bindarr. Connect with Readarr's address and API key (used for the reading only,
never saved or logged), or upload a copy of its `readarr.db` if it no longer runs. Readarr is only
read. Only the tables Bindarr needs are read from the copy (never Readarr's keys, users or
passwords); it waits in a private folder outside backups and is deleted after reading, on Start
again, and at Bindarr's next start. Admins only.

1. Bindarr reads Readarr and shows a preview: what's added, what's already in Bindarr, and what
   can't come across and why. Nothing is saved yet.
2. Choose whether this Readarr holds ebooks or audiobooks (with two Readarrs, run it twice), a path
   swap if the two apps see the same folder under different names, and whether to copy one of
   Readarr's quality profiles.
3. **Bring them over.** Bindarr backs up its database first. Book files are recorded where they
   are; nothing moves. Running it again adds no doubles.
4. Books keep Readarr's monitored setting but **wait**: the scheduled search, Search all, a
   series search and books found later for those authors all leave them alone until you select
   **Start searching for them**. Searching one book by hand still works. The list of what didn't
   come across can be saved as CSV. With two Readarrs (ebooks and audiobooks), run it twice: the
   second run adds the other format to the same books.

Tags, series, history and Readarr's own download settings don't come across (Bindarr has its own).
So far this has been tried only with made-up Readarr data, not a real Readarr.

### Moving over from LazyLibrarian, Mylar3, Kapowarr or Calibre

The same page has a **Move over from** choice. Each works like Readarr: read, a preview that saves
nothing, a backup, then confirm; safe to run twice; books brought over wait for
**Start searching for them**; the list of what didn't come across can be saved as CSV.

| From | How | What comes across | Checked against |
|---|---|---|---|
| LazyLibrarian | address + API key (the read-only key is enough), or a copy of `lazylibrarian.db` | authors, ebooks and audiobooks with their files, series (from the copy), magazines and issues | LazyLibrarian master, commit 5af3463 |
| Mylar3 | address + API key, or a copy of `mylar.db` (files come only with the copy) | comic runs (followed on ComicVine) and their issues and annuals with files; story arcs are listed in the CSV in reading order | Mylar3 v0.8.3 |
| Kapowarr | address + API key, or a copy of `Kapowarr.db` | comic runs (ComicVine), issues, files, root folders | Kapowarr 1.3.2 |
| Calibre | the library folder, as Bindarr sees it | authors, books, series, ISBNs, descriptions; one file per book (the best format) recorded where it is | Calibre 9.21 |

- The three apps take their key only in the web address. Bindarr keeps it out of every log line,
  won't follow a redirect to another address (the key would go with it), never quotes the address
  in an error, and never saves it.
- From a database copy, Bindarr reads only the tables and columns it lists in the code, never the
  ones with logins, passwords or keys.
- A file path in their database that leads outside the folder you chose (or has `..` in it) is
  listed as left out and never opened.
- Calibre can stay open: Bindarr takes a consistent copy of `metadata.db` and checks it; if Calibre
  is in the middle of saving, it asks you to close Calibre and try again. The library becomes a
  read-only library folder. **Follow these authors** is off unless you tick it (it says how many).
- Hundreds of ComicVine runs arriving at once are refreshed at most a hundred per discovery sweep,
  oldest first, so ComicVine's hourly limit holds; the preview says how long the first round takes.

Tried only with made-up data so far, not the real apps.

### Under a sub-path (URL base)

To reach Bindarr at `https://example.com/bindarr` instead of its own host name:

1. In **Settings → Host → URL base**, enter `/bindarr` (or set `BINDARR_URL_BASE=/bindarr`).
2. Restart Bindarr (the button appears next to the setting).
3. Point the proxy at Bindarr and have it pass the path on unchanged, e.g. for nginx:
   `location /bindarr/ { proxy_pass http://bindarr:8000; }` (no path after the port), with
   `proxy_http_version 1.1`, `Upgrade` and `Connection` headers so live updates (websocket)
   get through.

Pages, the API (`/bindarr/api/...`), live updates and the calendar feed all move under the base.
Plain paths keep answering too, so the container health check on `/api/health` and a proxy that
strips the prefix still work. Leave the setting empty to serve at the root (the default).

### Sign-in and the API key

- **Sign-in is on from the first run.** You can change the password, or turn sign-in off if
  Bindarr only runs on a network you trust, in **Settings → Security**.
- **More than one person:** **Settings → Users** adds people with their own name and password.
  An **Admin** can do everything; a **User** can browse the library, calendar, wanted list and
  history but can't change anything, start searches or open Settings. Bindarr always keeps at
  least one admin. Each person changes their own password under **My account** (the person
  icon, top right). **Recent changes** at the bottom of Settings → Users shows who added,
  changed, reset or deleted whom.
- **Forgot the password?** Ask an admin to reset it in **Settings → Users**. If no admin can
  sign in, run `bindarr reset-auth` (in Docker: `docker exec bindarr bindarr reset-auth`),
  restart, and create a new admin on the first page. It removes every account.
- **A new password or a new role signs that person out everywhere**, so it also ends a session
  someone else may have. **Sign out** ends only that sign-in, on the server too, so your other
  devices stay signed in.
- **Wrong passwords slow down only the address they come from:** after 5, it waits 1 second,
  then 2, 4, 8... (at most 15 minutes). Nobody else is locked out. Ten wrong tries on one name
  wait at most a minute, except in a browser that has signed in to that account before: it
  skips the name's wait, so someone guessing at your name can't keep you out.
- **Other apps** (request apps, scripts) use an API key: **Settings → Security → Generate API
  key**, then send it as `X-Api-Key: <key>` or `?api_key=<key>`. The key is never written into
  the web page while sign-in is on. With sign-in off, the page carries the key, so a key alone
  doesn't keep people out of the web UI.
- `/api/health` and `/api/system/status` stay open for health checks. `/api/health` answers
  only `{"status": "ok"}` (or `"fail"` with HTTP 503) and the version; the details behind it
  are on System → Status (`/api/system/checks`, which needs sign-in). The API docs (`/docs`, `/openapi.json`)
  need sign-in when it's on.
- Keys and passwords saved in Settings are write-only: the API never sends them back.
- **A saved key never goes to a new address.** Change the address of a connection, download
  client, indexer or notification (its host, port, scheme, path or login name) and Bindarr asks
  for the key or password again before it saves; Test only uses what is saved.

### Command line

```sh
bindarr                                  # start the server
bindarr backup                           # snapshot the database to <data>/backups/
bindarr backup --out /backups/today.db   # snapshot to a path
bindarr restore /backups/today.db        # load a snapshot on the next start
bindarr reset-auth                       # remove every account; the first page asks for a new admin
```

Backups use SQLite's online backup, so they're safe while Bindarr runs.

### Backups

**System → Backup** lists every backup with its date, size and the Bindarr version that made
it. From there: **Back up now**, download, delete, or restore one (or a `.db` file you
downloaded earlier). Bindarr backs up every day by itself and keeps the last 7 (both settings).

- A backup is the database: your library list, history and every setting. It never includes
  your books or other media.
- **It contains your API keys and passwords, so keep it private.**
- A restore always backs up the current database first, asks before it goes ahead, and takes
  effect when Bindarr restarts (**Restart now** is offered).
- Upgrading Bindarr also backs up the database before changing it.

### Updates

Once a day Bindarr asks GitHub for the latest release (no sign-in, nothing about your install
is sent). When a newer full release is out, a line at the top of each page and Settings →
Status link its release notes. Test versions (tags like `1.0.0-beta.1`) are never offered; a beta is offered the full
release of its own version when it's out.
Turn it off on System → Status. Offline, it stays quiet.

### Covers

Covers from Google Books, Open Library and the other metadata sites are fetched by Bindarr and
shown from Bindarr, so your browser never visits those sites and they don't see which books you
look at. Bindarr fetches only pictures (up to 10 MB) and only from the public internet, never
from your own network; a cover it can't get shows a plain placeholder.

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
