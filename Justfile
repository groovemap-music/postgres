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
check: format-check lint typecheck test pin-floor (hygiene "--base" "origin/release/18")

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

install-check: image

# Opens a data directory initialised under the pinned base with the locally built image and proves
# text ordering and amcheck are unchanged. Needs Docker and `just image` first; disposable.
collation-proof:
    IMAGE={{image_tag}} bash scripts/collation-proof.sh

release-dry-run: check build
    cd dist && sha256sum --check SHA256SUMS 2>/dev/null || shasum -a 256 --check SHA256SUMS
