"""The automation pin parser and the tag check, on recorded ls-remote output (no network)."""

from __future__ import annotations

from pathlib import Path

import automation_pin as ap
import pytest


ROOT = Path(__file__).resolve().parents[1]
SHA = "8e00573c94eac5e4f9a5cad6b989b51f6572fde5"
TAG_OBJECT = "1127a8f8" + "0" * 32
OTHER = "233a6a1" + "0" * 33
USES = "uses: groovemap-music/automation/.github/workflows/reusable-ci.yml"
GOOD = f"jobs:\n  required:\n    {USES}@{SHA} # v0.1.0\n"

ANNOTATED = f"{TAG_OBJECT}\trefs/tags/v0.1.0\n{SHA}\trefs/tags/v0.1.0^{{}}\n"
LIGHTWEIGHT = f"{SHA}\trefs/tags/v0.1.0\n"


def pin(text: str = GOOD) -> ap.Pin:
    return ap.scan_text("w.yml", text)[0]


def test_a_pin_is_read() -> None:
    found = pin()
    assert (found.workflow, found.sha, found.version, found.line) == ("reusable-ci.yml", SHA, "v0.1.0", 3)


def test_list_item_uses_is_read() -> None:
    assert pin(f"steps:\n  - {USES}@{SHA} # v0.1.0\n").sha == SHA


def test_other_actions_are_ignored() -> None:
    assert ap.scan_text("w.yml", "steps:\n  - uses: actions/checkout@" + "a" * 40 + " # v7.0.1\n    with:\n      x: 1\n") == []


@pytest.mark.parametrize(
    "line",
    [
        f"{USES}@{SHA}",  # the comment Dependabot drops
        f"{USES}@{SHA} # v0.1",
        f"{USES}@{SHA} #v0.1.0",
        f"{USES}@{SHA}  # v0.1.0",
        f"{USES}@{SHA} # v0.1.0 ",
        f"{USES}@{SHA} # v0.1.0 extra",
        f"{USES}@{SHA.upper()} # v0.1.0",
        f"{USES}@{SHA[:39]} # v0.1.0",
        f"{USES}@main # v0.1.0",
        f"{USES}@{SHA}\t# v0.1.0",
        f"{USES}@{SHA}\u00a0# v0.1.0",
        "# GroOveMap-Music/Automation is pinned below",
        f"{USES.upper()}@{SHA} # v0.1.0",
        f"uses: https://github.com/groovemap-music/automation/x.yml@{SHA} # v0.1.0",
    ],
)
def test_any_reference_that_is_not_exactly_a_pin_fails(line: str) -> None:
    with pytest.raises(ap.PinError):
        ap.scan_text("w.yml", f"jobs:\n  a:\n    {line}\n")


@pytest.mark.parametrize(
    "text",
    [
        f"    {USES}@{SHA} # v0.1.0\n    run: echo \\\n",  # any backslash
        f'    "uses": groovemap-music/x@{SHA} # v0.1.0\n',
        f'    uses: "groovemap-music/x@{SHA}"\n',
        f"    uses: 'actions/checkout@{SHA}'\n",
        f"    {{ uses: actions/checkout@{SHA} }}\n",
        f"    uses: &pin actions/checkout@{SHA}\n",
        "    uses: *pin\n",
        "    uses:\n      groovemap-music/automation/x.yml@" + SHA + "\n",
        "    uses: groovemap-music/\n      automation/x.yml\n",
        "    uses: actions/checkout@v1\n      continued\n",
        "    uses: actions/checkout@v1\n\tcontinued\n",
        f"    {USES}@{SHA} # v0.1.0\r\n",
        f"    uses: x@y\r    {USES}@{OTHER} # v0.1.0\n",  # bare CR hides a line
        "    uses: caf\u00e9/x@y\n",
        f"    uses: x@y\u2028{USES}@{SHA} # v0.1.0\n",
    ],
)
def test_anything_that_could_hide_a_reference_fails(text: str) -> None:
    with pytest.raises(ap.PinError):
        ap.scan_text("w.yml", text)


def test_a_sibling_after_a_uses_line_is_not_a_continuation() -> None:
    assert ap.scan_text("w.yml", "    - uses: actions/checkout@v1\n      with:\n        a: 1\n    - run: x\n") == []


