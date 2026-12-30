"""The quality checks (.github/workflows/quality.yml) only read the code and
use pinned tools: every action at a full commit, every tool image at a digest,
automatic runs only in the public repository, and the throwaway copy behind a
wall it proves before any check runs (scripts/ci/sandbox.sh)."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
QUALITY = ROOT / ".github" / "workflows" / "quality.yml"
SANDBOX = ROOT / "scripts" / "ci" / "sandbox.sh"


def _workflow() -> dict:
    return yaml.safe_load(QUALITY.read_text(encoding="utf-8"))


def test_quality_checks_only_read_and_use_pinned_tools():
    wf = _workflow()
    assert wf["permissions"] == {"contents": "read"}
    text = QUALITY.read_text(encoding="utf-8") + SANDBOX.read_text(encoding="utf-8")
    assert "secrets." not in text
    for name, job in wf["jobs"].items():
        assert "permissions" not in job, name
        assert job["timeout-minutes"], name
        # Automatic runs only in the public repository; by hand anywhere.
        assert job["if"] == (
            "github.repository == 'mrjustinstudio/bindarr' || github.event_name == 'workflow_dispatch'"
        ), name
        for step in job["steps"]:
            if "uses" in step:
                assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", step["uses"]), (name, step["uses"])
            if step.get("uses", "").startswith("actions/checkout@"):
                assert step["with"]["persist-credentials"] is False, name
    images = re.findall(r"(?:ghcr\.io|semgrep)/[\w./-]+:[\w.-]+(?:@sha256:[0-9a-f]{64})?", text)
    assert images and all("@sha256:" in i for i in images), images
    assert "schemathesis==" in text and "@lhci/cli@0." in text


def test_the_throwaway_copy_cannot_reach_the_internet():
    sh = SANDBOX.read_text(encoding="utf-8")
    assert "iptables -I DOCKER-USER" in sh and "--ctstate NEW -j REJECT" in sh
    # The wall is proved, and the copy only answers this runner.
    assert "1.1.1.1" in sh and "the wall isn't up" in sh
    assert "--publish 127.0.0.1:8000:8000" in sh
    # Made-up secrets are masked before anything could print them.
    assert sh.count("::add-mask::") >= 2


def test_browser_journeys_keep_nothing_typed():
    config = (ROOT / "frontend" / "e2e" / "playwright.config.js").read_text(encoding="utf-8")
    assert "trace: 'off'" in config and "video: 'off'" in config


def test_every_action_in_every_workflow_is_pinned_to_a_commit():
    for wf_path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        wf = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
        for name, job in wf["jobs"].items():
            for step in job.get("steps", []):
                if "uses" in step:
                    assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", step["uses"]), (wf_path.name, name, step["uses"])


def test_codeql_keeps_its_results_here_and_fails_on_unreviewed_ones():
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "codeql.yml").read_text(encoding="utf-8"))
    assert wf["permissions"] == {"contents": "read"}
    job = wf["jobs"]["codeql"]
    assert job["permissions"] == {"contents": "read", "actions": "read"}
    analyze = next(s for s in job["steps"] if "codeql-action/analyze" in s.get("uses", ""))
    assert analyze["with"]["upload"] == "never" and analyze["with"]["upload-database"] is False
    assert job["steps"][-1]["run"] == "python3 .github/scripts/codeql_check.py"
    assert (ROOT / ".github" / "scripts" / "codeql_check.py").is_file()


def test_semgrep_reads_the_workflows_and_lighthouse_retries_a_crash():
    text = QUALITY.read_text(encoding="utf-8")
    assert "--config p/dockerfile --config p/github-actions" in text and ".github/workflows" in text
    assert "trying once more" in text
