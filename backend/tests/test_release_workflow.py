"""The release workflow: image tags without a "v" that only move forward, a parts
list and a signature from pinned tools, and the same runner and Node as the tests.
Reads the files only; nothing runs on GitHub."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"


def _read(name: str) -> str:
    return (WORKFLOWS / name).read_text(encoding="utf-8")


def _image_tags():
    script = ROOT / "scripts" / "image_tags.py"
    spec = importlib.util.spec_from_file_location("image_tags", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.tags


@pytest.mark.parametrize(
    ("version", "released", "expected"),
    [
        ("1.0.0", ["v0.9.0", "v1.0.0-beta.1", "v1.0.0"], ["1.0.0", "1.0", "1", "latest", "beta"]),
        ("v0.9.0", ["v0.9.0"], ["0.9.0", "0.9", "0", "latest", "beta"]),
        ("1.1.0-beta.1", ["v0.9.0", "v1.0.0"], ["1.1.0-beta.1", "beta"]),
        ("1.1.0-beta.10", ["v1.1.0-beta.9", "v1.1.0-beta.2"], ["1.1.0-beta.10", "beta"]),
        ("1.1.0", ["v1.0.0", "v1.1.0-beta.1", "v1.1.0-beta.2"], ["1.1.0", "1.1", "1", "latest", "beta"]),
        ("0.9.1", ["v0.9.0", "v1.0.0"], ["0.9.1", "0.9", "0"]),
        ("1.0.1", ["v1.0.0", "v1.1.0"], ["1.0.1", "1.0"]),
        ("1.1.1", ["v1.1.0", "v1.2.0-beta.1"], ["1.1.1", "1.1", "1", "latest"]),
        ("1.0.0-beta.3", ["v1.0.0"], ["1.0.0-beta.3"]),
        ("1.0.0", ["nightly", "v1.0.0"], ["1.0.0", "1.0", "1", "latest", "beta"]),
    ],
)
def test_which_image_tags_a_release_moves(version, released, expected):
    assert _image_tags()(version, released) == expected


def test_tags_move_after_signing_to_the_signed_digest():
    release = _read("release.yml")
    assert 'case "$version" in *-*) final=false ;; *) final=true ;; esac' in release
    assert "python3 scripts/image_tags.py \"$version\" $(git tag -l 'v*')" in release
    assert "fetch-depth: 0" in release
    assert "  group: ${{ github.workflow }}\n  cancel-in-progress: false" in release
    # Image tags have no "v": the git tag name never names an image.
    for line in release.splitlines():
        if "${IMAGE}:" in line or "image }}:" in line:
            assert "GITHUB_REF_NAME" not in line and "github.ref_name" not in line, line
    lines = [line.strip() for line in release.splitlines()]
    moved = [i for i, line in enumerate(lines) if '--tag "${IMAGE}:${tag}"' in line]
    assert len(moved) == 1
    assert lines.index("- name: Sign the image") < lines.index("- name: Move the other tags") < moved[0]
    assert 'docker buildx imagetools create --tag "${IMAGE}:${tag}" "${IMAGE}@${DIGEST}"' in release
    assert not any(':latest"' in line or "-t \"" in line for line in lines)
    # The GitHub release and the Homebrew tap follow :latest.
    assert "make_latest: ${{ contains(format(' {0} ', needs.check.outputs.tags), ' latest ') }}" in release
    assert "if: contains(format(' {0} ', needs.check.outputs.tags), ' latest ')" in release


def test_a_release_has_a_parts_list_and_a_signature_from_pinned_tools():
    release = _read("release.yml")
    assert re.search(r"sbom: generator=docker/buildkit-syft-scanner:[\d.]+@sha256:[0-9a-f]{64}\n", release)
    assert "provenance: mode=max" in release
    assert re.search(r"uses: actions/attest-build-provenance@[0-9a-f]{40} # v\d", release)
    assert "subject-digest: ${{ steps.manifest.outputs.digest }}" in release
    assert "push-to-registry: true" in release
    assert "id-token: write" in release and "attestations: write" in release
    assert "continue-on-error: ${{ needs.check.outputs.final != 'true' }}" in release
    assert "{{ json .SBOM }}" in release and "{{ json .Provenance }}" in release
    assert "'.[$p].SPDX | select(.spdxVersion != null)'" in release
    assert 'f="release-out/bindarr-${VERSION}-${arch}.spdx.json"' in release
    assert "gh attestation verify oci://" in release


def test_tests_and_releases_run_on_one_runner_and_one_node():
    pins = {}
    for name in ("test.yml", "release.yml"):
        text = _read(name)
        jobs = re.split(r"\n  (?=[a-z_-]+:\n)", text.split("\njobs:\n", 1)[1])
        for job in jobs:
            job_name = job.split(":", 1)[0].strip()
            if job_name == "frontend-newest":
                assert "runs-on: ubuntu-latest" in job and "check-latest: true" in job
                continue
            for runner in re.findall(r"runs-on: (\S+)", job):
                pins.setdefault("runner", set()).add(runner)
            for node in re.findall(r"node-version: '([^']+)'", job):
                pins.setdefault("node", set()).add(node)
    assert pins["runner"] == {"ubuntu-24.04"}
    assert len(pins["node"]) == 1 and re.fullmatch(r"\d+\.\d+\.\d+", next(iter(pins["node"])))
