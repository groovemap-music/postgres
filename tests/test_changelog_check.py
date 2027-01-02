"""CHANGELOG.md stays in step with the git tags: an entry per release, an Unreleased section that matches the tree."""

from __future__ import annotations

import re
import subprocess
from typing import TYPE_CHECKING

import pytest

import changelog_check
from policy import PolicyError


if TYPE_CHECKING:
    from pathlib import Path


ROOT = changelog_check.ROOT
GOOD = "# Changelog\n\n## Unreleased\n\n- A change.\n\n## v19.0.1\n\n- Two.\n\n## v18.7.0\n\n- One.\n"
TAGS = ["v18.7.0", "v19.0.1"]


def test_a_changelog_with_every_entry_passes() -> None:
    changelog_check.check(GOOD, TAGS, ["Justfile"])


def test_the_repository_passes_against_its_own_tags() -> None:
    assert changelog_check.main(["check"]) == 0


def test_a_tag_that_shipped_from_a_release_branch_needs_an_entry() -> None:
    without = GOOD.replace("## v18.7.0\n\n- One.\n", "")
    with pytest.raises(PolicyError, match=re.escape("no `## v18.7.0` entry")):
        changelog_check.check(without, TAGS, [])


def test_an_empty_unreleased_fails_once_a_shipped_file_changed() -> None:
    empty = GOOD.replace("- A change.\n", "")
    with pytest.raises(PolicyError, match="Unreleased` is empty"):
        changelog_check.check(empty, TAGS, ["README.md"])


@pytest.mark.parametrize("path", ["CHANGELOG.md", "tests/test_x.py", "uv.lock"])
def test_an_empty_unreleased_is_fine_while_only_unshipped_files_changed(path: str) -> None:
    changelog_check.check(GOOD.replace("- A change.\n", ""), TAGS, [path])


def test_a_prepared_release_with_notes_stands_in_for_unreleased_before_its_tag() -> None:
    prepared = GOOD.replace("- A change.\n", "").replace("## v19.0.1", "## v19.0.2\n\n- A change.\n\n## v19.0.1")
    changelog_check.check(prepared, TAGS, ["README.md"])


def test_a_prepared_release_without_notes_does_not_stand_in_for_unreleased() -> None:
    empty = GOOD.replace("- A change.\n", "").replace("## v19.0.1", "## v19.0.2\n\n## v19.0.1")
    with pytest.raises(PolicyError, match="Unreleased` is empty"):
        changelog_check.check(empty, TAGS, ["README.md"])


def test_a_release_called_unreleased_fails_once_its_tag_exists() -> None:
    stale = GOOD + "\nThe unreleased 18.7.0 base bump is superseded.\n"
    with pytest.raises(PolicyError, match=re.escape("calls 18.7.0 unreleased")):
        changelog_check.check(stale, TAGS, [])


def test_the_release_notes_heading_the_other_entries_lack_fails() -> None:
    with pytest.raises(PolicyError, match=re.escape("`### Release notes`")):
        changelog_check.check(GOOD.replace("## v19.0.1\n", "## v19.0.1\n\n### Release notes\n"), TAGS, [])


def test_changelog_groups_are_allowed() -> None:
    changelog_check.check(GOOD.replace("- A change.", "### Added\n\n- A change."), TAGS, [])


def test_an_unexpected_section_fails() -> None:
    with pytest.raises(PolicyError, match=re.escape("entries are `## Unreleased` or `## vX.Y.Z`")):
        changelog_check.check(GOOD + "\n## Misc\n\n- x\n", TAGS, [])


def git(root: Path, *args: str) -> str:
    env = {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
        "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
    }
    command = ["git", "-C", str(root), "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args]
    done = subprocess.run(command, capture_output=True, text=True, check=True, env=env)  # noqa: S603
    return done.stdout


def commit(root: Path, name: str, tag: str | None = None) -> None:
    (root / name).parent.mkdir(parents=True, exist_ok=True)
    (root / name).write_text(name)
    git(root, "add", ".")
    git(root, "commit", "-m", name)
    if tag:
        git(root, "tag", tag)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-b", "main")
    commit(tmp_path, "a", "v19.0.0")
    git(tmp_path, "switch", "-c", "release/18")
    commit(tmp_path, "b", "v18.7.0")
    git(tmp_path, "switch", "main")
    return tmp_path


def test_tags_come_from_main_and_release_branches(repo: Path) -> None:
    git(repo, "switch", "-c", "feature")
    commit(repo, "c", "v9.9.9")
    git(repo, "switch", "main")
    assert changelog_check.release_tags(repo) == ["v18.7.0", "v19.0.0"]


def test_the_newest_tag_reachable_from_head_bounds_the_changed_files(repo: Path) -> None:
    commit(repo, "Justfile")
    commit(repo, "tests/test_x.py")
    tags = changelog_check.release_tags(repo)
    assert changelog_check.changed_since_release(repo, tags) == ["Justfile", "tests/test_x.py"]
    assert "b" not in changelog_check.changed_since_release(repo, tags)


def test_a_shallow_clone_is_refused(repo: Path, tmp_path_factory: pytest.TempPathFactory) -> None:
    commit(repo, "d")
    clone = tmp_path_factory.mktemp("shallow") / "clone"
    git(repo, "clone", "--depth=1", f"file://{repo}", str(clone))
    with pytest.raises(PolicyError, match="shallow clone"):
        changelog_check.release_tags(clone)
