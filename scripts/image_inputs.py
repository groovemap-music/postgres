"""Read, check and record the pinned inputs of the GrooveMap PostgreSQL image.

The Dockerfile is this repository's lock file: it pins the official postgres:19-alpine base by
manifest digest and pgvector by release tag and commit. `check` refuses a Dockerfile that loosens
any of those pins; `current` (fed the tag's index from the registry, weekly in CI) refuses a pin
that is no longer the build its tag points to; `pgvector-current` (fed `git ls-remote --tags` of
pgvector, weekly in CI) refuses a pgvector pin that is not the newest release or not its tag's
commit; `release-18-pgvector-current` does that for the pin on the release/18 branch, within
pgvector 0.8 and until v18's support ends; `syntax-current` does for the `# syntax=` frontend what
`current` does for the base;
`check` also holds the base labels to the FROM line and the licenses label to pyproject.toml's
license, `sync-labels` rewrites the base labels from the FROM line after a Dependabot bump, and
`image-labels` holds a built image's labels to the same values;
`release` writes the release evidence the reusable
release workflow attests (the inputs record, a third-party notice, a CycloneDX SBOM and SHA256SUMS)
from the same values.

Standard library only, so `just check` needs nothing but Python.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tomllib
import unicodedata
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import policy
from policy import PolicyError


if TYPE_CHECKING:
    from collections.abc import Callable


ROOT = Path(__file__).resolve().parents[1]

# The base must stay the official Alpine (musl) PostgreSQL image of the supported major: GrooveMap
# databases use the libc collation provider with en_US.UTF-8, and a glibc base would reorder every
# text index. A new major is a migration (pg_upgrade, proven by scripts/collation-proof.sh), so it
# moves here deliberately, never by a Dependabot bump.
BASE_REPOSITORY = "postgres"
POSTGRES_MAJOR = "19"
BASE_TAG = re.compile(rf"{POSTGRES_MAJOR}(?:\.\d+)?-alpine(?:3\.\d+)?")
FROM_LINE = re.compile(r"^FROM\s+(?P<repository>[^\s:@]+):(?P<tag>[^\s@]+)@sha256:(?P<digest>[0-9a-f]{64})\s*$", re.MULTILINE)
# One ARG instruction is one name, with a default or without: `ARG NAME` or `ARG NAME=value`.
ARG_SPEC = re.compile(r"(?P<name>[A-Z_]+)(?:=(?P<value>\S+))?")
PGVECTOR_TAG = re.compile(r"v\d+\.\d+\.\d+")
COMMIT = re.compile(r"[0-9a-f]{40}")
PGVECTOR_REPOSITORY = "https://github.com/pgvector/pgvector.git"
# One `git ls-remote --tags` line: an object, then a tag ref, peeled (`^{}`) for an annotated tag.
LS_REMOTE_LINE = re.compile(r"(?P<object>[0-9a-f]{40})\trefs/tags/(?P<tag>[^\s^]+)(?P<peeled>\^\{\})?")
# The release/18 line (v18.x.y). GitHub runs schedules from main only, so main's weekly run also checks
# that branch's pgvector pin. It stays on pgvector 0.8: the extension update to 1.0 has no downgrade.
# SECURITY.md promises pgvector fixes there until the support end, the last day the check compares.
RELEASE_18_BRANCH = "release/18"
RELEASE_18_PGVECTOR_LINE = (0, 8)
RELEASE_18_SUPPORT_END = date(2027, 3, 31)
# The BuildKit frontend the `# syntax=` directive loads, pinned by digest on the Dockerfile's first
# line. Dependabot's docker ecosystem reads FROM lines only, so `syntax-current` checks it weekly.
SYNTAX_LINE = re.compile(r"\A# syntax=(?P<repository>docker/dockerfile):(?P<tag>1)@sha256:(?P<digest>[0-9a-f]{64})[ \t]*\n")
VERSION = re.compile(r"v?(?P<postgres>\d+\.\d+)\.(?P<revision>\d+)")

# Upstream rebuilds postgres:19-alpine in place (Alpine updates, docker-library fixes) under the same
# tag. `current` holds the pin to the build the tag points to now; the weekly CI run runs it, so a
# rebuild main has not taken fails there until it is pinned and released (docs/pins.md: "How long a base
# rebuild may wait"). The platforms are the ones a release publishes, which the base must carry.
PLATFORMS = ("linux/amd64", "linux/arm64")
INDEX_TYPES = {"application/vnd.oci.image.index.v1+json", "application/vnd.docker.distribution.manifest.list.v2+json"}
CREATED = "org.opencontainers.image.created"
IMAGE_VERSION = "org.opencontainers.image.version"
REVISION = "org.opencontainers.image.revision"
LICENSES = "org.opencontainers.image.licenses"
# The base the image is built on, as the OCI annotations name it: the FROM line's reference without
# its digest, fully qualified, and the digest it pins. Dependabot rewrites only the FROM line, so
# `check` holds these labels to it; a bump that leaves them behind fails there, naming the values.
BASE_NAME = "org.opencontainers.image.base.name"
BASE_DIGEST = "org.opencontainers.image.base.digest"
BASE_REGISTRY = "docker.io/library"


@dataclass(frozen=True)
class ImageInputs:
    base_repository: str
    base_tag: str
    base_digest: str
    pgvector_version: str
    pgvector_commit: str

    @property
    def base_reference(self) -> str:
        return f"{self.base_repository}:{self.base_tag}@sha256:{self.base_digest}"

    @property
    def base_labels(self) -> dict[str, str]:
        """The org.opencontainers.image.base.* labels the FROM line implies."""
        return {BASE_NAME: f"{BASE_REGISTRY}/{self.base_repository}:{self.base_tag}", BASE_DIGEST: f"sha256:{self.base_digest}"}


def parse(dockerfile: str) -> ImageInputs:
    """The pinned inputs, or a PolicyError naming the first missing or loosened pin.

    The pins come from the same instruction parser `check_build_recipe` uses, so the values recorded in
    the release evidence are the ones the RUN builds.
    """
    found = checked_lines(dockerfile)
    froms = [arguments for keyword, arguments, _ in found if keyword == "FROM"]
    if len(froms) != 1:
        raise PolicyError(f"the image is one stage FROM the official base; found {len(froms)} FROM lines")
    base = FROM_LINE.fullmatch(f"FROM {froms[0]}")
    if not base:
        raise PolicyError("FROM must pin repository:tag@sha256:<digest>")
    if base["repository"] != BASE_REPOSITORY:
        raise PolicyError(f"the base must be the official {BASE_REPOSITORY} image, not {base['repository']}")
    if not BASE_TAG.fullmatch(base["tag"]):
        raise PolicyError(f"the base tag must be PostgreSQL {POSTGRES_MAJOR} on Alpine (musl), not {base['tag']}")
    version, commit = pgvector_pins(found)
    return ImageInputs(BASE_REPOSITORY, base["tag"], base["digest"], version, commit)


def pgvector_pins(found: list[tuple[str, str, int]]) -> tuple[str, str]:
    """PGVECTOR_VERSION and PGVECTOR_COMMIT as a release tag and a full commit, or a PolicyError."""
    args = pin_args(found)
    version = args["PGVECTOR_VERSION"]
    commit = args["PGVECTOR_COMMIT"]
    if not PGVECTOR_TAG.fullmatch(version):
        raise PolicyError(f"PGVECTOR_VERSION must be a release tag vX.Y.Z, not {version!r}")
    if not COMMIT.fullmatch(commit):
        raise PolicyError(f"PGVECTOR_COMMIT must be a full 40-character commit, not {commit!r}")
    return version, commit


# The only instructions the image may use: the base, build arguments, the one build RUN and labels.
# Anything else (ENV, ENTRYPOINT, USER, COPY, ADD, ...) changes the base's configuration or adds
# content the pins do not cover. Instructions are case-insensitive in a Dockerfile, so they are
# parsed rather than matched as text.
ALLOWED_INSTRUCTIONS = ("FROM", "ARG", "RUN", "LABEL")
ALLOWED_ARGS = ("PGVECTOR_VERSION", "PGVECTOR_COMMIT", "BUILD_DATE", "VCS_REF", "VERSION")
FLT16_WORKAROUND_VERSION = "v1.0.0"
FLT16_WORKAROUND = 'PG_CPPFLAGS="-DFLT16_MAX=__FLT16_MAX__"'
BUILD_DEPS = "apk add --no-cache --virtual .pgvector-build-deps git build-base clang22 llvm22"


def instruction_lines(dockerfile: str) -> list[tuple[str, str, int]]:
    """The Dockerfile's instructions as (KEYWORD, arguments, line), however they are cased or wrapped.

    Comment lines (a `# syntax=` directive included) and blank lines are dropped, also inside a
    continued instruction; a trailing backslash joins the next line. `line` is the 1-based line the
    instruction starts on.
    """
    found: list[tuple[str, str, int]] = []
    pending = ""
    start = 0
    for number, raw in enumerate(dockerfile.split("\n"), 1):
        line = raw.strip(" \t")
        if not line or line.startswith("#"):
            continue
        continued = line.endswith("\\")
        start = start if pending else number
        pending += (line[:-1].rstrip() if continued else line) + " "
        if continued:
            continue
        keyword, _, arguments = pending.strip().partition(" ")
        found.append((keyword.upper(), arguments.strip(), start))
        pending = ""
    if pending.strip():
        keyword, _, arguments = pending.strip().partition(" ")
        found.append((keyword.upper(), arguments.strip(), start))
    return found


def instructions(dockerfile: str) -> list[tuple[str, str]]:
    """The Dockerfile's instructions as (KEYWORD, arguments); see `instruction_lines`."""
    return [(keyword, arguments) for keyword, arguments, _ in instruction_lines(dockerfile)]


