"""`just bump-postgres`: a base's new PostgreSQL minor carried into the version metadata, on a scratch copy."""

from __future__ import annotations

import shutil
import tomllib
from typing import TYPE_CHECKING

import pytest

import bump_postgres
import image_inputs
import readme_usage
from policy import PolicyError


if TYPE_CHECKING:
    from pathlib import Path


ROOT = bump_postgres.ROOT
FILES = ("pyproject.toml", "uv.lock", "README.md", "CHANGELOG.md")
TAGS = ["v18.6.0", "v18.7.0", "v19.0.0", "v19.0.1", "v19.0.2"]


def _scratch(tmp_path: Path, version: str = "19.0.2") -> Path:
    """The files the bump reads and edits, with pyproject, uv.lock and the README at `version`."""
    root = tmp_path / "repo"
    (root / ".github/workflows").mkdir(parents=True)
    (root / "control").mkdir()
    (root / "baseline").mkdir()
    for name in ("Dockerfile", "NOTICE", "CHANGELOG.md", "Justfile", "control/Dockerfile", "baseline/Dockerfile", ".github/workflows/release.yml"):
        shutil.copy(ROOT / name, root / name)
    current = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    for name in ("pyproject.toml", "uv.lock", "README.md"):
        (root / name).write_text(
            (ROOT / name).read_text().replace(f'version = "{current}"', f'version = "{version}"').replace(f"v{current}", f"v{version}")
        )
    return root


def test_a_19_0_tree_becomes_19_1_in_every_file(tmp_path: Path) -> None:
    root = _scratch(tmp_path)
    before = {name: (root / name).read_text() for name in FILES}
    done = bump_postgres.bump(root, "19.1", TAGS)
    assert (done.old, done.new) == ("19.0.2", "19.1.0")
    after = {name: (root / name).read_text() for name in FILES}
    assert all(after[name] != before[name] for name in FILES)
    assert tomllib.loads(after["pyproject.toml"])["project"]["version"] == "19.1.0"
    assert image_inputs.postgres_version(image_inputs.release_version(root)) == "19.1"
    assert bump_postgres.lock_version(after["uv.lock"]) == "19.1.0"
    workflow = (root / readme_usage.WORKFLOW).read_text()
    assert readme_usage.check(after["README.md"], "19.1.0", workflow, TAGS) == "v19.1.0"
    assert f"{readme_usage.IMAGE}:v19.0.2" not in after["README.md"].split("## Using it", 1)[1].split("\n## ", 1)[0]
    # Only the version lines move: every other line of the lock and pyproject is untouched.
    for name in ("pyproject.toml", "uv.lock"):
        changed = [(old, new) for old, new in zip(before[name].splitlines(), after[name].splitlines(), strict=True) if old != new]
        assert changed == [('version = "19.0.2"', 'version = "19.1.0"')], name
    unreleased = after["CHANGELOG.md"].split("## Unreleased\n\n", 1)[1]
    base = image_inputs.check(root).base_reference
    assert unreleased.startswith("- PostgreSQL 19.1, from 19.0: the version is 19.1.0, so the next release is v19.1.0.\n")
    assert f"The pinned base, {base}, ships 19.1." in unreleased.split("\n\n", 1)[0]
    assert "`just bump-postgres 19.1`" in unreleased.split("\n\n", 1)[0]
    # The released sections are kept, after the new Unreleased entry. Right after a release the changelog has no
    # Unreleased section of its own; older Unreleased entries follow the new one when it has.
    older = before["CHANGELOG.md"].split("## Unreleased\n\n", 1)[-1].split("# Changelog\n\n", 1)[-1]
    assert after["CHANGELOG.md"].endswith(older)


