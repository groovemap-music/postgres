"""scripts/smoke-image.sh, run against a stand-in `docker` so its failure paths need no daemon.

The stand-in answers the way a real container would for each scenario: the server ready over TCP,
answering only on the unix socket (as the entrypoint's init-time temporary server does), or gone.
It records what the script ran, and plays back a chosen psql output for the SQL checks, so each
strengthened comparison is shown failing on a broken answer. The real image is exercised by
`just image` and the release's smoke job.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

import bump_postgres
import image_inputs
import readme_usage


if TYPE_CHECKING:
    from collections.abc import Callable


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/smoke-image.sh"
BASH = shutil.which("bash")

FAKE_DOCKER = r"""#!/usr/bin/env bash
# A stand-in for docker: behaviour comes from FAKE_* variables, calls are logged to $FAKE_DIR/calls.
printf '%s\n' "$*" >>"${FAKE_DIR}/calls"
case "$1" in
    image)
        if [[ "$3" == *@sha256:* && -e "${FAKE_DIR}/no-base" ]]; then echo "Error: No such image: $3" >&2; exit 1
        elif [[ "$3" == *@sha256:* ]]; then cat "${FAKE_DIR}/base.json"
        elif [[ -e "${FAKE_DIR}/no-image" ]]; then echo "Error: No such image: $3" >&2; exit 1
        else cat "${FAKE_DIR}/image.json"; fi ;;
    inspect) echo "${FAKE_RUNNING}" ;;
    logs) echo "FAKE-LOG database system is shut down" ;;
    exec)
        if [[ "$2" == -i ]]; then cat >"${FAKE_DIR}/sql"; cat "${FAKE_DIR}/output"; exit 0; fi
        case "$*" in
            *pg_isready*--host\ 127.0.0.1*) [[ "${FAKE_TCP}" == ready ]] ;;
            *pg_isready*) exit 0 ;;
            *"SELECT 1"*) exit 0 ;;
            *"SHOW server_version"*) echo "${FAKE_SERVER_VERSION}" ;;
            *"test -s"*) exit 0 ;;
            *"apk info --installed .pgvector-build-deps"*) [[ -e "${FAKE_DIR}/leftover-deps" ]] && { echo .pgvector-build-deps; exit 0; }; exit 1 ;;
            *"command -v"*) exit 1 ;;
            *) echo "unexpected: $*" >&2; exit 99 ;;
        esac ;;
    pull) if [[ -e "${FAKE_DIR}/pull-fails" ]]; then echo "toomanyrequests" >&2; exit 1; fi; rm -f "${FAKE_DIR}/no-base"; exit 0 ;;
    # A build does not add its base to the image list (BuildKit), so it never makes the base appear.
    run|rm|build) exit 0 ;;
    *) echo "unexpected: $*" >&2; exit 99 ;;
