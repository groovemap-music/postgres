"""Carry a new PostgreSQL minor into the version metadata: `just bump-postgres <MAJOR.MINOR>`.

The release version's MAJOR.MINOR is the PostgreSQL release the base ships (v19.0.2 is PostgreSQL
19.0), and `just image` fails while `SHOW server_version` says otherwise. Dependabot bumps only the
base digest, so a base that moves to a new minor (19.0 -> 19.1) fails until the version follows.
This makes that edit, the same way every time:

- pyproject.toml's version becomes MAJOR.MINOR.0, the first revision of the new minor;
- uv.lock's entry for this project names the same version;
- README.md's "Using it" names v<version>, the next release (`readme_usage.py check` requires it);
- CHANGELOG.md's Unreleased section gets an entry naming the base digest that ships the minor;
- the Dockerfile's base.name and base.digest labels are set to its FROM line (`just sync-base-labels`),
  since Dependabot's pull request rewrote only that line.

It refuses another major (that is a pg_upgrade migration, not a bump), a minor that is not newer than
the current one, and a Dockerfile whose base is not the major being bumped. Every file is edited in
memory and checked before any is written, so a refused bump leaves the tree as it was.
"""

from __future__ import annotations

import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

import image_inputs
import readme_usage


ROOT = Path(__file__).resolve().parents[1]
PROJECT = "groovemap-postgres"
POSTGRES = re.compile(r"(?P<major>\d+)\.(?P<minor>\d+)")
UNRELEASED = "## Unreleased\n"


@dataclass(frozen=True)
class Bump:
    old: str
    new: str
    files: dict[str, str]


def _replace_once(text: str, old: str, new: str, where: str) -> str:
    count = text.count(old)
    assert count == 1, f"{where}: expected exactly one {old!r}, found {count}"
    return text.replace(old, new)


def lock_version(lock: str) -> str:
    """The version uv.lock records for this project."""
    found = re.findall(rf'^\[\[package\]\]\nname = "{re.escape(PROJECT)}"\nversion = "(?P<version>[^"]+)"$', lock, re.MULTILINE)
    assert len(found) == 1, f"uv.lock must have exactly one {PROJECT} package entry; found {len(found)}"
    return found[0]


def changelog_entry(target: str, old_postgres: str, version: str, base: str) -> str:
    return (
        f"- PostgreSQL {target}, from {old_postgres}: the version is {version}, so the next release is v{version}.\n"
        f"  The pinned base, {base}, ships {target}. Made with `just bump-postgres {target}`.\n"
    )


def plan(root: Path, target: str, tags: list[str]) -> Bump:
    """The edited files for a bump to PostgreSQL `target`, or an AssertionError naming why not."""
    match = POSTGRES.fullmatch(target)
    assert match, f"pass the PostgreSQL release as MAJOR.MINOR, the way SHOW server_version prints it (e.g. 19.1), not {target!r}"
    pyproject = (root / "pyproject.toml").read_text()
    old = tomllib.loads(pyproject)["project"]["version"]
    old_postgres = image_inputs.postgres_version(old)
    old_major, old_minor = (int(part) for part in old_postgres.split("."))
    major, minor = int(match["major"]), int(match["minor"])
    assert major == old_major, (
        f"PostgreSQL {target} is another major than {old_postgres}: a move between majors is a pg_upgrade migration, not a bump (`just collation-proof`)"
    )
    assert minor > old_minor, f"pyproject.toml's version {old} already carries PostgreSQL {old_postgres}; {target} is not a newer minor"
    dockerfile = (root / "Dockerfile").read_text()
    synced = image_inputs.sync_labels(dockerfile)
    inputs = image_inputs.check(root, dockerfile=synced)
    assert inputs.base_tag.split(".")[0].split("-")[0] == str(major), f"the Dockerfile's base {inputs.base_tag} is not PostgreSQL {major}"
    new = f"{target}.0"

    lock = (root / "uv.lock").read_text()
    assert lock_version(lock) == old, f"uv.lock records {PROJECT} {lock_version(lock)}, but pyproject.toml says {old}; fix that first"
    readme = (root / "README.md").read_text()
    workflow = (root / readme_usage.WORKFLOW).read_text()
    assert readme_usage.check(readme, old, workflow, tags) == f"v{old}"
    changelog = (root / "CHANGELOG.md").read_text()

    files = {
        "pyproject.toml": _replace_once(pyproject, f'\nversion = "{old}"\n', f'\nversion = "{new}"\n', "pyproject.toml"),
        "uv.lock": _replace_once(lock, f'name = "{PROJECT}"\nversion = "{old}"\n', f'name = "{PROJECT}"\nversion = "{new}"\n', "uv.lock"),
        "README.md": readme.replace(f"{readme_usage.IMAGE}:v{old}", f"{readme_usage.IMAGE}:v{new}")
        .replace(f"refs/tags/v{old}", f"refs/tags/v{new}")
        .replace(f"`v{old}`", f"`v{new}`"),
        "CHANGELOG.md": _unreleased(changelog, changelog_entry(target, old_postgres, new, inputs.base_reference)),
    }
    if synced != dockerfile:
        files["Dockerfile"] = synced
    verify(files, new, target, workflow, tags)
    return Bump(old, new, files)


def _unreleased(changelog: str, entry: str) -> str:
    """The changelog with `entry` first under ## Unreleased, which is added below the title if missing."""
    if UNRELEASED not in changelog:
        title, _, rest = changelog.partition("\n\n")
        return f"{title}\n\n{UNRELEASED}\n{entry}\n{rest}"
    head, _, rest = changelog.partition(UNRELEASED)
    return f"{head}{UNRELEASED}\n{entry}\n{rest.lstrip('\n')}"


def verify(files: dict[str, str], version: str, target: str, workflow: str, tags: list[str]) -> None:
    """The four files agree on `version`, which carries PostgreSQL `target`."""
    assert tomllib.loads(files["pyproject.toml"])["project"]["version"] == version
    assert image_inputs.postgres_version(version) == target
    assert lock_version(files["uv.lock"]) == version
    assert readme_usage.check(files["README.md"], version, workflow, tags) == f"v{version}"
    unreleased = files["CHANGELOG.md"].partition(UNRELEASED)[2].split("\n## ", 1)[0]
    assert f"`just bump-postgres {target}`" in unreleased, "CHANGELOG.md's Unreleased section must record the bump"


def bump(root: Path, target: str, tags: list[str]) -> Bump:
    """Write the bump to `target` into root's files, after checking every edited file."""
    done = plan(root, target, tags)
    for name, text in done.files.items():
        (root / name).write_text(text)
    written = {name: (root / name).read_text() for name in done.files}
    verify(written, done.new, target, (root / readme_usage.WORKFLOW).read_text(), tags)
    return done


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: bump_postgres.py <MAJOR.MINOR>  (the PostgreSQL release the base now ships, e.g. 19.1)", file=sys.stderr)
        return 2
    done = bump(ROOT, argv[0], readme_usage.git_tags(ROOT))
    print(f"ok: {done.old} -> {done.new} (PostgreSQL {argv[0]}) in {', '.join(done.files)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