# Characters BuildKit and this parser could read differently: carriage returns, other line and
# paragraph separators, vertical tab, form feed, zero-width and format characters. Only LF ends a line
# and only a space or tab separates.
_HIDDEN = ("Cc", "Cf", "Zl", "Zp", "Zs")
# A parser directive, as BuildKit reads it (`# key=value`, any case, any spacing), and the three it acts on.
DIRECTIVE = re.compile(r"#\s*(?P<key>[a-zA-Z][a-zA-Z0-9]*)\s*=\s*(?P<value>.+?)\s*")
ACTIVE_DIRECTIVE = re.compile(r"#\s*(?:syntax|escape|check)\s*=", re.IGNORECASE)


def check_text(dockerfile: str) -> None:
    """Refuse the text BuildKit and this parser could read differently, so the checks below see what BuildKit builds.

    No character but LF, space and tab may separate or end a line; no line ends in two backslashes; the only
    parser directive is the pinned `# syntax=` on line 1 (an `# escape=` there would change which character
    continues a line, `# check=` would silence the build's own warnings), and a directive-looking comment
    for syntax, escape or check anywhere else is refused, whether or not BuildKit would act on it.
    """
    lines = dockerfile.split("\n")
    for number, text in enumerate(lines, 1):
        for character in text:
            if character not in " \t" and (character.isspace() or unicodedata.category(character) in _HIDDEN):
                raise PolicyError(
                    f"Dockerfile:{number}: U+{ord(character):04X} is not allowed; only LF ends a line and only a space or tab separates"
                )
        stripped = text.strip(" \t")
        if not stripped.startswith("#") and stripped.endswith("\\\\"):
            raise PolicyError(f"Dockerfile:{number}: a line ends in two backslashes; BuildKit and this check could read it differently")
    for number, text in enumerate(lines, 1):
        if number == 1 and SYNTAX_LINE.match(dockerfile):
            continue
        stripped = text.strip(" \t")
        if number == 1 and re.match(r"#\s*syntax\s*=", stripped, re.IGNORECASE):
            raise PolicyError("Dockerfile:1: the first line must pin its frontend: # syntax=docker/dockerfile:1@sha256:<digest>")
        if stripped.startswith("#") and ACTIVE_DIRECTIVE.match(stripped):
            raise PolicyError(f"Dockerfile:{number}: the only parser directive is the pinned `# syntax=` on line 1; found `{stripped[:40]}`")
    for number, text in enumerate(lines, 1):
        stripped = text.strip(" \t")
        if not DIRECTIVE.fullmatch(stripped):
            break
        if number != 1 or not SYNTAX_LINE.match(dockerfile):
            raise PolicyError(f"Dockerfile:{number}: the only parser directive is the pinned `# syntax=` on line 1; found `{stripped[:40]}`")


def decode_dockerfile(content: bytes) -> str:
    """A Dockerfile's text with its line endings as they are on disk, or a PolicyError if it is not UTF-8.

    Python's text mode turns a carriage return into a newline, which BuildKit does not: a step behind
    `# note<CR>` is a comment to BuildKit and a step to the checks. `check_text` refuses it only if it
    gets here.
    """
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError as unreadable:
        raise PolicyError(f"the Dockerfile is not UTF-8: {unreadable}") from None


def checked_lines(dockerfile: str) -> list[tuple[str, str, int]]:
    """`instruction_lines` of a Dockerfile whose text passes `check_text`: the one parser every check reads."""
    check_text(dockerfile)
    return instruction_lines(dockerfile)


def pin_args(found: list[tuple[str, str, int]]) -> dict[str, str]:
    """PGVECTOR_VERSION and PGVECTOR_COMMIT as the instructions set them: each once, as `ARG NAME=value`, nothing after the value."""
    pins: dict[str, list[str]] = {"PGVECTOR_VERSION": [], "PGVECTOR_COMMIT": []}
    for keyword, arguments, line in found:
        if keyword != "ARG":
            continue
        spec = ARG_SPEC.fullmatch(arguments)
        if not spec:
            raise PolicyError(
                f"Dockerfile:{line}: an ARG is one NAME or NAME=value with no other text, so no name is hidden after the first; found {arguments[:40]!r}"
            )
        if spec["name"] in pins:
            pins[spec["name"]].append(spec["value"] or "")
    for name, values in pins.items():
        if len(values) != 1:
            raise PolicyError(f"{name} must be set by exactly one `ARG {name}=<value>`, before the RUN; found {len(values)}")
    return {name: values[0] for name, values in pins.items()}