esac
"""


def _image(layers: list[str], labels: dict[str, str] | None = None) -> dict[str, object]:
    return {"RootFS": {"Layers": layers}, "Config": {"Entrypoint": ["docker-entrypoint.sh"], "Labels": labels or {}}}


def _labels() -> dict[str, str]:
    """The labels a correct build carries: what `just image` passes and the Dockerfile sets."""
    inputs = image_inputs.check()
    return {
        **inputs.base_labels,
        "io.groovemap.pgvector.version": inputs.pgvector_version,
        "io.groovemap.pgvector.commit": inputs.pgvector_commit,
        "org.opencontainers.image.licenses": image_inputs.project_license(),
        "org.opencontainers.image.created": "2026-12-24T12:00:00+00:00",
        "org.opencontainers.image.revision": "a" * 40,
        "org.opencontainers.image.version": "local",
    }


@pytest.fixture
def fake(tmp_path: Path) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "docker").write_text(FAKE_DOCKER)
    (bin_dir / "sleep").write_text("#!/bin/sh\n")
    for tool in bin_dir.iterdir():
        tool.chmod(0o755)
    (tmp_path / "base.json").write_text(json.dumps([_image(["a"])]))
    (tmp_path / "image.json").write_text(json.dumps([_image(["a", "b"], _labels())]))
    (tmp_path / "output").write_text("")
    (tmp_path / "calls").write_text("")
    return tmp_path


def _smoke(
    fake: Path, *, tcp: str = "ready", running: str = "true", root: Path = ROOT, server_version: str | None = None, build: bool = False
) -> subprocess.CompletedProcess[str]:
    assert BASH
    if server_version is None:
        server_version = image_inputs.postgres_version(image_inputs.release_version(root))
    env = {
        **os.environ,
        "PATH": f"{fake / 'bin'}{os.pathsep}{os.environ['PATH']}",
        "SKIP_BUILD": "" if build else "1",
        "IMAGE": "groovemap-postgres:test",
        "FAKE_DIR": str(fake),
        "FAKE_TCP": tcp,
        "FAKE_RUNNING": running,
        "FAKE_SERVER_VERSION": server_version,
    }
    return subprocess.run([BASH, str(root / "scripts/smoke-image.sh")], cwd=root, env=env, capture_output=True, text=True, check=False, timeout=60)  # noqa: S603


def _calls(fake: Path, needle: str) -> int:
    return sum(needle in line for line in (fake / "calls").read_text().splitlines())


def _expected(fake: Path) -> str:
    """The output the script expects from its SQL, read from the mismatch report it prints."""
    result = _smoke(fake)
    assert result.returncode == 1
    report = result.stderr.split("--- expected\n", 1)[1]
    return report.split("\n--- actual\n", 1)[0]


def test_a_server_answering_only_on_the_socket_is_not_ready(fake: Path) -> None:
    # The init-time temporary server answers psql and pg_isready over the unix socket; the old
    # loop took that as ready, and when the server never came up it fell through without failing.
    result = _smoke(fake, tcp="never")
    assert result.returncode == 1
    assert "never accepted TCP connections on 127.0.0.1" in result.stderr
    assert "FAKE-LOG database system is shut down" in result.stderr
    assert _calls(fake, "pg_isready --quiet --host 127.0.0.1") == 60
    assert not (fake / "sql").exists()


def test_a_container_that_exits_fails_without_waiting_out_the_timeout(fake: Path) -> None:
    result = _smoke(fake, tcp="never", running="false")
    assert result.returncode == 1
    assert "FAKE-LOG" in result.stderr
    assert _calls(fake, "pg_isready") == 1


def test_the_sql_checks_pin_pgvector_the_index_and_pg_stat_statements(fake: Path) -> None:
    expected = _expected(fake).splitlines()
    assert expected[1] == image_inputs.check().pgvector_version.removeprefix("v")
    hnsw, exact = (line for line in expected if "|" in line)
    assert hnsw.startswith("index smoke_hnsw|")
    assert exact.startswith("seq scan|")
    assert hnsw.split("|")[1] == exact.split("|")[1]
    sql = (fake / "sql").read_text()
    assert "SET enable_indexscan = off;" in sql
    assert "FROM pg_stat_statements WHERE query LIKE 'SELECT count(*) FROM smoke WHERE id <= $1%'" in sql


def test_the_expected_answers_pass(fake: Path) -> None:
    (fake / "output").write_text(_expected(fake))
    result = _smoke(fake)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[-1].startswith("ok: groovemap-postgres:test has pgvector ")


def test_every_docker_exec_names_the_container_docker_run_started(fake: Path) -> None:
    # The halfvec step once ran `docker exec -i "" psql`: an empty container name, which a real docker
    # refuses and this stand-in (it matches on -i) would not have noticed without this check.
    (fake / "output").write_text(_expected(fake))
    (fake / "calls").write_text("")
    result = _smoke(fake)
    assert result.returncode == 0, result.stderr
    lines = [line.split() for line in (fake / "calls").read_text().splitlines()]
    (started,) = {words[words.index("--name") + 1] for words in lines if words[:1] == ["run"]}
    assert started.startswith("groovemap-postgres-smoke-")
    executed = [next(word for word in words[1:] if not word.startswith("-")) for words in lines if words[:1] == ["exec"]]
    assert executed, "the script ran nothing in the container"
    assert set(executed) == {started}, f"docker exec named {set(executed)}, but docker run --name is {started}"
    # The halfvec checks are the last SQL the script sends, and they ran in that container.
    sql = (fake / "sql").read_text()
    assert "smoke_half_hnsw" in sql
    assert "CREATE TABLE smoke_half" in sql


@pytest.mark.parametrize(
    ("broken", "why"),
    [
        (lambda lines: [lines[0], "0.8.0", *lines[2:]], "another pgvector release"),
        (lambda lines: [line.replace("index smoke_hnsw|", "seq scan|") for line in lines], "the HNSW index is not used"),
        (
            lambda lines: [line.replace("index smoke_hnsw|94,67,81,54,183", "index smoke_hnsw|94,67,81,54,27") for line in lines],
            "HNSW returns other rows",
        ),
        (lambda lines: [*lines[:-3], "0", *lines[-2:]], "pg_stat_statements records nothing"),
    ],
)
def test_a_wrong_answer_fails(fake: Path, broken: Callable[[list[str]], list[str]], why: str) -> None:
    lines = _expected(fake).splitlines()
    changed = broken(lines)
    assert changed != lines, why
    (fake / "output").write_text("\n".join(changed))
    result = _smoke(fake)
    assert result.returncode == 1, why
    assert "smoke mismatch" in result.stderr


def _scratch_tree(tmp_path: Path) -> Path:
    """A copy of what the smoke script and `just bump-postgres` read, at this tree's version."""
    root = tmp_path / "repo"
    shutil.copytree(ROOT / "scripts", root / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
    (root / ".github/workflows").mkdir(parents=True)
    (root / "control").mkdir()
    shutil.copytree(ROOT / "baseline", root / "baseline")
    for name in (
        "Dockerfile",
        "NOTICE",
        "Justfile",
        "control/Dockerfile",
        "pyproject.toml",
        "uv.lock",
        "README.md",
        "CHANGELOG.md",
        ".github/workflows/release.yml",
    ):
        shutil.copy(ROOT / name, root / name)
    return root


def test_a_new_minor_fails_naming_the_bump_and_passes_after_it(fake: Path, tmp_path: Path) -> None:
    # Dependabot moves the base to the next minor (only the digest changes): the tripwire fails and
    # names the recipe and the version to pass; after `just bump-postgres` that check passes.
    (fake / "output").write_text(_expected(fake))
    root = _scratch_tree(tmp_path)
    major, minor = image_inputs.postgres_version(image_inputs.release_version(root)).split(".")
    newer = f"{major}.{int(minor) + 1}"
    before = _smoke(fake, root=root, server_version=newer)
    assert before.returncode == 1
    assert f"the image runs PostgreSQL {newer}, but pyproject's version says {major}.{minor}" in before.stderr
    assert f"run: just bump-postgres {newer} " in before.stderr
    tags = [f"v{major}.{minor}.0", readme_usage.named_tag((root / "README.md").read_text())]
    bump_postgres.bump(root, newer, tags)
    after = _smoke(fake, root=root, server_version=newer)
    assert after.returncode == 0, after.stderr
    assert after.stdout.splitlines()[-1].startswith("ok: groovemap-postgres:test has pgvector ")


def test_another_major_fails_as_a_migration_not_a_bump(fake: Path) -> None:
    major = int(image_inputs.postgres_version(image_inputs.release_version()).split(".")[0])
    result = _smoke(fake, server_version=f"{major + 1}.0")
    assert result.returncode == 1
    assert f"PostgreSQL {major + 1} is another major" in result.stderr
    assert "just bump-postgres" not in result.stderr
    assert not (fake / "sql").exists()


def test_skip_build_without_the_image_fails_naming_the_recipe(fake: Path) -> None:
    (fake / "no-image").write_text("")
    result = _smoke(fake)
    assert result.returncode == 1
    assert "groovemap-postgres:test is not present locally" in result.stderr
    assert "just image" in result.stderr
    assert not (fake / "sql").exists()


def test_a_missing_base_fails_naming_the_pull_and_downloads_nothing(fake: Path) -> None:
    # The script used to pull the base anonymously and silently: on a release runner a Docker Hub rate
    # limit then failed the release for a reason that was not the image. It downloads nothing now.
    (fake / "no-base").write_text("")
    result = _smoke(fake)
    assert result.returncode == 1
    assert "the base image " in result.stderr
    assert f"docker pull {image_inputs.check().base_reference}" in result.stderr
    assert _calls(fake, "pull") == 0
    assert not (fake / "sql").exists()


def test_a_build_without_the_base_pulls_it_before_building(fake: Path) -> None:
    (fake / "output").write_text(_expected(fake))
    (fake / "no-base").write_text("")
    result = _smoke(fake, build=True)
    assert result.returncode == 0, result.stderr
    calls = (fake / "calls").read_text().splitlines()
    pulls = [i for i, line in enumerate(calls) if line.startswith("pull ")]
    builds = [i for i, line in enumerate(calls) if line.startswith("build ")]
    assert len(pulls) == 1
    assert calls[pulls[0]] == f"pull --quiet {image_inputs.check().base_reference}"
    assert len(builds) == 1
    assert pulls[0] < builds[0]


def test_a_failed_base_download_stops_before_the_build(fake: Path) -> None:
    (fake / "no-base").write_text("")
    (fake / "pull-fails").write_text("")
    result = _smoke(fake, build=True)
    assert result.returncode == 1
    assert f"could not download the base image {image_inputs.check().base_reference}; nothing was built or tested" in result.stderr
    assert _calls(fake, "build") == 0
    assert not (fake / "sql").exists()


def test_a_build_with_the_base_present_does_not_pull_it(fake: Path) -> None:
    (fake / "output").write_text(_expected(fake))
    result = _smoke(fake, build=True)
    assert result.returncode == 0, result.stderr
    assert _calls(fake, "pull") == 0
    assert _calls(fake, "build ") == 1


def test_skip_build_never_pulls_even_without_the_base(fake: Path) -> None:
    (fake / "no-base").write_text("")
    result = _smoke(fake)
    assert result.returncode == 1
    assert _calls(fake, "pull") == 0


def test_a_run_never_downloads_an_image(fake: Path) -> None:
    (fake / "output").write_text(_expected(fake))
    assert _smoke(fake).returncode == 0
    assert _calls(fake, "pull") == 0


def test_the_build_tools_left_in_the_image_fail_whatever_compiler_they_hold(fake: Path) -> None:
    # The old check looked for clang-21 by name while the Dockerfile installs clang22, so a leftover
    # compiler passed. The apk virtual package that holds every build tool must simply be absent.
    (fake / "output").write_text(_expected(fake))
    (fake / "leftover-deps").write_text("")
    result = _smoke(fake)
    assert result.returncode == 1
    assert ".pgvector-build-deps packages were left in the image" in result.stderr
    assert _calls(fake, "apk info --installed .pgvector-build-deps") == 1
    assert "clang-21" not in SCRIPT.read_text()


def test_collation_proof_never_builds_and_fails_clearly_without_the_image(fake: Path) -> None:
    (fake / "no-image").write_text("")
    env = {
        **os.environ,
        "PATH": f"{fake / 'bin'}{os.pathsep}{os.environ['PATH']}",
        "IMAGE": "groovemap-postgres:test",
        "BASELINE_IMAGE": "postgres:19-alpine",
        "FAKE_DIR": str(fake),
        "COLLATION_PROOF_DIR": str(fake / "out"),
    }
    assert BASH
    result = subprocess.run(  # noqa: S603
        [BASH, str(ROOT / "scripts/collation-proof.sh")], cwd=ROOT, env=env, capture_output=True, text=True, check=False, timeout=60
    )
    assert result.returncode == 1
    assert "groovemap-postgres:test is not present locally" in result.stderr
    assert _calls(fake, "build") == 0


def _git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(ROOT), *args], check=True, capture_output=True, text=True).stdout.strip()  # noqa: S603, S607


def test_a_local_build_passes_the_commit_and_its_time(fake: Path) -> None:
    # Before, `just image` passed only VERSION, so created and revision were empty labels.
    (fake / "output").write_text(_expected(fake))
    result = _smoke(fake, build=True)
    assert result.returncode == 0, result.stderr
    builds = [line for line in (fake / "calls").read_text().splitlines() if line.startswith("build ")]
    revision = _git("rev-parse", "HEAD")
    assert builds == [
        f"build --tag groovemap-postgres:test --build-arg BUILD_DATE={_git('show', '-s', '--format=%cI', revision)} "
        f"--build-arg VCS_REF={revision} --build-arg VERSION=local ."
    ]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"org.opencontainers.image.base.digest": ""}, "base.digest=''"),
        ({"org.opencontainers.image.revision": ""}, "revision label is empty"),
    ],
)
def test_an_image_with_wrong_labels_fails_before_it_starts(fake: Path, change: dict[str, str], message: str) -> None:
    (fake / "image.json").write_text(json.dumps([_image(["a", "b"], {**_labels(), **change})]))
    result = _smoke(fake)
    assert result.returncode == 1
    assert message in result.stderr
    assert _calls(fake, "run ") == 0
