# Changelog

What changes in each version of Bindarr. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/) (0.x while it's a beta).

## [Unreleased]

## [0.8.0-beta.2] - 2026-12-30

A small beta on top of 0.8.0-beta.1. It carries two security fixes (the manual grab's passkey
and the cover proxy, the first two below) that affect 0.8.0-beta.1 only: 0.7.2 and older have
neither the cover proxy nor that alert.

### Changed
- Settings: the bar with Save changes and Discard stays at the top of the page while you
  scroll, as Radarr's toolbar does, so you can save from anywhere on a long page. A field you
  reach with Tab stops below the bar, not under it. On a narrow window with very large text,
  where the bar would take more than a quarter of the screen, it scrolls away as before.
- Fixed: saving the same thing twice at the same moment gave a server error. A double click
  on Save changes, or a person and a background job together, could do it: the first save
  of a new setting, adding the same new book twice, a reading list synced by hand while
  its 12-hour sync ran, an indexer or a book noted twice at once, or two admins adding the
  same user name. Each now saves once (the user name says it's taken). Save changes saves
  only once however fast you click, and a form's settings are saved together or not at all,
  never half. Anything like it still unknown answers "saved twice at the same moment"
  instead of a server error, and goes in the log.

### Security
- Fixed: a manual grab the indexer refused kept the download client's error, which can hold
  the tracker's download address with your passkey, for System > Status and sent it in the
  "indexer paused" alert. Keys and passkeys are now blanked there too, and errors earlier
  versions stored (History, the blocklist, indexer pauses) are blanked when Bindarr starts.
- Fixed: the cover proxy, which fetches a cover's address for anyone signed in, took an IPv4
  address written inside IPv6 the old ways (`::192.168.1.10`, `::ffff:0:192.168.1.10`) and
  site-local addresses (`fec0::/10`) as public, so a cover address could reach a machine on
  your home network. The address inside is checked now, and site-local is refused.
- Fixed: a cover address with a control character in it, or a site name with letters beyond
  ASCII (`bücher.example`), answered with a server error. A name like that is now written in
  its ASCII form as browsers write it (`straße.de` stays `straße.de`, not `strasse.de`), and
  a control character is refused.
- Fixed: when a connection failed (the Prowlarr test and its indexer list, a notification
  test, the download client in Activity, a manual search or grab), the message on screen
  kept the whole address the request went to. A webhook's secret (Discord keeps it in the
  address), a sign-in written into the address or a key in it could show there. The message
  now names only the site (`http://qbit:8080/…`), and keys are blanked.
- Fixed: when saving to the database failed, the error in the log (the log file, System >
  Logs) listed the values being saved, which can be a key or a password. Bindarr's database
  connection now leaves the values out of every error it writes.

## [0.8.0-beta.1] - 2026-12-30

A beta: the image tag is `:beta` (or `:0.8.0-beta.1`); `:latest` stays on 0.7.1.

**Before you update:** nothing has to be done by hand. Bindarr backs up its database before it
changes it, and everything you set up keeps working. Two things to know:

1. **A Hardcover key made since Hardcover added permissions** needs read:catalog, and for your
   shelves and lists read:me:content, read:library and read:lists (Settings > Metadata says
   which ones are missing when you press Test).
2. **Changing the address of a connection now asks for its key again**, so a saved key never
   goes to a new address.

### New
- Bindarr comes in five languages: English, Spanish, French, German and Portuguese (Brazil).
  Pages, dates, numbers and the server's messages (errors, test results, the setup checklist,
  System > Events) follow the browser's language. The user menu and My account have a Language
  choice; signed in, it's kept on the account (`PUT /api/auth/language`), and with sign-in off
  on the device. Names of books, authors and series are never translated. The translations are
  machine-made: [TRANSLATING.md](TRANSLATING.md) says how to correct one or add a language.
- Pages now send a full Content-Security-Policy: only Bindarr's own scripts run (no inline
  script, no eval), with `object-src 'none'`, `base-uri 'self'` and `form-action 'self'`. The
  theme script that runs before the page paints moved into `theme-boot.js` for this. The API
  pages (`/docs`, `/redoc`) keep only the frame-ancestors rule.
- Fixed: a download whose kind is neither torrent nor Usenet said "This is a torrent release";
  it now names the kind.
