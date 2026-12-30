# Changelog

What changes in each version of Bindarr. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/) (0.x while it's a beta).

## [Unreleased]

## [0.7.2] - 2026-12-30

A security fix. What to do:

1. Update. Nothing to change after: on its first start 0.7.2 tidies what 0.7.1 left behind
   (below), and does nothing more on later starts.
2. If you use a private tracker and Bindarr sends alerts (Discord or any other channel), look
   back through the "grab failed" alerts for a download address with your passkey in it. If
   you find one, and anyone else can read that channel, reset your passkey on the tracker's
   site. Bindarr can't take back an alert already sent.

### Security
- Fixed: when the download client refused a release, its error was stored in History and the
  blocklist, and sent in the "grab failed" alert, as it was. That error can hold the tracker's
  download address with your passkey. Who is affected: anyone whose client refused a release
  from a tracker that puts the passkey in the address; the passkey could be read in History and the
  blocklist by anyone who could open Bindarr (anyone on the network, with sign-in off), and by
  anyone who could read the alert's channel. Keys and passkeys are now
  blanked first, and on its first start 0.7.2 blanks them in errors already stored.
- Fixed: each health check (System, and the dashboard on every visit) left a row in Bindarr's
  settings. Who is affected: with sign-in on, only people signed in could call it, one row per
  visit. With sign-in off (an install kept open since 0.7.0, or one set to no sign-in), anyone
  who could reach Bindarr's address could add rows as fast as they liked and grow the database.
  The check now leaves nothing behind, and 0.7.2 removes the old rows when it starts.
- Fixed: a request body holding NaN, Infinity, a number like 1e999 or thousands of nested
  brackets made Bindarr answer with a server error instead of saying the input was wrong, on
  every route that takes a body, sign-in included, so anyone who could reach the address could
  cause them. It now answers 400 or 422. The 422 no longer repeats what was sent, so a mistyped
  form's password isn't sent back to the browser (or kept by a proxy that logs answers).

## [0.7.1] - 2026-12-30

A security fix. What to do:

1. Update soon, especially if anything other than you can set a book's title, author or series
   (metadata from Open Library or Hardcover, which anyone can edit, and reading lists).
2. Then look in your library folder, and in the folder that holds it, for a book filed in an
   odd place: a file or folder named `..`, `...epub` or similar, a book's files sitting at the
   top of the library folder instead of in an author's folder, or a book whose file is outside
   the library folder. In Bindarr, a book's page shows where each file is.
3. Move any you find to where they belong, or delete them yourself.

A book that 0.7.0 already filed outside the library, or at its root, stays where it is:
0.7.1 never removes a file or folder outside the library folder, the library folder itself, or
a folder holding it, not when you delete the book or its file, not on Search again and not on
an upgrade (the better copy goes inside the library and the old one is left). Bindarr says the
file was kept, not deleted, and writes a warning to the log.

### Security
- Fixed: Bindarr read a request of any size, before sign-in too, so enough big ones could use
  up its memory and stop it. Now no request over 1 MB is read (413). A cover upload (20 MB, which
  had no limit), a reading-list CSV (20 MB) and a database to restore (2 GB) keep their own
  limits, and their own words still answer first.
- Fixed: a title, author or series of `..` could file a book outside the library folder,
  and a later upgrade or delete could then remove the library folder itself. Names can no
  longer climb out, every path is checked to stay inside the library, and the recycle bin
  never removes the library folder, a folder holding it, or anything outside it.
- Fixed: when Bindarr kept a file (as above), deleting a book or its file, and Search again,
  said the file had been deleted.
- Changed by this: a file you linked to a book by hand from outside the library folder is no
  longer deleted by Bindarr; delete it yourself.
- Fixed: a signed-in change that the browser marks as coming from another site (another app
  on the same NAS included) is refused unless it carries Bindarr's own `X-Requested-With`
  header, which another site can't add. Scripts using the API key aren't affected.
- Fixed: the blackhole client could be pointed outside its completed folder by a release's
  own name (`/etc`, `../..`).
- Fixed: links inside a download are no longer imported (a link could point at any file
  Bindarr can read).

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
