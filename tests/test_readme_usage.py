"""The README shows how to pull, run, compose and verify the current release, and cannot go stale."""

from __future__ import annotations

import re
import subprocess
import tomllib
from typing import TYPE_CHECKING

import pytest

import readme_usage
from policy import PolicyError


if TYPE_CHECKING:
    from pathlib import Path


ROOT = readme_usage.ROOT
README = (ROOT / "README.md").read_text()
WORKFLOW = (ROOT / ".github/workflows/release.yml").read_text()
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
TAG = f"v{VERSION}"
TAGS = ["v18.6.0", "v18.7.0", "v19.0.0", "v19.0.1", TAG]


def test_the_readme_names_the_current_release() -> None:
    assert readme_usage.check(README, VERSION, WORKFLOW, TAGS) == TAG


def test_the_repository_passes_against_its_own_tags() -> None:
    assert readme_usage.main(["check"]) == 0


def test_the_readme_before_this_check_showed_no_tag() -> None:
    before = README.split("## Using it", 1)[0] + "## Using it\n\nA server running this image needs:\n"
    with pytest.raises(PolicyError, match=re.escape("names no ghcr.io/groovemap-music/postgres:<tag>")):
        readme_usage.check(before, VERSION, WORKFLOW, TAGS)


def test_a_release_that_left_the_readme_behind_fails() -> None:
    major, minor, revision = readme_usage.release_version(TAG)
    released = f"v{major}.{minor}.{revision + 1}"
    with pytest.raises(PolicyError, match=f"but pyproject.toml's version is {major}.{minor}.{revision + 1}"):
        readme_usage.check(README, released.removeprefix("v"), WORKFLOW, [*TAGS, released])
    with pytest.raises(PolicyError, match=f"but {released} is released"):
        readme_usage.check(README, VERSION, WORKFLOW, [*TAGS, released])


def test_a_release_change_names_the_tag_it_is_about_to_cut() -> None:
    major, minor, revision = readme_usage.release_version(TAG)
    upcoming = f"{major}.{minor}.{revision + 1}"
    assert readme_usage.check(README.replace(TAG, f"v{upcoming}"), upcoming, WORKFLOW, TAGS) == f"v{upcoming}"


def test_another_majors_tags_do_not_count() -> None:
    major = readme_usage.release_version(TAG)[0]
    assert readme_usage.check(README, VERSION, WORKFLOW, [*TAGS, f"v{major + 1}.0.0", f"v{major - 1}.99.0"]) == TAG
    assert readme_usage.newest_tag(["v1.2.3", "v1.10.0", "v1.9.9", "v2.0.0", "nightly", "v1.11"], 1) == "v1.10.0"
    assert readme_usage.newest_tag(["v2.0.0"], 1) is None


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        (f"docker pull ghcr.io/groovemap-music/postgres:{TAG}", "docker pull elsewhere", "must show `docker pull"),
        (f"image: ghcr.io/groovemap-music/postgres:{TAG}", "image: ghcr.io/groovemap-music/postgres:v1.0.0", "more than one tag"),
        ("-c shared_preload_libraries=pg_stat_statements -c", "-c", "`docker run` must pass -c shared_preload_libraries"),
        ("-c pg_stat_statements.track_utility=off\n", "\n", "`docker run` must pass -c pg_stat_statements.track_utility=off"),
        ("docker run --detach", "podman run --detach", "must show a `docker run`"),
        (f"image: ghcr.io/groovemap-music/postgres:{TAG}", "image: postgres", "Compose service with `image:"),
        ('"-c", "pg_stat_statements.track_utility=off"', '"-c", "x=y"', "Compose service must pass -c pg_stat_statements.track_utility"),
        ("gh attestation verify", "gh attestation inspect", "must show `gh attestation verify"),
        ("--repo groovemap-music/postgres", "--owner groovemap-music", "must pass --repo groovemap-music/postgres"),
        ("--signer-workflow groovemap-music/automation/", "--signer-repo groovemap-music/automation/", "must pass --signer-workflow"),
        (f"--source-ref refs/tags/{TAG}", "--source-ref refs/heads/main", f"must pass --source-ref refs/tags/{TAG}"),
    ],
)
def test_each_command_is_required(old: str, new: str, message: str) -> None:
    assert old in README
    with pytest.raises(PolicyError, match=message):
        readme_usage.check(README.replace(old, new, 1), VERSION, WORKFLOW, TAGS)


def test_the_signer_is_the_workflow_release_yml_calls() -> None:
    moved = WORKFLOW.replace(
        "groovemap-music/automation/.github/workflows/reusable-release.yml", "groovemap-music/other/.github/workflows/reusable-release.yml"
    )
    with pytest.raises(PolicyError, match="--signer-workflow groovemap-music/other/"):
        readme_usage.check(README, VERSION, moved, TAGS)
    with pytest.raises(PolicyError, match="found 0"):
        readme_usage.signer_workflow("jobs: {}\n")


def test_a_tag_that_is_not_a_release_fails() -> None:
    with pytest.raises(PolicyError, match=re.escape("vMAJOR.MINOR.REVISION, not 'latest'")):
        readme_usage.check(README.replace(TAG, "latest"), VERSION, WORKFLOW, TAGS)


def _repo(tmp_path: Path, *setup: list[str]) -> Path:
    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(tmp_path), "-c", "commit.gpgSign=false", "-c", "tag.gpgSign=false", *args], check=True, capture_output=True)  # noqa: S603, S607

    git("init", "--quiet")
    git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "--quiet", "--allow-empty", "--no-gpg-sign", "-m", "root")
    for args in setup:
        git(*args)
    return tmp_path


def test_git_tags_are_read_from_the_repository(tmp_path: Path) -> None:
    repo = _repo(tmp_path, ["tag", "v19.0.0"], ["tag", "v19.0.1"], ["tag", "other"])
    assert sorted(readme_usage.git_tags(repo)) == ["v19.0.0", "v19.0.1"]


def test_a_shallow_clone_is_refused(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True)  # noqa: S603, S607
    (repo / ".git" / "shallow").write_text(head.stdout)
    with pytest.raises(PolicyError, match="shallow clone"):
        readme_usage.git_tags(repo)


def test_git_failures_are_reported(tmp_path: Path) -> None:
    with pytest.raises(PolicyError, match="failed"):
        readme_usage.git_tags(tmp_path / "missing")


def test_usage() -> None:
    assert readme_usage.main([]) == 2


def test_the_signer_is_found_when_the_pin_carries_a_release_comment() -> None:
    pin = "    uses: groovemap-music/automation/.github/workflows/reusable-release.yml@" + "a" * 40
    for line in (pin, pin + " # v0.1.0"):
        assert readme_usage.signer_workflow(line + "\n") == "groovemap-music/automation/.github/workflows/reusable-release.yml"