def test_a_changelog_without_an_unreleased_section_gets_one(tmp_path: Path) -> None:
    root = _scratch(tmp_path)
    (root / "CHANGELOG.md").write_text("# Changelog\n\n## v19.0.2\n\n- released\n")
    bump_postgres.bump(root, "19.1", TAGS)
    changelog = (root / "CHANGELOG.md").read_text()
    assert changelog.startswith("# Changelog\n\n## Unreleased\n\n- PostgreSQL 19.1, from 19.0:")
    assert changelog.endswith("`just bump-postgres 19.1`.\n\n## v19.0.2\n\n- released\n")


@pytest.mark.parametrize(
    ("target", "message"),
    [
        ("20.0", "another major"),
        ("18.9", "another major"),
        ("19.0", "not a newer minor"),
        ("19", "MAJOR.MINOR"),
        ("19.1.0", "MAJOR.MINOR"),
        ("19beta1", "MAJOR.MINOR"),
    ],
)
def test_a_bump_that_is_not_a_newer_minor_is_refused_and_changes_nothing(tmp_path: Path, target: str, message: str) -> None:
    root = _scratch(tmp_path)
    before = {name: (root / name).read_text() for name in FILES}
    with pytest.raises(PolicyError, match=message):
        bump_postgres.bump(root, target, TAGS)
    assert {name: (root / name).read_text() for name in FILES} == before


def test_a_lock_out_of_step_with_pyproject_is_refused(tmp_path: Path) -> None:
    root = _scratch(tmp_path)
    lock = root / "uv.lock"
    lock.write_text(lock.read_text().replace('version = "19.0.2"', 'version = "19.0.1"'))
    with pytest.raises(PolicyError, match=r"uv\.lock records groovemap-postgres 19\.0\.1"):
        bump_postgres.bump(root, "19.1", TAGS)


def test_main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    assert bump_postgres.main([]) == 2
    root = _scratch(tmp_path)
    monkeypatch.setattr(bump_postgres, "ROOT", root)
    monkeypatch.setattr(readme_usage, "git_tags", lambda _root: TAGS)
    assert bump_postgres.main(["19.1"]) == 0
    assert capsys.readouterr().out.startswith("ok: 19.0.2 -> 19.1.0 (PostgreSQL 19.1) in pyproject.toml, uv.lock, README.md, CHANGELOG.md")


def test_the_justfile_recipe_runs_the_bump_and_checks_the_lock() -> None:
    justfile = (ROOT / "Justfile").read_text()
    recipe = justfile.split("\nbump-postgres version:\n", 1)[1].split("\n\n", 1)[0]
    assert "uv run python scripts/bump_postgres.py {{version}}" in recipe
    assert "uv lock --check --offline" in recipe
    assert "uv run python scripts/readme_usage.py check" in recipe


def test_a_dependabot_minor_bump_also_syncs_the_base_labels(tmp_path: Path) -> None:
    # Dependabot's pull request rewrites only the FROM line, so the base labels name the old build
    # and `just check` fails; the bump sets them with the version, and refuses nothing for it.
    root = _scratch(tmp_path)
    old = image_inputs.check(root).base_digest
    bumped = (root / "Dockerfile").read_text().replace(f"@sha256:{old}\n", f"@sha256:{'d' * 64}\n")
    (root / "Dockerfile").write_text(bumped)
    with pytest.raises(PolicyError, match="just sync-base-labels"):
        image_inputs.check(root)
    done = bump_postgres.bump(root, "19.1", TAGS)
    assert "Dockerfile" in done.files
    assert image_inputs.check(root).base_digest == "d" * 64
    assert image_inputs.labels((root / "Dockerfile").read_text())["org.opencontainers.image.base.digest"] == f"sha256:{'d' * 64}"
    assert image_inputs.sync_labels((root / "Dockerfile").read_text()) == (root / "Dockerfile").read_text()


def test_a_bump_whose_labels_already_match_leaves_the_dockerfile_alone(tmp_path: Path) -> None:
    root = _scratch(tmp_path)
    before = (root / "Dockerfile").read_text()
    assert "Dockerfile" not in bump_postgres.bump(root, "19.1", TAGS).files
    assert (root / "Dockerfile").read_text() == before
