"""pgvector and the `# syntax=` frontend must be the newest pins, which no Dependabot ecosystem reads, and CI must keep checking them."""

from __future__ import annotations

import hashlib
import io
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

import image_inputs


ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = (ROOT / "Dockerfile").read_text()
CI = (ROOT / ".github/workflows/ci.yml").read_text()
V087 = "f37c13f68b57d2c3472b2214fbcff699d6d34876"
V086 = "8ee86c96f0fd72390f890aa8a336fda6d3ab4c6c"
V100 = "5ffa949c3f286ec8fe3b37ec4c17dd24d2522afc"
SYNTAX_PIN = "572cebbc2b15e6f84c077742952674889cb63cd5e9b80abdffcbe587b6f19183"

# `git ls-remote --tags https://github.com/pgvector/pgvector.git` as it ended on 2026-12-14, when
# the pin was current: lightweight tags only, so each line is the commit.
LS_REMOTE_087 = f"""\
2627c5ff775ae6d7aef0c430121ccf857842d2f2\trefs/tags/v0.8.0
8ee86c96f0fd72390f890aa8a336fda6d3ab4c6c\trefs/tags/v0.8.6
{V087}\trefs/tags/v0.8.7
"""
# The same after pgvector v1.0.0, which the pin had not taken on 2026-12-23.
LS_REMOTE_100 = LS_REMOTE_087 + f"{V100}\trefs/tags/v1.0.0\n"


# The repository's Dockerfile as it pinned pgvector before v1.0.0, so the older-pin cases stay testable.
DOCKERFILE_087 = DOCKERFILE.replace("ARG PGVECTOR_VERSION=v1.0.0", "ARG PGVECTOR_VERSION=v0.8.7").replace(V100, V087)


def _pinned(version: str = "v0.8.7", commit: str = V087) -> image_inputs.ImageInputs:
    dockerfile = DOCKERFILE_087.replace("ARG PGVECTOR_VERSION=v0.8.7", f"ARG PGVECTOR_VERSION={version}").replace(V087, commit)
    return image_inputs.parse(dockerfile)


def test_the_repository_pins_v100() -> None:
    inputs = image_inputs.parse(DOCKERFILE)
    assert (inputs.pgvector_version, inputs.pgvector_commit) == ("v1.0.0", V100)
    assert image_inputs.pgvector_current(inputs, LS_REMOTE_100) == f"ok: pgvector v1.0.0 ({V100}) is the newest release and its tag's commit"


def test_the_newest_release_at_its_commit_passes() -> None:
    assert image_inputs.pgvector_current(_pinned(), LS_REMOTE_087) == f"ok: pgvector v0.8.7 ({V087}) is the newest release and its tag's commit"


def test_a_newer_release_fails_naming_the_tag() -> None:
    # The finding: nothing told anyone when pgvector released; v1.0.0 is out and the pin is v0.8.7.
    with pytest.raises(AssertionError) as raised:
        image_inputs.pgvector_current(_pinned(), LS_REMOTE_100)
    message = str(raised.value)
    assert message.startswith(f"pgvector v1.0.0 is released at commit {V100}, but the Dockerfile pins v0.8.7.")
    assert "PGVECTOR_COMMIT" in message
    assert "just collation-proof" in message


def test_every_release_since_the_pin_is_named_and_the_newest_wins() -> None:
    with pytest.raises(AssertionError) as raised:
        image_inputs.pgvector_current(_pinned("v0.8.6", V086), LS_REMOTE_100)
    assert f"pgvector v1.0.0 is released at commit {V100}, but the Dockerfile pins v0.8.6 (new since then: v0.8.7, v1.0.0)" in str(raised.value)


def test_releases_compare_as_numbers_not_text() -> None:
    ls_remote = LS_REMOTE_087 + f"{'a' * 40}\trefs/tags/v0.10.0\n{'b' * 40}\trefs/tags/v0.9.0\n"
    with pytest.raises(AssertionError, match=r"pgvector v0\.10\.0 is released .* \(new since then: v0\.9\.0, v0\.10\.0\)"):
        image_inputs.pgvector_current(_pinned(), ls_remote)