# The instruction sequence of the whole file, after FROM: the pins, the one RUN, the build's own
# arguments with no default (their value comes from the build command), then LABELs.
SEQUENCE = (
    ("FROM", None, "FROM <base>@sha256:<digest>"),
    ("ARG", re.compile(r"PGVECTOR_VERSION=\S+"), "ARG PGVECTOR_VERSION=<tag>"),
    ("ARG", re.compile(r"PGVECTOR_COMMIT=\S+"), "ARG PGVECTOR_COMMIT=<commit>"),
    ("RUN", None, "the RUN that builds pgvector"),
    ("ARG", re.compile(r"BUILD_DATE"), "ARG BUILD_DATE, with no default"),
    ("ARG", re.compile(r"VCS_REF"), "ARG VCS_REF, with no default"),
    ("ARG", re.compile(r"VERSION"), "ARG VERSION, with no default"),
)
LABEL_KEYS = (
    "org.opencontainers.image.title",
    "org.opencontainers.image.description",
    "org.opencontainers.image.licenses",
    "org.opencontainers.image.base.name",
    "org.opencontainers.image.base.digest",
    "org.opencontainers.image.created",
    "org.opencontainers.image.revision",
    "org.opencontainers.image.version",
    "io.groovemap.pgvector.version",
    "io.groovemap.pgvector.commit",
)


def check_sequence(found: list[tuple[str, str, int]]) -> None:
    """The instructions are exactly FROM, the two pin ARGs, RUN, the three bare ARGs, then LABELs with known keys."""
    for number, (keyword, pattern, description) in enumerate(SEQUENCE):
        if number >= len(found):
            raise PolicyError(f"Dockerfile ends early: instruction {number + 1} must be {description}")
        have, arguments, line = found[number]
        if have != keyword or (pattern is not None and not pattern.fullmatch(arguments)):
            raise PolicyError(f"Dockerfile:{line}: instruction {number + 1} must be {description}; found {have} {arguments[:40]}")
    rest = found[len(SEQUENCE) :]
    if not rest:
        raise PolicyError("Dockerfile ends early: it needs its LABEL instructions after the ARGs")
    for keyword, arguments, line in rest:
        if keyword != "LABEL":
            raise PolicyError(f"Dockerfile:{line}: after the ARGs only LABEL may follow; found {keyword} {arguments[:40]}")
        try:
            keys = [pair.partition("=")[0] for pair in shlex.split(arguments)]
        except ValueError as unreadable:
            raise PolicyError(f"Dockerfile:{line}: LABEL is not readable: {unreadable}") from None
        unknown = [key for key in keys if key not in LABEL_KEYS]
        if unknown:
            raise PolicyError(f"Dockerfile:{line}: LABEL {unknown[0]} is not one of the image's labels ({', '.join(LABEL_KEYS)})")


def check_instructions(found: list[tuple[str, str, int]]) -> None:
    """Only FROM, ARG, RUN and LABEL, one stage, one RUN layer, and no ARG the build does not know."""
    for keyword, arguments, line in found:
        if keyword not in ALLOWED_INSTRUCTIONS:
            raise PolicyError(f"Dockerfile:{line}: the image may use only {', '.join(ALLOWED_INSTRUCTIONS)}; found {keyword} {arguments[:40]}")
        if keyword == "ARG":
            spec = ARG_SPEC.fullmatch(arguments)
            if not spec:
                raise PolicyError(
                    f"Dockerfile:{line}: an ARG is one NAME or NAME=value with no other text, so no name is hidden after the first; found {arguments[:40]!r}"
                )
            if spec["name"] not in ALLOWED_ARGS:
                raise PolicyError(f"Dockerfile:{line}: ARG {spec['name']} is not one of {', '.join(ALLOWED_ARGS)}")
    stages = [line for keyword, _, line in found if keyword == "FROM"]
    if len(stages) != 1:
        raise PolicyError(
            f"Dockerfile:{stages[1] if len(stages) > 1 else 1}: the image is one stage FROM the official base; found {len(stages)} FROM lines"
        )
    if found[0][0] != "FROM":
        raise PolicyError(f"Dockerfile:{found[0][2]}: FROM must be the first instruction")
    runs = [line for keyword, _, line in found if keyword == "RUN"]
    if len(runs) != 1:
        raise PolicyError(f"Dockerfile:{runs[1] if len(runs) > 1 else 1}: pgvector is built in exactly one RUN layer; found {len(runs)}")
    check_sequence(found)


def run_steps(version: str) -> list[str]:
    """The exact `&&`-joined steps of the one RUN that builds pgvector `version`; nothing else may run.

    The RUN is an allowlist, not a blocklist: every step is written out here, in order, and a RUN that
    differs by one character, or holds one more step, is refused. The shell metacharacters that could hide
    a command (`;`, `|`, a single `&`, backticks, redirects, here-documents, a subshell, `sh -c`, `eval`)
    are in no step, so each one fails the comparison without being listed.
    """
    make = 'make -C /tmp/pgvector OPTFLAGS=""'
    if version == FLT16_WORKAROUND_VERSION:
        make += f" {FLT16_WORKAROUND}"
    return [
        BUILD_DEPS,
        f'git clone --quiet --depth 1 --branch "${{PGVECTOR_VERSION}}" {PGVECTOR_REPOSITORY} /tmp/pgvector',
        'test "$(git -C /tmp/pgvector rev-parse HEAD)" = "${PGVECTOR_COMMIT}"',
        make,
        "make -C /tmp/pgvector install",
        "install -D -m 0644 /tmp/pgvector/LICENSE /usr/local/share/licenses/pgvector/LICENSE",
        "rm -rf /tmp/pgvector",
        "apk del --no-network .pgvector-build-deps",
    ]


def check_run_commands(run: str, version: str, line: int) -> None:
    """The RUN (on Dockerfile line `line`) is exactly `run_steps(version)` joined by ` && `, step for step."""
    have = run.split(" && ")
    want = run_steps(version)
    for number, (step, expected) in enumerate(zip(have, want, strict=False), 1):
        if step != expected:
            raise PolicyError(
                f"Dockerfile:{line}: RUN step {number} must be exactly `{expected}` (the RUN may run only the pgvector build's steps, "
                f"so no other command, separator, redirect or substitution); found `{step[:120]}`"
            )
    if len(have) != len(want):
        extra = have[len(want)] if len(have) > len(want) else ""
        raise PolicyError(
            f"Dockerfile:{line}: the RUN has {len(have)} steps but the pgvector build has {len(want)}"
            + (f"; remove `{extra[:120]}`" if extra else f"; it is missing `{want[len(have)]}`")
        )


def check_build_recipe(dockerfile: str) -> None:
    """The image uses only FROM/ARG/RUN/LABEL; its pgvector build verifies the commit, stays portable, and leaves no toolchain.

    Every refusal names the Dockerfile line it is about.
    """
    found = checked_lines(dockerfile)
    check_instructions(found)
    run, run_line = next((arguments, line) for keyword, arguments, line in found if keyword == "RUN")
    version = pin_args(found)["PGVECTOR_VERSION"]
    try:
        check_run_rules(run, version)
    except PolicyError as refused:
        raise PolicyError(f"Dockerfile:{run_line}: {refused}") from None
    check_run_commands(run, version, run_line)