- Manga search results say whether a title is for adults: `adult` is true, false or null
  (AniList didn't say), never guessed, in `GET /api/manga/lookup`, `GET /api/search` and
  `GET /api/search/lookup` (null for books). Bindarr's own manga search shows an **Adult**
  label on those and still lists them; a request app can leave them out. AniList, ComicVine and
  MangaDex are now sent `Bindarr/<version>` as the User-Agent, not "Bindarr/0.1.0".
- A metadata key is saved as the site wants it: spaces, line breaks and quotes around it come
  off, and for Hardcover a leading "Bearer " (its page shows the key that way, and Bindarr was
  sending "Bearer Bearer ...", which Hardcover refuses). A key saved that way before is read the
  same way, so it works without pasting it again. Pasting only the word saves nothing and says so.
- Hardcover keys carry permissions now. Settings > Metadata names the four Bindarr needs
  (`read:catalog`, `read:me:content`, `read:library`, `read:lists`; no write ones). **Test
  connection** tries each one, passes for a key that can search, and says what a narrower key
  can't read; a Hardcover reading list that needs a missing one says which. Only a 401 marks a
  Hardcover key refused: a 403 or a "not allowed" GraphQL error is a missing permission, and
  Bindarr keeps asking for the rest.
- A metadata key the site refuses is now said, not taken for "no books found". When Hardcover,
  Google Books or ComicVine answers that the saved key is wrong (401, or 403 / ComicVine's
  "Invalid API Key" where the site means the key), System > Status shows a warning with a link
  to Settings > Metadata, and the key's field says "Hardcover refused the API key. Paste a new
  one in Settings > Metadata." (admins only). The rescan, searches and the Hardcover reading
  lists then stop asking with that key; Google Books is asked without one meanwhile. Bindarr
  asks again when the key is changed, when its new **Test connection** button is pressed, and
  once a day, and the warning goes at the next good answer. A timeout, a 5xx or a 429 is still
  "didn't answer", never a refused key. The key is never written into a log line, an answer
  or Copy diagnostics (`POST /api/settings/metadata/{site}/test`;
  `metadata_keys_refused` in `GET /api/settings`).

### Security
- Fixed (also in 0.7.1): a request body holding NaN, Infinity, a number like 1e999 or
  thousands of nested brackets made every route that takes a body answer with a server
  error instead of saying the input was wrong. It now answers 422, which says where and
  what is wrong but no longer repeats what was sent (a typed password came back in it).
- Fixed (also in 0.7.1): when the download client refused a release, its own error went into
  History and the grab-failed alert as it was, and it can hold the tracker's download address
  with your passkey. Keys and passkeys are now blanked first. A failed import shows Bindarr's
  own sentence; a system error's text (paths) stays in the log.
- Fixed: each health check (`/api/health`, which is open, System → Status and the dashboard)
  left a row in the database, so an uptime monitor, or anyone who could reach the address, grew
  the database and its backups. The check now writes and deletes in one go, `/api/health` keeps
  its answer for 5 seconds, and rows an older build left are removed at startup. (0.7.1 has no
  open `/api/health`; its dashboard left one row per visit.)
- Fixed (admin only, also in 0.7.1): the older Calibre import (Settings → Maintenance) took the
  folders and file names in a library's `metadata.db` as they were, so a made-up `metadata.db` could
  register a file outside the library, like Bindarr's own database, as an edition that Bindarr
  could later rename or delete. Only files inside the library count now, and `metadata.db` is
  opened read only.
- Fixed (admin only, also in 0.7.1): some errors sent an exception's own text to the page (the
  Status checks, Retry on several downloads). They now say what failed and the log has the
  details. A connection error's reason still shows, with any key in it blanked out.
- Covers: a name pointing at a NAT64 address (`64:ff9b::/96`) is checked as the IPv4 address
  inside it, so on a network with NAT64 it can't reach a machine at home.
