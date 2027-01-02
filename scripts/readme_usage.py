"""Hold the README's "Using it" commands to a published release, and that release to the newest one.

The reusable release workflow publishes version-only tags, so a reader needs the exact tag. The
README names it in a `docker pull`, a `docker run`, a Compose service and a
`gh attestation verify`. The evidence that a release is published is baseline/Dockerfile: its index
digest comes from the registry, and CI downloads it for the collation proof. A git tag is no evidence
(v19.0.4 has a tag and no image), and neither is pyproject.toml's version, which names the next release
before it exists. `check` refuses a README that:

- names more than one tag of ghcr.io/groovemap-music/postgres, or none;
- names a tag other than the one baseline/Dockerfile pins (`just bump-baseline` moves both);
- drops the pull, the run's two `-c` settings, the Compose service or its two settings, or verifies
  the attestation with a signer other than the reusable workflow release.yml calls.

It also refuses a baseline older than the newest release tag before pyproject.toml's version, so the
next release cannot be prepared while the last one is not pinned. The version's own tag does not count:
the release workflow runs this check on that tag, before its image exists.

Git tags come from the repository itself; a shallow clone may lack them, so it is refused rather
than trusted. CI checks out with full history and tags.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tomllib
from pathlib import Path

import image_inputs
import policy
from policy import PolicyError


ROOT = Path(__file__).resolve().parents[1]
README = Path("README.md")
PYPROJECT = Path("pyproject.toml")
WORKFLOW = Path(".github/workflows/release.yml")

IMAGE = image_inputs.RELEASED_REPOSITORY
# Release tags nobody should pull, each with the reason: no image was published, or the published one failed
# the release's smoke test. The README and the baseline may not name them, and no release waits for them.
UNUSABLE = {
    "v19.0.4": "never published: its arm64 build failed, because pgvector 1.0.0 needs FLT16_MAX, which musl's float.h lacks",
}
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


def previous_release(tags: list[str], version: str) -> str | None:
    """The newest vX.Y.Z tag of `version`'s major that is older than it, unusable ones aside, or None."""
    current = release_version(f"v{version}")
    releases = [tag for tag in tags if RELEASE_TAG.fullmatch(tag) and tag not in UNUSABLE]
    return max(
        (tag for tag in releases if release_version(tag)[0] == current[0] and release_version(tag) < current), key=release_version, default=None
    )


def published_tag(baseline: str, version: str, tags: list[str]) -> str:
    """The release baseline/Dockerfile pins, or a PolicyError if it is no release or is behind the last one."""
    tag = image_inputs.released(baseline).removeprefix(f"{IMAGE}:").partition("@")[0]
    if tag in UNUSABLE:
        raise PolicyError(f"{image_inputs.RELEASED_FILE} pins {tag}, which must not be used ({UNUSABLE[tag]})")
    if tag not in tags:
        raise PolicyError(f"{image_inputs.RELEASED_FILE} pins {tag}, but the repository has no such tag (git fetch --tags)")
    previous = previous_release(tags, version)
    if previous and release_version(tag) < release_version(previous):
        raise PolicyError(
            f"{image_inputs.RELEASED_FILE} pins {tag}, but {previous} was released before {version}; run: just bump-baseline {previous}"
            " (if its image was never published or failed its smoke test, add it to UNUSABLE in scripts/readme_usage.py)"
        )
    return tag


def named_tag(readme: str) -> str:
    """The one release tag the README's image references name."""
    named = sorted({match["tag"] for match in IMAGE_TAG.finditer(readme)})
    if not named:
        raise PolicyError(f"README.md names no {IMAGE}:<tag>; a reader needs the exact tag to pull")
    if len(named) != 1:
        raise PolicyError(f"README.md names {IMAGE} at more than one tag: {', '.join(named)}")
    release_version(named[0])
    return named[0]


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


def check(readme: str, baseline: str, version: str, workflow: str, tags: list[str]) -> str:
    """The tag the README names, or a PolicyError naming what is stale or missing."""
    tag = named_tag(readme)
    published = published_tag(baseline, version, tags)
    if tag != published:
        raise PolicyError(f"README.md names {IMAGE}:{tag}, but {image_inputs.RELEASED_FILE} pins {published}; run: just bump-baseline {published}")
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
    baseline = (ROOT / image_inputs.RELEASED_FILE).read_text()
    tag = check((ROOT / README).read_text(), baseline, version, (ROOT / WORKFLOW).read_text(), git_tags(ROOT))
    print(f"ok: {README} pulls, runs and verifies {IMAGE}:{tag}, the published release {image_inputs.RELEASED_FILE} pins")
    return 0


if __name__ == "__main__":
    sys.exit(policy.run(main, sys.argv[1:]))
