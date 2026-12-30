# Bindarr on Synology

Step-by-step install for DSM 7.2+ (Container Manager) and DSM 7.0/7.1
(legacy Docker package). Two paths: GUI via Container Manager, or
SSH + `docker compose`. Both end up with the same running container.

---

## Prerequisites

- DSM 7.0 or later (DSM 7.2+ recommended — the Container Manager UI
  is cleaner than legacy Docker)
- Container Manager package installed (Package Center → search →
  install). On 7.2+ this replaces the older "Docker" package.
- Multi-arch image works on both x86 (DS+ / DS-RS / DVA) and ARM
  (DS-J / DS / some DS+ models) — Docker picks the right variant
  automatically.
- About 100 MB of free disk for the container image, plus whatever
  you allocate for the SQLite + library mount.
- The user and group IDs Bindarr should run as (it doesn't run as root).
  Use the account that owns your books and downloads: SSH in and run
  `id <user>`. Synology's first user is usually `uid=1026`, and the
  `users` group is `gid=100`.

---

## Path A — Container Manager UI (recommended)

### 1. Add GHCR as a registry

Container Manager → **Registry** → gear icon (top right) → **Settings**
→ **Add** → fill in:

- **Registry name:** `GHCR`
- **Registry URL:** `https://ghcr.io`
- Leave the username and password empty: the image is public.

Save. The dropdown next to the search bar now offers GHCR alongside
Docker Hub.

### 2. Pull the image

Registry → switch the dropdown to **GHCR** → search `bindarr` →
select `mrjustinstudio/bindarr` → **Download**. When prompted for a
tag pick a version such as `0.7.1` (or `latest` to follow the newest release).

### 3. Prepare the host folders

File Station → create:

- `/volume1/docker/bindarr/data` (Bindarr's SQLite + runtime state)
- `/volume1/docker/bindarr/data/backups` (auto-rotated DB snapshots
  land here once Bindarr starts)

Optional but recommended for any non-tiny library:

- A separate share that holds your books, e.g. `/volume1/Books`. Map
  that to `/library` inside the container so library files and the
  database live on different volumes.

### 4. Create the container

Container Manager → **Container** → **Create** → pick the downloaded
`mrjustinstudio/bindarr` image → **Next**.

**General**

- Container name: `bindarr`
- Enable auto-restart: ✓
- Resource limits: leave default unless you've got a tight box

**Advanced (port + volume + env)**

| Section | Setting |
|---|---|
| Port settings | Local `8000` → Container `8000` (TCP) |
| Volume settings | Bind `/volume1/docker/bindarr/data` → `/data` (read/write) |
| Volume settings (optional) | Bind `/volume1/Books` → `/library` (read/write) |
| Environment | `BINDARR_DATA_DIR=/data` |
| Environment | `PUID=1026` and `PGID=100` (your IDs from the prerequisites) |
| Environment (if you mounted /library) | `BINDARR_LIBRARY_DIR=/library` |
| Environment (optional) | `BINDARR_LOG_LEVEL=INFO` |

Network: leave on **bridge**. Bindarr doesn't need host networking.

**Apply** → **Done**. The container starts.

### 5. Reach the UI

Open `http://<synology-ip>:8000` in a browser. The first page asks you
to create the admin account (username and a password of at least 8
characters); nothing else works until that's done. Then you land on the
Dashboard with empty stats. Health probe: `http://<synology-ip>:8000/api/system/status`
should return `{"app":"bindarr","version":"0.7.1",...}`.

---

## Path B — SSH + `docker compose`

Faster if you're comfortable on the command line, and one-step
upgrades via `docker compose pull && docker compose up -d`.

### 1. Enable SSH

Control Panel → Terminal & SNMP → ✓ "Enable SSH service" → Apply.

### 2. SSH in + prepare the workspace

```sh
ssh admin@<synology-ip>
sudo -i
mkdir -p /volume1/docker/bindarr/data
cd /volume1/docker/bindarr
```

### 3. Grab the bundled `docker-compose.yml`

The repo has a ready-to-use compose file. Easiest path is to
download it on your laptop and `scp` it over:

```sh
# On your laptop:
curl -fsSLo /tmp/docker-compose.yml https://raw.githubusercontent.com/mrjustinstudio/bindarr/main/docker-compose.yml
scp /tmp/docker-compose.yml admin@<synology-ip>:/volume1/docker/bindarr/
```

(Or paste the file in via the SSH session — it's small.)

The shipped compose file uses `ghcr.io/mrjustinstudio/bindarr:latest`,
maps `8000:8000`, mounts `./data:/data`, and sets
`BINDARR_DATA_DIR=/data` and `PUID`/`PGID` (default 1000). Edit it before
`up`: set `PUID`/`PGID` to your IDs, and add a separate `/library` mount
or a pinned tag (`:0.7.1`) if you want.

### 4. Bring it up

```sh
docker compose up -d
docker logs -f bindarr   # watch first-run init; Ctrl+C when settled
```

Reach `http://<synology-ip>:8000` and create the admin account.

---

## First-run configuration

Open Settings (gear icon in the sidebar, above System) and walk through:

1. **Host tab** — confirm Bind / Port reflect what you expect; adjust
   Log Level if you want debug output.
2. **Connections tab** — drop in:
   - Prowlarr URL + API key (Settings → Indexers in Prowlarr to copy
     the key)
   - Your download client: qBittorrent URL + username/password
     (typically `http://<synology-ip>:<qbit-port>`), or Deluge,
     Transmission or SABnzbd (Usenet; URL + API key). With more than
     one set up, pick which one Bindarr uses under "Download client".
   - Optional: Google Books / Hardcover / ComicVine API keys for
     metadata.
3. **Quality tab** — review the four per-format quality profiles
   (ebook / audiobook / comic / magazine). Defaults work; reorder
   format priority if you have a preference.
4. **System → Tasks** — defaults are sensible (watcher 30s, grab
   30min, discovery 6h, rescan 24h). Tighten under "Show Advanced"
   if you want.
5. **Notifications** — Discord webhook, ntfy, Slack, Pushover, SMTP
   are all optional.
6. **Security tab** — generate an API key for any external
   integrations (downloaders, requesters). Sign-in (Forms) is on from
   the first run; you can change the password here, or turn sign-in off
   if Bindarr only runs on a network you trust.
7. **Save changes** — every staged edit lands in one shot when you
   click the green button at the top.

After saving, click **Test connection** under each integration to
confirm the credentials work.

---

## Backups

Bindarr auto-snapshots the SQLite DB every 24h to
`/data/backups/bindarr-YYYYMMDD-HHMMSS.db` and keeps the most recent
N (default 7, set in System → Backup).

Manual snapshot anytime:

```sh
# Via Container Manager → Action → Open Terminal:
bindarr backup
```

Restore a snapshot (requires a restart):

```sh
bindarr restore /data/backups/bindarr-20260507-203044.db
# Container Manager → Container → bindarr → Restart
```

For host-side backups, the entire `/volume1/docker/bindarr/data` folder
is what Hyper Backup wants — point a job at it and you're covered.

---

## Upgrades

### Path A (Container Manager UI)

1. Registry → GHCR → re-search `bindarr` → **Download** the new tag
2. Container → bindarr → **Action** → **Reset** → choose the new image
3. Existing volumes + env are preserved across the reset

### Path B (SSH)

```sh
cd /volume1/docker/bindarr
docker compose pull
docker compose up -d
docker logs -f bindarr      # confirm startup
```

The `bindarr.db.bak-<timestamp>` file rotated by `bindarr restore`
also doubles as a pre-upgrade rollback safety net for upgrades that
include schema migrations.

---

## Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| `docker pull` returns 403 / "denied" | A stale `docker login` for ghcr.io. Run `docker logout ghcr.io` and pull again; the image needs no sign-in. |
| Container starts but UI is blank | Frontend chunk failed to load. Hard-refresh (`Cmd-Shift-R` / `Ctrl-Shift-R`). Check `docker logs bindarr` for errors. |
| `Permission denied` writing to `/data` or the library | Bindarr runs as `PUID`:`PGID`, not root. It hands `/data` to that user on start, but never changes a separate `/library` mount. Set `PUID`/`PGID` to the folder's owner (`id <user>` over SSH), or give that user write access in File Station. |
| Imports use twice the disk space | Bindarr couldn't hardlink the download, so it copied it. Run Bindarr as the same user as your download client, with downloads and library on the same volume. |
| Connections tab tests fail with "connection refused" | Prowlarr or download client URL points at a host the container can't reach. From the container's perspective, `localhost` means the container itself, not the Synology — use the Synology's LAN IP or the docker network alias. |
| `Test connection` button is greyed out | You have unsaved changes in Settings — the test would hit stale config. Click Save changes first. |
| Forgot the password | Ask an admin to reset it in **Settings → Users**. If no admin can sign in: Container Manager → bindarr → **Action** → **Open Terminal** (or `docker exec -it bindarr sh`), run `bindarr reset-auth`, restart, and create a new admin on the first page (it removes every account). |
| Browser warns about HTTPS cert | Bindarr serves plain HTTP; if you want HTTPS, front it with a reverse proxy (Caddy, Nginx, Synology's built-in reverse proxy under Control Panel → Login Portal → Advanced). |

---

## Checking a release

`scripts/verify-release.sh` in the source repo checks, without signing
in anywhere, that a release's image, Helm chart and assets can be
downloaded by anyone.
