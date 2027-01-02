"""pgvector and the `# syntax=` frontend must be the newest pins, which no Dependabot ecosystem reads, and CI must keep checking them."""

from __future__ import annotations

import hashlib
import io
import json
import re
import subprocess
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

import image_inputs
from policy import PolicyError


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
    with pytest.raises(PolicyError) as raised:
        image_inputs.pgvector_current(_pinned(), LS_REMOTE_100)
    message = str(raised.value)
    assert message.startswith(f"pgvector v1.0.0 is released at commit {V100}, but the Dockerfile pins v0.8.7.")
    assert "PGVECTOR_COMMIT" in message
    assert "just collation-proof" in message


def test_every_release_since_the_pin_is_named_and_the_newest_wins() -> None:
    with pytest.raises(PolicyError) as raised:
        image_inputs.pgvector_current(_pinned("v0.8.6", V086), LS_REMOTE_100)
    assert f"pgvector v1.0.0 is released at commit {V100}, but the Dockerfile pins v0.8.6 (new since then: v0.8.7, v1.0.0)" in str(raised.value)


def test_releases_compare_as_numbers_not_text() -> None:
    ls_remote = LS_REMOTE_087 + f"{'a' * 40}\trefs/tags/v0.10.0\n{'b' * 40}\trefs/tags/v0.9.0\n"
    with pytest.raises(PolicyError, match=r"pgvector v0\.10\.0 is released .* \(new since then: v0\.9\.0, v0\.10\.0\)"):
        image_inputs.pgvector_current(_pinned(), ls_remote)


@pytest.mark.parametrize("tag", ["v1.0.0-rc1", "v1.0.0-beta", "v1.0", "1.0.0", "nightly"])
def test_a_pre_release_or_other_tag_is_not_a_release(tag: str) -> None:
    assert image_inputs.pgvector_current(_pinned(), LS_REMOTE_087 + f"{'d' * 40}\trefs/tags/{tag}\n").startswith("ok: ")


def test_an_annotated_tag_is_checked_at_the_commit_it_peels_to() -> None:
    # An annotated tag lists its tag object, then the commit (`^{}`) the build's clone checks out.
    tag_object = "e" * 40
    ls_remote = f"{tag_object}\trefs/tags/v0.8.7\n{V087}\trefs/tags/v0.8.7^{{}}\n"
    assert image_inputs.pgvector_current(_pinned(), ls_remote).startswith("ok: ")
    with pytest.raises(PolicyError, match=re.escape(f"tag v0.8.7 is commit {V087}")):
        image_inputs.pgvector_current(_pinned(commit=tag_object), ls_remote)


def test_a_moved_tag_fails() -> None:
    moved = "1" * 40
    with pytest.raises(PolicyError) as raised:
        image_inputs.pgvector_current(_pinned(), LS_REMOTE_087.replace(V087, moved))
    message = str(raised.value)
    assert f"pgvector's tag v0.8.7 is commit {moved}, but PGVECTOR_COMMIT is {V087}" in message
    assert "is released" not in message


def test_a_moved_tag_and_a_newer_release_are_both_named() -> None:
    with pytest.raises(PolicyError) as raised:
        image_inputs.pgvector_current(_pinned(commit=V086), LS_REMOTE_100)
    lines = str(raised.value).splitlines()
    assert len(lines) == 2
    assert lines[0].startswith(f"pgvector's tag v0.8.7 is commit {V087}, but PGVECTOR_COMMIT is {V086}")
    assert lines[1].startswith("pgvector v1.0.0 is released")


def test_a_deleted_tag_fails() -> None:
    ls_remote = LS_REMOTE_087.replace(f"{V087}\trefs/tags/v0.8.7\n", "")
    with pytest.raises(PolicyError, match=r"PGVECTOR_VERSION v0\.8\.7 is no longer a tag"):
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
    with pytest.raises(PolicyError, match=message):
        image_inputs.pgvector_current(_pinned(), ls_remote)


def test_the_build_must_clone_the_repository_the_check_reads() -> None:
    elsewhere = DOCKERFILE.replace("https://github.com/pgvector/pgvector.git", "https://example.com/pgvector.git")
    with pytest.raises(PolicyError, match=re.escape("cloned at PGVECTOR_VERSION from https://github.com/pgvector/pgvector.git")):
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
    with pytest.raises(PolicyError, match="first line must pin its frontend"):
        image_inputs.syntax(dockerfile)


