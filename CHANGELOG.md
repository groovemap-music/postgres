# Changelog

## Unreleased

- `SECURITY.md` says where to report a vulnerability (this repository's private advisory form, with
  an acknowledgement within a few days), which lines are supported (`v19.x.y` from `main`, `v18.x.y`
  from `release/18`) and how a base-image or pgvector fix reaches a release: Dependabot's Monday base
  bumps, the weekly `base-current` and `pgvector-current` jobs, and the README's 14-day base-rebuild
  window. It says CI does not scan the built image yet, and marks the v18 support period and the
  pgvector fix target for the owner to fill in. Before, nothing said where to report a
  vulnerability. `tests/test_security_policy.py` holds it to the README, `dependabot.yml` and
  `ci.yml`, and fails once a workflow gains an image scan the policy doesn't describe.

- `just bump-postgres <MAJOR.MINOR>` carries a base's new PostgreSQL minor into the version
  metadata: it sets `pyproject.toml`, `uv.lock` and the README's tag to `<MAJOR.MINOR>.0`, adds a
  CHANGELOG entry naming the base digest, and checks the result; it refuses a new major or an older
  minor. `just image` still fails while `SHOW server_version` differs from the version (the
  tripwire stays), and its message now names the recipe and the exact version to pass. Before, each
  Dependabot base bump to a new minor stayed red until someone made the edit by hand. The README's
  "A Dependabot bump to a new PostgreSQL minor" is the named step.

- The README's "Using it" now shows how to get and run the image: `docker pull` of the current tag,
  a `docker run` and a Compose service with the two `-c` settings, and the `gh attestation verify`
  that checks the published attestation (signed by automation's reusable release workflow, so
  `--signer-workflow` is named). Before, the tag appeared only here. `just lint` refuses a README
  whose tag is not `v` + the `pyproject.toml` version or is older than the newest git tag of its
  major (`scripts/readme_usage.py`), so a release cannot leave it stale.

- Base bumped to postgres:19-alpine@sha256:13bce259ad07db8cc889c7b393bcaef807dd1a3d0d858dfcbbd22d42ac12f357
  (PostgreSQL 19.0 on Alpine 3.25, built 2026-12-16), from cac45fb483caee3668946088a1c0532db89d5285c28dbfeac889b4068296e06f
  (Alpine 3.24, 2026-11-20), which v19.0.0 to v19.0.2 ship. Upstream had rebuilt the tag twice since: on
  2026-12-08 (Alpine 3.25) and on 2026-12-16 (docker-library/postgres 5f4fd26: the entrypoint's
  temporary init server no longer archives WAL). pgvector v0.8.7 unchanged, now built with clang-22,
  the base's JIT toolchain on Alpine 3.25.
- A weekly `base-current` CI job (`just base-current`) fails while the Dockerfile pins anything but
  the build `postgres:19-alpine` points to now. The README states how long a base rebuild may wait:
  at most 14 days from upstream's build to a published release.

- The release now starts the images it publishes. A `smoke` job in `release.yml` runs
  `scripts/smoke-image.sh` on native `ubuntu-24.04` and `ubuntu-24.04-arm` runners against each
  published platform image by digest, and fails the release if pgvector, pg_stat_statements or the
  musl collation does not work. Before, no automation ran an arm64 image, and the published images
  (a fresh compile at tag time) were never started. `just lint` now refuses a release whose smoke
  job drops a published platform.

## v19.0.2

### Release notes

- This release republishes the v19.0.1 image index, `ghcr.io/groovemap-music/postgres`, now with its
  GitHub attestation. v19.0.1 published a correct index but its attestation step failed, so it could
  not be attested. The index is built from the same base digest and pgvector v0.8.7 as v19.0.1.
  Pin the v19.0.2 index digest.

## v19.0.1

### Release notes

- This release publishes `ghcr.io/groovemap-music/postgres` as a multi-platform index with
  `linux/amd64` and `linux/arm64`, each built on a native runner, so arm64 hosts pull a native image.
  Pin the index digest. The base digest and pgvector v0.8.7 are unchanged.

## v19.0.0

- PostgreSQL 19: base moved to postgres:19-alpine@sha256:cac45fb483caee3668946088a1c0532db89d5285c28dbfeac889b4068296e06f
  (PostgreSQL 19.0, Alpine 3.24), from postgres:18-alpine. pgvector v0.8.7 unchanged (its CI covers
  PostgreSQL 19), still built with the base's clang-21. The unreleased 18.7.0 base bump is superseded.
- A major move: an existing data directory needs `pg_upgrade`, not an image swap. The collation proof
  now carries a PostgreSQL 18 directory over with pg_upgrade (copy mode, on Alpine with the old
  image's binaries) and checks text order, amcheck and, from the released v18.6.1 image, pgvector rows
  and HNSW results: all unchanged, so no REINDEX is needed.

## v18.6.1

- Base image bumped to postgres:18-alpine@sha256:123b17998ccaf47e53b502e8c6a1e79afd8f579c6f3eec83c563da026f957395
  (Alpine 3.24.4; still PostgreSQL 18.6), from 77f585114c32fbca283dc835b0596f4e52b51b4c6662d7810b2f4084f60a1873
  (Alpine 3.24.2). pgvector v0.8.7 unchanged. The collation proof ran against the previous base: indexes built
  under 77f5851 read identically under the new image and amcheck is clean, so an existing data directory needs
  no REINDEX. The collation proof now always baselines on the base main pins (27b1c26).

## v18.6.0

- First release: the official postgres:18-alpine (PostgreSQL 18.6, Alpine 3.24,
  sha256:77f585114c32fbca283dc835b0596f4e52b51b4c6662d7810b2f4084f60a1873) plus pgvector v0.8.7
  (f37c13f68b57d2c3472b2214fbcff699d6d34876), built from source with the base's clang-21 toolchain.
