"""Read and verify this repository's groovemap-music/automation pins.

Every reference in .github/workflows must read exactly
`uses: groovemap-music/automation/.github/workflows/<file>.yml@<40 lowercase hex> # vX.Y.Z`.
The comment lets Dependabot move the pin release by release. A comment is only a claim, though:
`verify` asks automation's own repository whether the tag really peels to the pinned commit, and
it never resolves the SHA itself (that would also resolve a fork's commits).

Parsing fails closed. Anything that names the repository without that exact shape is an error,
and so is anything that could hide a reference from line matching: a backslash, a carriage
return, non-ASCII text, and quoted, flow, anchored or multi-line `uses:` syntax.

Standard library only and Python 3.9+: CI runs it with the runner's own python3.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
REMOTE = "https://github.com/groovemap-music/automation.git"

NAME = "groovemap-music/automation"
# Whitespace is [ \t] on purpose: \s also matches carriage returns and other line separators.
PIN_LINE = re.compile(
    r"^[ \t]*(?:-[ \t]+)?uses:[ \t]+groovemap-music/automation/\.github/workflows/(?P<file>[A-Za-z0-9._-]+\.yml)"
    r"@(?P<sha>[0-9a-f]{40}) # (?P<version>v[0-9]+\.[0-9]+\.[0-9]+)$"
)
USES_KEY = re.compile(r"""["']?uses["']?[ \t]*:""", re.IGNORECASE)
PLAIN_USES = re.compile(r"^(?P<lead>[ \t]*(?:-[ \t]+)?)uses:[ \t]+(?P<value>[^\s\"'&*!|>{}\[\]#%@`,?:-][^ \t]*)(?:[ \t]+#.*)?$")
HEX40 = re.compile(r"[0-9a-f]{40}")
VERSION = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+")
FORBIDDEN = re.compile("[\\\\\r\x00\x0b\x0c\x85\u2028\u2029]|[^\x00-\x7f]")

LsRemote = Callable[[str], str]


class PinError(Exception):
    """A pin that is malformed, unverifiable or not what its comment says."""


class Pin:
    def __init__(self, path: str, line: int, workflow: str, sha: str, version: str) -> None:
        self.path = path
        self.line = line
        self.workflow = workflow
        self.sha = sha
        self.version = version

    def __repr__(self) -> str:
        return f"{self.path}:{self.line}: {self.workflow}@{self.sha} # {self.version}"


def scan_text(path: str, text: str) -> list[Pin]:
    """The automation pins in one workflow file; PinError on anything that is not exactly a pin."""
    bad = FORBIDDEN.search(text)
    if bad:
        raise PinError(f"{path}: forbidden character {bad.group()!r}: a backslash, carriage return or non-ASCII text can hide a reference")
    lines = text.split("\n")
    pins: list[Pin] = []
    for number, line in enumerate(lines, start=1):
        where = f"{path}:{number}"
        if NAME in line.lower():
            match = PIN_LINE.match(line)
            if not match:
                raise PinError(
                    f"{where}: a groovemap-music/automation reference must be exactly 'uses: .../<file>.yml@<40 lowercase hex> # vX.Y.Z': {line.strip()!r}"
                )
            pins.append(Pin(path, number, match["file"], match["sha"], match["version"]))
        if USES_KEY.search(line) and "uses" in line.lower():
            plain = PLAIN_USES.match(line)
            if not plain:
                raise PinError(f"{where}: unsupported uses: syntax (quoted, flow, anchored, empty or inline): {line.strip()!r}")
            column = len(plain["lead"])
            for follower in lines[number:]:
                if not follower.strip() or follower.lstrip(" \t").startswith("#"):
                    continue
                if len(follower) - len(follower.lstrip(" ")) > column or follower.startswith("\t"):
                    raise PinError(f"{where}: a uses: value continued on the next line")
                break
    return pins


def scan(workflows: Path = WORKFLOWS) -> list[Pin]:
    pins: list[Pin] = []
    for path in sorted([*workflows.glob("*.yml"), *workflows.glob("*.yaml")]):
        # read_bytes, not read_text(newline=""): the newline argument needs Python 3.13, and the
        # ubuntu-24.04 runner's python3 is 3.12. Decoding the raw bytes keeps a bare CR visible.
        pins.extend(scan_text(f"{path.parent.parent.name}/{path.parent.name}/{path.name}", path.read_bytes().decode("utf-8")))
    return pins


def pin_for(pins: list[Pin], workflow: str) -> str:
    """The one commit every reference to `workflow` pins; PinError unless there is exactly one."""
    shas = sorted({p.sha for p in pins if p.workflow == workflow})
    if len(shas) != 1:
        raise PinError(f".github/workflows must pin {workflow} to exactly one full commit SHA, found {len(shas)}")
    return shas[0]


def ls_remote(version: str) -> str:
    """automation's own tag refs, annotated and peeled. Never the SHA: that resolves fork commits too."""
    if not VERSION.fullmatch(version):
        raise PinError(f"not a version tag: {version!r}")
    done = subprocess.run(  # noqa: S603
        ["git", "ls-remote", REMOTE, f"refs/tags/{version}", f"refs/tags/{version}^{{}}"],  # noqa: S607
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    )
    if done.returncode != 0:
        raise PinError(f"git ls-remote {REMOTE} failed: {done.stderr.strip()}")
    return done.stdout


def tag_commit(output: str, version: str) -> str:
    """The commit `version` peels to in recorded ls-remote output: the ^{} line if annotated, else the direct line."""
    direct = None
    peeled = None
    for line in output.split("\n"):
        if not line:
            continue
        parts = line.split("\t")
        if len(parts) != 2 or not HEX40.fullmatch(parts[0]):
            raise PinError(f"unreadable ls-remote line: {line!r}")
        if parts[1] == f"refs/tags/{version}":
            direct = parts[0]
        elif parts[1] == f"refs/tags/{version}^{{}}":
            peeled = parts[0]
        else:
            raise PinError(f"unexpected ref in ls-remote output: {parts[1]!r}")
    commit = peeled or direct
    if commit is None:
        raise PinError(f"automation has no tag {version}")
    return commit


def verify_pin(pin: Pin, remote: LsRemote | None = None) -> None:
    commit = tag_commit((remote or ls_remote)(pin.version), pin.version)
    if commit != pin.sha:
        raise PinError(f"{pin}: tag {pin.version} peels to {commit}, not the pinned {pin.sha}")


def verify(pins: list[Pin], remote: LsRemote | None = None) -> None:
    if not pins:
        raise PinError("no groovemap-music/automation pin found in .github/workflows")
    seen: set[tuple[str, str]] = set()
    for pin in pins:
        if (pin.sha, pin.version) not in seen:
            seen.add((pin.sha, pin.version))
            verify_pin(pin, remote)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "command", choices=["check", "verify"], help="check: shape only, offline. verify: shape, then the tag against automation's refs (network)"
    )
    parser.add_argument("--workflow", help="also print the one commit this reusable workflow is pinned to (after verifying, for verify)")
    args = parser.parse_args(argv)
    try:
        pins = scan(WORKFLOWS)
        if not pins:
            raise PinError("no groovemap-music/automation pin found in .github/workflows")
        sha = pin_for(pins, args.workflow) if args.workflow else None
        if args.command == "verify":
            verify(pins)
    except PinError as error:
        print(f"ERROR {error}", file=sys.stderr)
        return 2
    if sha:
        print(sha)
    return 0


if __name__ == "__main__":
    sys.exit(main())