def test_check_refuses_a_loosened_syntax_pin(tmp_path: Path) -> None:
    (tmp_path / "Dockerfile").write_text(DOCKERFILE.replace(f"@sha256:{SYNTAX_PIN}", ""))
    (tmp_path / "NOTICE").write_text((ROOT / "NOTICE").read_text())
    with pytest.raises(PolicyError, match="first line must pin its frontend"):
        image_inputs.check(tmp_path)


def test_the_frontend_the_tag_points_to_passes() -> None:
    index = _frontend()
    digest = hashlib.sha256(index).hexdigest()
    assert image_inputs.syntax_current(_with_syntax(index), index) == f"ok: docker/dockerfile:1@sha256:{digest} is what docker/dockerfile:1 points to"


def test_a_new_frontend_build_fails_naming_both_digests() -> None:
    index = _frontend()
    with pytest.raises(PolicyError) as raised:
        image_inputs.syntax_current(DOCKERFILE, index)
    message = str(raised.value)
    assert f"docker/dockerfile:1 now points to sha256:{hashlib.sha256(index).hexdigest()}" in message
    assert f"pins sha256:{SYNTAX_PIN}" in message
    assert "Dependabot does not bump that line" in message


def test_a_frontend_that_is_not_an_index_is_refused() -> None:
    index = _frontend(media_type="application/vnd.oci.image.manifest.v1+json")
    with pytest.raises(PolicyError, match="not a multi-platform index"):
        image_inputs.syntax_current(_with_syntax(index), index)


def test_ci_checks_pgvector_and_the_frontend_weekly() -> None:
    image_inputs.check_ci(CI)


@pytest.mark.parametrize(
    ("old", "message"),
    [
        ("| python3 scripts/image_inputs.py pgvector-current", "pgvector-current"),
        ("| python3 scripts/image_inputs.py release-18-pgvector-current", "release/18's pgvector pin"),
        ("      - if: ${{ !cancelled() }}\n", "release/18's pgvector pin"),
        ("git ls-remote --tags https://github.com/pgvector/pgvector.git |", "pgvector-current"),
        ("| python3 scripts/image_inputs.py syntax-current", "syntax-current"),
        ("runs-on: ubuntu-24.04-arm", "native arm64 runner"),
        ("- run: bash scripts/smoke-image.sh", "smoke-image.sh"),
    ],
)
def test_ci_without_a_weekly_pin_check_is_refused(old: str, message: str) -> None:
    assert old in CI
    with pytest.raises(PolicyError, match=message):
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


# release/18: its Dockerfile as that branch has it, for the lines the check reads.
DOCKERFILE_18 = DOCKERFILE_087.replace("postgres:19-alpine", "postgres:18-alpine").replace(' PG_CPPFLAGS="-DFLT16_MAX=__FLT16_MAX__"', "")
V088 = "8" * 40
LS_REMOTE_088 = LS_REMOTE_100 + f"{V088}\trefs/tags/v0.8.8\n"
LAST_DAY = date(2027, 3, 31)


def _release_18(ls_remote: str, dockerfile: str = DOCKERFILE_18, today: date = LAST_DAY) -> str:
    return image_inputs.release_18_pgvector_current(lambda: dockerfile, ls_remote, today)


def test_release_18_is_held_to_its_own_line_not_to_1_0() -> None:
    later = LS_REMOTE_100 + f"{'a' * 40}\trefs/tags/v0.9.0\n{'b' * 40}\trefs/tags/v0.8.8-rc1\n{'c' * 40}\trefs/tags/v0.80.0\n"
    assert _release_18(later) == f"ok: release/18's pgvector v0.8.7 ({V087}) is the newest 0.8 release and its tag's commit"


def test_a_newer_0_8_release_fails_for_release_18_through_the_last_day() -> None:
    for today in (date(2027, 1, 4), LAST_DAY):
        with pytest.raises(PolicyError) as raised:
            _release_18(LS_REMOTE_088, today=today)
        message = str(raised.value)
        assert message.startswith(f"pgvector v0.8.8 is released at commit {V088}, but release/18's Dockerfile pins v0.8.7. Set PGVECTOR_VERSION")
        assert "v1.0.0" not in message


def test_release_18_is_not_compared_after_its_support_ends() -> None:
    def gone() -> str:
        raise AssertionError("the branch is not read after the support end")

    message = image_inputs.release_18_pgvector_current(gone, LS_REMOTE_088, date(2027, 4, 1))
    assert message.startswith("v18 support ended on 2027-03-31: release/18's pgvector pin is no longer checked.")


