#!/usr/bin/env bash
#
# Verify a Bindarr release is reachable to anonymous end users.
#
# Run it after each release (or after changing the repo, the GHCR
# package or GitHub Pages). It does anonymous-only checks, so it
# reports the same outcome that a brand-new operator's `docker pull`
# / `brew install` would hit.
#
# Usage:
#   scripts/verify-release.sh                # latest release
#   scripts/verify-release.sh v0.4.1         # a specific tag
#   scripts/verify-release.sh --full         # also pipx-install + boot the
#                                              server (slow but exhaustive)

set -u

# The GitHub owner; BINDARR_GH_OWNER overrides it.
OWNER="${BINDARR_GH_OWNER:-mrjustinstudio}"
REPO="bindarr"
TAG=""
FULL=0

for arg in "$@"; do
  case "$arg" in
    --full) FULL=1 ;;
    -h|--help)
      sed -n '3,16p' "$0" | sed 's/^# //'
      exit 0
      ;;
    *) TAG="$arg" ;;
  esac
done

# ---- output helpers ----------------------------------------------------

if [ -t 1 ]; then
  GREEN=$'\033[32m' ; RED=$'\033[31m' ; DIM=$'\033[2m' ; BOLD=$'\033[1m' ; CLR=$'\033[0m'
else
  GREEN="" ; RED="" ; DIM="" ; BOLD="" ; CLR=""
fi

PASS=0
FAIL=0
SKIP=0

pass() { printf '  %s✓%s %s\n' "$GREEN" "$CLR" "$1"; PASS=$((PASS+1)); }
fail() { printf '  %s✗%s %s\n' "$RED" "$CLR" "$1"; FAIL=$((FAIL+1)); }
skip() { printf '  %s○%s %s%s%s\n' "$DIM" "$CLR" "$DIM" "$1" "$CLR"; SKIP=$((SKIP+1)); }
section() { printf '\n%s== %s ==%s\n' "$BOLD" "$1" "$CLR"; }

need() { command -v "$1" >/dev/null 2>&1; }

# ---- preflight ---------------------------------------------------------

for cmd in curl python3; do
  if ! need "$cmd"; then
    printf 'verify-release: required tool %s not installed\n' "$cmd" >&2
    exit 2
  fi
done

# Resolve the release tag if none was given.
if [ -z "$TAG" ]; then
  if need gh; then
    TAG=$(gh release view -R "$OWNER/$REPO" --json tagName --jq .tagName 2>/dev/null || true)
  fi
  if [ -z "$TAG" ]; then
    # Fallback: anonymous GitHub API. Works only if the repo is public,
    # but that's exactly what this script is checking — so a failure
    # here is informative.
    TAG=$(curl -fsS "https://api.github.com/repos/$OWNER/$REPO/releases/latest" 2>/dev/null \
      | python3 -c "import sys,json; print(json.load(sys.stdin).get('tag_name',''))" 2>/dev/null \
      || true)
  fi
  if [ -z "$TAG" ]; then
    printf 'verify-release: could not resolve latest tag (repo may still be private)\n' >&2
    TAG="v0.4.1"
    printf 'verify-release: falling back to %s\n' "$TAG" >&2
  fi
fi
VERSION="${TAG#v}"

printf '%sBindarr release verifier%s\n' "$BOLD" "$CLR"
printf '  repo:    %s/%s\n' "$OWNER" "$REPO"
printf '  tag:     %s (version %s)\n' "$TAG" "$VERSION"
printf '  full:    %s\n' "$( [ $FULL -eq 1 ] && echo yes || echo no )"

# ---- 1. Repo visibility ------------------------------------------------
# Anonymous /repos/{owner}/{repo} returns 200 with "private": false when
# the repo is public, 404 when private. No auth header — a token would
# mask the public/private distinction we're testing.

section "Repo visibility (anonymous)"

REPO_BODY=$(curl -fsS -H "User-Agent: bindarr-verify" \
  "https://api.github.com/repos/$OWNER/$REPO" 2>/dev/null || true)

if [ -z "$REPO_BODY" ]; then
  fail "anonymous GET /repos/$OWNER/$REPO failed (repo private or rate-limited)"
else
  IS_PRIVATE=$(printf '%s' "$REPO_BODY" | python3 -c "import sys,json; print(json.load(sys.stdin).get('private',''))" 2>/dev/null || echo "")
  if [ "$IS_PRIVATE" = "False" ]; then
    pass "repo is public"
  else
    fail "repo reports private=$IS_PRIVATE"
  fi
fi

# ---- 2. Release asset download ----------------------------------------
# These are the actual URLs `brew install` and `helm install ./X.tgz`
# resolve. Anonymous + no redirect-cookies — same as an end user.

