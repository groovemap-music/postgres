"""Run the published image on every platform a release ships, and hold release.yml to doing it.

automation's reusable release workflow builds each platform on its native runner and publishes one
multi-platform index, but it never starts the image it pushed. The published bits are a fresh
compile at tag time, not the image CI smoke-tested, and CI only runs on amd64. So release.yml's
`smoke` job runs, on each platform's native runner, scripts/smoke-image.sh against the exact
platform image the tag's index points to, and a failure fails the release.

`platform-digest` reads the published index (`docker buildx imagetools inspect --raw`) on stdin and
prints the manifest digest of one platform's image. `check` refuses a release.yml that publishes a
platform its smoke job does not run natively, that smoke-tests anything but the published digest,
or that rebuilds the image instead of running the one it published.

Standard library only: the smoke job runs it with the runner's own python3.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import policy
from policy import PolicyError


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = Path(".github/workflows/release.yml")

# The GitHub-hosted runner that runs each platform natively, never under emulation.
NATIVE_RUNNERS = {"linux/amd64": "ubuntu-24.04", "linux/arm64": "ubuntu-24.04-arm"}
INDEX_TYPES = {"application/vnd.oci.image.index.v1+json", "application/vnd.docker.distribution.manifest.list.v2+json"}
ATTESTATION = "attestation-manifest"
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
JOB = re.compile(r"^  (?P<name>[A-Za-z0-9_-]+):[ \t]*\n(?P<body>(?:(?:    .*|[ \t]*)\n)*)", re.MULTILINE)


def platform_digest(index: object, platform: str) -> str:
    """The manifest digest of `platform`'s image in a published multi-platform index.

    The index must be a multi-platform index listing each platform once, with BuildKit's
    provenance attestation for the one asked for, as the reusable release workflow publishes it.
    """
    if not (isinstance(index, dict) and index.get("mediaType") in INDEX_TYPES):
        raise PolicyError("the published tag is not a multi-platform index")
    manifests = [entry for entry in index.get("manifests", []) if isinstance(entry, dict)]
    images: dict[str, list[str]] = {}
    for entry in manifests:
        if entry.get("annotations", {}).get("vnd.docker.reference.type") == ATTESTATION:
            continue
        found = entry.get("platform", {})
        images.setdefault(f"{found.get('os')}/{found.get('architecture')}", []).append(str(entry.get("digest", "")))
    digests = images.get(platform, [])
    if not digests:
        raise PolicyError(f"the published index has no {platform} image; it lists {', '.join(sorted(images)) or 'nothing'}")
    if len(digests) != 1:
        raise PolicyError(f"the published index lists {platform} {len(digests)} times")
    digest = digests[0]
    if not DIGEST.fullmatch(digest):
        raise PolicyError(f"the published {platform} image digest is not an immutable sha256 digest: {digest!r}")
    attested = [
        entry
        for entry in manifests
        if entry.get("annotations", {}).get("vnd.docker.reference.type") == ATTESTATION
        and entry.get("annotations", {}).get("vnd.docker.reference.digest") == digest
    ]
    if len(attested) != 1:
        raise PolicyError(f"the published {platform} image has no BuildKit provenance attestation")
    return digest


def jobs(workflow: str) -> dict[str, str]:
    """Each top-level job of a workflow, by name, as the text of its body."""
    start = re.search(r"^jobs:[ \t]*\n", workflow, re.MULTILINE)
    if not start:
        raise PolicyError("release.yml has no jobs")
    return {match["name"]: match["body"] for match in JOB.finditer(workflow, start.end())}


def check_workflow(workflow: str) -> list[str]:
    """The platforms release.yml publishes and smoke-tests natively, or a PolicyError naming the gap."""
    found = jobs(workflow)
    if "publish" not in found:
        raise PolicyError("release.yml must publish through a job named publish")
    platforms_line = re.search(r"^      platforms:[ \t]*(?P<value>\S+)[ \t]*$", found["publish"], re.MULTILINE)
    platforms = platforms_line["value"].split(",") if platforms_line else ["linux/amd64"]
    for platform in platforms:
        if platform not in NATIVE_RUNNERS:
            raise PolicyError(f"release.yml publishes {platform}, which has no native runner to smoke-test it on")
    smoke = [body for body in found.values() if re.search(r"^    needs:[ \t]*\[?[ \t]*publish[ \t]*\]?[ \t]*$", body, re.MULTILINE)]
    if len(smoke) != 1:
        raise PolicyError(f"release.yml must have one job with `needs: publish` that runs each published platform image; found {len(smoke)}")
    body = smoke[0]
    if not (re.search(r"^    runs-on:[ \t]*\$\{\{ matrix\.runner \}\}[ \t]*$", body, re.MULTILINE)):
        raise PolicyError("the smoke job must run on its matrix runner")
    entries = re.findall(r"^          - platform:[ \t]*(\S+)[ \t]*\n            runner:[ \t]*(\S+)[ \t]*$", body, re.MULTILINE)
    runners = dict(entries)
    if len(runners) != len(entries):
        raise PolicyError("the smoke matrix lists a platform more than once")
    for platform in platforms:
        if platform not in runners:
            raise PolicyError(f"the smoke matrix does not run the published {platform} image")
        if runners[platform] != NATIVE_RUNNERS[platform]:
            raise PolicyError(f"the smoke matrix must run {platform} on its native runner {NATIVE_RUNNERS[platform]}, not {runners[platform]}")
    if sorted(runners) != sorted(platforms):
        raise PolicyError(f"the smoke matrix runs {', '.join(sorted(runners))} but the release publishes {', '.join(platforms)}")
    if "python3 scripts/release_smoke.py platform-digest" not in body:
        raise PolicyError("the smoke job must resolve the published tag to each platform's image digest")
    if not (re.search(r"^          IMAGE:[ \t]*\$\{\{ steps\.[A-Za-z0-9_-]+\.outputs\.reference \}\}[ \t]*$", body, re.MULTILINE)):
        raise PolicyError("the smoke job must run the published platform image by digest (IMAGE: ${{ steps.<id>.outputs.reference }})")
    if not (re.search(r'^          SKIP_BUILD:[ \t]*"1"[ \t]*$', body, re.MULTILINE)):
        raise PolicyError('the smoke job must run the published image, not rebuild it (SKIP_BUILD: "1")')
    if not (re.search(r"^        run:[ \t]*bash scripts/smoke-image\.sh[ \t]*$", body, re.MULTILINE)):
        raise PolicyError("the smoke job must run scripts/smoke-image.sh")
    # smoke-image.sh refuses an image that is not present locally, so the job must download the exact
    # digest it is about to test, in a step before the smoke step, and fail if that download fails.
    pull = re.search(
        r"^          IMAGE:[ \t]*\$\{\{ steps\.[A-Za-z0-9_-]+\.outputs\.reference \}\}[ \t]*\n        run: \|\n(?P<script>(?:          .*\n)+)",
        body,
        re.MULTILINE,
    )
    if not (pull and 'docker pull --quiet "${IMAGE}"' in pull["script"] and "exit 1" in pull["script"]):
        raise PolicyError('the smoke job must download the published image by digest (docker pull --quiet "${IMAGE}") and fail the job if it cannot')
    if not (pull.start() < body.index("bash scripts/smoke-image.sh")):
        raise PolicyError("the smoke job must download the published image before it runs the smoke script")
    # smoke-image.sh downloads nothing, not even the base it compares with, so the job downloads the
    # base (named by the tagged checkout) in a step of its own, with a clear error, before the smoke step.
    base = (
        re.search(r"^        run: \|\n(?P<script>(?:          .*\n)+)", body[body.index("Download the base image") :], re.MULTILINE)
        if "Download the base image" in body
        else None
    )
    if not (base and 'docker pull --quiet "${base}"' in base["script"] and "exit 1" in base["script"]):
        raise PolicyError('the smoke job must download the base image (docker pull --quiet "${base}") in its own step and fail the job if it cannot')
    if not (body.index("Download the base image") < body.index("bash scripts/smoke-image.sh")):
        raise PolicyError("the smoke job must download the base image before it runs the smoke script")
    # A by-hand run of an already published tag must stay read-only and must not publish.
    if not (re.search(r"^    permissions:\n      contents: read\n      packages: read\n", body, re.MULTILINE)):
        raise PolicyError("the smoke job must have only contents: read and packages: read")
    if not re.search(r"^    if:[ \t]*github\.event_name == 'push'[ \t]*$", found["publish"], re.MULTILINE):
        raise PolicyError("the publish job must run only for a pushed tag, so a by-hand run publishes nothing")
    if re.search(r"^  (?:contents|packages|id-token|attestations):[ \t]*write", workflow.split("\njobs:", 1)[0], re.MULTILINE):
        raise PolicyError("workflow-level permissions must stay read-only; the publish job asks for its own write permissions")
    runs = re.findall(r"^        run:.*(?:\n(?:          .*|[ \t]*))*", body, re.MULTILINE)
    if any("${{" in run for run in runs):
        raise PolicyError("no run script may interpolate an expression; pass values through env")
    if not ("workflow_dispatch" in workflow.split("\njobs:", 1)[0] and "^v[0-9]+[.][0-9]+[.][0-9]+$" in body):
        raise PolicyError("a by-hand run must validate its tag input against ^v[0-9]+[.][0-9]+[.][0-9]+$")
    if not (re.search(r"^        working-directory:[ \t]*tagged[ \t]*$", body, re.MULTILINE)):
        raise PolicyError("the smoke script must run from the tagged source, which knows the base that tag was built on")
    return platforms


def main(argv: list[str]) -> int:
    if argv == ["check"]:
        platforms = check_workflow((ROOT / WORKFLOW).read_text())
        print(f"ok: {WORKFLOW} smoke-tests the published {', '.join(platforms)} images on native runners")
        return 0
    if len(argv) == 2 and argv[0] == "platform-digest":
        print(platform_digest(json.loads(sys.stdin.read()), argv[1]))
        return 0
    print("usage: release_smoke.py check | platform-digest <os/architecture> < index.json", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(policy.run(main, sys.argv[1:]))