@pytest.mark.parametrize("tag", ["v1.0.0-rc1", "v1.0.0-beta", "v1.0", "1.0.0", "nightly"])
def test_a_pre_release_or_other_tag_is_not_a_release(tag: str) -> None:
    assert image_inputs.pgvector_current(_pinned(), LS_REMOTE_087 + f"{'d' * 40}\trefs/tags/{tag}\n").startswith("ok: ")


def test_an_annotated_tag_is_checked_at_the_commit_it_peels_to() -> None:
    # An annotated tag lists its tag object, then the commit (`^{}`) the build's clone checks out.
    tag_object = "e" * 40
    ls_remote = f"{tag_object}\trefs/tags/v0.8.7\n{V087}\trefs/tags/v0.8.7^{{}}\n"
    assert image_inputs.pgvector_current(_pinned(), ls_remote).startswith("ok: ")
    with pytest.raises(AssertionError, match=re.escape(f"tag v0.8.7 is commit {V087}")):
        image_inputs.pgvector_current(_pinned(commit=tag_object), ls_remote)


def test_a_moved_tag_fails() -> None:
    moved = "1" * 40
    with pytest.raises(AssertionError) as raised:
        image_inputs.pgvector_current(_pinned(), LS_REMOTE_087.replace(V087, moved))
    message = str(raised.value)
    assert f"pgvector's tag v0.8.7 is commit {moved}, but PGVECTOR_COMMIT is {V087}" in message
    assert "is released" not in message


def test_a_moved_tag_and_a_newer_release_are_both_named() -> None:
    with pytest.raises(AssertionError) as raised:
        image_inputs.pgvector_current(_pinned(commit=V086), LS_REMOTE_100)
    lines = str(raised.value).splitlines()
    assert len(lines) == 2
    assert lines[0].startswith(f"pgvector's tag v0.8.7 is commit {V087}, but PGVECTOR_COMMIT is {V086}")
    assert lines[1].startswith("pgvector v1.0.0 is released")


def test_a_deleted_tag_fails() -> None:
    ls_remote = LS_REMOTE_087.replace(f"{V087}\trefs/tags/v0.8.7\n", "")
    with pytest.raises(AssertionError, match=r"PGVECTOR_VERSION v0\.8\.7 is no longer a tag"):
        image_inputs.pgvector_current(_pinned(), ls_remote)


@pytest.mark.parametrize(
    ("ls_remote", "message"),
    [
        ("", "listed no tags"),
        ("\n\n", "listed no tags"),
        ("fatal: repository not found\n", "not a `git ls-remote --tags` line"),
        (f"{V087}\trefs/heads/master\n", "not a `git ls-remote --tags` line"),
        (f"{V087[:12]}\trefs/tags/v0.8.7\n", "not a `git ls-remote --tags` line"),
    ],
)
def test_output_that_is_not_ls_remote_is_refused(ls_remote: str, message: str) -> None:
    with pytest.raises(AssertionError, match=message):
        image_inputs.pgvector_current(_pinned(), ls_remote)


def test_the_build_must_clone_the_repository_the_check_reads() -> None:
    elsewhere = DOCKERFILE.replace("https://github.com/pgvector/pgvector.git", "https://example.com/pgvector.git")
    with pytest.raises(AssertionError, match=re.escape("cloned at PGVECTOR_VERSION from https://github.com/pgvector/pgvector.git")):
        image_inputs.check_build_recipe(elsewhere)


def _frontend(*, media_type: str = "application/vnd.oci.image.index.v1+json") -> bytes:
    manifests = [
        {
            "mediaType": "application/vnd.oci.image.manifest.v1+json",
            "digest": "sha256:" + "f" * 64,
            "platform": {"os": "linux", "architecture": "amd64"},
        }
    ]
    return json.dumps({"schemaVersion": 2, "mediaType": media_type, "manifests": manifests}).encode()


def _with_syntax(index: bytes) -> str:
    return DOCKERFILE.replace(SYNTAX_PIN, hashlib.sha256(index).hexdigest())


def test_the_syntax_line_is_pinned_by_digest() -> None:
    assert image_inputs.syntax(DOCKERFILE) == ("docker/dockerfile:1", SYNTAX_PIN)