section "Release-asset anonymous download"

ASSETS=(
  "bindarr-$VERSION.tar.gz"
  "bindarr-$VERSION.tgz"
  "bindarr.rb"
  "bindarr.unraid.xml"
  "bindarr.casaos.yaml"
  "umbrel-app.yml"
  "docker-compose.yml"
)

for name in "${ASSETS[@]}"; do
  url="https://github.com/$OWNER/$REPO/releases/download/$TAG/$name"
  http=$(curl -sIL -o /dev/null -w '%{http_code}' "$url" 2>/dev/null || echo "000")
  if [ "$http" = "200" ]; then
    pass "$name → HTTP 200"
  else
    fail "$name → HTTP $http"
  fi
done

# Verify the sdist's SHA matches what the Formula declares — even when
# the URL is reachable, a divergence would mean the auto-stamper missed.
if curl -fsSL -o /tmp/_bindarr_sdist.$$ \
    "https://github.com/$OWNER/$REPO/releases/download/$TAG/bindarr-$VERSION.tar.gz" 2>/dev/null && \
   curl -fsSL -o /tmp/_bindarr_formula.$$ \
    "https://github.com/$OWNER/$REPO/releases/download/$TAG/bindarr.rb" 2>/dev/null; then
  ACTUAL=$(shasum -a 256 /tmp/_bindarr_sdist.$$ | awk '{print $1}')
  CLAIMED=$(grep '^  sha256 ' /tmp/_bindarr_formula.$$ | sed 's/^  sha256 "\(.*\)"$/\1/')
  if [ "$ACTUAL" = "$CLAIMED" ]; then
    pass "Formula sha256 matches the published sdist"
  else
    fail "Formula sha256 mismatch (formula=$CLAIMED actual=$ACTUAL)"
  fi
  rm -f /tmp/_bindarr_sdist.$$ /tmp/_bindarr_formula.$$
else
  skip "sha-vs-sdist comparison (assets unreachable)"
fi

# ---- 3. GHCR anonymous pull -------------------------------------------
# Anonymous pull = mint a no-auth token from /token, use it to GET
# /v2/<repo>/manifests/<tag>. If the package is private, /token won't
# issue a token at all; we treat that as the failure.

section "GHCR anonymous pull"

GHCR_TOKEN=$(curl -fsS \
  "https://ghcr.io/token?scope=repository:$OWNER/$REPO:pull" 2>/dev/null \
  | python3 -c "import sys,json; print(json.load(sys.stdin).get('token',''))" 2>/dev/null \
  || true)

if [ -z "$GHCR_TOKEN" ]; then
  fail "anonymous token request returned no token (package private?)"
else
  http=$(curl -sIL -H "Authorization: Bearer $GHCR_TOKEN" \
    -H "Accept: application/vnd.oci.image.index.v1+json,application/vnd.docker.distribution.manifest.list.v2+json" \
    "https://ghcr.io/v2/$OWNER/$REPO/manifests/$VERSION" \
    -o /dev/null -w '%{http_code}' 2>/dev/null || echo "000")
  if [ "$http" = "200" ]; then
    pass "manifest /v2/$OWNER/$REPO/manifests/$VERSION → HTTP 200"

    # Inspect arches.
    body=$(curl -fsS -H "Authorization: Bearer $GHCR_TOKEN" \
      -H "Accept: application/vnd.oci.image.index.v1+json,application/vnd.docker.distribution.manifest.list.v2+json" \
      "https://ghcr.io/v2/$OWNER/$REPO/manifests/$VERSION" 2>/dev/null || echo "")
    arches=$(printf '%s' "$body" | python3 -c "
import sys, json
m = json.load(sys.stdin)
arches = sorted({p.get('platform', {}).get('architecture') for p in m.get('manifests', []) if p.get('platform', {}).get('architecture') not in (None, 'unknown')})
print(','.join(arches))
" 2>/dev/null || echo "")
    if printf '%s' "$arches" | grep -q amd64 && printf '%s' "$arches" | grep -q arm64; then
      pass "multi-arch manifest covers amd64 + arm64"
    else
      fail "manifest is missing an arch: got '$arches'"
    fi
  else
    fail "manifest GET → HTTP $http"
  fi
fi

# ---- 4. Helm chart-repo (GitHub Pages) --------------------------------

section "Helm chart-repo (gh-pages)"

INDEX_URL="https://$OWNER.github.io/$REPO/index.yaml"
http=$(curl -sIL -o /dev/null -w '%{http_code}' "$INDEX_URL" 2>/dev/null || echo "000")
if [ "$http" = "200" ]; then
  pass "$INDEX_URL → HTTP 200"
  # Confirm our chart is listed and the version matches.
  found=$(curl -fsS "$INDEX_URL" 2>/dev/null \
    | python3 -c "
import sys
try:
  import yaml
except ImportError:
  print('no-pyyaml')
  sys.exit(0)
data = yaml.safe_load(sys.stdin)
entries = data.get('entries', {}).get('bindarr', [])
versions = sorted({e.get('version') for e in entries})
print(','.join(versions))
" 2>/dev/null || echo "")
  case "$found" in
    no-pyyaml)
      skip "chart-version listing (PyYAML not available — pip install pyyaml to enable)"
      ;;
    *"$VERSION"*)
      pass "chart $VERSION listed in index"
      ;;
    "")
      fail "could not parse index.yaml"
      ;;
    *)
      fail "chart $VERSION not in index (found: $found)"
      ;;
  esac
