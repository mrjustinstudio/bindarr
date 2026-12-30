#!/usr/bin/env bash
# A throwaway Bindarr for the checks that need one running
# (.github/workflows/quality.yml), from the image the image job built
# (bindarr-image.tar.gz in the working folder). Made-up account only.
#
#   sandbox.sh start         start it, make the first account and an API key
#   sandbox.sh schemathesis  odd input to every route in docs/openapi.json: no 500s
#   sandbox.sh zap           OWASP ZAP's baseline look, signed in
#
# 1. Shut in: before it starts, the runner refuses every new connection from
#    the containers' network to anything outside it, so nothing a check makes
#    it do (a fuzzed search, say) reaches Google Books, ComicVine or anyone
#    else. It can still answer this runner. A test connection proves the wall.
# 2. On http://127.0.0.1:8000, as this runner's user (PUID/PGID), with an
#    empty data folder.
# 3. The password and the key are made for this run, masked, never printed.
set -euo pipefail

NAME=bindarr-sandbox
IMAGE=bindarr-ci:test
URL=http://127.0.0.1:8000
STATE="${RUNNER_TEMP:-/tmp}/bindarr-sandbox"
ZAP_IMAGE='ghcr.io/zaproxy/zaproxy:2.17.1@sha256:d0fa70b1d435b883ed66ab97f8b50a5406dc75e9fbaeef80a8884293c8f9437c'
mkdir -p "$STATE/data"

start() {
  docker load --input bindarr-image.tar.gz

  local subnet
  subnet="$(docker network inspect bridge --format '{{(index .IPAM.Config 0).Subnet}}')"
  sudo iptables -I DOCKER-USER -s "$subnet" ! -d "$subnet" -m conntrack --ctstate NEW -j REJECT
  echo "The copy's network ($subnet) can't start connections outside itself"

  docker run --detach --name "$NAME" \
    --publish 127.0.0.1:8000:8000 \
    --env PUID="$(id -u)" --env PGID="$(id -g)" \
    --volume "$STATE/data:/data" \
    "$IMAGE" >/dev/null
  for _ in $(seq 1 90); do
    curl --silent --fail "$URL/api/health" >/dev/null 2>&1 && break
    sleep 1
  done
  if ! curl --silent --fail "$URL/api/health" >/dev/null; then
    docker logs "$NAME" 2>&1 | tail -100
    exit 1
  fi

  if docker exec "$NAME" python -c "import socket; socket.create_connection(('1.1.1.1', 443), timeout=5)" 2>/dev/null; then
    echo "The copy reached the internet: the wall isn't up" >&2
    exit 1
  fi
  echo "Checked: the copy can't reach the internet"

  # First run: the admin account, then an API key for the scanners.
  local pass key
  pass="$(head -c 24 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 24)"
  echo "::add-mask::$pass"
  curl -fsS -c "$STATE/cookies" -H 'Content-Type: application/json' -H 'X-Requested-With: bindarr' \
    -d "{\"username\":\"scanner\",\"password\":\"$pass\"}" "$URL/api/auth/setup" >/dev/null
  key="$(curl -fsS -b "$STATE/cookies" -H 'X-Requested-With: bindarr' -X POST "$URL/api/security/api-key/generate" \
    | python3 -c 'import json,sys; print(json.load(sys.stdin)["api_key"])')"
  echo "::add-mask::$key"
  printf '%s' "$key" > "$STATE/key"
  echo "$URL" > "$STATE/url"  # for scripts/ci/signed_out.py
  echo "Bindarr is up at $URL with no way out."
}

schemathesis_run() {
  # Schemathesis comes from the job's own venv (quality.yml), never the app's.
  # docs/openapi.json is the published part of the API: it leaves out sign-in,
  # keys, users, Restart and Shut down, so nothing here can end the scan's
  # key. They are left out by name too, in case one is ever published; the
  # backend tests give them odd input instead (tests/test_left_out_routes.py).
  # A run whose key stopped working answers only 401s and would pass, so
  # "Authentication failed" in its report fails the job.
  local out="$STATE/schemathesis.txt"
  set +e
  "${ST:-st}" run docs/openapi.json --url "$URL" \
    --header "X-Api-Key: $(cat "$STATE/key")" \
    --checks not_a_server_error \
    --exclude-path-regex '^/api/(auth|users|security)(/|$)|^/api/system/(restart|shutdown|restore)' \
    --max-examples 25 --workers 1 --seed 20261230 \
    --suppress-health-check all \
    --request-timeout 20 2>&1 | tee "$out"
  local code=${PIPESTATUS[0]}
  set -e
  if sed 's/\x1b\[[0-9;]*m//g' "$out" | grep -qi "authentication failed"; then
    echo "::error::Schemathesis reported Authentication failed: its key stopped working, so most routes went untried"
    return 1
  fi
  return "$code"
}

zap_run() {
  mkdir -p "$STATE/zap"
  cp .github/zap/rules.tsv "$STATE/zap/"
  chmod -R a+rwX "$STATE/zap"
  # Any warning fails, apart from the notes rules.tsv lists. -j adds ZAP's
  # browser crawler: the pages are drawn by JavaScript, so the plain crawler
  # only ever finds the front page.
  docker run --rm --network host --volume "$STATE/zap:/zap/wrk:rw" \
    --env ZAP_AUTH_HEADER=X-Api-Key \
    --env ZAP_AUTH_HEADER_VALUE="$(cat "$STATE/key")" \
    --env ZAP_AUTH_HEADER_SITE=127.0.0.1 \
    "$ZAP_IMAGE" \
    zap-baseline.py -t "$URL/" -j -c rules.tsv -m 3 -r report.html
}

case "${1:-}" in
  start) start ;;
  schemathesis) schemathesis_run ;;
  zap) zap_run ;;
  *) echo "usage: $0 start|schemathesis|zap" >&2; exit 2 ;;
esac