@pytest.mark.parametrize(
    "dockerfile",
    [
        DOCKERFILE.replace(f"@sha256:{SYNTAX_PIN}", ""),
        DOCKERFILE.replace("docker/dockerfile:1@", "docker/dockerfile:1.12@"),
        DOCKERFILE.replace("docker/dockerfile:1@", "example.com/dockerfile:1@"),
        DOCKERFILE.partition("\n")[2],
    ],
)
def test_a_loosened_or_missing_syntax_pin_is_refused(dockerfile: str) -> None:
    with pytest.raises(AssertionError, match="first line must pin its frontend"):
        image_inputs.syntax(dockerfile)


def test_check_refuses_a_loosened_syntax_pin(tmp_path: Path) -> None:
    (tmp_path / "Dockerfile").write_text(DOCKERFILE.replace(f"@sha256:{SYNTAX_PIN}", ""))
    (tmp_path / "NOTICE").write_text((ROOT / "NOTICE").read_text())
    with pytest.raises(AssertionError, match="first line must pin its frontend"):
        image_inputs.check(tmp_path)


def test_the_frontend_the_tag_points_to_passes() -> None:
    index = _frontend()
    digest = hashlib.sha256(index).hexdigest()
    assert image_inputs.syntax_current(_with_syntax(index), index) == f"ok: docker/dockerfile:1@sha256:{digest} is what docker/dockerfile:1 points to"


def test_a_new_frontend_build_fails_naming_both_digests() -> None:
    index = _frontend()
    with pytest.raises(AssertionError) as raised:
        image_inputs.syntax_current(DOCKERFILE, index)
    message = str(raised.value)
    assert f"docker/dockerfile:1 now points to sha256:{hashlib.sha256(index).hexdigest()}" in message
    assert f"pins sha256:{SYNTAX_PIN}" in message
    assert "Dependabot does not bump that line" in message


def test_a_frontend_that_is_not_an_index_is_refused() -> None:
    index = _frontend(media_type="application/vnd.oci.image.manifest.v1+json")
    with pytest.raises(AssertionError, match="not a multi-platform index"):
        image_inputs.syntax_current(_with_syntax(index), index)


def test_ci_checks_pgvector_and_the_frontend_weekly() -> None:
    image_inputs.check_ci(CI)


@pytest.mark.parametrize(
    ("old", "message"),
    [
        ("| python3 scripts/image_inputs.py pgvector-current", "pgvector-current"),
        ("git ls-remote --tags https://github.com/pgvector/pgvector.git |", "pgvector-current"),
        ("| python3 scripts/image_inputs.py syntax-current", "syntax-current"),
        ("runs-on: ubuntu-24.04-arm", "native arm64 runner"),
        ("- run: bash scripts/smoke-image.sh", "smoke-image.sh"),
    ],
)
def test_ci_without_a_weekly_pin_check_is_refused(old: str, message: str) -> None:
    assert old in CI
    with pytest.raises(AssertionError, match=message):
        image_inputs.check_ci(CI.replace(old, ""))


def test_main_pgvector_current(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(image_inputs.sys, "stdin", io.StringIO(LS_REMOTE_100))
    assert image_inputs.main(["pgvector-current"]) == 0
    assert capsys.readouterr().out.startswith("ok: pgvector v1.0.0")


def test_main_syntax_tag_and_current(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert image_inputs.main(["syntax-tag"]) == 0
    assert capsys.readouterr().out.strip() == "docker/dockerfile:1"
    index = _frontend()
    (tmp_path / "Dockerfile").write_text(_with_syntax(index))
    monkeypatch.setattr(image_inputs, "ROOT", tmp_path)
    monkeypatch.setattr(image_inputs, "check", lambda: image_inputs.parse(_with_syntax(index)))
    monkeypatch.setattr(image_inputs.sys, "stdin", SimpleNamespace(buffer=io.BytesIO(index)))
    assert image_inputs.main(["syntax-current"]) == 0
    assert capsys.readouterr().out.startswith("ok: docker/dockerfile:1@sha256:")