else
  fail "$INDEX_URL → HTTP $http (Pages not enabled?)"
fi

# ---- 5. Homebrew tap public + formula matches ------------------------

section "Homebrew tap"

TAP_FORMULA_URL="https://raw.githubusercontent.com/$OWNER/homebrew-tap/main/Formula/bindarr.rb"
TAP_BODY=$(curl -fsS "$TAP_FORMULA_URL" 2>/dev/null || true)
if [ -z "$TAP_BODY" ]; then
  fail "tap formula not reachable at $TAP_FORMULA_URL"
else
  pass "tap formula reachable"
  TAP_VERSION=$(printf '%s' "$TAP_BODY" | grep '^  url ' | sed -E 's|.*/v([^/]+)/.*|\1|')
  if [ "$TAP_VERSION" = "$VERSION" ]; then
    pass "tap formula version is $VERSION (auto-sync worked)"
  else
    fail "tap formula version is $TAP_VERSION (expected $VERSION)"
  fi
fi

# ---- 6. Optional: full install via pipx + boot test ------------------

if [ $FULL -eq 1 ]; then
  section "Full pipx install + boot smoke (--full)"

  if ! need pipx; then
    skip "pipx not installed (brew install pipx)"
  else
    SDIST_URL="https://github.com/$OWNER/$REPO/releases/download/$TAG/bindarr-$VERSION.tar.gz"
    if pipx install "$SDIST_URL" --force >/dev/null 2>&1; then
      pass "pipx install $SDIST_URL"
      BIN="$(pipx environment --value PIPX_BIN_DIR 2>/dev/null || echo $HOME/.local/bin)/bindarr"
      if [ -x "$BIN" ]; then
        TMP=$(mktemp -d)
        BINDARR_DATA_DIR=$TMP BINDARR_PORT=8765 "$BIN" >/dev/null 2>&1 &
        SPID=$!
        for i in 1 2 3 4 5 6 7 8 9 10; do
          if curl -fsS http://127.0.0.1:8765/api/system/status >/dev/null 2>&1; then break; fi
          sleep 0.5
        done
        body=$(curl -fsS http://127.0.0.1:8765/api/system/status 2>/dev/null || true)
        served_version=$(printf '%s' "$body" | python3 -c "import sys,json; print(json.load(sys.stdin).get('version',''))" 2>/dev/null || echo "")
        if [ "$served_version" = "$VERSION" ]; then
          pass "live server reports version $VERSION"
        else
          fail "live server version was '$served_version' (expected $VERSION)"
        fi
        # UI smoke
        ui_http=$(curl -sIL -o /dev/null -w '%{http_code}' http://127.0.0.1:8765/ 2>/dev/null || echo "000")
        if [ "$ui_http" = "200" ]; then
          pass "UI / → HTTP 200"
        else
          fail "UI / → HTTP $ui_http"
        fi
        kill $SPID 2>/dev/null
        wait $SPID 2>/dev/null
        rm -rf "$TMP"
      else
        fail "pipx install reported success but no bindarr binary at $BIN"
      fi
      pipx uninstall bindarr >/dev/null 2>&1
    else
      fail "pipx install $SDIST_URL"
    fi
  fi
fi

# ---- summary -----------------------------------------------------------

printf '\n%s' "$BOLD"
printf '%d passed, %d failed, %d skipped' "$PASS" "$FAIL" "$SKIP"
printf '%s\n' "$CLR"

if [ $FAIL -gt 0 ]; then
  printf '\n%sFix the failing checks. Common causes:%s\n' "$BOLD" "$CLR"
  printf '  - Repo still private:  Settings → Change visibility → Public\n'
  printf '  - GHCR pkg private:    https://github.com/users/%s/packages/container/%s/settings\n' "$OWNER" "$REPO"
  printf '  - Pages not enabled:   Settings → Pages → Source: gh-pages branch\n'
  exit 1
fi
exit 0
