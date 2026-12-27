# Changelog

What changes in each version of Bindarr. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/) (0.x while it's a beta).

## [Unreleased]

### Changed
- Releases: a tag with a hyphen (`v1.0.0-rc1`) is published as a pre-release and doesn't move
  the image's `latest` tag or the Homebrew tap.

## [0.7.0] - 2026-12-27

The first public version, a beta.

Before this, Bindarr was built and used privately from May 2026 on one home server, with
Prowlarr, qBittorrent, Kavita and Audiobookshelf. Those versions (up to 0.6.0) were never
published; this one carries everything they had, ready for other people's servers.

### What's in it

- Ebooks, audiobooks, comics and magazines, end to end: search, add, monitor, find new books,
  grab, import and notify. One book can want several formats at once (an ebook and an
  audiobook of the same title), each grabbed and imported on its own.
- Authors and series that add their new books by themselves; comic series follow ComicVine
  volumes issue by issue.
- Metadata from Google Books, Open Library, Hardcover and ComicVine.
- Releases from Prowlarr, picked by a quality profile per format (format order, size limits,
  upgrade cutoff), with a blocklist and a search back-off that spares indexers' daily limits.
- Eleven download clients: qBittorrent, Deluge, Transmission, rTorrent/ruTorrent, Flood,
  aria2, Synology Download Station, SABnzbd, NZBGet, and torrent and Usenet blackhole folders.
- Seeding rules per site (qBittorrent): private trackers, as Prowlarr marks them, seed with no
  limit and are never removed; public torrents stop at a goal and are cleaned up after import.
- Imports that hardlink into a one-folder-per-book library, with upgrades replaced in place
  and replaced files kept in a recycle bin. Kavita and Audiobookshelf rescan after each
  import.
- Reading lists: Goodreads shelves, Hardcover, Open Library, RSS or Atom feeds, custom JSON,
  CSV and another Bindarr.
- Twenty notification channels, from Discord, Slack and email to ntfy, Telegram, Gotify,
  Apprise and a custom script, each with a Test button.
- Wanted, Calendar (with an iCal feed), History, Activity, manual import, a dashboard, library
  breakdowns, logs and scheduled tasks you can run by hand.
- A published API description (`docs/openapi.json`) for request apps, with an API key.
- Docker images for amd64 and arm64, a Helm chart, an Unraid template, and Synology,
  CasaOS and Umbrel guides.

### New for the public release

- **Sign-in is on from the first run.** A new install shows one page, "create your admin
  account", and nothing else works until it's done. Installs that already chose a mode keep
  it; an older install that never chose one stays open, as before. `bindarr reset-auth`
  brings back the first-run page. Sign-in can still be turned off in Settings → Security.
- **Two ways past the sign-in are closed.** The Vite dev server's origin is trusted only with
  `BINDARR_DEV_MODE=1`, and with sign-in on the API key is never written into the page.
- **The API docs (`/docs`, `/redoc`, `/openapi.json`) need sign-in** when it's on.
- **Security headers** on every response: `X-Content-Type-Options`, `Referrer-Policy` and
  `X-Frame-Options` / CSP `frame-ancestors`. Dashboards that embed Bindarr can be allowed
  with `BINDARR_FRAME_ANCESTORS`.
- **The container runs as PUID:PGID** (default 1000:1000), not root, like the *arr images.
  Only Bindarr's own files in the data folder (database, logs, backups, covers) are handed to
  that user on start. In the library, only what older root images made changes owner:
  hardlinked imports keep the download client's owner. A separate library mount is never
  changed, only checked. `PUID=0` keeps running as root.
- **Changing the password signs out every other browser.** Cookies from before the change stop
  working; the browser that made the change stays signed in.
- `/api/auth/status` no longer tells signed-out visitors the account's username, and an
  `?api_key=` in an address is hidden in the container's access log too.
- Settings > Connections > Prowlarr: choose which Prowlarr indexers Bindarr searches (all by
  default). A Prowlarr search waits for its slowest indexer, so leaving out a slow one keeps
  searches quick. Searches wait up to 60 seconds by default (10-300, set beside it).
- The Dockerfile builds on Synology's classic builder (no BuildKit needed).
- **No built-in tracker names.** Whether a site is private comes only from Prowlarr's privacy
  flag; a site Bindarr can't place is treated as private (seeds forever, never removed).
- The sidebar shows Bindarr's version, taken from the installed package.
- `/api/system/status` lists the four media types (`media_types`) instead of the old
  `v1_scope`.
- The new logo, GPL-3.0-or-later, and public docs: SECURITY.md, CONTRIBUTING.md, issue
  templates and THIRD_PARTY.md.
