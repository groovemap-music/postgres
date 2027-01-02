# Changelog

## Unreleased

### Added

- The weekly `Pinned pgvector is the newest release` job also checks the pgvector pin on `release/18`,
  which it fetches, against the newest pgvector 0.8 release. Before, it compared `main`'s pin only, so a
  pgvector fix for `v18.x.y` would have gone unnoticed although `SECURITY.md` promises it within 14 days.
  A branch or pin that cannot be read fails the job. After 2027-03-31, when v18 support ends, the step says
  so and compares nothing. `just release-18-pgvector-current` runs it locally.

- `just bump-baseline vX.Y.Z` pins a published release in `baseline/Dockerfile` by the index digest the
  registry serves and names it in the README's commands. It downloads no image and refuses a tag without one.
- `just collation-proof` runs a second time from v19.0.3, the last release with pgvector 0.8.7
  (`baseline/pgvector-0.8/Dockerfile`), and fails if that run updates nothing.

### Changed

- The README starts with using the image and says that only exact `vX.Y.Z` tags exist. The pin rules, the
  development checks and the release steps moved to `docs/pins.md`, `docs/development.md` and `docs/releasing.md`.
- The collation proof's baseline is v19.0.5. Dependabot checks it every weekday instead of every Monday.

### Fixed

- The README's commands name a published release, the one `baseline/Dockerfile` pins. Before, preparing a release
  rewrote them to a version that did not exist yet and called it current. `just check` refuses a README that
  differs from the baseline, and a new version while the baseline is behind the last published release;
  `just bump-postgres` no longer edits the README.
- `just check` refuses an `io.groovemap.pgvector.version` or `io.groovemap.pgvector.commit` label that
  does not take its value from `PGVECTOR_VERSION` or `PGVECTOR_COMMIT`, and the smoke test holds the built
  image's two labels to the pins. Before, a written-out label could name another pgvector commit than the
  one the image was built from.
- `SECURITY.md` states the two dates it left blank: `v18.x.y` is supported until 2027-03-31 (the README's
  "Release lines" says so too), and a release follows a pgvector security release within 14 days,
  counted from the pgvector release that fixes the vulnerability.
- The Dockerfile check now accepts exactly the pgvector build's eight `RUN` steps instead of refusing a list of
  bad ones. Before, a `wget` inside a `test`, a single `&`, a second `git clone`, a setuid `install` and a
  redirect into `/docker-entrypoint-initdb.d` all passed `just check`. Any other command, separator,
  redirect, substitution or changed argument is refused, and the error names the Dockerfile line and the step.
- The same check now holds the whole Dockerfile to one instruction sequence (`FROM`, `ARG PGVECTOR_VERSION=`,
  `ARG PGVECTOR_COMMIT=`, the `RUN`, the bare `ARG`s `BUILD_DATE`, `VCS_REF` and `VERSION`, then `LABEL`s with
  known keys) and reads the pins with the same parser the `RUN` check uses. Before, a second name on an `ARG`
  (`ARG VERSION=1 MAKEFLAGS=--eval=...`) reached the build's environment, and a lower-case, indented or
  repeated `ARG PGVECTOR_COMMIT` built one commit while the release evidence recorded another. A
  `# escape=` line, any parser directive but the pinned `# syntax=`, carriage returns and other hidden line
  separators are refused, because BuildKit and the check could read them differently. The check now also
  refuses Unicode spaces (such as U+00A0): a backslash followed by one continued the line for the check but
  not for BuildKit. Carriage returns are now also refused in the file on disk: it was read with line endings
  translated, so a `RUN` step behind `# note<CR>` was a comment to BuildKit and a step to the check.
- The policy gates (`image_inputs.py`, `release_smoke.py`, `readme_usage.py`, `changelog_check.py`,
  `bump_postgres.py`) no longer use Python `assert`, so `python -O` or `PYTHONOPTIMIZE=1` cannot turn them
  off, and a refusal prints `error: <reason>` and exits 1 instead of a traceback. A test refuses a new
  `assert` in `scripts/`.

## v19.0.5

v19.0.4 was never published, so this is the first release with pgvector 1.0.0. Its Changed, Fixed and
Added entries are under v19.0.4 below.

