"""Hold CHANGELOG.md to the git tags, so it cannot fall out of step with what shipped.

`check` refuses a CHANGELOG.md that:

- has no `## vX.Y.Z` entry for a vX.Y.Z tag reachable from `main` or any `release/*` branch (local or
  `origin/`); a tag that shipped from a release line is as much a release as one from `main`;
- leaves `## Unreleased` empty while HEAD has commits after its newest reachable release tag that
  change a shipped file (everything but CHANGELOG.md, tests/ and uv.lock), so a change cannot reach
  the next release without a user-facing line. A `## vX.Y.Z` section with notes, for a version newer
  than every release tag, is that line too: it is the release commit's own entry, written before its
  tag exists (the tag is made after CI passes on the commit);
- names a release as unreleased or superseded ("the unreleased 18.7.0 base bump") when that tag exists;
- uses a sub-heading other than `### Added`, `### Changed` or `### Fixed` (v19.0.1 and v19.0.2 once used
  `### Release notes`; an entry is `## vX.Y.Z` followed by its bullets, optionally grouped).

Git history comes from the repository itself; a shallow clone may lack tags and commits, so it is
refused rather than trusted. CI checks out with full history and tags.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import policy
from policy import PolicyError


ROOT = Path(__file__).resolve().parents[1]
CHANGELOG = Path("CHANGELOG.md")

RELEASE_TAG = re.compile(r"v\d+\.\d+\.\d+")
HEADING = re.compile(r"^(?P<hashes>#{2,6})[ \t]+(?P<title>.*?)[ \t]*$", re.MULTILINE)
STALE = re.compile(r"\bunreleased\s+(\d+\.\d+\.\d+)\b", re.IGNORECASE)
GROUPS = ("Added", "Changed", "Fixed")
NOT_SHIPPED = ("CHANGELOG.md", "tests/", "uv.lock")


def version(tag: str) -> tuple[int, ...]:
    """A vX.Y.Z tag as numbers, so that v19.0.10 sorts after v19.0.9."""
    return tuple(int(part) for part in tag[1:].split("."))


def sections(changelog: str) -> dict[str, str]:
    """Each `## ` heading's title mapped to its body, up to the next `## ` heading."""
    found: dict[str, str] = {}
    matches = [match for match in HEADING.finditer(changelog) if match["hashes"] == "##"]
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(changelog)
        found[match["title"]] = changelog[match.end() : end].strip()
    return found


def check(changelog: str, tags: list[str], shipped_since_tag: list[str]) -> None:
    """Raise PolicyError naming what CHANGELOG.md is missing or gets wrong.

    `tags` are the release tags reachable from main and release/*; `shipped_since_tag` are the files
    changed since the newest release tag reachable from HEAD.
    """
    found = sections(changelog)
    for tag in sorted(tags):
        if tag not in found:
            raise PolicyError(f"CHANGELOG.md has no `## {tag}` entry, but the tag {tag} exists")
    for title in found:
        if not (title == "Unreleased" or RELEASE_TAG.fullmatch(title)):
            raise PolicyError(f"CHANGELOG.md has a `## {title}` section; entries are `## Unreleased` or `## vX.Y.Z`")
    for match in HEADING.finditer(changelog):
        if match["hashes"] != "##" and not (match["hashes"] == "###" and match["title"] in GROUPS):
            raise PolicyError(
                f"CHANGELOG.md has `{match['hashes']} {match['title']}`; entries are bullets, optionally under {', '.join(f'### {name}' for name in GROUPS)}"
            )
    for match in STALE.finditer(changelog):
        if f"v{match[1]}" in tags:
            raise PolicyError(f"CHANGELOG.md calls {match[1]} unreleased, but the tag v{match[1]} exists; say which line it shipped from")
    shipped = [path for path in shipped_since_tag if not path.startswith(NOT_SHIPPED)]
    newest = max((version(tag) for tag in tags), default=(0, 0, 0))
    prepared = [title for title, body in found.items() if RELEASE_TAG.fullmatch(title) and version(title) > newest and body]
    if not (found.get("Unreleased") or prepared or not shipped):
        raise PolicyError(
            f"CHANGELOG.md's `## Unreleased` is empty, but {len(shipped)} shipped file(s) changed since the last release tag, e.g. {shipped[0] if shipped else ''}"
        )


def git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=False)  # noqa: S603, S607
    if done.returncode != 0:
        raise PolicyError(f"git {' '.join(args)} failed: {done.stderr.strip()}")
    return done.stdout


def release_tags(root: Path) -> list[str]:
    """vX.Y.Z tags reachable from main or a release/* branch, local or origin's."""
    if git(root, "rev-parse", "--is-shallow-repository").strip() != "false":
        raise PolicyError("a shallow clone may lack the release tags; fetch full history and tags (git fetch --unshallow --tags)")
    refs = git(
        root,
        "for-each-ref",
        "--format=%(refname)",
        "refs/heads/main",
        "refs/remotes/origin/main",
        "refs/heads/release/",
        "refs/remotes/origin/release/",
    ).split()
    tags: set[str] = set()
    for ref in refs:
        tags.update(tag for tag in git(root, "tag", "--merged", ref, "--list", "v*").split() if RELEASE_TAG.fullmatch(tag))
    return sorted(tags)


def changed_since_release(root: Path, tags: list[str]) -> list[str]:
    """Files changed between HEAD and the newest release tag reachable from it (all files before the first)."""
    reachable = [tag for tag in git(root, "tag", "--merged", "HEAD", "--list", "v*").split() if tag in tags]
    if not reachable:
        return git(root, "ls-files").splitlines()
    newest = max(reachable, key=lambda tag: tuple(int(part) for part in tag[1:].split(".")))
    return git(root, "diff", "--name-only", f"{newest}..HEAD").splitlines()


def main(argv: list[str]) -> int:
    if argv != ["check"]:
        print("usage: changelog_check.py check", file=sys.stderr)
        return 2
    tags = release_tags(ROOT)
    check((ROOT / CHANGELOG).read_text(), tags, changed_since_release(ROOT, tags))
    print(f"ok: {CHANGELOG} has an entry for each of the {len(tags)} release tags and an Unreleased section that matches the tree")
    return 0


if __name__ == "__main__":
    sys.exit(policy.run(main, sys.argv[1:]))
