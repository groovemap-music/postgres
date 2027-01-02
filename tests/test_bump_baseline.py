"""`just bump-baseline`: the README and the collation proof's baseline moved together to a published release."""

from __future__ import annotations

import hashlib
import io
import json
import shutil
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

import bump_baseline
import image_inputs
import readme_usage
from policy import PolicyError


if TYPE_CHECKING:
    from pathlib import Path


ROOT = bump_baseline.ROOT
TAG = readme_usage.named_tag((ROOT / "README.md").read_text())
MAJOR, MINOR, REVISION = readme_usage.release_version(TAG)
NEXT = f"v{MAJOR}.{MINOR}.{REVISION + 1}"
TAGS = [TAG, NEXT]
INDEX = json.dumps({"mediaType": "application/vnd.oci.image.index.v1+json", "manifests": []}).encode()
DIGEST = hashlib.sha256(INDEX).hexdigest()


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    shutil.copytree(ROOT / "baseline", tmp_path / "baseline")
    (tmp_path / ".github/workflows").mkdir(parents=True)
    for name in ("README.md", ".github/workflows/release.yml"):
        shutil.copy(ROOT / name, tmp_path / name)
    (tmp_path / "pyproject.toml").write_text(f'[project]\nversion = "{NEXT.removeprefix("v")}"\n')
    monkeypatch.setattr(bump_baseline, "ROOT", tmp_path)
    monkeypatch.setattr(readme_usage, "git_tags", lambda _root: TAGS)
    return tmp_path


def _run(monkeypatch: pytest.MonkeyPatch, tag: str, index: bytes = INDEX) -> int:
    monkeypatch.setattr("sys.stdin", SimpleNamespace(buffer=io.BytesIO(index)))
    return bump_baseline.main([tag])


def test_it_moves_both_files_and_a_second_run_changes_nothing(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    frozen = (root / image_inputs.PGVECTOR_08_FILE).read_text()
    for _ in range(2):
        assert _run(monkeypatch, NEXT) == 0
        baseline, readme = (root / "baseline/Dockerfile").read_text(), (root / "README.md").read_text()
        assert image_inputs.released(baseline) == f"{readme_usage.IMAGE}:{NEXT}@sha256:{DIGEST}"
        assert readme_usage.named_tag(readme) == NEXT
        assert f"--source-ref refs/tags/{NEXT}" in readme
    assert (root / image_inputs.PGVECTOR_08_FILE).read_text() == frozen


def test_it_finishes_a_dependabot_bump_that_moved_only_the_baseline(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = root / "baseline/Dockerfile"
    path.write_text(path.read_text().replace(image_inputs.released(path.read_text()), f"{readme_usage.IMAGE}:{NEXT}@sha256:{DIGEST}"))
    before = path.read_text()
    assert _run(monkeypatch, NEXT) == 0
    assert path.read_text() == before
    assert readme_usage.named_tag((root / "README.md").read_text()) == NEXT


@pytest.mark.parametrize(
    ("tag", "index", "message"),
    [
        (NEXT, b"", "is it published"),
        (NEXT, b'{"mediaType": "application/vnd.oci.image.manifest.v1+json"}', "not a multi-platform index"),
        (NEXT, b"[]", "not a multi-platform index"),
        ("latest", INDEX, "vMAJOR.MINOR.REVISION"),
        ("v19.0.4", INDEX, "never published"),
        ("v99.0.0", INDEX, "no such tag"),
    ],
)
def test_a_refused_move_changes_nothing(root: Path, monkeypatch: pytest.MonkeyPatch, tag: str, index: bytes, message: str) -> None:
    names = ("README.md", "baseline/Dockerfile")
    before = [(root / name).read_text() for name in names]
    with pytest.raises(PolicyError, match=message):
        _run(monkeypatch, tag, index)
    assert [(root / name).read_text() for name in names] == before


def test_usage() -> None:
    assert bump_baseline.main([]) == 2


def test_dependabot_checks_the_baseline_every_weekday_and_never_the_pgvector_0_8_one() -> None:
    entries = (ROOT / ".github/dependabot.yml").read_text().split("  - package-ecosystem: ")[1:]
    baseline = [entry for entry in entries if "directory: /baseline" in entry]
    assert len(baseline) == 1
    assert "directory: /baseline\n" in baseline[0]
    assert "interval: daily" in baseline[0]