**Before you upgrade** (existing databases; a new database needs nothing). This release ships pgvector
1.0.0; v19.0.3 shipped 0.8.7 (v19.0.4 was never published). In this order:

1. Back up first (`pg_dumpall`, or a copy of the stopped data directory). The extension update has no
   downgrade script; going back means restoring that backup under v19.0.3.
2. Pin the v19.0.5 index digest, not the tag, and swap the image. PostgreSQL stays 19.0, so there is no
   `pg_upgrade`. Before the next step, the existing vectors and HNSW indexes still work: the collation
   proof checks that the old index is still chosen for a nearest-neighbour query under the new image
   (the query plan; it runs the answers after the update).
3. In every database that has the extension, run `ALTER EXTENSION vector UPDATE;`. List the databases
   with `SELECT datname FROM pg_database WHERE datallowconn;` and connect to each. `template1` counts if
   it has the extension, or new databases are created with the old version.
4. In each, check `SELECT extversion FROM pg_extension WHERE extname = 'vector';` says `1.0.0`. No
   `REINDEX` is needed: the update script only adds `vector_dims(sparsevec)` and pgvector's notes name
   no index format change. The proof confirms it on an index v19.0.2 built: same ten nearest neighbours
   after the update, the index valid, and a new row taking.

**What behaves differently** (only for queries that order by distance):

- HNSW iterative index scans are on by default, which can slow queries with a distance filter; rewrite
  them (materialized CTE, filter outside) or run `ALTER DATABASE dbname SET hnsw.iterative_scan = off;`.
- The IVFFlat default `probes` is now `sqrt(lists)`; `ALTER DATABASE dbname SET ivfflat.probes = 1;`
  restores the old value.
- pgvector 1.0.0 dropped PostgreSQL 13 and 14; this image is PostgreSQL 19 (and v18.x.y stays on 0.8.7).

See the README's "Upgrading pgvector".

### Fixed

- pgvector 1.0.0 did not compile on `linux/arm64`, which failed the v19.0.4 release before anything was
  published: `src/halfvec.h:84: 'FLT16_MAX' undeclared`. musl's `float.h` does not define it (pgvector
  issue 1087; upstream fixed it after 1.0.0 in commit `59989d2a`, unreleased). The build now passes
  `PG_CPPFLAGS="-DFLT16_MAX=__FLT16_MAX__"`, the compiler's own constant, which reaches both the gcc
  objects and the clang bitcode. `PG_CFLAGS` is not used: it would replace pgvector's own flags. Drop
  it when a pinned pgvector release carries the fix: `just lint` demands it for v1.0.0 and refuses it for any
  other version.

### Added

- CI builds the image and runs the smoke test on a native `linux/arm64` runner (the `arm64-image` job)
  on every pull request and push. It built `linux/amd64` only, so the arm64 failure surfaced at
  release. `just lint` refuses a `ci.yml` without that job.
- The smoke test checks halfvec, the type that failed to build: three thousand generated rows, an HNSW
  index the plan must use, the same nearest rows as an exact scan, 65504 accepted and 70000 refused.

## v19.0.4

**Never published.** The release run failed building `linux/arm64` (pgvector 1.0.0 needs `FLT16_MAX`,
which musl lacks: see v19.0.5 above), so this tag has no image and no index. Its upgrade notes moved to
v19.0.5, the first release anyone can pull; the entries below are what it changed.

### Changed

- pgvector v0.8.7 to v1.0.0 (commit `5ffa949c`), and the `# syntax=` frontend pin to
  `docker/dockerfile:1` digest `572cebbc`. Both were the weekly `pgvector-current` and
  `syntax-current` CI failures. The collation proof's vector leg (seed under v19.0.2's 0.8.7, update,
  compare answers) now also checks the old index is used and valid after the update and takes a new
  row.

### Fixed

- `scripts/smoke-image.sh` pulled the base image it compares with anonymously and silently, so a Docker
  Hub rate limit failed a release for a reason that was not the image, and the README said it downloaded
  nothing. With `SKIP_BUILD=1` it now downloads nothing and fails naming `docker pull <base>` when the
  base is missing. When it builds it downloads the base first, only if absent (BuildKit does not add the
  base to the image list), and fails saying nothing was built or tested if it cannot. The release's smoke
  job downloads the base in its own step with a clear error, and `just lint` refuses a `release.yml`
  without that step.
