# homebrew-tap

Homebrew tap for [Bindarr](https://github.com/mrjustinstudio/bindarr).

## Usage

```sh
brew tap mrjustinstudio/tap
brew install bindarr
brew services start bindarr        # daemon under launchd / Linux systemd
```

## How this stays in sync

`Formula/bindarr.rb` is **auto-pushed** to this repo by the
[Bindarr release pipeline](https://github.com/mrjustinstudio/bindarr/blob/main/.github/workflows/release.yml).
Every `v*.*.*` tag on the source repo:

1. Builds + uploads the Python sdist as a Release asset.
2. Computes its SHA256.
3. Rewrites `url:` and `sha256:` in the canonical Formula source at
   [`packaging/homebrew/bindarr.rb`](https://github.com/mrjustinstudio/bindarr/blob/main/packaging/homebrew/bindarr.rb).
4. Pushes the updated file here as `Formula/bindarr.rb` (gated on the
   `HOMEBREW_TAP_TOKEN` secret being set on the source repo).

So this repo's only mutation pattern is bot-driven version bumps. Don't
hand-edit `Formula/bindarr.rb` — your edits will be overwritten on the
next release. File issues against the source repo instead.

## How auth works

`tap_sync` in the bindarr release pipeline pushes via SSH using a
**deploy key** scoped to this repo. The keypair was generated once,
the public half installed here as a writable deploy key, the private
half stored as the `HOMEBREW_TAP_DEPLOY_KEY` secret on the bindarr
repo. No PATs, no broader account access — the key can only push to
this single repo.

If the secret is ever removed or rotated, the release pipeline skips
the tap sync gracefully — the Formula is still attached to each
GitHub Release as a downloadable asset.

To rotate the key, follow the same procedure that bootstrapped it:

```sh
TMP=$(mktemp -d)
ssh-keygen -t ed25519 -f "$TMP/key" -N "" -C "bindarr-release-bot@homebrew-tap"

# Add the new public key as a writable deploy key (delete the old one first via gh api or the web UI).
gh api -X POST repos/mrjustinstudio/homebrew-tap/keys \
  -f title="bindarr-release-bot" \
  -f "key=$(cat $TMP/key.pub)" \
  -F read_only=false

# Replace the secret on the bindarr repo.
gh secret set HOMEBREW_TAP_DEPLOY_KEY -R mrjustinstudio/bindarr < "$TMP/key"
rm -rf "$TMP"
```
