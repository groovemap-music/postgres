"""Read, check and record the pinned inputs of the GrooveMap PostgreSQL image.

The Dockerfile is this repository's lock file: it pins the official postgres:18-alpine base by
manifest digest and pgvector by release tag and commit. `check` refuses a Dockerfile that loosens
any of those pins; `release` writes the release evidence the reusable release workflow attests
(the inputs record, a third-party notice, a CycloneDX SBOM and SHA256SUMS) from the same values.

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
from pathlib import Path
from typing import Any

import policy
from policy import PolicyError


ROOT = Path(__file__).resolve().parents[1]

# The base must stay the official Alpine (musl) PostgreSQL image of the supported major: GrooveMap
# databases use the libc collation provider with en_US.UTF-8, and a glibc base would reorder every
# text index. This is the release/18 maintenance line, so the major never moves on this branch.
BASE_REPOSITORY = "postgres"
POSTGRES_MAJOR = "18"
BASE_TAG = re.compile(rf"{POSTGRES_MAJOR}(?:\.\d+)?-alpine(?:3\.\d+)?")
# What a collation proof on this line starts from: the base release/18 pins.
BASELINE_REF = "origin/release/18"
FROM_LINE = re.compile(r"^FROM\s+(?P<repository>[^\s:@]+):(?P<tag>[^\s@]+)@sha256:(?P<digest>[0-9a-f]{64})\s*$", re.MULTILINE)
# One ARG instruction is one name, with a default or without: `ARG NAME` or `ARG NAME=value`.
ARG_SPEC = re.compile(r"(?P<name>[A-Z_]+)(?:=(?P<value>\S+))?")
PGVECTOR_TAG = re.compile(r"v\d+\.\d+\.\d+")
COMMIT = re.compile(r"[0-9a-f]{40}")
PGVECTOR_REPOSITORY = "https://github.com/pgvector/pgvector.git"
# The BuildKit frontend the `# syntax=` directive loads, pinned by digest on the Dockerfile's first line.
SYNTAX_LINE = re.compile(r"\A# syntax=(?P<repository>docker/dockerfile):(?P<tag>1)@sha256:(?P<digest>[0-9a-f]{64})[ \t]*\n")
VERSION = re.compile(r"v?(?P<postgres>\d+\.\d+)\.(?P<revision>\d+)")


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


def syntax(dockerfile: str) -> tuple[str, str]:
    """The `# syntax=` frontend as (reference, digest), or a PolicyError if the first line does not pin it."""
    match = SYNTAX_LINE.match(dockerfile)
    if not match:
        raise PolicyError("the Dockerfile's first line must pin its frontend: # syntax=docker/dockerfile:1@sha256:<digest>")
    return f"{match['repository']}:{match['tag']}", match["digest"]


def check(root: Path = ROOT, dockerfile: str | None = None) -> ImageInputs:
    """Every static check on root's Dockerfile, or on `dockerfile` in its place."""
    dockerfile = decode_dockerfile((root / "Dockerfile").read_bytes()) if dockerfile is None else dockerfile
    inputs = parse(dockerfile)
    syntax(dockerfile)
    check_build_recipe(dockerfile)
    check_pgvector_labels(dockerfile)
    return inputs


def postgres_version(version: str) -> str:
    """The PostgreSQL major.minor a release version carries: v18.6.0 -> 18.6."""
    match = VERSION.fullmatch(version)
    if not match:
        raise PolicyError(f"a release version is vMAJOR.MINOR.REVISION, with MAJOR.MINOR the PostgreSQL release: {version!r}")
    return match["postgres"]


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


def notices(inputs: ImageInputs) -> dict[str, object]:
    return {
        "image": "ghcr.io/groovemap-music/postgres",
        "license": "MIT",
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


def sbom(inputs: ImageInputs, version: str) -> dict[str, object]:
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
                "licenses": [{"license": {"id": "MIT"}}],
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
        "THIRD_PARTY_NOTICES.json": notices(inputs),
        "sbom.json": sbom(inputs, version),
    }
    paths = []
    for name, content in written.items():
        path = out / name
        path.write_text(json.dumps(content, indent=2, sort_keys=True) + "\n")
        paths.append(path)
    sums = "".join(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n" for path in paths)
    (out / "SHA256SUMS").write_text(sums)
    return paths


def baseline(root: Path = ROOT, ref: str = BASELINE_REF) -> str:
    """The base image a collation proof must start from: the one `ref` pins, else this Dockerfile's.

    A base bump (Dependabot's digest update) is checked against the base already released, so
    an index built under the previous base is read under the new image. Without `ref` (a fresh
    clone with no remote, or the first commit) the proof falls back to this Dockerfile's base.
    """
    git = subprocess.run(["git", "-C", str(root), "show", f"{ref}:Dockerfile"], capture_output=True, check=False)  # noqa: S603, S607
    content = git.stdout if git.returncode == 0 else (root / "Dockerfile").read_bytes()
    return parse(decode_dockerfile(content)).base_reference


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
        print(f"ok: {inputs.base_reference} + pgvector {inputs.pgvector_version} ({inputs.pgvector_commit})")
        return 0
    if argv == ["release"]:
        for path in release(release_version(ROOT, ref_name=os.environ.get("GITHUB_REF_NAME"))):
            print(path.relative_to(ROOT))
        return 0
    if argv[:1] == ["base"]:
        print(check().base_reference)
        return 0
    if argv[:1] == ["compare-base"] and len(argv) == 3:
        base, image = (json.loads(Path(name).read_text())[0] for name in argv[1:])
        print(compare_base(base, image))
        return 0
    if argv[:1] == ["baseline"] and len(argv) <= 2:
        print(baseline(ref=argv[1]) if len(argv) == 2 else baseline())
        return 0
    if argv == ["postgres-version"]:
        print(postgres_version(release_version(ROOT)))
        return 0
    if argv == ["pgvector-version"]:
        print(check().pgvector_version.removeprefix("v"))
        return 0
    print(
        "usage: image_inputs.py check | base | compare-base <base.json> <image.json> | pgvector-version | baseline [<ref>] | postgres-version | release",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    sys.exit(policy.run(main, sys.argv[1:]))
