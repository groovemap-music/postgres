# Changelog

## Unreleased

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