def check_run_rules(run: str, version: str) -> None:
    """The reasons behind the RUN's steps, each named, so a weakened build says which rule it broke."""
    if f'--branch "${{PGVECTOR_VERSION}}" {PGVECTOR_REPOSITORY} ' not in run:
        raise PolicyError(f"pgvector must be cloned at PGVECTOR_VERSION from {PGVECTOR_REPOSITORY}")
    if 'rev-parse HEAD)" = "${PGVECTOR_COMMIT}"' not in run:
        raise PolicyError("the clone must be verified against PGVECTOR_COMMIT")
    if 'OPTFLAGS=""' not in run:
        raise PolicyError('pgvector must build with OPTFLAGS="" (no -march=native)')
    # pgvector v1.0.0 needs FLT16_MAX on musl/arm64 (issue 1087, fixed after it); a release that carries the
    # fix must not keep the define, so it is demanded for exactly that version and refused for any other.
    if version == FLT16_WORKAROUND_VERSION:
        if FLT16_WORKAROUND not in run:
            raise PolicyError(f"pgvector {version} does not compile on arm64 with musl (pgvector issue 1087): build it with {FLT16_WORKAROUND}")
    else:
        if "FLT16_MAX" in run:
            raise PolicyError(
                f"{FLT16_WORKAROUND} works around pgvector issue 1087 in {FLT16_WORKAROUND_VERSION} only; "
                f"drop it for {version}, and check `just image` builds on arm64"
            )
    if "PG_CFLAGS" in run:
        raise PolicyError("PG_CFLAGS would replace pgvector's own compiler flags; pass PG_CPPFLAGS")
    if "apk add --no-cache --virtual .pgvector-build-deps" not in run:
        raise PolicyError("build tools are one virtual package")
    if "apk del --no-network .pgvector-build-deps" not in run:
        raise PolicyError("build tools are removed in the same layer")
    if "rm -rf /tmp/pgvector" not in run:
        raise PolicyError("the pgvector source is removed in the same layer")
    if "/usr/local/share/licenses/pgvector/LICENSE" not in run:
        raise PolicyError("pgvector's license ships in the image")


def labels(dockerfile: str) -> dict[str, str]:
    """Every LABEL the Dockerfile sets, key to value as written (an ARG reference stays `${NAME}`)."""
    found: dict[str, str] = {}
    for keyword, arguments in instructions(dockerfile):
        if keyword != "LABEL":
            continue
        for pair in shlex.split(arguments):
            key, equals, value = pair.partition("=")
            if not equals:
                raise PolicyError(f"LABEL is written key=value; found {pair[:40]!r}")
            if key in found:
                raise PolicyError(f"LABEL {key} is set twice")
            found[key] = value
    return found


# One word of a LABEL as written, quotes and escapes kept: BuildKit expands `${NAME}` bare or in double
# quotes, but not in single quotes or after a backslash, which `labels` (shlex) cannot tell apart.
LABEL_WORD = re.compile(r"""(?:"(?:[^"\\]|\\.)*"|'[^']*'|\\.|[^\s"'\\])+""")
PGVECTOR_LABELS = {"io.groovemap.pgvector.version": "PGVECTOR_VERSION", "io.groovemap.pgvector.commit": "PGVECTOR_COMMIT"}


def check_pgvector_labels(dockerfile: str) -> None:
    """The pgvector labels take their values from the ARGs the RUN builds, so they cannot name another release or commit.

    A written-out value is refused even while it equals the pin: the next bump, or a `--build-arg`, would
    leave it behind.
    """
    found = labels(dockerfile)
    words = [word for keyword, arguments in instructions(dockerfile) if keyword == "LABEL" for word in LABEL_WORD.findall(arguments)]
    for key, name in PGVECTOR_LABELS.items():
        accepted = {f"{key}={value}" for value in (f'"${{{name}}}"', f"${{{name}}}", f'"${name}"', f"${name}")}
        if key not in found:
            raise PolicyError(f'the image must carry LABEL {key}="${{{name}}}", the pgvector pin it was built from')
        if not accepted.intersection(words):
            raise PolicyError(
                f'LABEL {key} must be written {key}="${{{name}}}", so it names the pgvector the RUN builds; found the value {found[key]!r}'
            )


def project_license(root: Path = ROOT) -> str:
    """The license of this repository's own source and image packaging: pyproject.toml's, one SPDX expression.

    LICENSE is MIT, and NOTICE says so. The label, the SBOM's metadata component and the third-party
    notice all describe this project, so all three use this one value; PostgreSQL's and pgvector's
    licenses are recorded on their own components, and the base's Alpine packages in BuildKit's SBOM.
    """
    found = tomllib.loads((root / "pyproject.toml").read_text())["project"].get("license")
    if not (isinstance(found, str) and found.strip()):
        raise PolicyError("pyproject.toml must state the project's license as an SPDX expression")
    return found


def check_labels(dockerfile: str, inputs: ImageInputs, license_expression: str) -> None:
    """The base labels name the base the FROM line pins, and the licenses label is the project's license."""
    found = labels(dockerfile)
    for key, want in inputs.base_labels.items():
        have = found.get(key)
        if have != want:
            raise PolicyError(
                f"LABEL {key} is {have!r}, but the FROM line pins {inputs.base_reference} (Dependabot bumps only the FROM line): "
                f"run `{SYNC_COMMAND}` to set it to {want!r}"
            )
    have = found.get(LICENSES)
    if have != license_expression:
        raise PolicyError(
            f"LABEL {LICENSES} is {have!r}, but pyproject.toml licenses this project as {license_expression!r}; "
            "the label, sbom.json and THIRD_PARTY_NOTICES.json all state that one expression"
        )


SYNC_COMMAND = "just sync-base-labels"


def sync_labels(dockerfile: str) -> str:
    """The Dockerfile with its base.name and base.digest labels rewritten from the FROM line; unchanged if they match.

    Each label must already be written once, as key="value" or key=value; only its value changes, so
    the rest of the file (comments, continuations, other labels) is kept byte for byte.
    """
    inputs = parse(dockerfile)
    for key, want in inputs.base_labels.items():
        pattern = re.compile(rf'(?<![\w.]){re.escape(key)}=(?:"[^"\n]*"|[^\s"\\]*)')
        found = list(pattern.finditer(dockerfile))
        if len(found) != 1:
            raise PolicyError(f"the Dockerfile must set LABEL {key} exactly once to sync it; found {len(found)}")
        dockerfile = f'{dockerfile[: found[0].start()]}{key}="{want}"{dockerfile[found[0].end() :]}'
    if {key: labels(dockerfile).get(key) for key in inputs.base_labels} != inputs.base_labels:
        raise PolicyError("the base labels must be in a LABEL instruction")
    return dockerfile


def check_image_labels(image: dict[str, Any], inputs: ImageInputs, license_expression: str) -> str:
    """A summary line if a built image (one `docker image inspect` entry) carries the labels it should, else a PolicyError.

    The base labels must name the pinned base, the pgvector labels the pinned release and commit, the
    licenses label the project's license, and the
    created, revision and version labels must not be empty: `just image` passes the commit's time and
    the commit, as the release does.
    """
    found = image["Config"].get("Labels") or {}
    want = {
        **inputs.base_labels,
        LICENSES: license_expression,
        "io.groovemap.pgvector.version": inputs.pgvector_version,
        "io.groovemap.pgvector.commit": inputs.pgvector_commit,
    }
    wrong = [f"{key}={found.get(key)!r} (want {value!r})" for key, value in want.items() if found.get(key) != value]
    empty = [key for key in (CREATED, REVISION, IMAGE_VERSION) if not str(found.get(key) or "").strip()]
    if wrong:
        raise PolicyError("the image's labels do not match the Dockerfile's pins: " + "; ".join(wrong))
    if empty:
        raise PolicyError(f"the image's {', '.join(empty)} label{'s are' if len(empty) > 1 else ' is'} empty: build it with `just image`")
    return f"ok: the image's labels name its base {found[BASE_NAME]}@{found[BASE_DIGEST]}, license {found[LICENSES]}, revision {found[REVISION]}"