- The smoke test's leftover-toolchain check looked for `clang-21` while the image builds with
  `clang22`. It now fails if the `.pgvector-build-deps` apk package that holds every build tool is still
  installed, whatever compiler the Dockerfile names.
- The collation proof's check that the old HNSW index is valid and ready after the update always failed
  with "division by zero", on a healthy index too: PostgreSQL folds a constant `1 / 0` while planning.
  It is a `DO` block that raises a clear error now.
- Record: `v19.0.3` was published without its smoke test, and was smoke-tested afterwards by hand. The
  `Publish image` run 51891964726 (`workflow_dispatch` on `main`, 2026-12-26, tag `v19.0.3`) passed on
  both platforms: <https://github.com/groovemap-music/postgres/actions/runs/51891964726>; `linux/amd64`
  `sha256:8243cb1f0624d277775bbc10b72e6c37db28e1f453901c84d8dda5921821a38e`, `linux/arm64`
  `sha256:e72cf91ab0c7fa8357f442351c9ecb0675f9d4f7543261819067d7a6e3c6744b`.
- The release's smoke job now downloads the exact per-platform image digest before it runs
  `scripts/smoke-image.sh`, and fails with a clear message if the download fails. Since the
  smoke script began refusing an image that is not present locally (v19.0.3's run), both smoke jobs
  failed before testing anything, so v19.0.3 was published without a smoke test. `SKIP_BUILD=1`
  still never downloads or builds an image on a developer's machine. `just lint` refuses a
  `release.yml` whose smoke job does not download the image first.

### Added

- The `Publish image` workflow can be run by hand from `main` with a `tag` input (`vX.Y.Z`,
  validated, never interpolated into a shell command) to smoke-test an already published tag on both
  native platforms. It builds, publishes, attests and moves nothing, with read-only permissions, and
  runs the tag's own smoke script, Dockerfile and `pyproject.toml`, so the tag is tested against the
  base it was built on.

## v19.0.3

- Operators: this release ships a new base build. `postgres:19-alpine` is pinned to digest `6b82e2d3`
  (PostgreSQL 19.0, the same PostgreSQL release as v19.0.2, which used `cac45fb4`), and the image's
  `org.opencontainers.image.base.digest` label names it. PostgreSQL's version does not change, so no
  `pg_upgrade` or data migration is needed. The image's `org.opencontainers.image.licenses` label is
  now `MIT`; v19.0.2 said `MIT AND PostgreSQL`. Pin the v19.0.3 index digest, not the tag.

### Added

- The collation proof now tests a pgvector bump against existing vector data. Its baseline is the
  last released GrooveMap image, pinned by index digest in `baseline/Dockerfile` (Dependabot's
  `/baseline` entry moves it once a release is published; `just lint` refuses a floating tag), and
  its vector leg runs whenever the baseline ships pgvector, on the same major as on a new one: it
  seeds rows and an HNSW index under the baseline, opens the data under the new image, checks the
  index is used, runs `ALTER EXTENSION vector UPDATE`, checks the version reached the image's, and
  compares the nearest-neighbour answers. pgvector's upgrade notes ask for no `REINDEX` (checked for
  0.8.7 to 1.0). Before, the leg ran only across a major move with a hand-set `BASELINE_IMAGE`, so
  CI (whose baseline was the base without pgvector) never ran it. `tests/test_collation_proof.py`
  runs the script against a fake `docker` and fails on the old script. `COLLATION_BASELINE_REF` and
  `image_inputs.py baseline` are gone.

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
- A weekly `base-current` CI job (`just base-current`) fails while the Dockerfile pins anything but
  the build `postgres:19-alpine` points to now. The README states how long a base rebuild may wait:
  at most 14 days from upstream's build to a published release.
- Weekly `pgvector-current` and `syntax-current` CI jobs (`just pgvector-current`,
  `just syntax-current`) fail while pgvector has a newer release than the Dockerfile pins, its pinned
  tag no longer points at the pinned commit, or the `# syntax=` line is not the build
  `docker/dockerfile:1` points to now. Dependabot reads neither. `just lint` refuses a `ci.yml`
  without them.