- Covers from the metadata sites now come through Bindarr (`GET /api/covers?url=`), so pages
  load pictures only from Bindarr itself (`img-src 'self' data: blob:`, no longer any https or
  http site) and Google Books and the others no longer see who looks at which book. Bindarr
  fetches only http(s) addresses on the usual ports with no name or password in them, only from
  public addresses (never the home network, this machine or the NAS: the name is looked up once
  and the connection goes to that checked address, and every redirect is checked the same way,
  at most 3), with no cookies or keys sent along, only pictures judged by their bytes (JPEG, PNG,
  WebP, GIF or AVIF, never SVG) of at most 10 MB, a few at a time and within 15 seconds, and
  keeps them in memory (64 MB at most) for six hours. A cover it can't get shows the plain
  placeholder, and the answer only says "No picture." Request apps that read `cover_url` are
  unchanged.
- Editing a book, author, series, manga or magazine title no longer answers a server error for
  odd input: a null for a yes/no or the status is refused (422) instead of reaching the
  database, titles and names are limited (500 characters for a book, 255 for a name), and text
  with a broken character (half of an emoji pair on its own, which the database can't store)
  is refused with "The text has a broken character in it. Nothing was saved." on every route.
- The 1 MB request limit from 0.7.1 also covers the uploads that are new since: a database to
  move over from (Readarr and the other four) keeps its own 2 GB limit, and its own words
  answer first.
- Fixed (critical): with a URL base set, an address with the base twice
  (`/bindarr/bindarr/api/...`) skipped sign-in. The sign-in check now reads the same path the
  router matches. Installs with no URL base were not affected.
- Fixed: a deleted user's sign-in could come back as the next account made (SQLite reuses the
  id). New accounts now start their sessions at a random number, never at an old one.
- 0.7.1's fix for `..` names (books filed outside the library) holds across several library
  folders: names can't climb out of any of them, and the recycle bin never removes a library
  folder, a folder holding one, or anything in no library folder. A file linked to a book by
  hand from outside every library folder is left alone. A library folder that is a link, a stored path written with other capitals, and an author folder that is a
  link (only the link goes, never what it points to) all work. When the database can't be read,
  these checks still run against the library folder set by `BINDARR_LIBRARY_DIR`. OneDrive and
  deduplicated files on Windows go to the recycle bin like any other book.
- Fixed: an EPUB can't unpack a huge `container.xml`, and a cover fetched from an address is
  at most 20 MB and only http(s). (Links inside a download and a blackhole release's own name
  were fixed in 0.7.1.)
- The live-updates connection shows a User no folder paths, as the other pages already did.
- A saved key, token or password never goes to a new address. Changing the address of a
  connection, download client, indexer, notification or Bindarr reading list (its scheme, host,
  port, path or login name) without typing the key again is refused with a message saying so
  (422). Test only ever uses what is saved, so it can't reach the new address first.
- Signing out ends that sign-in on the server, not just in the browser: each sign-in has its own
  row, so a copied cookie stops working, and your other devices stay signed in. Sign-ins from
  before this version keep working until they expire (at most 30 days).
- Wrong passwords slow down only the address they come from: after 5, that address waits 1
  second, then 2, 4, 8... (at most 15 minutes) before the next try. Nobody else is locked out.
  Ten wrong tries on one name wait at most a minute, except in a browser that has signed in to
  that account before (a signed `bindarr_device` cookie, kept a year, ended by a new password):
  it skips the name's wait, so someone guessing at the name can't keep the owner out. The wait
  per address still applies to it.
- Checks: CodeQL weekly and by hand (results stay in the run; a finding fails until someone
  marks it reviewed), Semgrep's Dockerfile and GitHub Actions rules, one retry when Lighthouse
  crashes, and every action in every workflow pinned to a commit.
- Pages send Permissions-Policy (no camera, microphone, location, payments...),
  Cross-Origin-Opener-Policy, Cross-Origin-Embedder-Policy (credentialless, so covers from the
  metadata sites still show) and Cross-Origin-Resource-Policy, and styles no longer allow
  inline (`style-src 'self'`).
- A number too big for the database (an id past 2^63, say) answers 422, not a server error.
- The image no longer carries pip (or the copy of setuptools inside it); nothing at run time
  used it.
- Spreadsheet-safe CSVs: a cell from someone else's data that a spreadsheet would run as a
  formula (`=`, `+`, `-`, `@`) gets a `'` in front, in every move-over list and the recycle
  bin's log.
- Faster with a large library: book lists load authors, series and editions in batches (a
  30,000-book list went from 9 s to about 1 s), and the grab sweep's scan of the library runs
  off the main thread, so Bindarr keeps answering while it works.
