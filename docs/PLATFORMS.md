# Roadmap: Bindarr on more systems

Bindarr runs today wherever Docker runs, and anywhere Python 3.11+ runs. The aim is the same reach
as Radarr: Windows, macOS, Linux, Docker, NAS boxes (Synology, Unraid, TrueNAS) and FreeBSD. This
page says what exists, what's planned and what's hard. Nothing under "planned" is built yet, and the
order can change with what people ask for. Interested in one of them? Say so in a GitHub issue.

## What exists

Bindarr is a Python web server (FastAPI) with its web UI built in: Node (Vite) builds the UI once
into `backend/bindarr/static/`, and the Python package carries it. Its Python dependencies all have
ready-made builds for every system (FastAPI, uvicorn, SQLAlchemy, httpx, pydantic); there's no
native code to compile.

Each release (`.github/workflows/release.yml`, on a version tag) makes:

- the Docker image for amd64 and arm64 at `ghcr.io/mrjustinstudio/bindarr`, with `latest` and
  version tags;
- a Python source package (sdist) with the UI inside, for `pipx install`;
- a Helm chart, also published as a chart repo (Kubernetes, k3s, TrueNAS SCALE);
- a Homebrew formula (`packaging/homebrew/`);
- an Unraid template, an Umbrel app and a CasaOS app (`packaging/`);
- `docker-compose.yml` and a Synology guide (`docs/INSTALL-SYNOLOGY.md`).

Everything Bindarr keeps (database, logs, backups, recycle bin) is in one data folder: `./data`
unless `BINDARR_DATA_DIR` says otherwise, `/data` in Docker. The library is `<data>/library` unless
`BINDARR_LIBRARY_DIR` says otherwise.

What's missing: builds for people who don't run Docker or Python, meaning a Windows installer, a
macOS app and Linux packages.

## Planned for every desktop build

1. **A proper data folder per system**, instead of `./data` beside wherever Bindarr started:
   `C:\ProgramData\Bindarr` on Windows, `~/Library/Application Support/Bindarr` on macOS (Homebrew
   already uses `$(brew --prefix)/var/bindarr`), `/var/lib/bindarr` for Linux and FreeBSD packages,
   `/data` in Docker as now. Plus a `--data` option.
2. **One UI build used everywhere:** CI builds it once on Linux and every system's build takes it.
3. **A bundled Python,** so nobody has to install one: PyInstaller in "one folder" mode, or
   `python-build-standalone` plus Bindarr's packages. Each system is built on its own kind of
   machine, so desktop builds may trail Docker's Python version a little.
4. **A start test for each build:** start it, wait for `/api/system/status`, open the home page.
5. **A "new version" notice in the app,** linking to the download page. Self-updating, like
   Radarr's, comes later; it's hardest on Windows, where a running service must replace its own
   files.
6. **Restart without Docker.** Settings → Restart ends the process and relies on Docker's restart
   policy to start it again. Desktop builds need their service manager to do that (systemd
   `Restart=always`, a Windows service wrapper, launchd `KeepAlive`), and on Windows Bindarr should
   stop its server loop itself, since `SIGTERM` there ends the process without a clean shutdown.

## Things that differ off Docker

Bindarr mostly moves files, so the file system matters.

- **Hardlinks.** Imports hardlink from the download folder into the library, so seeding keeps
  working without double the disk. That works on Linux, macOS (APFS) and Windows (NTFS), but only
  within one drive; elsewhere it falls back to copying. Keep downloads and library on one drive.
- **Windows file names.** File names are cleaned of `< > : " / \ | ? *` today. Windows also refuses
  names ending in a dot or space, names such as `CON`, `NUL` and `COM1`, and paths over 260
  characters unless long paths are on. These need a fix and tests before a Windows build.
- **Paths.** The download client and Bindarr must see the same download path (there's no remote
  path mapping yet). On one machine that's automatic; a client on another machine needs a shared
  folder mapped to the same path.
- **Kavita and Audiobookshelf folder mappings** default to Docker-style paths; on a desktop install
  they're usually empty.

## System by system

### Docker (and so most NAS boxes)
- **Today:** the multi-arch image, running as PUID:PGID.
- **Planned:** the "new version" notice.
- **Hard:** nothing new. The ARM build is slow under emulation on x86 runners.

### Synology
- **Today:** the Docker image through Container Manager, with a step-by-step guide.
- **Possible:** a native package (`.spk`) through SynoCommunity, only if people ask. DSM 7 runs
  native packages as a limited user without access to shared folders until it's granted, and
  builds are per processor family.

### Unraid
- **Today:** `unraid-template.xml`, attached to each release.
- **Planned:** a listing in Community Applications (a templates repo and a support thread).

### TrueNAS
- **Today:** SCALE 24.10 and later runs Docker Compose apps, so "Install via YAML" with the public
  image works; the Helm chart covers Kubernetes users.
- **Planned:** a guide, then a listing in the official apps catalog. TrueNAS CORE (FreeBSD) is
  winding down and would be covered by the FreeBSD build in a jail.

### Windows
- **Planned:** a `.zip`, and an Inno Setup installer that can set Bindarr up as a Windows service
  (through a small wrapper such as WinSW) or to run at sign-in with a tray icon, like Radarr's.
- **Signing:** the first builds ship unsigned. The first time, SmartScreen says "Windows protected
  your PC":
  1. Click **More info**.
  2. Click **Run anyway**.
- **Hard:** the file-name rules above; virus scanners that flag PyInstaller builds; updating a
  running service; the firewall prompt on first start; a service account can't see mapped network
  drives (use `\\server\share` paths or run the service as your user).

### macOS
- **Today:** Homebrew (`brew install bindarr`, `brew services start bindarr`).
- **Planned:** `Bindarr.app` in a `.dmg` that starts the server, opens the browser and adds a menu
  bar icon (Open, Stop, Start at login), signed and notarized.
- **Hard:** folders on external drives and network shares need Full Disk Access or picking the
  folder once; Apple Silicon and Intel need separate builds or a universal Python.

### Linux
- **Today:** `pipx install` of the sdist.
- **Planned:**
  1. A wheel on each release, and a systemd service file with a short guide.
  2. A self-contained `.tar.gz` for x86 and ARM, with the service file and an install script that
     makes a `bindarr` user, the data folder and the service.
  3. Later, `.deb` and `.rpm` (with `nfpm`), and maybe an AUR entry.
- **Hard:** the spread of distributions (built on an older glibc so it runs on older systems), and
  file ownership, so the `bindarr` user can write to the library and read the download folder.

### FreeBSD
- **Planned:** first, pip install plus an `rc.d` service script and a guide; later a FreeBSD port
  (`pkg install bindarr`).
- **Hard:** GitHub has no FreeBSD runners (a FreeBSD VM inside a Linux runner can run the tests),
  and a port needs a maintainer and the ports review. This one waits for real interest.

## Suggested order

1. Check the guides for Docker, Synology, Unraid and TrueNAS "Install via YAML" against the public
   image.
2. Data folder defaults, the `--data` option, restart without Docker, and the "new version" notice.
   Every later step needs them.
3. A wheel on each release, a systemd file and an `rc.d` file, for Linux and FreeBSD.
4. The Windows file-name fixes, then the Windows zip, installer and service.
5. The macOS app.
6. The self-contained Linux `.tar.gz`, then `.deb` and `.rpm`.
7. Listings: Unraid Community Applications, then the TrueNAS catalog.
8. On request: a FreeBSD port, a native Synology package, other NAS boxes (QNAP, OpenMediaVault
   and Asustor all run the Docker image).
