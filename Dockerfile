# --- frontend build ---
# No `--platform=$BUILDPLATFORM` here: Synology Container Manager's classic
# builder (no BuildKit) doesn't know it. Multi-arch release builds run this
# stage under QEMU on arm64 too; slower, but the JS/CSS output is the same.
FROM node:26-alpine AS frontend
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json* ./
RUN npm install
COPY frontend/ ./
RUN npm run build

# --- backend ---
FROM python:3.15-slim AS runtime
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

COPY backend/pyproject.toml ./
COPY backend/bindarr ./bindarr

# Drop the built UI into the package's static dir BEFORE pip install so
# the wheel ships with the assets (main.py mounts them from
# site-packages/bindarr/static at runtime).
COPY --from=frontend /app/backend/bindarr/static ./bindarr/static

# Then pip goes, with the copy Python keeps for ensurepip: pip carries its
# own setuptools, which image scanners report, and nothing at run time uses
# either (hatchling builds the package).
RUN pip install . \
 && python -m pip uninstall --yes pip \
 && rm -rf /usr/local/lib/python3*/ensurepip/_bundled \
 && ! python -c "import pip" 2>/dev/null
# The license and the third-party notices travel with the image.
COPY LICENSE THIRD_PARTY.md /app/

# Bindarr runs as PUID:PGID (default 1000:1000), not root, like the *arr
# images: the entrypoint hands the data folder to that user once, then
# switches to it (backend/bindarr/container.py). PUID=0 keeps running as root.
# Set PUID/PGID to the user your download client runs as, so imports can
# hardlink its files.
ENV BINDARR_DATA_DIR=/data PUID=1000 PGID=1000 UMASK=022
VOLUME ["/data"]
EXPOSE 8000

# Probe /api/system/status with stdlib only — no curl in slim image.
# Lets Docker, Synology, Unraid, k8s surface health without extra
# dependencies. start-period covers init_db + first lifespan run.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,sys; \
sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/system/status', timeout=4).status == 200 else 1)"

# Reviewed: the image starts as root only to hand /data to PUID:PGID once, then drops to
# them before the server or any command runs (backend/bindarr/container.py), the way the
# *arr images do. It stays root only if someone sets PUID=0 themselves.
# nosemgrep: dockerfile.security.missing-user-entrypoint.missing-user-entrypoint
ENTRYPOINT ["python", "-m", "bindarr.container"]
# nosemgrep: dockerfile.security.missing-user.missing-user
CMD ["bindarr"]