- The release now starts the images it publishes. A `smoke` job in `release.yml` runs
  `scripts/smoke-image.sh` on native `ubuntu-24.04` and `ubuntu-24.04-arm` runners against each
  published platform image by digest, and fails the release if pgvector, pg_stat_statements or the
  musl collation does not work. Before, no automation ran an arm64 image, and the published images
  (a fresh compile at tag time) were never started. `just lint` now refuses a release whose smoke
  job drops a published platform.
- `just hygiene` runs the publication-hygiene script at the revision `reusable-ci.yml` is pinned to;
  `just setup` fetches it once per clone and `just check` runs it offline.
- `just check` now refuses a CHANGELOG.md that is out of step with the git tags
  (`scripts/changelog_check.py`): a `vX.Y.Z` tag reachable from `main` or `release/*` with no entry,
  an empty Unreleased section while shipped files have changed since the last release tag, a release
  called unreleased when its tag exists, or a sub-heading other than Added, Changed or Fixed.

### Changed

- Base bumped to postgres:19-alpine@sha256:6b82e2d3451fb17269ec8993e3aaad8e02f8d729c8c207a0a3cb83a3e938b6b8
  (PostgreSQL 19.0), from cac45fb483caee3668946088a1c0532db89d5285c28dbfeac889b4068296e06f (Alpine 3.24,
  2026-11-20), which v19.0.0 to v19.0.2 ship. pgvector v0.8.7 unchanged, now built with clang-22 and
  llvm-22, the base's own JIT toolchain, as the Dockerfile's pgvector build names them.
- The reusable CI and release workflows move from automation 9c0473a (CI) and d55ef78 (release) to
  automation v0.1.0 (8e00573c), the same commit for both.
- The collation proof's glibc control image is pinned by digest in `control/Dockerfile`, and
  Dependabot bumps it on `main` with the base. Before, it was the mutable tag `postgres:<major>`.
  `CONTROL_IMAGE` still overrides it. `release/18` floats its control until a backport adds the file.

### Fixed

- CI builds and smoke-tests the image once per run, not three times: `install-command` (`just
  install-check`) is the one build and smoke, `integration-command` is now `just collation-proof`
  alone and reuses that image, and `image-command` is dropped (the reusable workflow runs its steps
  in one job, and the image step runs last). `just collation-proof` and a `SKIP_BUILD=1` smoke fail
  naming `just image` when the image is not present locally. `tests/test_ci_builds_once.py` fails
  if any CI step set builds the image more than once. Before, every run built it three times.
- The Dockerfile pin policy refuses what it used to miss: instructions other than `FROM`, `ARG`, `RUN`
  and `LABEL` in any letter case, and a `RUN` that does more than the build's own commands.
  `scripts/smoke-image.sh` also checks that the built image is the pinned base plus exactly one layer,
  with the base's config apart from its labels.
- `scripts/smoke-image.sh` waits for the server over TCP, which only the final server answers (the
  entrypoint's temporary init server also answered on the unix socket), and fails with the container
  logs on timeout instead of carrying on. It asserts the installed pgvector version equals the
  Dockerfile's, that the HNSW index returns the same top 5 as an exact scan on tie-free data, and that
  pg_stat_statements records an ordinary statement.
- NOTICE names the PostgreSQL 19 base image, not 18, and `just check` fails when NOTICE and the
  Dockerfile disagree.
- Every image reference in the scripts, the Justfile and the workflows must carry a `@sha256`
  digest, except the documented local build; `just lint` refuses an unpinned one.
- The image records its base and states one license. It now carries
  `org.opencontainers.image.base.name` and `org.opencontainers.image.base.digest` (the `FROM` line's
  reference and digest), and `just check` fails when they disagree with the `FROM` line. Dependabot
  rewrites only that line, so the failure names the fix, `just sync-base-labels`, which rewrites both
  labels from it in place (a second run changes nothing); `just bump-postgres` does the same. Its `org.opencontainers.image.licenses` label is `MIT`, this
  project's license, as `dist/sbom.json` and `dist/THIRD_PARTY_NOTICES.json` already said (it read
  `MIT AND PostgreSQL`); all three now come from `pyproject.toml`'s license and `just check` holds the
  label to it. `just image` passes the commit and its commit time, so a local build's `created` and
  `revision` labels are no longer empty, and it fails when the built image's labels are wrong.
