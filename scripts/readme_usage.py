"""Hold the README's "Using it" commands to the release they name, so a release cannot leave them stale.

The reusable release workflow publishes version-only tags, so a reader needs the exact tag. The
README names it in a `docker pull`, a `docker run`, a Compose service and a
`gh attestation verify`. `check` refuses a README that:

- names more than one tag of ghcr.io/groovemap-music/postgres, or none;
- names a tag that is not `v` + the pyproject.toml version (the release workflow refuses a tag that
  is not, so the README names what the next tag of this commit must be);
- names a tag older than the newest vX.Y.Z git tag of its major, which is what a release that did
  not bump the README leaves behind;
- drops the pull, the run's two `-c` settings, the Compose service or its two settings, or verifies
  the attestation with a signer other than the reusable workflow release.yml calls.

Git tags come from the repository itself; a shallow clone may lack them, so it is refused rather
than trusted. CI checks out with full history and tags.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tomllib
from pathlib import Path

import policy
from policy import PolicyError


ROOT = Path(__file__).resolve().parents[1]
README = Path("README.md")
PYPROJECT = Path("pyproject.toml")
WORKFLOW = Path(".github/workflows/release.yml")

IMAGE = "ghcr.io/groovemap-music/postgres"
REPOSITORY = "groovemap-music/postgres"
SETTINGS = ("shared_preload_libraries=pg_stat_statements", "pg_stat_statements.track_utility=off")
RELEASE_TAG = re.compile(r"v(\d+)\.(\d+)\.(\d+)")
IMAGE_TAG = re.compile(re.escape(IMAGE) + r":(?P<tag>[A-Za-z0-9_.-]+)")
FENCE = re.compile(r"^```(?P<lang>[a-z]*)[ \t]*\n(?P<body>.*?)^```[ \t]*$", re.MULTILINE | re.DOTALL)
SIGNER = re.compile(
    r"^[ \t]*uses:[ \t]*(?P<workflow>[\w.-]+/[\w.-]+/\.github/workflows/reusable-release\.yml)@[0-9a-f]{40}[ \t]*(?:#.*)?$", re.MULTILINE
)


def release_version(text: str) -> tuple[int, int, int]:
    """(major, minor, revision) of a vX.Y.Z tag."""
    match = RELEASE_TAG.fullmatch(text)
    if not match:
        raise PolicyError(f"a release tag is vMAJOR.MINOR.REVISION, not {text!r}")
    return int(match[1]), int(match[2]), int(match[3])


def newest_tag(tags: list[str], major: int) -> str | None:
    """The newest vX.Y.Z tag with this major, or None when the major has no release yet."""
    releases = [tag for tag in tags if RELEASE_TAG.fullmatch(tag) and release_version(tag)[0] == major]
    return max(releases, key=release_version, default=None)


def signer_workflow(workflow: str) -> str:
    """The reusable workflow that release.yml calls, which signs the attestations it creates."""
    found = {match["workflow"] for match in SIGNER.finditer(workflow)}
    if len(found) != 1:
        raise PolicyError(f"release.yml must call one reusable-release.yml pinned to a commit; found {len(found)}")
    return found.pop()


def blocks(readme: str, lang: str) -> list[str]:
    return [match["body"] for match in FENCE.finditer(readme) if match["lang"] == lang]


def joined(block: str) -> str:
    """A shell block with its line continuations joined, one command per line."""
    return re.sub(r"\\\n[ \t]*", " ", block)


def check(readme: str, version: str, workflow: str, tags: list[str]) -> str:
    """The tag the README names, or a PolicyError naming what is stale or missing."""
    named = sorted({match["tag"] for match in IMAGE_TAG.finditer(readme)})
    if not named:
        raise PolicyError(f"README.md names no {IMAGE}:<tag>; a reader needs the exact tag to pull")
    if len(named) != 1:
        raise PolicyError(f"README.md names {IMAGE} at more than one tag: {', '.join(named)}")
    tag = named[0]
    current = release_version(tag)
    if tag != f"v{version}":
        raise PolicyError(f"README.md names {IMAGE}:{tag}, but pyproject.toml's version is {version}, so the next release is v{version}")
    newest = newest_tag(tags, current[0])
    if not (newest is None or release_version(newest) <= current):
        raise PolicyError(f"README.md names {IMAGE}:{tag}, but {newest} is released; bump the version and README.md together")
    image = f"{IMAGE}:{tag}"
    shell = [joined(block) for block in blocks(readme, "bash")]
    commands = [line.strip() for block in shell for line in block.splitlines()]
    if f"docker pull {image}" not in commands:
        raise PolicyError(f"README.md must show `docker pull {image}`")
    runs = [line for line in commands if line.startswith("docker run ") and image in line]
    if not runs:
        raise PolicyError(f"README.md must show a `docker run` of {image}")
    for setting in SETTINGS:
        if not all(f"-c {setting}" in line for line in runs):
            raise PolicyError(f"README.md's `docker run` must pass -c {setting}")
    composes = [block for block in blocks(readme, "yaml") if re.search(rf"^[ \t]*image:[ \t]*{re.escape(image)}[ \t]*$", block, re.MULTILINE)]
    if not composes:
        raise PolicyError(f"README.md must show a Compose service with `image: {image}`")
    for setting in SETTINGS:
        if not all(f'"-c", "{setting}"' in block for block in composes):
            raise PolicyError(f"README.md's Compose service must pass -c {setting}")
    verifies = [line for line in commands if line.startswith(f"gh attestation verify oci://{image} ")]
    if not verifies:
        raise PolicyError(f"README.md must show `gh attestation verify oci://{image}`")
    signer = signer_workflow(workflow)
    for flag in (f"--repo {REPOSITORY}", f"--signer-workflow {signer}", f"--source-ref refs/tags/{tag}"):
        if not all(f" {flag}" in f"{line} " for line in verifies):
            raise PolicyError(f"README.md's `gh attestation verify` must pass {flag}")
    return tag


def git_tags(root: Path) -> list[str]:
    """Every tag in the repository; refuses a shallow clone, whose tags may be missing."""

    def git(*args: str) -> str:
        done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=False)  # noqa: S603, S607
        if done.returncode != 0:
            raise PolicyError(f"git {' '.join(args)} failed: {done.stderr.strip()}")
        return done.stdout

    if git("rev-parse", "--is-shallow-repository").strip() != "false":
        raise PolicyError("a shallow clone may lack the release tags; fetch full history and tags (git fetch --unshallow --tags)")
    return git("tag", "--list", "v*").split()


def main(argv: list[str]) -> int:
    if argv != ["check"]:
        print("usage: readme_usage.py check", file=sys.stderr)
        return 2
    version = tomllib.loads((ROOT / PYPROJECT).read_text())["project"]["version"]
    tag = check((ROOT / README).read_text(), version, (ROOT / WORKFLOW).read_text(), git_tags(ROOT))
    print(f"ok: {README} pulls, runs and verifies {IMAGE}:{tag}, the current release")
    return 0


if __name__ == "__main__":
    sys.exit(policy.run(main, sys.argv[1:]))
