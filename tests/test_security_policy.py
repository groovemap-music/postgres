"""SECURITY.md says where to report a vulnerability and how a fix ships, and states only what the repository does."""

from __future__ import annotations

import re
from pathlib import Path

import image_inputs


ROOT = Path(__file__).resolve().parents[1]
SECURITY = ROOT / "SECURITY.md"
README = (ROOT / "README.md").read_text()
PINS = (ROOT / "docs/pins.md").read_text()
CI = (ROOT / ".github/workflows/ci.yml").read_text()
RELEASE = (ROOT / ".github/workflows/release.yml").read_text()
DEPENDABOT = (ROOT / ".github/dependabot.yml").read_text()
ADVISORY_FORM = "https://github.com/groovemap-music/postgres/security/advisories/new"
LINE = re.compile(r"^\| `(?P<line>v\d+\.x\.y)` \| `(?P<branch>[\w./-]+)` \| `(?P<base>postgres:\d+-alpine)` \|", re.MULTILINE)
WINDOW = re.compile(r"\*\*at most (\d+) days\*\*")
SUPPORT_END = re.compile(r"supported until (\d{4}-\d{2}-\d{2})")
BLANK = re.compile(r"owner to fill|fill in|\bTODO\b|\bTBD\b|states one yet", re.IGNORECASE)
SCANNERS = re.compile(r"trivy|grype|scout|scan-action|upload-sarif|security-events", re.IGNORECASE)


def _policy() -> str:
    assert SECURITY.is_file(), "SECURITY.md is missing: nothing says where to report a vulnerability"
    return SECURITY.read_text()


def _section(text: str, heading: str) -> str:
    return text.split(f"## {heading}\n", 1)[1].split("\n## ", 1)[0]


def test_reports_go_to_this_repositorys_private_advisory_form() -> None:
    policy = _section(_policy(), "Reporting a vulnerability")
    assert ADVISORY_FORM in policy
    assert "do not open a public issue" in policy
    assert "acknowledge" in policy


def test_supported_lines_are_the_readmes_release_lines() -> None:
    supported = [m.group("line", "branch", "base") for m in LINE.finditer(_section(_policy(), "Supported versions"))]
    released = [m.group("line", "branch", "base") for m in LINE.finditer(_section(README, "Release lines"))]
    assert supported == released == [("v19.x.y", "main", "postgres:19-alpine"), ("v18.x.y", "release/18", "postgres:18-alpine")]


def test_it_leaves_no_blank_for_the_owner() -> None:
    assert BLANK.findall(_policy()) == []


def test_the_18_lines_support_end_is_the_readmes() -> None:
    policy = _section(_policy(), "Supported versions")
    assert SUPPORT_END.findall(policy) == SUPPORT_END.findall(_section(README, "Release lines")) == ["2027-03-31"]
    assert "| `v18.x.y` | `release/18` | `postgres:18-alpine` | until 2027-03-31 |" in policy
    # The weekly check of release/18's pgvector pin stops after the same day.
    assert image_inputs.RELEASE_18_SUPPORT_END.isoformat() == "2027-03-31"
    assert "checks `release/18` until 2027-03-31" in " ".join(_section(_policy(), "How a fix reaches a release").split())


def test_a_pgvector_security_release_has_a_target() -> None:
    policy = " ".join(_section(_policy(), "How a fix reaches a release").split())
    assert "follows a pgvector security release within 14 days, counted from the pgvector release that fixes" in policy


def test_the_base_rebuild_window_is_the_docs() -> None:
    assert WINDOW.findall(_policy()) == WINDOW.findall(_section(PINS, "How long a base rebuild may wait")) == ["14"]


def test_the_automation_it_names_exists() -> None:
    policy = _section(_policy(), "How a fix reaches a release")
    # Dependabot's docker ecosystem checks the base on Mondays, for main and for release/18.
    docker = [entry for entry in DEPENDABOT.split("  - package-ecosystem: ")[1:] if entry.startswith("docker\n    directory: /\n")]
    assert len(docker) == 2
    assert all("interval: weekly" in entry and "day: monday" in entry for entry in docker)
    assert ["target-branch: release/18" in entry for entry in docker] == [False, True]
    assert "every Monday, for `main` and for `release/18`" in policy
    # The weekly scheduled run's pin checks.
    assert re.search(r"^  schedule:\n    - cron: \"\d+ \d+ \* \* \d\"$", CI, re.MULTILINE)
    for job in ("base-current", "pgvector-current"):
        assert re.search(rf"^  {job}:$", CI, re.MULTILINE), job
        assert f"`{job}` job fails" in policy


def test_it_says_no_image_scan_runs_while_none_does() -> None:
    # When a scan job lands in a workflow, this fails until SECURITY.md describes it.
    policy = _section(_policy(), "How a fix reaches a release")
    assert "CI does not scan the built image" in policy
    assert not SCANNERS.search(CI)
    assert not SCANNERS.search(RELEASE)