- Long lists come a page at a time. The library pages and Wanted show 120 books and a Show
  more button; the filter box, the chips and the sort run on the server, and Update filtered and
  Search filtered still act on every match. With 50,000 books a page answers in about 50 ms (the
  whole list took 1.1 s and 19 MB). API: `limit` (1 to 500), `offset`, `q`, `sort`, `dir`,
  `monitored`, `has_files` and `missing_files` on `GET /api/ebooks` (and the other four),
  with `X-Total-Count` and `X-Filtered-Count` headers; `GET /api/ebooks/ids` for every match;
  `q`, `limit` and `offset` on `GET /api/wanted`, and `GET /api/wanted/counts` per format.
  Without `limit` the lists answer as before.
- The grab sweep's library check went from about 2.5 minutes to about 10 s for 50,000 books
  (settings, active downloads and folders asked once, not once per book), and it saves each copy
  it finds as it goes, so imports, sign-ins and discovery never wait for it. The discovery sweep
  gives pages a turn between authors.
- The page's scripts are sent compressed and kept by the browser for a year (their names change
  with each build). API answers and the page itself, which carry keys, are never compressed.
- ComicVine without a key answers 400 ("Add a ComicVine API key in Settings > Metadata
  first.") like the other services that aren't set up, instead of 503.
- A Readarr move-over waits while another move-over is reading or saving.
- A setup checklist after the first account is made (Library folder, Indexers, Download client,
  then the optional Metadata keys, Notifications and Your books). Each step turns Done by itself
  and can be skipped. Until all are done or skipped, admins see "Setup not finished: N steps
  left" with Continue setup and Dismiss. API: `GET /api/setup`, `POST /api/setup/skip`,
  `/unskip`, `/dismiss` (admin only).
- Settings opens on an index of its pages, each with a line about it. Connections is split into
  Indexers, Download clients and Metadata; Connections keeps Kavita and Audiobookshelf. Every
  field on a settings page is saved by the one Save changes bar (no Save button on single fields).
- The Calendar opens on a month grid (‹ Today ›, weeks start on your locale's first day); List
  shows the old view, and the choice is remembered. On a phone the month is a list of days.
- A toolbar row on the library, Authors, Series and Queue pages: actions on the left as icons with
  a label, view options (Size, View, Sort) on the right. Library pages gain an Overview view
  (cover, title, author, year, series and the start of the description) in place of List.
- Activity → Blocklist is its own page, under Queue and History.
- A slow or unreachable metadata site during a rescan is now one warning line in the log, not an
  error with a traceback.
- Fixed: the shade behind the book drawer and dialogs left a strip uncovered at the top.
- Several library folders (Settings → Library folders), like Radarr's root folders: free space
  and online state for each, a folder for each kind of book, and a choice on each book, series,
  magazine and author. Folders can be read-only. An offline folder (another NAS switched off)
  gives a warning and its books never count as missing. Today's folder becomes the first one;
  nothing moves. API: `GET /api/library-folders`, and `library_folder_id` on the add and edit calls.
- Scan a library folder in place: finds the books already there (no size limit, in the
  background, Stop and rescan of changes only), matches them, and a review page confirms them in
  bulk. Confirming records each file where it is; nothing is moved, renamed or deleted. Links
  aren't followed, files still being copied wait, and books it adds start Not monitored.
- Moving over from Readarr (Settings → Moving over): authors, books (with monitored), book files
  recorded where they are, a quality profile and root folders, from the running app or a copy of
  readarr.db. A preview first; a backup before saving (database step 7); safe to run twice, and an
  ebook Readarr then an audiobook Readarr give one book with both formats. Books brought over wait
  until you select Start searching for them: no scheduled search, Search all or series search
  touches them (one book searched by hand still runs). A list of what didn't come across can be
  saved. Tried only with made-up Readarr data so far.
- Moving over from LazyLibrarian, Mylar3, Kapowarr and Calibre too (Settings → Moving over → Move
  over from): authors, books, series, magazines and their issues, comic runs and issues, files
  recorded where they are, and folders, each from its API or a database copy (Calibre from its
  library folder). The key stays out of logs, redirects and errors; only listed tables are read;
  paths outside the chosen folder are left out; Calibre's database is copied safely and checked;
  ComicVine runs are refreshed at most a hundred per sweep. Tried only with made-up data so far.
- A Bindarr meeting a database from a newer Bindarr (after going back a version) now pauses its
  automatic searches and discovery, and says so on Status and in a banner for admins. Searches you
  start still run.
- To go back to an older Bindarr after moving over from Readarr, restore the "before-upgrade" backup
  (System > Backup): versions before this one don't know books are waiting and would search for them.
- Scanning a folder of hundreds of thousands of files stays quick and light, and a kind folder
  ("Ebooks/Author/Book.pdf") is no longer taken for the author.
- The user menu (the person icon, top right) holds My account, Theme, Keyboard shortcuts, then
  Restart and Shut down for admins, then Sign out. It works by keyboard. After Restart the page
  shows Restarting… and reloads by itself when Bindarr is back. In Docker it offers Restart only
  (the container would start a shut-down Bindarr again). Restarts and shut downs are written to
  System → Events, and a running folder scan finishes its current item first.
- More than one person can sign in (Settings → Users). An Admin can do everything; a User can
  browse the library, calendar, wanted list and history, and doesn't see buttons they can't
  use. Pages only admins can open say so, with a way home. Your current account becomes the
  first Admin. My account (the person icon, top right) changes your own password and theme,
  and the menu now has Sign out. A new password or role signs that person out everywhere;
  wrong sign-ins are limited per address and per name ("Wrong name or password.").
- Updates page (sidebar → Updates): every Bindarr version with its change notes from GitHub,
  "You're on this one" by the version you run, Check now, and how to update (Bindarr never
  updates itself). The "is out" banner and Settings → Status link to it ("What's new").
- Every page shows its states the same way: grey placeholders in the page's shape while it
  loads ("Still working…" after 5 seconds), an empty card with the button that fills it, a grey
  "not set up" card with a Set up button, and an error card with a plain sentence, Try again
  and Show details for the technical text. Results of actions show as small notes at the bottom
  right ("Saved", "Backup made"); errors stay until closed.
- When Bindarr itself can't be reached, a red "Can't reach Bindarr. Retrying…" line shows at
  the top and pages keep what they last showed; they fill back in by themselves when it answers.
- Deletes, restores and other changes that lose data ask first in Bindarr's own dialog (Cancel
  and a red button named for the action; Esc cancels). The browser's own pop-ups are gone.
- Manga: a Manga tab to find a manga on AniList and add it with All volumes, New volumes
  only, or None, and optionally the chapters not in a volume yet. Volumes are listed from
  AniList and MangaDex and kept up to date by the discovery sweep; a manga neither counts can
  have its volumes listed by hand. Releases are matched by name and volume number, a pack
  counts for every volume in it (the sweep takes the one that holds the most wanted volumes and
  doesn't grab a volume a pack in flight already holds), and each wanted volume in a pack is
  filed. Saved as `Manga/<Series>/<Series> Vol. 01.cbz` for Kavita. API: `/api/manga`,
  `/api/manga/lookup`, `/api/manga/series`.
- Magazine titles: add a magazine by name on the Magazines tab, with All new issues (every
  issue from today on) or list only. Issues are found by searching Prowlarr for the name and
  reading the date in each release, on adding and on each discovery sweep; older issues are
  listed unwanted, and any one can be wanted by itself or by its date. API:
  `/api/magazines/titles`, `POST /api/magazines/titles/{id}/issues`.

- URL base: serve Bindarr under a sub-path behind a reverse proxy, e.g.
  `https://example.com/bindarr`. Settings → Host → URL base, or `BINDARR_URL_BASE`; applies after
  a restart. Pages, assets, the API, live updates, the calendar feed and the app icon all follow
  it. Empty (the default) serves at the root as before.
- Light mode. Bindarr follows your device's light or dark setting by default; Settings → Host →
  Appearance (or the Theme button in the sidebar) picks System, Light or Dark for this browser.
- Light and dark icons: the browser tab icon follows the browser's light or dark setting, and
  the app has a web app manifest with home-screen icons.
- Settings → Backups: every backup with its date, size, version and why it was made; Back up
  now, download, delete, and restore from a listed backup or an uploaded file. A restore asks
  first, always backs up the current database, and offers Restart now. The page says plainly
  that backups contain your keys.
- Daily update check: a line at the top of each page and on Settings → Status when a newer full
  release is out, with its release notes. Pre-releases are never offered; it can be turned off.
- Settings → Status: version, database size and schema, last backup, next jobs, and checks
  that fail for real (database can't be written, disk nearly full, a database from a newer
  build). `/api/health` is open for uptime monitors and says only ok or fail (503) and the
  version.
- Remote path mappings (Settings → Connections): when the download client sees its downloads
  under another folder than Bindarr (another container, a seedbox), each mapping swaps the
  client's folder for Bindarr's before importing.
- Author monitor options: All books, Future books (published from the day you choose it),
  Missing books (no upgrades of ones you have) or None, on the author page. Adding a book can
  follow a new author the same way. Books discovery finds follow the author's option, and now
  keep their publish date.
- Wanted → Cutoff Unmet: books you have below the quality profile's cutoff, which auto-grab
  tries to upgrade, with Search all.
- Numbered database migrations with a `schema_migrations` table. An existing database is
  backed up before an upgrade changes it; a failed step leaves it as it was.

### Changed
- The words the server sends (errors, test results, the setup checklist, System → Status
  checks, System → Events) come in the language picked in the user menu. Before, they came in
  the browser's language, so English in a German page if the browser was set to English.
- System → Status has the Save changes bar, so unticking "Check for new versions every day"
  is saved. Before, the tick changed on the page but could never be saved.
- The sign-in page opens no live-updates connection until someone has signed in (the server
  only refused it and the browser logged an error), and is the page's main part for screen
  readers.
- Links inside text are underlined, not only coloured (the setup checklist, Status, Series,
  Dashboard, Calendar and others), and every drop-down has a name a screen reader reads (History's
  period and indexer, Manual import's format).
- A beta shows its version as its tag does (`0.8.0-beta.1`, not pip's `0.8.0b1`), in the
  sidebar, the API and System > Updates, and is offered the full release of the same version
  (0.8.0) when it's out.
- Security problems can be reported privately on GitHub (Security > Report a vulnerability) as
  well as by email; SECURITY.md lists the published notices.
- One sidebar in the same order as Radarr and Sonarr: Library (Dashboard, the five media pages,
  Breakdowns), Authors, Series, Manual import, Calendar, Activity (Queue, History), Wanted,
  Settings, then System. The media tabs at the top are gone; the open item shows its pages
  under it.
- New System section with six pages: Status, Tasks (was Settings → Schedules), Backup (was
  Settings → Backups), Updates, Events (new: changes people made, such as adding someone or
  changing a role) and Logs. Old links still work.
- The Wanted count is no longer shown in the sidebar; count badges are kept to Activity.
- A User no longer sees folder paths in History's error messages (an admin still sees the
  whole message). A new test signs in as a User, calls every page a User can read, and fails
  on any folder path.
- Icons are the same Lucide set everywhere, including where a page used emoji or text marks
  (folders, locks, the health check and "Sent" marks, the monitor star).
- New magazine imports go to `Magazines/<Title>/<Title> - 2027-01.pdf` (Kavita's layout)
  instead of `<Author>/magazines/...`, unless Settings → Maintenance has a magazine path
  template. Files already in the library stay where they are. Kavita's default folder mapping
  now includes `/library/Manga=/manga`.
- An indexer that refuses a download (HTTP 429, a grab limit, or a 5xx) is now paused as a
  whole, for 5 min, 15 min, 1 h, 3 h, 6 h, 12 h, then 24 h after each refusal in a row; a good
  grab resets it. Before, the grab sweep tried the indexer's next release every half hour and
  every refusal sent a grab failure alert. A refusal no longer blocklists the release, and one
  "indexer paused" alert replaces the per-release ones. The dashboard's System health and the
  indexer list in Settings → Connections show "paused until …", with Resume now.
- The daily backup now runs even when the metadata refresh is set to a week, and copies the
  database with SQLite's backup API (it used to copy the file, missing what was still in the
  write-ahead log).
- Faint grey text, counts and a few buttons are darker (light mode) or lighter (dark mode) so
  every page meets WCAG AA contrast.
- Releases: a tag with a hyphen (`v1.0.0-rc1`) is published as a pre-release and doesn't move
  the image's `latest` tag or the Homebrew tap.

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