def compare_base(base: dict[str, Any], image: dict[str, Any]) -> str:
    """A summary line if `image` is `base` plus exactly one layer and the same config, else a PolicyError.

    Both arguments are one `docker image inspect` entry. The Dockerfile policy cannot see what a RUN
    does to the filesystem, so the built image is held to the base: its layers are the first of the
    image's, exactly one layer was added, and `.Config` (entrypoint, user, env, volumes, ports, ...)
    is the base's apart from Labels, which the image sets, and `Image`, the builder's record of the
    parent image id.
    """
    base_layers = base["RootFS"]["Layers"]
    image_layers = image["RootFS"]["Layers"]
    if image_layers[: len(base_layers)] != base_layers:
        raise PolicyError("the image's layers do not start with the base's: it is not built on the pinned base")
    if len(image_layers) != len(base_layers) + 1:
        raise PolicyError(f"the image adds {len(image_layers) - len(base_layers)} layers to the base; it adds exactly one (the pgvector RUN)")
    ignored = {"Labels", "Image"}
    base_config = {key: value for key, value in base["Config"].items() if key not in ignored}
    image_config = {key: value for key, value in image["Config"].items() if key not in ignored}
    changed = sorted(key for key in base_config.keys() | image_config.keys() if base_config.get(key) != image_config.get(key))
    if changed:
        raise PolicyError(f"the image changes the base's config: {', '.join(changed)}")
    return f"ok: the image is the pinned base plus one layer, with the base's config apart from Labels ({len(base_layers)} base layers)"


NOTICE_BASE = re.compile(r"\(docker\.io/library/(?P<repository>[^\s:)]+):(?P<tag>[^\s)]+)\)")


def check_notice(notice: str, inputs: ImageInputs) -> None:
    """NOTICE names the base image the Dockerfile builds FROM, so the licensing text is not about another major."""
    named = NOTICE_BASE.search(notice)
    if not named:
        raise PolicyError("NOTICE must name the base image as (docker.io/library/<repository>:<tag>)")
    found = f"{named['repository']}:{named['tag']}"
    if found != f"{inputs.base_repository}:{inputs.base_tag}":
        raise PolicyError(f"NOTICE names {found} but the Dockerfile builds FROM {inputs.base_repository}:{inputs.base_tag}")


def syntax(dockerfile: str) -> tuple[str, str]:
    """The `# syntax=` frontend as (reference, digest), or a PolicyError if the first line does not pin it."""
    match = SYNTAX_LINE.match(dockerfile)
    if not match:
        raise PolicyError("the Dockerfile's first line must pin its frontend: # syntax=docker/dockerfile:1@sha256:<digest>")
    return f"{match['repository']}:{match['tag']}", match["digest"]


CONTROL_FILE = "control/Dockerfile"
# A reference to an image: `repository:tag`, where the tag may be a shell expansion, with or without a digest.
IMAGE_REFERENCE = re.compile(
    r"(?<![\w$/.])(?P<name>[a-z0-9][a-z0-9._-]*(?:/[a-z0-9._-]+)*):(?P<tag>\$\{[^}]+\}|[A-Za-z0-9_][A-Za-z0-9_.-]*)(?P<digest>@sha256:[0-9a-f]{64})?"
)
IMAGE_LINE = re.compile(r"docker|FROM|image|IMAGE|_REF")
# The only image references allowed without a digest, each with the reason.
UNPINNED_IMAGES = {
    "groovemap-postgres:local": "the image under test, built from this Dockerfile on the machine running the script; never pulled",
}


def control(dockerfile: str) -> str:
    """The glibc control image, `postgres:<major>@sha256:<digest>`, or a PolicyError naming the loosened pin.

    The control is Debian's postgres of the supported major: musl and glibc must order text differently
    or the collation proof cannot tell them apart, so an Alpine tag is refused.
    """
    froms = re.findall(r"^FROM\s.*$", dockerfile, re.MULTILINE)
    if len(froms) != 1:
        raise PolicyError(f"{CONTROL_FILE} is one FROM line; found {len(froms)}")
    match = FROM_LINE.fullmatch(froms[0])
    if not match:
        raise PolicyError(f"{CONTROL_FILE} must pin its FROM as repository:tag@sha256:<digest>")
    if match["repository"] != BASE_REPOSITORY:
        raise PolicyError(f"the control must be the official {BASE_REPOSITORY} image, not {match['repository']}")
    if match["tag"] != POSTGRES_MAJOR:
        raise PolicyError(f"the control tag must be the Debian (glibc) PostgreSQL {POSTGRES_MAJOR} image, not {match['tag']}")
    return f"{match['repository']}:{match['tag']}@sha256:{match['digest']}"


RELEASED_FILE = "baseline/Dockerfile"
# The last release with pgvector 0.8, which the collation proof also starts from: it keeps the 0.8 to 1.x
# extension update proven once the newest release ships the candidate's own pgvector. Dependabot reads
# /baseline only, not this folder below it, so nothing bumps this pin.
PGVECTOR_08_FILE = "baseline/pgvector-0.8/Dockerfile"
RELEASED_REPOSITORY = "ghcr.io/groovemap-music/postgres"
RELEASED_TAG = re.compile(r"v\d+\.\d+\.\d+")


def released(dockerfile: str, name: str = RELEASED_FILE) -> str:
    """A released GrooveMap image pinned in `name`, `ghcr.io/groovemap-music/postgres:v<x.y.z>@sha256:<index digest>`, or a PolicyError.

    The collation proof starts from it, so the data it reads was written by a published image: pgvector
    included, which the official base does not ship. A floating tag would test whatever it points to today.
    """
    froms = re.findall(r"^FROM\s.*$", dockerfile, re.MULTILINE)
    if len(froms) != 1:
        raise PolicyError(f"{name} is one FROM line; found {len(froms)}")
    match = FROM_LINE.fullmatch(froms[0])
    if not match:
        raise PolicyError(f"{name} must pin its FROM as repository:tag@sha256:<digest>")
    if match["repository"] != RELEASED_REPOSITORY:
        raise PolicyError(f"the baseline must be {RELEASED_REPOSITORY}, not {match['repository']}")
    if not RELEASED_TAG.fullmatch(match["tag"]):
        raise PolicyError(f"the baseline tag must be a release (v<major>.<minor>.<revision>), not {match['tag']}")
    return f"{match['repository']}:{match['tag']}@sha256:{match['digest']}"


def unpinned_images(text: str, name: str) -> list[str]:
    """Image references in a script, justfile or workflow that carry no @sha256 digest and are not allowlisted."""
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith(("#", "name:")) or not IMAGE_LINE.search(line):
            continue
        for match in IMAGE_REFERENCE.finditer(line):
            reference = f"{match['name']}:{match['tag']}"
            if not match["digest"] and reference not in UNPINNED_IMAGES:
                found.append(f"{name}:{number}: {reference}")
    return found