- `just lint`'s image-pin check and the tests read the `Justfile` by the name git tracks. They opened
  `justfile`, which exists only on a case-insensitive disk such as macOS's, so on Linux CI they would
  fail with a missing file.
- CHANGELOG.md called the 18.7.0 base bump unreleased although v18.7.0 shipped from `release/18`; it
  now has that entry, and v19.0.1 and v19.0.2 no longer use a "Release notes" heading the other
  entries lack.

## v19.0.2

- This release republishes the v19.0.1 image index, `ghcr.io/groovemap-music/postgres`, now with its
  GitHub attestation. v19.0.1 published a correct index but its attestation step failed, so it could
  not be attested. The index is built from the same base digest and pgvector v0.8.7 as v19.0.1.
  Pin the v19.0.2 index digest.

## v19.0.1

- This release publishes `ghcr.io/groovemap-music/postgres` as a multi-platform index with
  `linux/amd64` and `linux/arm64`, each built on a native runner, so arm64 hosts pull a native image.
  Pin the index digest. The base digest and pgvector v0.8.7 are unchanged.

## v19.0.0

- PostgreSQL 19: base moved to postgres:19-alpine@sha256:cac45fb483caee3668946088a1c0532db89d5285c28dbfeac889b4068296e06f
  (PostgreSQL 19.0, Alpine 3.24), from postgres:18-alpine. pgvector v0.8.7 unchanged (its CI covers
  PostgreSQL 19), still built with the base's clang-21. The PostgreSQL 18.7 base bump is not in this release: it
  shipped from `release/18` as v18.7.0, below.
- A major move: an existing data directory needs `pg_upgrade`, not an image swap. The collation proof
  now carries a PostgreSQL 18 directory over with pg_upgrade (copy mode, on Alpine with the old
  image's binaries) and checks text order, amcheck and, from the released v18.6.1 image, pgvector rows
  and HNSW results: all unchanged, so no REINDEX is needed.

## v18.7.1

Cut from `release/18`, not from `main` (PostgreSQL 19). Recorded here so `main`'s changelog check, which
requires an entry for every release tag, stays green. The full entry is on `release/18`.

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
- `scripts/smoke-image.sh` is the stronger script this branch has: it waits for the server over TCP and fails
  on a timeout (the init-time server answers only on the unix socket), asserts the installed pgvector
  version, that an HNSW index is used and returns the same rows as an exact scan (for `vector` and
  `halfvec`), that `pg_stat_statements` records ordinary statements, that the image is the pinned base
  plus exactly one layer with the base's config, and that no `.pgvector-build-deps` package is left (the
  old check named `clang-21`, but the build installs `clang22`). It never downloads an image itself
  unless it builds one; the release downloads them in named steps.
- Not backported: the once-per-run CI build, the weekly currency jobs and the base labels. Their
  absence is a gap on this line, not a decision.

## v18.7.0

Cut on 2026-11-30 from `release/18`, not from `main` (which had moved to PostgreSQL 19 and released
v19.0.0 the same day). It is the first release of the PostgreSQL 18 maintenance line.

- PostgreSQL 18.7: base bumped to
  postgres:18-alpine@sha256:0115267ab5a509022df9319c77be365cef335adb71556c75f60f5360ee247e71
  (Alpine 3.24.4), from 123b17998ccaf47e53b502e8c6a1e79afd8f579c6f3eec83c563da026f957395
  (PostgreSQL 18.6, Alpine 3.24.4). pgvector v0.8.7 unchanged. The collation proof ran against the
  released v18.6.1 image: indexes built under it read identically under the new image and amcheck is
  clean, so collation needs no REINDEX.
- `release/18` is the PostgreSQL 18 maintenance line: its collation proof baselines on
  `origin/release/18`, CI runs on that branch, and the base check keeps it on PostgreSQL 18. The
  README gained "Release lines", which says which branch releases which major.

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
