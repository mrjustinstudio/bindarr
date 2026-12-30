#!/usr/bin/env bash
# Build the pages and start Bindarr from source on 127.0.0.1:8000 with a
# throwaway data folder (quality.yml: the browser and Lighthouse jobs).
#
#   local.sh            start it on the first-run screen (Playwright makes the account)
#   local.sh --account  also make the first account and keep its sign-in
#                       cookie in $RUNNER_TEMP/bindarr-cookie (Lighthouse)
#
# Its pages call no outside service while the library is empty; nothing
# here searches.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
TMP="${RUNNER_TEMP:-/tmp}"

(cd "$ROOT/frontend" && npm ci --no-audit --no-fund && npm run build)
python -m pip install --quiet -e "$ROOT/backend"

export BINDARR_DATA_DIR="$TMP/bindarr-data"
export BINDARR_HOST=127.0.0.1 BINDARR_PORT=8000
mkdir -p "$BINDARR_DATA_DIR"
nohup bindarr > "$TMP/bindarr.log" 2>&1 &
for _ in $(seq 1 60); do
  curl -fsS http://127.0.0.1:8000/api/health >/dev/null 2>&1 && break
  sleep 1
done
curl -fsS http://127.0.0.1:8000/api/health >/dev/null

if [ "${1:-}" = "--account" ]; then
  pass="$(head -c 24 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 24)"
  echo "::add-mask::$pass"
  curl -fsS -c "$TMP/bindarr-cookies" -H 'Content-Type: application/json' \
    -d "{\"username\":\"lighthouse\",\"password\":\"$pass\"}" http://127.0.0.1:8000/api/auth/setup >/dev/null
  cookie="$(awk '$6 == "bindarr_session" { print $7 }' "$TMP/bindarr-cookies")"
  echo "::add-mask::$cookie"
  printf '%s' "$cookie" > "$TMP/bindarr-cookie"
fi
echo "Bindarr is up at http://127.0.0.1:8000"