# Named as git tracks it: `justfile` would open on a case-insensitive disk (macOS) and not on Linux CI.
JUSTFILE = "Justfile"


def image_pin_files(root: Path = ROOT) -> list[Path]:
    """The files check_image_pins reads: the shell scripts, the Justfile and the workflows."""
    return [*sorted((root / "scripts").glob("*.sh")), root / JUSTFILE, *sorted((root / ".github/workflows").glob("*.yml"))]


def check_image_pins(root: Path = ROOT) -> None:
    """Every image reference in scripts/, the Justfile and the workflows is pinned by digest, or documented in UNPINNED_IMAGES."""
    files = image_pin_files(root)
    problems = [problem for file in files for problem in unpinned_images(file.read_text(), str(file.relative_to(root)))]
    if problems:
        raise PolicyError(
            "image references without @sha256:<digest> (pin them, or document the exception in UNPINNED_IMAGES):\n" + "\n".join(problems)
        )


def check(root: Path = ROOT, dockerfile: str | None = None) -> ImageInputs:
    """Every static check on root's files; `dockerfile` stands in for root's Dockerfile when an edit is checked before it is written."""
    dockerfile = decode_dockerfile((root / "Dockerfile").read_bytes()) if dockerfile is None else dockerfile
    inputs = parse(dockerfile)
    syntax(dockerfile)
    check_build_recipe(dockerfile)
    check_pgvector_labels(dockerfile)
    check_notice((root / "NOTICE").read_text(), inputs)
    check_labels(dockerfile, inputs, project_license(root))
    control((root / CONTROL_FILE).read_text())
    released((root / RELEASED_FILE).read_text())
    released((root / PGVECTOR_08_FILE).read_text(), PGVECTOR_08_FILE)
    check_image_pins(root)
    return inputs


def current(inputs: ImageInputs, index: bytes, now: datetime | None = None) -> str:
    """A summary line if the pinned base is the build its tag points to now, else a PolicyError.

    `index` is the tag's index exactly as the registry serves it (`docker buildx imagetools inspect
    --raw postgres:19-alpine`): its sha256 is the digest the tag resolves to, so the comparison is
    against the bytes, not a digest anyone reported. A pin that is not the current build fails
    whatever its age; the message says how long ago upstream built the one main is missing.
    """
    digest = hashlib.sha256(index).hexdigest()
    document = json.loads(index)
    if not (isinstance(document, dict) and document.get("mediaType") in INDEX_TYPES):
        raise PolicyError(f"{inputs.base_repository}:{inputs.base_tag} is not a multi-platform index; a release publishes {', '.join(PLATFORMS)}")
    builds: dict[str, dict[str, str]] = {}
    for entry in document.get("manifests", []):
        found = entry.get("platform", {}) if isinstance(entry, dict) else {}
        platform = f"{found.get('os')}/{found.get('architecture')}"
        if platform in PLATFORMS:
            builds[platform] = entry.get("annotations", {})
    missing = [platform for platform in PLATFORMS if platform not in builds]
    if missing:
        raise PolicyError(f"{inputs.base_repository}:{inputs.base_tag} no longer carries {', '.join(missing)}, which a release publishes")
    stamps = sorted(stamp for stamp in (build.get(CREATED) for build in builds.values()) if stamp)
    built = datetime.fromisoformat(stamps[-1]) if stamps else None
    release = builds[PLATFORMS[0]].get(IMAGE_VERSION, "version unknown")
    if digest != inputs.base_digest:
        if built is None:
            age = "build date unknown"
        else:
            days = ((now or datetime.now(UTC)) - built).days
            age = f"built {built.date().isoformat()}, {days} day{'' if days == 1 else 's'} ago"
        raise PolicyError(
            f"{inputs.base_repository}:{inputs.base_tag} now points to sha256:{digest} ({release}, {age}), "
            f"but the Dockerfile pins sha256:{inputs.base_digest}. Merge the base bump, run `just image` and "
            "`just collation-proof`, and release it (docs/pins.md: How long a base rebuild may wait)."
        )
    return f"ok: {inputs.base_reference} is what {inputs.base_repository}:{inputs.base_tag} points to ({release})"


def pgvector_tags(ls_remote: str) -> dict[str, str]:
    """Each tag's commit in `git ls-remote --tags` output, or a PolicyError on output that is not that.

    An annotated tag is listed twice, its tag object and then the commit it peels to (`^{}`); a
    lightweight tag once, as the commit. The build checks the clone's HEAD, which is the commit.
    """
    objects: dict[str, str] = {}
    peeled: dict[str, str] = {}
    for line in ls_remote.splitlines():
        if not line.strip():
            continue
        match = LS_REMOTE_LINE.fullmatch(line.strip())
        if not match:
            raise PolicyError(f"not a `git ls-remote --tags` line: {line[:80]!r}")
        (peeled if match["peeled"] else objects)[match["tag"]] = match["object"]
    if not objects:
        raise PolicyError(f"git ls-remote --tags {PGVECTOR_REPOSITORY} listed no tags")
    return {**objects, **peeled}


def release_key(tag: str) -> tuple[int, ...]:
    """A vX.Y.Z tag as numbers, so v0.10.0 sorts after v0.9.0."""
    return tuple(int(part) for part in tag.removeprefix("v").split("."))


def pgvector_problems(version: str, commit: str, tags: dict[str, str], dockerfile: str, line: tuple[int, ...] = ()) -> list[str]:
    """What is wrong with a pgvector pin: its tag gone or moved, or a newer vX.Y.Z release in `line` (every release, if empty).

    `dockerfile` names the file that holds the pin, for the messages. Pre-releases are not releases.
    """
    problems = []
    if version not in tags:
        problems.append(f"PGVECTOR_VERSION {version} is no longer a tag of {PGVECTOR_REPOSITORY}; the build of {dockerfile} cannot clone it.")
    elif tags[version] != commit:
        problems.append(
            f"pgvector's tag {version} is commit {tags[version]}, but PGVECTOR_COMMIT is {commit} in {dockerfile}; "
            "the build refuses that clone. Find out why the tag moved before pinning its new commit."
        )
    releases = [tag for tag in tags if PGVECTOR_TAG.fullmatch(tag) and release_key(tag)[: len(line)] == line]
    newer = sorted((tag for tag in releases if release_key(tag) > release_key(version)), key=release_key)
    if newer:
        newest = newer[-1]
        between = f" (new since then: {', '.join(newer)})" if len(newer) > 1 else ""
        problems.append(
            f"pgvector {newest} is released at commit {tags[newest]}, but {dockerfile} pins {version}{between}. "
            "Set PGVECTOR_VERSION and PGVECTOR_COMMIT to it, run `just image` and `just collation-proof`, and release it."
        )
    return problems


