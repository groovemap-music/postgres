set shell := ["bash", "-euo", "pipefail", "-c"]

image_tag := "groovemap-postgres:local"

default:
    @just --list

setup:
    just hygiene --fetch
    uv sync --dev --frozen

format:
    uv run ruff format .

format-check:
    uv run ruff format --check .

lint:
    uv run ruff check .
    uv run python scripts/image_inputs.py check
    uv run python scripts/release_smoke.py check
    uv run python scripts/readme_usage.py check
    uv run python scripts/changelog_check.py check
    python3 -I -B scripts/automation_pin.py check

typecheck:
    uv run mypy

test:
    uv run pytest --cov --cov-report=term-missing --cov-report=xml

coverage: test

# The automation pin job runs scripts/automation_pin.py on the ubuntu-24.04 runner's python3, which is
# 3.12 (runner-images Ubuntu2404-Readme: "Python 3.12.3"). Run the verifier and its tests on 3.12; the
# project's 3.14 requirement does not apply to this stdlib-only script. The test dependencies come from
# the committed uv.lock, hash-checked, never resolved fresh from an index.
pin-floor:
    #!/usr/bin/env bash
    set -euo pipefail
    uv run --no-project --python 3.12 python -I -B scripts/automation_pin.py check
    floor="$(git rev-parse --git-common-dir)/pin-floor"
    mkdir -p "$floor"
    uv export --frozen --only-group dev --no-emit-project > "$floor/requirements.txt"
    uv venv --quiet --clear --python 3.12 "$floor/venv"
    uv pip install --quiet --python "$floor/venv/bin/python" --require-hashes -r "$floor/requirements.txt"
    "$floor/venv/bin/python" -I -B -m pytest tests/test_automation_pin.py

# Offline and credential-free: formatting, lint, the Dockerfile pin policy, types, tests and publication hygiene.
check: format-check lint typecheck test pin-floor (hygiene "--base" "origin/main")

# CI's required publication-hygiene step, at the revision this repository pins reusable-ci.yml to.
hygiene *args:
    #!/usr/bin/env bash
    set -euo pipefail
    set -- {{args}}
    # Offline: every pin must be well-formed and reusable-ci.yml pinned to exactly one commit.
    pin="$(python3 -I -B scripts/automation_pin.py check --workflow reusable-ci.yml)"
    cache="$(git rev-parse --git-common-dir)/publication-hygiene"
    script="$cache/$pin.py"
    if [[ "${1:-}" == --fetch ]]; then
      if [[ ! -s "$script" ]]; then
        # Before any automation code is fetched: the pin's '# vX.Y.Z' tag must peel to that commit in
        # automation's own refs (network). The commit fetched below is the one verified here.
        pin="$(python3 -I -B scripts/automation_pin.py verify --workflow reusable-ci.yml)"
        script="$cache/$pin.py"
        mkdir -p "$cache"
        work="$(mktemp -d "$cache/fetch.XXXXXX")"
        trap 'rm -rf "$work"' EXIT
        git init --quiet --bare "$work/source"
        git --git-dir="$work/source" fetch --quiet --depth=1 --no-tags https://github.com/groovemap-music/automation.git "$pin"
        git --git-dir="$work/source" show "$pin:scripts/publication-hygiene.py" > "$work/script.py"
        mv "$work/script.py" "$script"
      fi
      exit 0
    fi
    if [[ ! -s "$script" ]]; then
      echo "ERROR publication hygiene for $pin is not fetched; run: just hygiene --fetch" >&2
      exit 2
    fi
    exec python3 -I -B "$script" "$@"

# Network, read-only: fails unless the Dockerfile pins the build its base tag points to now (CI runs it weekly).
base-current:
    docker buildx imagetools inspect --raw "$(uv run python scripts/image_inputs.py tag)" | uv run python scripts/image_inputs.py current

# Network, read-only, anonymous: fails, naming the tag, unless the Dockerfile pins pgvector's newest release at its tag's commit (CI runs it weekly).
pgvector-current:
    GIT_TERMINAL_PROMPT=0 git ls-remote --tags https://github.com/pgvector/pgvector.git | uv run python scripts/image_inputs.py pgvector-current

# Network, anonymous: the same for the pin on origin's release/18 (fetched), against pgvector 0.8 releases only, until v18's support ends (CI runs it weekly).
release-18-pgvector-current:
    GIT_TERMINAL_PROMPT=0 git ls-remote --tags https://github.com/pgvector/pgvector.git | uv run python scripts/image_inputs.py release-18-pgvector-current

# Network, read-only: fails unless the `# syntax=` line pins the build docker/dockerfile:1 points to now (CI runs it weekly).
syntax-current:
    docker buildx imagetools inspect --raw "$(uv run python scripts/image_inputs.py syntax-tag)" | uv run python scripts/image_inputs.py syntax-current

# Offline: after a base bump to a new PostgreSQL minor (`just image` names the version), sets the
# version to <MAJOR.MINOR>.0 in pyproject.toml and uv.lock, adds a CHANGELOG.md entry, and checks the
# result. README.md keeps naming the published release. Refuses a new major or an older minor.
bump-postgres version:
    uv run python scripts/bump_postgres.py {{version}}
    uv lock --check --offline
    uv run python scripts/readme_usage.py check
    uv run python scripts/image_inputs.py postgres-version

# Network, read-only, downloads no image: pins a published release (vX.Y.Z) in baseline/Dockerfile by the
# index digest the registry serves, and names it in README.md's commands. Fails for a tag with no image.
bump-baseline tag:
    docker buildx imagetools inspect --raw "$(uv run python scripts/image_inputs.py released | cut -d: -f1):{{tag}}" | uv run python scripts/bump_baseline.py {{tag}}

# Offline: after a Dependabot base bump (which rewrites only the FROM line), sets the base.name and
# base.digest labels to the FROM line in place; a second run changes nothing.
sync-base-labels:
    uv run python scripts/image_inputs.py sync-labels

audit:
    uv run pip-audit

# Python dev tooling only; the image's own components are recorded in dist/THIRD_PARTY_NOTICES.json.
license-check:
    uv run pip-licenses --fail-on "GPL-2.0-only;GPL-3.0-only;AGPL-3.0-only"

secret-scan:
    gitleaks git --redact --no-banner
    gitleaks dir . --redact --no-banner

# The release evidence (inputs record, notices, SBOM, SHA256SUMS) without building or publishing.
build:
    uv run python scripts/image_inputs.py release

# Builds the image locally (never pushed) and smoke-tests it on a disposable container.
image:
    IMAGE={{image_tag}} bash scripts/smoke-image.sh

# CI's install step: the image is this repository's built artifact, so installing it is building and smoking it, once.
# `collation-proof` then reuses that image; CI's image-command stays empty.
install-check: image

# Opens a data directory initialised under the pinned base with the locally built image and proves
# text ordering and amcheck are unchanged. Needs Docker and `just image` first; disposable. The first run
# starts from the newest published release, the second from the last one with pgvector 0.8, so the
# extension update from 0.8 stays proven after a release ships the new pgvector.
collation-proof:
    IMAGE={{image_tag}} bash scripts/collation-proof.sh
    IMAGE={{image_tag}} BASELINE_IMAGE="$(uv run python scripts/image_inputs.py released-pgvector-0.8)" REQUIRE_PGVECTOR_CHANGE=1 COLLATION_PROOF_DIR=dist/collation-proof-pgvector-0.8 bash scripts/collation-proof.sh

release-dry-run: check build
    cd dist && sha256sum --check SHA256SUMS 2>/dev/null || shasum -a 256 --check SHA256SUMS
