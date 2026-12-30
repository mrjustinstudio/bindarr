# Releasing Bindarr

## The first public commit

The public repository (github.com/mrjustinstudio/bindarr) starts with one clean commit, made
from the private repository with its `scripts/public-tree.sh`. That script isn't in the
public tree, and neither is anything else listed in `.public-exclude`. Never make the public
repository from a plain copy of a working folder.

1. In the private repository, commit everything on `main` and check that the tests pass.
2. Make the tree, check it and commit it as the studio:

   ```sh
   scripts/public-tree.sh ../bindarr-public --commit
   ```

   The script stops if the working tree isn't clean, if an excluded path is left, or if it
   finds the owner's names. The commit's author and committer are both
   `Mr. Justin Studio <hello@mrjustin.studio>`, whatever this machine's git identity is. The
   script checks that before it finishes.
3. Create the empty public repository on GitHub (no README, no license), then push:

   ```sh
   git -C ../bindarr-public remote add origin git@github.com:mrjustinstudio/bindarr.git
   git -C ../bindarr-public push -u origin main
   ```

Later public changes are commits in the public repository, made with the same identity.

## A release

1. Set the version in `backend/pyproject.toml` and `frontend/package.json` (they must match).
2. In `CHANGELOG.md`, move the `[Unreleased]` notes under the new version and give it today's
   date.
3. Commit, then tag that commit `v<version>` (for example `v0.7.0`) and push the tag.

Image tags have no `v` (`v1.2.0` publishes `:1.2.0`). Which other tags move
(`scripts/image_tags.py`, from every version tag in the repository):

1. A tag with a hyphen (`v1.2.0-beta.1`) is a pre-release: `:1.2.0-beta.1` and `:beta`. The
   GitHub release is marked Pre-release and the Homebrew tap stays on the last full release.
2. Any other tag is a full release: `:1.2.0`, `:1.2`, `:1`, `:latest` and `:beta`, marked Latest.
3. A tag only moves forward: an older fix (`v0.9.1` after `v1.0.0`) gets `:0.9.1` and `:0.9`,
   and leaves `:0`, `:latest`, `:beta`, the Latest mark and the tap on the newer release.

Releases run one at a time, in the order the tags were pushed.

The `Release` workflow (`.github/workflows/release.yml`) then:

- stops if the tag isn't `v` plus the version in `backend/pyproject.toml`, or if the two
  version files disagree;
- runs ruff, pytest, ESLint and Vitest on the tagged commit, and builds nothing if they fail;
- builds the amd64 and arm64 images with a build record (provenance) and a parts list (SBOM,
  from Docker's scanner pinned by digest), pushes them to `ghcr.io/mrjustinstudio/bindarr` as
  `<version>`, signs that image (`actions/attest-build-provenance`, pinned by commit), then
  moves the other tags to the signed digest. A missing signature stops a full release; a
  pre-release goes on with a warning;
- attaches `bindarr-<version>-provenance.json` and one SPDX parts list per platform, and adds
  the image tags and the `gh attestation verify` command to the release notes;
- attaches the Python sdist, the Helm chart, the Homebrew formula, the Unraid, CasaOS and
  Umbrel files (Umbrel pinned to the image's version and digest), the changelog and the
  license to the GitHub release;
- publishes the Helm chart to the `gh-pages` branch, and the formula to the tap repository
  when its deploy key is set.

Afterwards, `scripts/verify-release.sh` checks what a new user would see (anonymous image
pull, Helm repo, Homebrew tap).

Every job runs on `ubuntu-24.04` with Node 26.13.1, the same as `test.yml`, so a release never
meets a machine the tests didn't. `test.yml`'s `frontend-newest` job runs the frontend checks on
`ubuntu-latest` and the newest Node 26; once it has passed there for a while, move the pins
forward together (a test checks they agree). Signing works once the release runs on the
public repository (GitHub signs for public repositories on the free plan).

## Owner steps after the first release

The first release creates some things that only the owner can finish on GitHub:

1. **Make the image public.** The first push creates the `bindarr` package under the
   organisation as private. In GitHub, open the organisation's **Packages → bindarr →
   Package settings** and set the visibility to **Public**. Until then, `docker pull` asks
   for a sign-in.
2. **Turn on GitHub Pages for the Helm chart.** After the first release has made the
   `gh-pages` branch, open the repository's **Settings → Pages** and choose **Deploy from a
   branch**, branch `gh-pages`, folder `/ (root)`. Then
   `helm repo add bindarr https://mrjustinstudio.github.io/bindarr` works.
3. **Create the Homebrew tap.** Create the public repository `mrjustinstudio/homebrew-tap`
   and copy `packaging/homebrew-tap/` into it as its first commit (the same studio identity).
   Make an SSH key pair, add the public half to that repository as a deploy key with write
   access, and add the private half to the bindarr repository as the Actions secret
   `HOMEBREW_TAP_DEPLOY_KEY`. Later releases then update the formula there by themselves.
   Without the secret the release skips this step and only attaches the formula.
4. Run `scripts/verify-release.sh` to check all three.