def pgvector_current(inputs: ImageInputs, ls_remote: str) -> str:
    """A summary line if the pin is pgvector's newest vX.Y.Z release at its tag's commit, else a PolicyError.

    `ls_remote` is `git ls-remote --tags` of pgvector's repository. Every problem is named: a newer
    release, and a pinned tag that is gone or no longer peels to PGVECTOR_COMMIT (which the build would
    refuse).
    """
    problems = pgvector_problems(inputs.pgvector_version, inputs.pgvector_commit, pgvector_tags(ls_remote), "the Dockerfile")
    if problems:
        raise PolicyError("\n".join(problems))
    return f"ok: pgvector {inputs.pgvector_version} ({inputs.pgvector_commit}) is the newest release and its tag's commit"


def release_18_dockerfile(root: Path = ROOT) -> str:
    """release/18's Dockerfile as `origin` has it now, or a PolicyError; never a missing or stale local ref.

    CI checks out main alone, so the branch is fetched here. The fetch is anonymous and not `--depth`
    limited, which would make a full local clone shallow.
    """
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    for arguments in (["fetch", "--quiet", "--no-tags", "origin", f"refs/heads/{RELEASE_18_BRANCH}"], ["show", "FETCH_HEAD:Dockerfile"]):
        done = subprocess.run(["git", "-C", str(root), *arguments], capture_output=True, check=False, env=env)  # noqa: S603, S607
        if done.returncode != 0:
            raise PolicyError(
                f"cannot read {RELEASE_18_BRANCH}'s Dockerfile from origin, so its pgvector pin is unchecked: "
                f"`git {' '.join(arguments)}` failed: {' '.join(done.stderr.decode(errors='replace').split())}"
            )
    return decode_dockerfile(done.stdout)


def release_18_pgvector_current(read_dockerfile: Callable[[], str], ls_remote: str, today: date) -> str:
    """`pgvector_current` for release/18's pin, against pgvector 0.8 releases only, through RELEASE_18_SUPPORT_END.

    After that day it compares nothing and says so, without reading the branch, which may be gone by then.
    """
    if today > RELEASE_18_SUPPORT_END:
        return (
            f"v18 support ended on {RELEASE_18_SUPPORT_END}: {RELEASE_18_BRANCH}'s pgvector pin is no longer checked. "
            "Remove this step from ci.yml and its check from scripts/image_inputs.py."
        )
    where = f"{RELEASE_18_BRANCH}'s Dockerfile"
    dockerfile = read_dockerfile()
    try:
        version, commit = pgvector_pins(checked_lines(dockerfile))
    except PolicyError as refused:
        raise PolicyError(f"{RELEASE_18_BRANCH}: {refused}") from None
    series = ".".join(str(part) for part in RELEASE_18_PGVECTOR_LINE)
    if release_key(version)[: len(RELEASE_18_PGVECTOR_LINE)] != RELEASE_18_PGVECTOR_LINE:
        raise PolicyError(f"{where} pins pgvector {version}, but v18.x.y stays on pgvector {series}: a database moved off it cannot be downgraded")
    problems = pgvector_problems(version, commit, pgvector_tags(ls_remote), where, RELEASE_18_PGVECTOR_LINE)
    if problems:
        raise PolicyError("\n".join(problems))
    return f"ok: {RELEASE_18_BRANCH}'s pgvector {version} ({commit}) is the newest {series} release and its tag's commit"


def syntax_current(dockerfile: str, index: bytes) -> str:
    """A summary line if the `# syntax=` digest is the index its tag points to now, else a PolicyError.

    `index` is the tag's index as the registry serves it (`docker buildx imagetools inspect --raw
    docker/dockerfile:1`); as in `current`, its sha256 is the digest the tag resolves to.
    """
    reference, pinned = syntax(dockerfile)
    document = json.loads(index)
    if not (isinstance(document, dict) and document.get("mediaType") in INDEX_TYPES):
        raise PolicyError(f"{reference} is not a multi-platform index")
    digest = hashlib.sha256(index).hexdigest()
    if digest != pinned:
        raise PolicyError(
            f"{reference} now points to sha256:{digest}, but the Dockerfile's `# syntax=` line pins sha256:{pinned}. "
            "Dependabot does not bump that line: pin the new digest there, and CI's image job builds with it."
        )
    return f"ok: {reference}@sha256:{pinned} is what {reference} points to"


def check_ci(workflow: str) -> None:
    """ci.yml runs `current`, `pgvector-current` (for main and release/18) and `syntax-current` on a schedule, and builds the image on native arm64."""
    if not (re.search(r"^  schedule:[ \t]*\n    - cron:", workflow, re.MULTILINE)):
        raise PolicyError("ci.yml must run on a schedule")
    if not (
        re.search(
            r'^      - run: docker buildx imagetools inspect --raw "\$\(python3 scripts/image_inputs\.py tag\)" \| python3 scripts/image_inputs\.py current[ \t]*$',
            workflow,
            re.MULTILINE,
        )
    ):
        raise PolicyError("ci.yml must compare the pinned base with what its tag points to (image_inputs.py current)")
    if not (
        re.search(
            rf"^      - run: git ls-remote --tags {re.escape(PGVECTOR_REPOSITORY)} \| python3 scripts/image_inputs\.py pgvector-current[ \t]*$",
            workflow,
            re.MULTILINE,
        )
    ):
        raise PolicyError("ci.yml must compare the pgvector pin with pgvector's tags (image_inputs.py pgvector-current)")
    # A step of the same job, run even when main's own comparison failed, so one red pin never hides the other.
    if not (
        re.search(
            r"^  pgvector-current:[ \t]*\n(?:(?!^  \S).*\n)*?      - if: \$\{\{ !cancelled\(\) \}\}[ \t]*\n"
            rf"        run: git ls-remote --tags {re.escape(PGVECTOR_REPOSITORY)} \| python3 scripts/image_inputs\.py release-18-pgvector-current[ \t]*$",
            workflow,
            re.MULTILINE,
        )
    ):
        raise PolicyError("ci.yml's pgvector-current job must also compare release/18's pgvector pin (image_inputs.py release-18-pgvector-current)")
    if not (
        re.search(
            r'^      - run: docker buildx imagetools inspect --raw "\$\(python3 scripts/image_inputs\.py syntax-tag\)" \| python3 scripts/image_inputs\.py syntax-current[ \t]*$',
            workflow,
            re.MULTILINE,
        )
    ):
        raise PolicyError("ci.yml must compare the `# syntax=` pin with what its tag points to (image_inputs.py syntax-current)")
    if not (re.search(r"^  arm64-image:[ \t]*\n(?:(?!^  \S).*\n)*?    runs-on: ubuntu-24\.04-arm[ \t]*$", workflow, re.MULTILINE)):
        raise PolicyError("ci.yml must build the image on a native arm64 runner (an arm64-image job on ubuntu-24.04-arm)")
    if not (re.search(r"^  arm64-image:[ \t]*\n(?:(?!^  \S).*\n)*?      - run: bash scripts/smoke-image\.sh[ \t]*$", workflow, re.MULTILINE)):
        raise PolicyError("ci.yml's arm64-image job must run scripts/smoke-image.sh, which builds the image and smoke-tests it")


def postgres_version(version: str) -> str:
    """The PostgreSQL major.minor a release version carries: v19.0.0 -> 19.0."""
    match = VERSION.fullmatch(version)
    if not match:
        raise PolicyError(f"a release version is vMAJOR.MINOR.REVISION, with MAJOR.MINOR the PostgreSQL release: {version!r}")
    return match["postgres"]


