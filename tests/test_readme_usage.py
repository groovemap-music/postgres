"""The README shows how to pull, run, compose and verify a published release, and cannot go stale."""

from __future__ import annotations

import re
import subprocess
from typing import TYPE_CHECKING

import pytest

import readme_usage
from policy import PolicyError


if TYPE_CHECKING:
    from pathlib import Path


ROOT = readme_usage.ROOT
README = (ROOT / "README.md").read_text()
WORKFLOW = (ROOT / ".github/workflows/release.yml").read_text()
BASELINE = (ROOT / "baseline/Dockerfile").read_text()
TAG = readme_usage.named_tag(README)
MAJOR, MINOR, REVISION = readme_usage.release_version(TAG)
VERSION = TAG.removeprefix("v")
NEXT = f"{MAJOR}.{MINOR}.{REVISION + 1}"
TAGS = ["v18.6.0", "v18.7.0", "v19.0.0", "v19.0.1", TAG]


def test_the_readme_names_the_current_release() -> None:
    assert readme_usage.check(README, BASELINE, VERSION, WORKFLOW, TAGS) == TAG


def test_the_repository_passes_against_its_own_tags() -> None:
    assert readme_usage.main(["check"]) == 0


def test_the_readme_before_this_check_showed_no_tag() -> None:
    before = README.split("## Using it", 1)[0] + "## Using it\n\nA server running this image needs:\n"
    with pytest.raises(PolicyError, match=re.escape("names no ghcr.io/groovemap-music/postgres:<tag>")):
        readme_usage.check(before, BASELINE, VERSION, WORKFLOW, TAGS)


def test_the_readme_is_true_before_during_and_after_a_release() -> None:
    # Prepared, then tagged (the release workflow runs this check on the tag before its image exists): same answer.
    assert readme_usage.check(README, BASELINE, NEXT, WORKFLOW, TAGS) == TAG
    assert readme_usage.check(README, BASELINE, NEXT, WORKFLOW, [*TAGS, f"v{NEXT}"]) == TAG
    # Published and pinned: the baseline moves (Dependabot), and the README must follow it.
    moved = BASELINE.replace(f":{TAG}@", f":v{NEXT}@")
    with pytest.raises(PolicyError, match=f"pins v{NEXT}; run: just bump-baseline v{NEXT}"):
        readme_usage.check(README, moved, NEXT, WORKFLOW, [*TAGS, f"v{NEXT}"])
    assert readme_usage.check(README.replace(TAG, f"v{NEXT}"), moved, NEXT, WORKFLOW, [*TAGS, f"v{NEXT}"]) == f"v{NEXT}"


def test_the_readme_cannot_name_a_release_before_it_is_published() -> None:
    with pytest.raises(PolicyError, match=f"names .*:v{NEXT}, but baseline/Dockerfile pins {TAG}"):
        readme_usage.check(README.replace(TAG, f"v{NEXT}"), BASELINE, NEXT, WORKFLOW, [*TAGS, f"v{NEXT}"])


def test_the_next_release_cannot_be_prepared_while_the_baseline_is_behind() -> None:
    after = f"{MAJOR}.{MINOR}.{REVISION + 2}"
    with pytest.raises(PolicyError, match=f"v{NEXT} was released before {after}; run: just bump-baseline v{NEXT}"):
        readme_usage.check(README, BASELINE, after, WORKFLOW, [*TAGS, f"v{NEXT}"])


def test_an_unusable_release_is_neither_named_nor_waited_for() -> None:
    tags = ["v19.0.3", "v19.0.4", "v19.0.5"]
    assert readme_usage.previous_release(tags, "19.0.5") == "v19.0.3"
    baseline = BASELINE.replace(f":{TAG}@", ":v19.0.4@")
    with pytest.raises(PolicyError, match=r"pins v19\.0\.4, which must not be used"):
        readme_usage.published_tag(baseline, "19.0.5", tags)
    with pytest.raises(PolicyError, match="the repository has no such tag"):
        readme_usage.published_tag(BASELINE, VERSION, ["v18.6.0"])


def test_another_majors_tags_do_not_count() -> None:
    assert readme_usage.check(README, BASELINE, VERSION, WORKFLOW, [*TAGS, f"v{MAJOR + 1}.0.0", f"v{MAJOR - 1}.99.0"]) == TAG
    assert readme_usage.previous_release(["v1.2.3", "v1.10.0", "v1.9.9", "v1.11.0", "v2.0.0", "nightly", "v1.11"], "1.11.0") == "v1.10.0"
    assert readme_usage.previous_release(["v1.0.0"], "2.0.0") is None


def test_the_readme_puts_using_the_image_first_and_says_only_exact_tags_exist() -> None:
    headings = re.findall(r"^## (.+)$", README, re.MULTILINE)
    assert headings[0] == "Using it"
    first = README.split("## Using it\n", 1)[1].split("```", 1)[0]
    assert "one exact tag, `vX.Y.Z`" in first
    assert "no `latest`, no `19`" in first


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
        readme_usage.check(README.replace(old, new, 1), BASELINE, VERSION, WORKFLOW, TAGS)


def test_the_signer_is_the_workflow_release_yml_calls() -> None:
    moved = WORKFLOW.replace(
        "groovemap-music/automation/.github/workflows/reusable-release.yml", "groovemap-music/other/.github/workflows/reusable-release.yml"
    )
    with pytest.raises(PolicyError, match="--signer-workflow groovemap-music/other/"):
        readme_usage.check(README, BASELINE, VERSION, moved, TAGS)
    with pytest.raises(PolicyError, match="found 0"):
        readme_usage.signer_workflow("jobs: {}\n")


def test_a_tag_that_is_not_a_release_fails() -> None:
    with pytest.raises(PolicyError, match=re.escape("vMAJOR.MINOR.REVISION, not 'latest'")):
        readme_usage.check(README.replace(TAG, "latest"), BASELINE, VERSION, WORKFLOW, TAGS)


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
