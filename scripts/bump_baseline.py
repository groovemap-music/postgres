"""Move the published release this repository names: `just bump-baseline <vX.Y.Z>`.

baseline/Dockerfile pins the newest published GrooveMap image, which the collation proof starts from,
and README.md's commands name the same release (`readme_usage.py check` holds the two together). Standard
input is that tag's index exactly as the registry serves it (`docker buildx imagetools inspect --raw`),
so a tag without an image cannot be pinned: there is no index to read. The digest is the sha256 of those
bytes. Both files are edited in memory and checked before either is written; a second run changes nothing.
"""

from __future__ import annotations

import hashlib
import json
import sys
import tomllib
from pathlib import Path

import image_inputs
import policy
import readme_usage
from policy import PolicyError


ROOT = Path(__file__).resolve().parents[1]


def index_digest(index: bytes, tag: str) -> str:
    """The digest of a published multi-platform index, or a PolicyError if the bytes are not one."""
    try:
        document = json.loads(index)
    except ValueError as error:
        raise PolicyError(f"the registry returned no index for {readme_usage.IMAGE}:{tag}; is it published?") from error
    if not (isinstance(document, dict) and document.get("mediaType") in image_inputs.INDEX_TYPES):
        raise PolicyError(f"{readme_usage.IMAGE}:{tag} is not a multi-platform index; pin the index, not one platform's image")
    return hashlib.sha256(index).hexdigest()


def plan(root: Path, tag: str, index: bytes, tags: list[str]) -> dict[str, str]:
    """baseline/Dockerfile and README.md naming `tag`, or a PolicyError naming why not."""
    readme_usage.release_version(tag)
    baseline = (root / image_inputs.RELEASED_FILE).read_text()
    readme = (root / readme_usage.README).read_text()
    pinned = image_inputs.released(baseline)
    named = readme_usage.named_tag(readme)
    files = {
        image_inputs.RELEASED_FILE: baseline.replace(pinned, f"{readme_usage.IMAGE}:{tag}@sha256:{index_digest(index, tag)}"),
        str(readme_usage.README): readme.replace(f"{readme_usage.IMAGE}:{named}", f"{readme_usage.IMAGE}:{tag}").replace(
            f"refs/tags/{named}", f"refs/tags/{tag}"
        ),
    }
    version = tomllib.loads((root / readme_usage.PYPROJECT).read_text())["project"]["version"]
    workflow = (root / readme_usage.WORKFLOW).read_text()
    readme_usage.check(files[str(readme_usage.README)], files[image_inputs.RELEASED_FILE], version, workflow, tags)
    return files


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: bump_baseline.py <vX.Y.Z> < index.json  (the published release to pin)", file=sys.stderr)
        return 2
    # Standard input is read first, so `docker buildx` never writes into a closed pipe.
    files = plan(ROOT, argv[0], sys.stdin.buffer.read(), readme_usage.git_tags(ROOT))
    for name, text in files.items():
        (ROOT / name).write_text(text)
    print(f"ok: {' and '.join(files)} name {image_inputs.released(files[image_inputs.RELEASED_FILE])}")
    return 0


if __name__ == "__main__":
    sys.exit(policy.run(main, sys.argv[1:]))