def notices(inputs: ImageInputs, license_expression: str) -> dict[str, object]:
    return {
        "image": "ghcr.io/groovemap-music/postgres",
        "license": license_expression,
        "components": [
            {
                "name": "PostgreSQL (official Docker image)",
                "source": f"docker.io/library/{inputs.base_reference}",
                "license": "PostgreSQL",
                "note": "Unmodified base image; its Alpine packages keep their own licenses (see the image's BuildKit SBOM).",
            },
            {
                "name": "pgvector",
                "source": f"https://github.com/pgvector/pgvector/tree/{inputs.pgvector_commit}",
                "version": inputs.pgvector_version,
                "license": "PostgreSQL",
                "license_file": "/usr/local/share/licenses/pgvector/LICENSE",
            },
        ],
    }


def cyclonedx_license(expression: str) -> dict[str, object]:
    """A CycloneDX license choice: a single SPDX identifier as `license.id`, a compound one as `expression`."""
    return {"license": {"id": expression}} if re.fullmatch(r"[A-Za-z0-9.+-]+", expression) else {"expression": expression}


def sbom(inputs: ImageInputs, version: str, license_expression: str) -> dict[str, object]:
    """A CycloneDX 1.6 SBOM of the inputs this repository adds; BuildKit's SBOM covers the full image."""
    serial = hashlib.sha256(f"{version}:{inputs.base_digest}:{inputs.pgvector_commit}".encode()).hexdigest()
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "serialNumber": f"urn:uuid:{serial[:8]}-{serial[8:12]}-{serial[12:16]}-{serial[16:20]}-{serial[20:32]}",
        "version": 1,
        "metadata": {
            "component": {
                "type": "container",
                "name": "ghcr.io/groovemap-music/postgres",
                "version": version,
                "licenses": [cyclonedx_license(license_expression)],
            }
        },
        "components": [
            {
                "type": "container",
                "name": "docker.io/library/postgres",
                "version": inputs.base_tag,
                "hashes": [{"alg": "SHA-256", "content": inputs.base_digest}],
                "purl": f"pkg:docker/library/postgres@sha256%3A{inputs.base_digest}?tag={inputs.base_tag}",
                "licenses": [{"license": {"id": "PostgreSQL"}}],
            },
            {
                "type": "library",
                "name": "pgvector",
                "version": inputs.pgvector_version.removeprefix("v"),
                "purl": f"pkg:github/pgvector/pgvector@{inputs.pgvector_version}",
                "licenses": [{"license": {"id": "PostgreSQL"}}],
                "externalReferences": [{"type": "vcs", "url": f"https://github.com/pgvector/pgvector/commit/{inputs.pgvector_commit}"}],
            },
        ],
    }


def release(version: str, root: Path = ROOT, dist: Path | None = None) -> list[Path]:
    """Write the release evidence into dist/ and return the files SHA256SUMS covers."""
    inputs = check(root)
    record = {"version": version, "postgres": postgres_version(version), "base_reference": inputs.base_reference, **asdict(inputs)}
    out = dist or root / "dist"
    out.mkdir(parents=True, exist_ok=True)
    written = {
        "image-inputs.json": record,
        "THIRD_PARTY_NOTICES.json": notices(inputs, project_license(root)),
        "sbom.json": sbom(inputs, version, project_license(root)),
    }
    paths = []
    for name, content in written.items():
        path = out / name
        path.write_text(json.dumps(content, indent=2, sort_keys=True) + "\n")
        paths.append(path)
    sums = "".join(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n" for path in paths)
    (out / "SHA256SUMS").write_text(sums)
    return paths


def release_version(root: Path = ROOT, ref_name: str | None = None) -> str:
    """The release version: pyproject's, which a pushed tag (GITHUB_REF_NAME) must equal."""
    version = "v" + tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]
    postgres_version(version)
    if ref_name and ref_name.startswith("v") and not (ref_name == version):
        raise PolicyError(f"tag {ref_name} does not match pyproject version {version}")
    return version


def main(argv: list[str]) -> int:
    if argv[:1] == ["check"]:
        inputs = check()
        check_ci((ROOT / ".github/workflows/ci.yml").read_text())
        print(f"ok: {inputs.base_reference} + pgvector {inputs.pgvector_version} ({inputs.pgvector_commit})")
        return 0
    if argv[:1] == ["compare-base"] and len(argv) == 3:
        base, image = (json.loads(Path(name).read_text())[0] for name in argv[1:])
        print(compare_base(base, image))
        return 0
    if argv == ["sync-labels"]:
        path = ROOT / "Dockerfile"
        before = decode_dockerfile(path.read_bytes())
        after = sync_labels(before)
        if after != before:
            path.write_text(after)
        inputs = check(ROOT)
        state = "set" if after != before else "already matched"
        print(f"ok: the base labels {state} the FROM line, {inputs.base_reference}")
        return 0
    if argv[:1] == ["image-labels"] and len(argv) == 2:
        inputs = check()
        print(check_image_labels(json.loads(Path(argv[1]).read_text())[0], inputs, project_license()))
        return 0
    if argv == ["control"]:
        check()
        print(control((ROOT / CONTROL_FILE).read_text()))
        return 0
    if argv == ["tag"]:
        inputs = check()
        print(f"{inputs.base_repository}:{inputs.base_tag}")
        return 0
    if argv == ["current"]:
        print(current(check(), sys.stdin.buffer.read()))
        return 0
    if argv == ["pgvector-current"]:
        print(pgvector_current(check(), sys.stdin.read()))
        return 0
    if argv == ["release-18-pgvector-current"]:
        # Standard input is read first, so `git ls-remote` never writes into a closed pipe.
        print(release_18_pgvector_current(release_18_dockerfile, sys.stdin.read(), datetime.now(UTC).date()))
        return 0
    if argv == ["syntax-tag"]:
        check()
        print(syntax(decode_dockerfile((ROOT / "Dockerfile").read_bytes()))[0])
        return 0
    if argv == ["syntax-current"]:
        check()
        print(syntax_current(decode_dockerfile((ROOT / "Dockerfile").read_bytes()), sys.stdin.buffer.read()))
        return 0
    if argv == ["release"]:
        for path in release(release_version(ROOT, ref_name=os.environ.get("GITHUB_REF_NAME"))):
            print(path.relative_to(ROOT))
        return 0
    if argv[:1] == ["base"]:
        print(check().base_reference)
        return 0
    if argv == ["released"]:
        print(released((ROOT / RELEASED_FILE).read_text()))
        return 0
    if argv == ["released-pgvector-0.8"]:
        print(released((ROOT / PGVECTOR_08_FILE).read_text(), PGVECTOR_08_FILE))
        return 0
    if argv == ["postgres-version"]:
        print(postgres_version(release_version(ROOT)))
        return 0
    if argv == ["pgvector-version"]:
        print(check().pgvector_version.removeprefix("v"))
        return 0
    print(
        "usage: image_inputs.py check | base | control | tag | current < index.json | pgvector-current < ls-remote.txt"
        " | release-18-pgvector-current < ls-remote.txt | syntax-tag | syntax-current < index.json | released | released-pgvector-0.8 | compare-base <base.json> <image.json>"
        " | image-labels <image.json> | sync-labels | postgres-version"
        " | pgvector-version | release",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    sys.exit(policy.run(main, sys.argv[1:]))
