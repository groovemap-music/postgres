"""The collation proof's pgvector leg: when it runs, and what it asserts, against a stand-in for docker.

The script is run for real; only `docker` is faked, so the decisions (seed under the baseline, update the
extension under the candidate, compare versions and answers) are the script's own.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import image_inputs


ROOT = Path(__file__).resolve().parents[1]
# The tests run this script; setting COLLATION_PROOF_SCRIPT points them at another revision of it.
SCRIPT = Path(os.environ.get("COLLATION_PROOF_SCRIPT", ROOT / "scripts/collation-proof.sh"))
BASH = shutil.which("bash")

FAKE_DOCKER = r"""#!/usr/bin/env bash
printf '%s\n' "$*" >>"${FAKE_DIR}/calls"
case "$1" in
    run)
        if [[ "$*" == *"--version"* ]]; then echo "postgres (PostgreSQL) 19.0"; fi
        exit 0 ;;
    exec)
        if [[ "$2" == -i ]]; then
            cat >>"${FAKE_DIR}/sql-$3"
            if [[ "$3" == *-control ]]; then echo "sort_md5=glibc"; else echo "sort_md5=musl"; fi
            exit 0
        fi
        case "$*" in
            *vector.control*) [[ "${FAKE_VECTOR}" == yes ]] ;;
            *update_extensions.sql*) exit 1 ;;
            *extversion*)
                if grep -qs "ALTER EXTENSION" "${FAKE_DIR}/sql-$2"; then echo "${FAKE_EXT_AFTER}"; else echo "${FAKE_EXT}"; fi ;;
            *EXPLAIN*) echo "Index Scan using vector_probe_hnsw on vector_probe" ;;
            *) exit 0 ;;
        esac ;;
    *) exit 0 ;;
