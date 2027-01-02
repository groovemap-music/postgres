"""Policy gates are real checks: no `assert` in scripts/, and a refusal is one plain line and exit 1, with or without -O."""

from __future__ import annotations

import ast
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import policy
from policy import PolicyError


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = sorted((ROOT / "scripts").glob("*.py"))


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda path: path.name)
def test_no_script_uses_assert(script: Path) -> None:
    # `python -O` and PYTHONOPTIMIZE=1 delete every assert, which would turn the gate off.
    found = [node.lineno for node in ast.walk(ast.parse(script.read_text())) if isinstance(node, ast.Assert)]
    assert not found, f"{script.name} uses assert on line(s) {found}: raise PolicyError instead"


def test_run_prints_one_line_and_returns_1(capsys: pytest.CaptureFixture[str]) -> None:
    def refuse(_argv: list[str]) -> int:
        raise PolicyError("Dockerfile:3: nope")

    assert policy.run(refuse, []) == 1
    captured = capsys.readouterr()
    assert captured.err == "error: Dockerfile:3: nope\n"
    assert captured.out == ""
    assert policy.run(lambda _argv: 0, []) == 0


def _repo(tmp_path: Path) -> Path:
    for name in ("scripts", ".github", "baseline", "control"):
        shutil.copytree(ROOT / name, tmp_path / name, ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("Dockerfile", "NOTICE", "Justfile", "pyproject.toml", "README.md", "CHANGELOG.md"):
        shutil.copy(ROOT / name, tmp_path / name)
    return tmp_path


@pytest.mark.parametrize("flags", [[], ["-O"], ["-OO"]], ids=["plain", "O", "OO"])
@pytest.mark.parametrize("optimize", ["", "1", "2"], ids=["env-off", "env-1", "env-2"])
def test_a_refused_dockerfile_exits_1_in_one_line_however_python_is_run(tmp_path: Path, flags: list[str], optimize: str) -> None:
    repo = _repo(tmp_path)
    dockerfile = repo / "Dockerfile"
    dockerfile.write_text(dockerfile.read_text() + "\nENV PGDATA=/tmp/elsewhere\n")
    env = {"PATH": "/usr/bin:/bin"} | ({"PYTHONOPTIMIZE": optimize} if optimize else {})
    done = subprocess.run(  # noqa: S603
        [sys.executable, *flags, "-B", str(repo / "scripts/image_inputs.py"), "check"], capture_output=True, text=True, env=env, check=False
    )
    assert done.returncode == 1
    assert done.stdout == ""
    assert done.stderr.count("\n") == 1, done.stderr
    assert done.stderr.startswith("error: Dockerfile:")
    assert "Traceback" not in done.stderr


@pytest.mark.parametrize(
    ("script", "argument", "stdin"),
    [
        ("image_inputs.py", "pgvector-current", "not ls-remote output\n"),
        ("readme_usage.py", "check", None),
        ("release_smoke.py", "check", None),
        ("changelog_check.py", "check", None),
    ],
)
def test_every_gate_script_refuses_without_a_traceback_under_python_O(tmp_path: Path, script: str, argument: str, stdin: str | None) -> None:
    repo = _repo(tmp_path)
    if script == "readme_usage.py":
        (repo / "README.md").write_text("no image tag here\n")
    elif script == "release_smoke.py":
        (repo / ".github/workflows/release.yml").write_text("name: x\njobs: {}\n")
    elif script == "changelog_check.py":
        (repo / "CHANGELOG.md").write_text("# Changelog\n\n## v1.2.3 stray\n")
    env = {"PATH": "/usr/bin:/bin", "PYTHONOPTIMIZE": "1"}
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-O", "-B", str(repo / "scripts" / script), argument],
        input=stdin or "",
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert done.returncode == 1, done.stderr
    assert done.stderr.startswith("error: ")
    assert "Traceback" not in done.stderr
