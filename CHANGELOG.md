# Changelog

## Unreleased

- `v18.x.y` is supported until 2027-03-31; the README's "Release lines" says so. Until then `main`'s weekly
  CI run also checks this branch's pgvector pin against the newest pgvector 0.8 release.
- The Dockerfile check is the allowlist `main` has: one instruction sequence, exactly the pgvector build's
  eight `RUN` steps, `LABEL`s with known keys, and the pins read by the same parser. Before, an added `wget`,
  `ENV` or `ENTRYPOINT`, a second name on an `ARG`, or a second, lower-case `ARG PGVECTOR_COMMIT` passed
  `just check`. Parser directives other than the pinned `# syntax=`, hidden line separators and Unicode
  spaces (such as U+00A0), and carriage returns in the file on disk, are refused, because BuildKit and the check could read them differently.
- `just check` refuses an `io.groovemap.pgvector.version` or `io.groovemap.pgvector.commit` label that does
  not take its value from `PGVECTOR_VERSION` or `PGVECTOR_COMMIT`.
- The policy gates (`image_inputs.py`, `release_smoke.py`) no longer use Python `assert`, so `python -O` or
  `PYTHONOPTIMIZE=1` cannot turn them off, and a refusal prints `error: <reason>` and exits 1 instead of a
  traceback. A test refuses a new `assert` in `scripts/`.

## v18.7.1

**Before you upgrade** (existing v18.7.0 databases; a new database needs nothing). PostgreSQL stays
18.7 and pgvector stays 0.8.7, so there is no `pg_upgrade` and no `ALTER EXTENSION vector UPDATE`. In
this order:

1. Back up first (`pg_dumpall`, or a copy of the stopped data directory).
2. Pin the v18.7.1 index digest, not the tag, swap the image and restart the container. The data
   directory is read as it is: the base is still Alpine (musl) with the libc `en_US.UTF-8` collation.
3. No `REINDEX` is needed. CI's collation proof passed for each of the two base bumps (0115267 to
   160c9d7, 160c9d7 to 8b91ad9): text order unchanged and amcheck clean.

**Going back:** pin the v18.7.0 index digest again and restart. Nothing in this release changes the
data directory or the extension version, so the older image reads it unchanged. If something did go
wrong, restore the backup from step 1 under v18.7.0.

- Base bumped twice since v18.7.0, to postgres:18-alpine@sha256:8b91ad9fee480dd9c050dd82285299bd6922db2a7cf19afb00fdb936ec561ce5
  (from 0115267ab5a5, through 160c9d7): the v18 line was outside the 14-day base window the README
  promises, because v18.7.0 (2026-11-30) was still the newest release while these two merged. pgvector
  v0.8.7 is unchanged.
- The release now starts the image it publishes. `release.yml` gains a `smoke` job that downloads the
  published image and the base it was built on, and runs `scripts/smoke-image.sh` against the exact
  digest on a native runner; a failure fails the release. It can also be run by hand on a published tag
  (`workflow_dispatch`, read-only: it builds and publishes nothing). `just lint` refuses a `release.yml`
  that weakens it (`scripts/release_smoke.py`). This line publishes `linux/amd64`, as v18.7.0 did.
- `scripts/smoke-image.sh` is the stronger script `main` has: it waits for the server over TCP and fails
  on a timeout (the init-time server answers only on the unix socket), asserts the installed pgvector
  version, that an HNSW index is used and returns the same rows as an exact scan (for `vector` and
  `halfvec`), that `pg_stat_statements` records ordinary statements, that the image is the pinned base
  plus exactly one layer with the base's config, and that no `.pgvector-build-deps` package is left (the
  old check named `clang-21`, but the build installs `clang22`). It never downloads an image itself
  unless it builds one; the release downloads them in named steps.
- Not backported: the once-per-run CI build, the weekly currency jobs and the base labels. Their
  absence is a gap on this line, not a decision.

## v18.7.0

- PostgreSQL 18.7: base bumped to
  postgres:18-alpine@sha256:0115267ab5a509022df9319c77be365cef335adb71556c75f60f5360ee247e71
  (Alpine 3.24.4), from 123b17998ccaf47e53b502e8c6a1e79afd8f579c6f3eec83c563da026f957395
  (PostgreSQL 18.6, Alpine 3.24.4). pgvector v0.8.7 unchanged. The collation proof ran against the
  released v18.6.1 image: indexes built under it read identically under the new image and amcheck is
  clean, so collation needs no REINDEX.
- First release cut from the `release/18` maintenance line. `main` has moved to PostgreSQL 19 (v19
  releases); this line keeps base updates coming for PostgreSQL 18. Its collation proof baselines on
  `origin/release/18`, and CI runs on this branch.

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
