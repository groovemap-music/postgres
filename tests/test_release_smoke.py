"""The release runs each published platform image natively, and release.yml cannot quietly stop."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

import release_smoke
from policy import PolicyError


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = (ROOT / ".github/workflows/release.yml").read_text()
AMD64 = "sha256:" + "a" * 64
ARM64 = "sha256:" + "b" * 64


def _attestation(digest: str, marker: str) -> dict[str, object]:
    return {
        "mediaType": "application/vnd.oci.image.manifest.v1+json",
        "digest": "sha256:" + marker * 64,
        "platform": {"os": "unknown", "architecture": "unknown"},
        "annotations": {"vnd.docker.reference.type": "attestation-manifest", "vnd.docker.reference.digest": digest},
    }


def _index(*extra: dict[str, object]) -> dict[str, object]:
    """An index as the reusable release workflow publishes it: two platform images, each attested."""
    return {
        "schemaVersion": 2,
        "mediaType": "application/vnd.oci.image.index.v1+json",
        "manifests": [
            {"mediaType": "application/vnd.oci.image.manifest.v1+json", "digest": AMD64, "platform": {"os": "linux", "architecture": "amd64"}},
            {"mediaType": "application/vnd.oci.image.manifest.v1+json", "digest": ARM64, "platform": {"os": "linux", "architecture": "arm64"}},
            _attestation(AMD64, "c"),
            _attestation(ARM64, "d"),
            *extra,
        ],
    }


def test_each_platform_resolves_to_its_own_image() -> None:
    assert release_smoke.platform_digest(_index(), "linux/amd64") == AMD64
    assert release_smoke.platform_digest(_index(), "linux/arm64") == ARM64


def test_a_manifest_list_is_an_index_too() -> None:
    index = _index()
    index["mediaType"] = "application/vnd.docker.distribution.manifest.list.v2+json"
    assert release_smoke.platform_digest(index, "linux/arm64") == ARM64


@pytest.mark.parametrize(
    ("index", "platform", "message"),
    [
        ({"mediaType": "application/vnd.oci.image.manifest.v1+json", "config": {}}, "linux/amd64", "not a multi-platform index"),
        ([], "linux/amd64", "not a multi-platform index"),
        (_index(), "linux/s390x", r"has no linux/s390x image; it lists linux/amd64, linux/arm64"),
        ({"mediaType": "application/vnd.oci.image.index.v1+json", "manifests": []}, "linux/arm64", "it lists nothing"),
        (
            _index({"digest": "sha256:" + "e" * 64, "platform": {"os": "linux", "architecture": "arm64"}}),
            "linux/arm64",
            "lists linux/arm64 2 times",
        ),
    ],
)
def test_an_index_without_exactly_one_platform_image_is_refused(index: object, platform: str, message: str) -> None:
    with pytest.raises(PolicyError, match=message):
        release_smoke.platform_digest(index, platform)


def test_a_mutable_digest_is_refused() -> None:
    index = _index()
    manifests = index["manifests"]
    assert isinstance(manifests, list)
    manifests[1]["digest"] = "latest"
    with pytest.raises(PolicyError, match="immutable sha256"):
        release_smoke.platform_digest(index, "linux/arm64")


def test_an_unattested_image_is_refused() -> None:
    index = _index()
    manifests = index["manifests"]
    assert isinstance(manifests, list)
    del manifests[3]
    with pytest.raises(PolicyError, match="no BuildKit provenance"):
        release_smoke.platform_digest(index, "linux/arm64")
    assert release_smoke.platform_digest(index, "linux/amd64") == AMD64


def test_the_repository_release_smoke_tests_every_published_platform() -> None:
    assert release_smoke.check_workflow(WORKFLOW) == ["linux/amd64", "linux/arm64"]


def test_a_smoke_job_that_downloads_after_it_runs_is_refused() -> None:
    # The fault of v19.0.3: the image was never downloaded before smoke-image.sh looked for it.
    pull = WORKFLOW[WORKFLOW.index("      # docker run used to download") : WORKFLOW.index("      - name: Smoke-test the published image")]
    reordered = WORKFLOW.replace(pull, "") + "\n" + pull
    with pytest.raises(PolicyError, match="before it runs the smoke script"):
        release_smoke.check_workflow(reordered)


def _without_smoke_job(workflow: str) -> str:
    head, smoke = workflow.split("\n  smoke:\n", 1)
    assert "needs: publish" in smoke
    return head.rstrip().rsplit("\n\n", 1)[0] + "\n"


def test_the_release_before_the_smoke_job_is_refused() -> None:
    # The release as it was: publish only, so nothing ever started the published images.
    old = _without_smoke_job(WORKFLOW)
    assert "\n  smoke:\n" not in old
    assert "platforms: linux/amd64,linux/arm64" in old
    with pytest.raises(PolicyError, match="one job with `needs: publish`"):
        release_smoke.check_workflow(old)


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        # arm64 is the platform no other automation runs; dropping it, or running it on amd64, is refused.
        ("          - platform: linux/arm64\n            runner: ubuntu-24.04-arm\n", "", "does not run the published linux/arm64 image"),
        ("runner: ubuntu-24.04-arm", "runner: ubuntu-24.04", "native runner ubuntu-24.04-arm, not ubuntu-24.04"),
        ("            runner: ubuntu-24.04\n", "            runner: ubuntu-24.04-arm\n", "native runner ubuntu-24.04, not ubuntu-24.04-arm"),
        ("platforms: linux/amd64,linux/arm64", "platforms: linux/amd64,linux/arm64,linux/riscv64", "linux/riscv64, which has no native runner"),
        ("platforms: linux/amd64,linux/arm64", "platforms: linux/amd64", "runs linux/amd64, linux/arm64 but the release publishes linux/amd64"),
        (
            "          - platform: linux/arm64\n            runner: ubuntu-24.04-arm\n",
            "          - platform: linux/arm64\n            runner: ubuntu-24.04-arm\n          - platform: linux/arm64\n            runner: ubuntu-24.04-arm\n",
            "more than once",
        ),
        ("    runs-on: ${{ matrix.runner }}", "    runs-on: ubuntu-24.04", "run on its matrix runner"),
        ("    needs: publish\n", "", "one job with `needs: publish`"),
        ("python3 scripts/release_smoke.py platform-digest", "true", "resolve the published tag"),
        ("IMAGE: ${{ steps.image.outputs.reference }}", "IMAGE: ghcr.io/groovemap-music/postgres:${{ github.ref_name }}", "by digest"),
        ('SKIP_BUILD: "1"', 'SKIP_BUILD: "0"', "not rebuild it"),
        ("run: bash scripts/smoke-image.sh", "run: echo skipped", "must run scripts/smoke-image.sh"),
        ('docker pull --quiet "${IMAGE}"', "true", "must download the published image by digest"),
        ('docker pull --quiet "${base}"', "true", "must download the base image"),
        ("      - name: Download the base image\n", "      - name: Fetch it\n", "must download the base image"),
        ("            exit 1\n          fi\n\n      - name: Smoke-test", "          fi\n\n      - name: Smoke-test", "and fail the job if it cannot"),
        ("      packages: read\n", "      packages: write\n", "only contents: read and packages: read"),
        ("    if: github.event_name == 'push'\n", "", "publish job must run only for a pushed tag"),
        ("  contents: read\n\njobs:", "  contents: read\n  packages: write\n\njobs:", "workflow-level permissions must stay read-only"),
        ("        working-directory: tagged\n", "", "from the tagged source"),
        ("=~ ^v[0-9]+[.][0-9]+[.][0-9]+$", "=~ ^v", "validate its tag input"),
        ('echo "tag=${tag}" >> "${GITHUB_OUTPUT}"', 'echo "tag=${{ inputs.tag }}" >> "${GITHUB_OUTPUT}"', "may interpolate an expression"),
    ],
)
def test_a_weakened_release_smoke_is_refused(old: str, new: str, message: str) -> None:
    assert old in WORKFLOW
    with pytest.raises(PolicyError, match=message):
        release_smoke.check_workflow(WORKFLOW.replace(old, new))


def test_a_release_without_jobs_or_publish_is_refused() -> None:
    with pytest.raises(PolicyError, match="no jobs"):
        release_smoke.check_workflow("name: x\n")
    with pytest.raises(PolicyError, match="job named publish"):
        release_smoke.check_workflow(WORKFLOW.replace("\n  publish:\n", "\n  release:\n"))


def test_an_unset_platforms_input_means_amd64_only() -> None:
    # The reusable workflow's default is linux/amd64; the smoke matrix must then match it.
    workflow = WORKFLOW.replace("      platforms: linux/amd64,linux/arm64\n", "")
    with pytest.raises(PolicyError, match=r"but the release publishes linux/amd64$"):
        release_smoke.check_workflow(workflow)


def test_main(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    assert release_smoke.main(["check"]) == 0
    assert "linux/amd64, linux/arm64" in capsys.readouterr().out
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(_index())))
    assert release_smoke.main(["platform-digest", "linux/arm64"]) == 0
    assert capsys.readouterr().out.strip() == ARM64
    assert release_smoke.main([]) == 2
    assert release_smoke.main(["platform-digest"]) == 2
