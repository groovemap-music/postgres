"""The pinned base must be the build postgres:19-alpine points to now, and CI must keep checking it."""

from __future__ import annotations

import hashlib
import io
import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

import image_inputs
from policy import PolicyError


ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = (ROOT / "Dockerfile").read_text()
CI = (ROOT / ".github/workflows/ci.yml").read_text()
# The base v19.0.0 to v19.0.2 shipped: 19.0 on Alpine 3.24, built 2026-11-20.
OLD_PIN = "cac45fb483caee3668946088a1c0532db89d5285c28dbfeac889b4068296e06f"


def _build(architecture: str, created: str | None = "2026-12-08T01:18:52Z") -> dict[str, object]:
    annotations = {"org.opencontainers.image.version": "19.0-alpine3.25"}
    if created:
        annotations["org.opencontainers.image.created"] = created
    return {
        "mediaType": "application/vnd.oci.image.manifest.v1+json",
        "digest": "sha256:" + hashlib.sha256(architecture.encode()).hexdigest(),
        "platform": {"os": "linux", "architecture": architecture},
        "annotations": annotations,
    }


def _index(*builds: dict[str, object], media_type: str = "application/vnd.oci.image.index.v1+json") -> bytes:
    """The tag's index as the registry serves it: upstream's platforms plus BuildKit attestations."""
    attestation = {
        "mediaType": "application/vnd.oci.image.manifest.v1+json",
        "digest": "sha256:" + "c" * 64,
        "platform": {"os": "unknown", "architecture": "unknown"},
        "annotations": {"vnd.docker.reference.type": "attestation-manifest"},
    }
    manifests = list(builds or (_build("amd64"), _build("arm64"), _build("s390x")))
    return json.dumps({"schemaVersion": 2, "mediaType": media_type, "manifests": [*manifests, attestation]}).encode()


def _pinned(index: bytes) -> image_inputs.ImageInputs:
    """The repository's Dockerfile, pinned to the build `index` describes."""
    digest = image_inputs.parse(DOCKERFILE).base_digest
    return image_inputs.parse(DOCKERFILE.replace(digest, hashlib.sha256(index).hexdigest()))


def _old() -> image_inputs.ImageInputs:
    digest = image_inputs.parse(DOCKERFILE).base_digest
    return image_inputs.parse(DOCKERFILE.replace(digest, OLD_PIN))


def test_the_build_the_tag_points_to_passes() -> None:
    index = _index()
    summary = image_inputs.current(_pinned(index), index)
    assert summary.startswith(f"ok: postgres:19-alpine@sha256:{hashlib.sha256(index).hexdigest()} is what postgres:19-alpine points to")
    assert "19.0-alpine3.25" in summary


def test_an_upstream_rebuild_main_has_not_taken_fails() -> None:
    # The finding: upstream rebuilt 19.0 on Alpine 3.25 (2026-12-08) and main still pinned cac45fb.
    index = _index()
    with pytest.raises(PolicyError) as raised:
        image_inputs.current(_old(), index, now=datetime(2026, 12, 14, 12, tzinfo=UTC))
    message = str(raised.value)
    assert f"now points to sha256:{hashlib.sha256(index).hexdigest()}" in message
    assert f"pins sha256:{OLD_PIN}" in message
    assert "built 2026-12-08, 6 days ago" in message
    assert "just collation-proof" in message


def test_the_digest_is_the_served_bytes_not_a_reported_one() -> None:
    index = _index()
    reformatted = json.dumps(json.loads(index), indent=2).encode()
    with pytest.raises(PolicyError, match="now points to"):
        image_inputs.current(_pinned(index), reformatted)


def test_a_rebuild_without_a_build_date_still_fails() -> None:
    index = _index(_build("amd64", created=None), _build("arm64", created=None))
    with pytest.raises(PolicyError, match="build date unknown"):
        image_inputs.current(_old(), index)


def test_the_age_counts_from_the_newest_platform_build() -> None:
    index = _index(_build("amd64", "2026-12-15T00:00:00Z"), _build("arm64", "2026-12-15T12:00:00Z"))
    with pytest.raises(PolicyError, match=r"built 2026-12-15, 1 day ago"):
        image_inputs.current(_old(), index, now=datetime(2026, 12, 16, 13, tzinfo=UTC))


def test_a_base_without_a_published_platform_fails() -> None:
    index = _index(_build("amd64"))
    with pytest.raises(PolicyError, match="no longer carries linux/arm64"):
        image_inputs.current(_pinned(index), index)


def test_a_single_platform_manifest_is_not_the_tag() -> None:
    index = _index(media_type="application/vnd.oci.image.manifest.v1+json")
    with pytest.raises(PolicyError, match="not a multi-platform index"):
        image_inputs.current(_pinned(index), index)


def test_ci_checks_the_base_weekly() -> None:
    image_inputs.check_ci(CI)


@pytest.mark.parametrize(
    ("old", "message"),
    [
        ('    - cron: "41 8 * * 1"\n', "on a schedule"),
        ("| python3 scripts/image_inputs.py current", "image_inputs.py current"),
    ],
)
def test_ci_without_the_weekly_base_check_is_refused(old: str, message: str) -> None:
    assert old in CI
    with pytest.raises(PolicyError, match=message):
        image_inputs.check_ci(CI.replace(old, ""))


def test_main_tag_and_current(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    assert image_inputs.main(["tag"]) == 0
    assert capsys.readouterr().out.strip() == "postgres:19-alpine"
    index = _index()
    monkeypatch.setattr(image_inputs, "check", lambda: _pinned(index))
    monkeypatch.setattr(image_inputs.sys, "stdin", SimpleNamespace(buffer=io.BytesIO(index)))
    assert image_inputs.main(["current"]) == 0
    assert capsys.readouterr().out.startswith("ok: ")