esac
"""


def _proof(
    tmp_path: Path,
    *,
    vector: bool = True,
    ext_after: str = "0.8.7 0.8.7",
    ext_before: str = "0.8.6 0.8.7",
    baseline: str | None = "baseline:old",
    require_change: bool = False,
) -> tuple[subprocess.CompletedProcess[str], Path]:
    fake = tmp_path / "fake"
    (fake / "bin").mkdir(parents=True)
    (fake / "bin/docker").write_text(FAKE_DOCKER)
    (fake / "bin/docker").chmod(0o755)
    (fake / "bin/sleep").write_text("#!/bin/sh\n")
    (fake / "bin/sleep").chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{fake / 'bin'}{os.pathsep}{os.environ['PATH']}",
        "IMAGE": "candidate:new",
        "CONTROL_IMAGE": "control:19",
        "FAKE_DIR": str(fake),
        "FAKE_VECTOR": "yes" if vector else "no",
        "FAKE_EXT": ext_before,
        "FAKE_EXT_AFTER": ext_after,
        "COLLATION_PROOF_DIR": str(tmp_path / "out"),
    }
    env.pop("BASELINE_IMAGE", None)
    env.pop("REQUIRE_PGVECTOR_CHANGE", None)
    if require_change:
        env["REQUIRE_PGVECTOR_CHANGE"] = "1"
    if baseline:
        env["BASELINE_IMAGE"] = baseline
    assert BASH
    result = subprocess.run([BASH, str(SCRIPT)], cwd=ROOT, env=env, capture_output=True, text=True, check=False, timeout=60)  # noqa: S603
    return result, fake


def _sql(fake: Path, side: str) -> str:
    files = sorted(fake.glob(f"sql-*-{side}"))
    return "".join(file.read_text() for file in files)


def test_a_baseline_with_pgvector_runs_the_leg_on_the_same_major(tmp_path: Path) -> None:
    # Both images are PostgreSQL 19 here: before, the leg ran only across a major move.
    result, fake = _proof(tmp_path)
    assert result.returncode == 0, result.stderr
    old, new = _sql(fake, "old"), _sql(fake, "new")
    assert "CREATE INDEX vector_probe_hnsw ON vector_probe USING hnsw" in old
    assert "ALTER EXTENSION vector UPDATE" in new
    assert "vector_knn" in new
    assert "vector extension: 0.8.6 -> 0.8.7" in result.stdout
    # After the update the old index is checked again and must take a write and return it.
    assert "INSERT INTO vector_probe VALUES (999999" in new
    assert "indisvalid AND indisready" in new
    # PostgreSQL folds a constant 1 / 0 while planning, so it fails on a healthy index: raise in a DO block.
    assert "1 / 0" not in new
    assert "RAISE EXCEPTION 'the HNSW index vector_probe_hnsw" in new
    assert "exercised no pgvector version change" not in result.stdout


def test_a_baseline_already_on_the_candidates_pgvector_says_no_version_changed(tmp_path: Path) -> None:
    fake_before = "0.8.7 0.8.7"
    result, _ = _proof(tmp_path, ext_before=fake_before)
    assert result.returncode == 0, result.stderr
    assert "exercised no pgvector version change" in result.stdout


def test_a_baseline_without_pgvector_skips_the_leg(tmp_path: Path) -> None:
    result, fake = _proof(tmp_path, vector=False)
    assert result.returncode == 0, result.stderr
    assert "vector" not in _sql(fake, "old") + _sql(fake, "new")
    assert "the vector leg is skipped" in result.stdout


def test_the_extension_not_reaching_the_candidates_version_fails(tmp_path: Path) -> None:
    result, _ = _proof(tmp_path, ext_after="0.8.6 0.9.0")
    assert result.returncode == 1
    assert "pgvector is 0.8.6, but candidate:new ships 0.9.0" in result.stderr


def test_the_default_baseline_is_the_released_image_pinned_in_the_repo(tmp_path: Path) -> None:
    result, fake = _proof(tmp_path, baseline=None)
    assert result.returncode == 0, result.stderr
    released = image_inputs.released((ROOT / "baseline/Dockerfile").read_text())
    started = [line for line in (fake / "calls").read_text().splitlines() if line.startswith("run --detach")]
    assert started[0].endswith(f" {released}")
    assert "@sha256:" in released


def test_a_run_that_must_change_pgvector_passes_when_it_does(tmp_path: Path) -> None:
    result, _ = _proof(tmp_path, require_change=True)
    assert result.returncode == 0, result.stderr
    assert "vector extension: 0.8.6 -> 0.8.7" in result.stdout


def test_a_run_that_must_change_pgvector_fails_on_the_same_version(tmp_path: Path) -> None:
    result, _ = _proof(tmp_path, ext_before="0.8.7 0.8.7", require_change=True)
    assert result.returncode == 1
    assert "FAIL: baseline:old already has pgvector 0.8.7" in result.stderr


def test_a_run_that_must_change_pgvector_fails_without_pgvector(tmp_path: Path) -> None:
    result, _ = _proof(tmp_path, vector=False, require_change=True)
    assert result.returncode == 1
    assert "FAIL: baseline:old ships no pgvector" in result.stderr


def test_the_recipe_proves_the_newest_release_and_the_update_from_pgvector_0_8() -> None:
    recipe = (ROOT / "Justfile").read_text().split("\ncollation-proof:\n", 1)[1].split("\n\n", 1)[0].splitlines()
    assert [line.strip().endswith("bash scripts/collation-proof.sh") for line in recipe] == [True, True]
    assert "BASELINE_IMAGE" not in recipe[0]
    assert "image_inputs.py released-pgvector-0.8" in recipe[1]
    assert "REQUIRE_PGVECTOR_CHANGE=1" in recipe[1]
    assert image_inputs.released((ROOT / image_inputs.PGVECTOR_08_FILE).read_text()).startswith("ghcr.io/groovemap-music/postgres:v19.0.3@sha256:")