@pytest.mark.parametrize(
    ("ls_remote", "dockerfile", "message"),
    [
        (LS_REMOTE_100.replace(V087, "1" * 40), DOCKERFILE_18, "tag v0.8.7 is commit 1{40}, .* in release/18's Dockerfile"),
        (LS_REMOTE_100.replace(f"{V087}\trefs/tags/v0.8.7\n", ""), DOCKERFILE_18, r"v0\.8\.7 is no longer a tag .* release/18's Dockerfile"),
        ("", DOCKERFILE_18, "listed no tags"),
        (LS_REMOTE_100, "", "^release/18: PGVECTOR_VERSION must be set by exactly one"),
        (LS_REMOTE_100, DOCKERFILE_18.replace(V087, V087[:7]), "^release/18: PGVECTOR_COMMIT must be a full"),
        (
            LS_REMOTE_100,
            DOCKERFILE_18.replace("PGVECTOR_VERSION=v0.8.7", "PGVECTOR_VERSION=master"),
            "^release/18: PGVECTOR_VERSION must be a release",
        ),
        (LS_REMOTE_100, DOCKERFILE, r"release/18's Dockerfile pins pgvector v1\.0\.0, but v18\.x\.y stays on pgvector 0\.8"),
    ],
)
def test_a_wrong_or_unreadable_release_18_pin_fails(ls_remote: str, dockerfile: str, message: str) -> None:
    with pytest.raises(PolicyError, match=message):
        _release_18(ls_remote, dockerfile)


def _git(root: Path, *arguments: str) -> None:
    identity = ("-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false")
    subprocess.run(["git", "-C", str(root), *identity, *arguments], check=True, capture_output=True)  # noqa: S603, S607


def _ci_checkout(tmp_path: Path, release_18: dict[str, str] | None) -> Path:
    """A shallow clone of main alone, as actions/checkout leaves it, from an origin whose release/18 holds these files."""
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    _git(origin, "commit", "-q", "--allow-empty", "-m", "main")
    if release_18 is not None:
        _git(origin, "checkout", "-q", "-b", "release/18")
        for name, text in release_18.items():
            (origin / name).write_text(text)
            _git(origin, "add", name)
        _git(origin, "commit", "-q", "--allow-empty", "-m", "18")
        _git(origin, "checkout", "-q", "main")
    clone = tmp_path / "clone"
    _git(tmp_path, "clone", "-q", "--depth", "1", "--single-branch", "--branch", "main", origin.as_uri(), str(clone))
    found = subprocess.run(["git", "-C", str(clone), "branch", "-r"], check=True, capture_output=True, text=True).stdout  # noqa: S603, S607
    assert "release/18" not in found
    return clone


def test_release_18s_dockerfile_is_fetched_into_a_checkout_of_main_alone(tmp_path: Path) -> None:
    clone = _ci_checkout(tmp_path, {"Dockerfile": DOCKERFILE_18})
    assert image_inputs.release_18_dockerfile(clone) == DOCKERFILE_18
    # A later push is seen: nothing is read from an earlier fetch.
    origin = tmp_path / "origin"
    _git(origin, "checkout", "-q", "release/18")
    (origin / "Dockerfile").write_text("FROM x\n")
    _git(origin, "commit", "-q", "-a", "-m", "moved")
    assert image_inputs.release_18_dockerfile(clone) == "FROM x\n"


@pytest.mark.parametrize("release_18", [None, {}], ids=["no-branch", "no-dockerfile"])
def test_a_release_18_that_cannot_be_read_fails(tmp_path: Path, release_18: dict[str, str] | None) -> None:
    clone = _ci_checkout(tmp_path, release_18)
    with pytest.raises(PolicyError, match="cannot read release/18's Dockerfile from origin, so its pgvector pin is unchecked"):
        image_inputs.release_18_dockerfile(clone)


def test_main_release_18_pgvector_current(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    class Clock(image_inputs.datetime):
        @classmethod
        def now(cls, tz: object = None) -> Clock:  # noqa: ARG003
            return cls(2027, 3, 31, 23, 59, tzinfo=image_inputs.UTC)

    monkeypatch.setattr(image_inputs, "datetime", Clock)
    monkeypatch.setattr(image_inputs, "release_18_dockerfile", lambda: DOCKERFILE_18)
    monkeypatch.setattr(image_inputs.sys, "stdin", io.StringIO(LS_REMOTE_100))
    assert image_inputs.main(["release-18-pgvector-current"]) == 0
    assert capsys.readouterr().out.startswith("ok: release/18's pgvector v0.8.7")
