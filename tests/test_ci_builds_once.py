"""CI builds and smoke-tests the image once per job, and every later step reuses it.

The reusable workflow runs install-command, integration-command and image-command as steps of one
job on one runner, so an image built by any of them is there for the rest. Before, install
(`just install-check`, which is `just image`), integration (`just image && just collation-proof`)
and image (`just image`) each built and smoked it: three builds per run.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CI = (ROOT / ".github/workflows/ci.yml").read_text()
JUSTFILE = (ROOT / "Justfile").read_text()
INPUTS = ("install-command", "image-command", "integration-command")
BUILDERS = {"scripts/smoke-image.sh", "docker build", "docker buildx build"}


def _recipes() -> dict[str, list[str]]:
    """Recipe name to its body lines and dependencies (as `just <dep>` commands)."""
    out: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in JUSTFILE.splitlines():
        head = re.match(r"^([a-z][\w-]*)\b[^:=\n]*:(?!=)\s*(.*)$", line)
        if head and not line.startswith((" ", "\t")):
            current = out.setdefault(head.group(1), [])
            current.extend(f"just {dep}" for dep in head.group(2).split() if re.fullmatch(r"[a-z][\w-]*", dep))
        elif current is not None and line.startswith((" ", "\t")):
            current.append(line.strip())
        elif line.strip() == "":
            continue
        else:
            current = None
    return out


def _builds(command: str, recipes: dict[str, list[str]]) -> int:
    """How many times running `command` builds the image, following `just` recipes and `&&`/`;` lists."""
    total = 0
    for part in re.split(r"&&|;|\|\|", command):
        words = shlex.split(part)
        if words[:1] == ["just"] and len(words) > 1 and words[1] in recipes:
            total += sum(_builds(line, recipes) for line in recipes[words[1]])
        elif any(b in part for b in BUILDERS) and "SKIP_BUILD=1" not in part:
            total += 1
    return total


def _ci_commands() -> dict[str, str]:
    block = CI.split("  required:\n", 1)[1].split("\n  base-current:", 1)[0]
    found = dict(re.findall(r"^      (install-command|image-command|integration-command): (.+)$", block, re.MULTILINE))
    assert "install-command" in found, "install-command is required by reusable-ci.yml"
    return found


def test_the_recipe_walker_counts_the_old_commands() -> None:
    recipes = _recipes()
    assert _builds("just install-check", recipes) == 1
    assert _builds("just image", recipes) == 1
    assert _builds("just image && just collation-proof", recipes) == 1
    assert _builds("just collation-proof", recipes) == 0


def test_the_image_is_built_once_per_ci_job() -> None:
    recipes = _recipes()
    commands = _ci_commands()
    per_step = {name: _builds(commands[name], recipes) for name in INPUTS if name in commands}
    assert sum(per_step.values()) == 1, f"the required job builds the image {sum(per_step.values())} times: {per_step}"


def test_integration_reuses_the_image_instead_of_building_it() -> None:
    commands = _ci_commands()
    assert _builds(commands["integration-command"], _recipes()) == 0
    assert "collation-proof" in commands["integration-command"]