def test_a_dedented_uses_after_a_block_is_still_seen() -> None:
    text = f"    - run: |\n        echo hi\n    - {USES}@{OTHER} # v0.1.0\n"
    assert ap.scan_text("w.yml", text)[0].sha == OTHER


def test_text_in_a_run_block_that_names_the_repository_fails() -> None:
    with pytest.raises(ap.PinError):
        ap.scan_text("w.yml", f"    run: |\n      echo {USES}@{SHA} # v0.1.0\n")


def test_pin_for_requires_exactly_one_commit() -> None:
    a = ap.Pin("a", 1, "reusable-ci.yml", SHA, "v0.1.0")
    b = ap.Pin("b", 1, "reusable-ci.yml", OTHER, "v0.1.0")
    assert ap.pin_for([a, a], "reusable-ci.yml") == SHA
    with pytest.raises(ap.PinError):
        ap.pin_for([a, b], "reusable-ci.yml")
    with pytest.raises(ap.PinError):
        ap.pin_for([a], "reusable-release.yml")


@pytest.mark.parametrize("recorded", [ANNOTATED, LIGHTWEIGHT])
def test_matching_tag_passes(recorded: str) -> None:
    ap.verify([pin()], lambda _v: recorded)


def test_annotated_tag_uses_the_peeled_line_not_the_tag_object() -> None:
    assert ap.tag_commit(ANNOTATED, "v0.1.0") == SHA
    assert ap.tag_commit(LIGHTWEIGHT, "v0.1.0") == SHA


def test_pin_at_the_tag_object_fails() -> None:
    with pytest.raises(ap.PinError, match="peels to"):
        ap.verify([pin(GOOD.replace(SHA, TAG_OBJECT))], lambda _v: ANNOTATED)


def test_mismatched_sha_fails() -> None:
    with pytest.raises(ap.PinError, match="peels to"):
        ap.verify([pin(GOOD.replace(SHA, OTHER))], lambda _v: ANNOTATED)


@pytest.mark.parametrize("recorded", ["", "\n"])
def test_missing_tag_fails(recorded: str) -> None:
    with pytest.raises(ap.PinError, match="no tag"):
        ap.verify([pin()], lambda _v: recorded)


@pytest.mark.parametrize("recorded", ["garbage\n", f"{SHA}\trefs/heads/v0.1.0\n", f"{SHA} refs/tags/v0.1.0\n"])
def test_unreadable_remote_output_fails(recorded: str) -> None:
    with pytest.raises(ap.PinError):
        ap.verify([pin()], lambda _v: recorded)


def test_verify_needs_a_pin_and_checks_each_distinct_tag_once() -> None:
    with pytest.raises(ap.PinError):
        ap.verify([], lambda _v: ANNOTATED)
    asked: list[str] = []

    def remote(version: str) -> str:
        asked.append(version)
        return ANNOTATED

    ap.verify([pin(), pin()], remote)
    assert asked == ["v0.1.0"]


def test_ls_remote_refuses_a_non_version() -> None:
    with pytest.raises(ap.PinError):
        ap.ls_remote("main --upload-pack=x")


def test_the_repository_workflows_are_well_formed() -> None:
    pins = ap.scan()
    assert {p.workflow for p in pins} == {"reusable-ci.yml", "reusable-release.yml"}
    assert all(p.version.startswith("v") for p in pins)
    assert ap.pin_for(pins, "reusable-ci.yml")


def test_ci_runs_the_caller_owned_automation_pin_job() -> None:
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
    job = ci[ci.index("  automation-pin:") :]
    assert "name: Automation pin" in job
    assert "runs-on: ubuntu-24.04" in job
    assert "contents: read" in job
    assert "persist-credentials: false" in job
    assert "run: python3 scripts/automation_pin.py verify" in job
    assert "secrets" not in job
    assert job.count("uses:") == 1


def test_main_reports_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(ap, "WORKFLOWS", tmp_path)
    assert ap.main(["check"]) == 2
    (tmp_path / "ci.yml").write_text(GOOD)
    assert ap.main(["check", "--workflow", "reusable-ci.yml"]) == 0
    assert capsys.readouterr().out.strip() == SHA
    monkeypatch.setattr(ap, "ls_remote", lambda _v: ANNOTATED)
    assert ap.main(["verify", "--workflow", "reusable-ci.yml"]) == 0
    assert ap.main(["check", "--workflow", "reusable-release.yml"]) == 2
