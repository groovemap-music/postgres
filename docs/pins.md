# What is pinned, and how a pin moves

The README's [What is pinned](../README.md#what-is-pinned) is the short form of this page.

## What the Dockerfile pins

The Dockerfile is the lock file:

- the base, `postgres:19-alpine`, by manifest digest. It matches the digest deployment reviews for
  its `postgres` service. Dependabot bumps the digest within the major (see
  [How long a base rebuild may wait](#how-long-a-base-rebuild-may-wait)); a new major is a deliberate migration.
- pgvector, by release tag, checked against that tag's commit during the build. A moved tag fails
  the build. No Dependabot ecosystem reads these two `ARG` lines; the weekly CI run checks them (see
  [Pins Dependabot cannot see](#pins-dependabot-cannot-see)).
- the BuildKit frontend, `docker/dockerfile:1`, by digest on the `# syntax=` line. Dependabot's
  docker ecosystem reads `FROM` lines only, so the weekly CI run checks this one too.

The image's labels record its base: `org.opencontainers.image.base.name` is the `FROM` line's
reference (`docker.io/library/postgres:19-alpine`) and `org.opencontainers.image.base.digest` its
digest. Dependabot rewrites only the `FROM` line, so `just check` fails on its pull request until
both labels match it again, and names the fix: `just sync-base-labels` (offline) rewrites them from
the `FROM` line in place, and a second run changes nothing. `org.opencontainers.image.licenses` is this
project's own license, MIT (`LICENSE`, `pyproject.toml`), and `dist/sbom.json` and
`dist/THIRD_PARTY_NOTICES.json` state the same; PostgreSQL's and pgvector's PostgreSQL License are on
their own components there and in `NOTICE`, and the base's Alpine packages are in BuildKit's SBOM.
`just image` passes the commit and its commit time, as the release does, so a local build has no
empty `created` or `revision` label, and it fails if the built image's labels are wrong.

`just check` refuses a Dockerfile that drops any of these pins, leaves the base, adds a second build stage
or RUN layer, uses any instruction but `FROM`, `ARG`, `RUN` and `LABEL` (in any case), or lets the one RUN
differ from the pgvector build: each of its eight steps is written out in `image_inputs.py`, in order and to
the character, so any other command, separator, redirect or substitution is refused, and the error names the
Dockerfile line and the step. The rest of the file is held to one sequence too (the two pin `ARG`s once each
before the RUN, then three bare `ARG`s, then `LABEL`s with known keys), with no parser directive but the
pinned `# syntax=`.

The check cannot see what the base's digest is under its tag (the weekly CI run compares it)
or what the build does to the filesystem; `just image` does, by checking that the built image is
the pinned base plus exactly one layer, with the base's config apart from its labels.

The base's PostgreSQL release is in the version: `v19.0.0` is PostgreSQL 19.0, and
the last number is this repository's own revision for that release (a base digest or pgvector bump).

## How long a base rebuild may wait

Upstream rebuilds `postgres:19-alpine` in place, under the same tag, when Alpine or docker-library's
packaging changes: PostgreSQL 19.0 was rebuilt on 2026-12-08 (Alpine 3.25) and again on 2026-12-16.
A rebuild waits **at most 14 days** from upstream's build to a published release of this image:

1. Dependabot proposes the digest bump on its weekly Monday run, so within 7 days.
2. Within 7 days after that, the bump gets its base labels (`just sync-base-labels`, committed to
   Dependabot's branch), is merged, proved with `just image` and `just collation-proof`
   (CI's install and integration steps run them: the image is built and smoked once, then reused), and released as the next `v19.x.y` revision.

The weekly scheduled CI run also runs the `base-current` job (`just base-current` locally, read-only
network). It reads the index `postgres:19-alpine` points to from the registry and fails while the
Dockerfile pins any other build, naming both digests and how long ago upstream built the missing
one. A red `base-current` means a rebuild is waiting: merge the open Dependabot bump, or bump the
digest by hand, then release it. It compares with the newest build, so a second rebuild keeps it red
rather than starting the wait again. It checks main's pin; cutting the release is still the
operator's step. `just lint` refuses a `ci.yml` without it. `release/18` keeps the same window for
`postgres:18-alpine` through its own Dependabot entry; `base-current` covers `main` only.

## A Dependabot bump to a new PostgreSQL minor

When upstream's `postgres:19-alpine` moves to a new minor (19.0 to 19.1, often a security release),
Dependabot's pull request changes only the base digest. Its CI goes red on purpose: `just image`
checks that `SHOW server_version` is the MAJOR.MINOR in `pyproject.toml`'s version, and fails with
`run: just bump-postgres 19.1` naming the version the image runs. The named step is:

1. Check out the Dependabot branch and run `just bump-postgres <MAJOR.MINOR>` with the version CI
   printed (offline). It sets the version to `<MAJOR.MINOR>.0` in `pyproject.toml`, in `uv.lock`'s
   entry for this project, adds a `CHANGELOG.md` Unreleased entry naming
   the base digest, and sets the Dockerfile's two `org.opencontainers.image.base.*` labels to the
   new `FROM` line (what `just sync-base-labels` does). Then it checks the lock
   (`uv lock --check --offline`). It leaves the README alone, which names a release that is already
   published (see [The release the README names](releasing.md#the-release-the-readme-names)), and refuses
   to run while the README or `baseline/Dockerfile` is behind, naming `just bump-baseline`.
2. Commit the change to the same pull request and push. `just image` (CI's install step) passes once the version matches.
3. Release it as `v<MAJOR.MINOR>.0` (tagging needs operator approval).

The recipe refuses a new major (a `pg_upgrade` migration, not a bump), a minor no newer than the current
one, and a Dockerfile whose base is another major. A digest bump that stays on the same minor needs only
`just sync-base-labels`, committed to Dependabot's branch; it is released as the next revision. `release/18`
has no recipe until it is ported there, so on that branch make the same edits by hand.

## Pins Dependabot cannot see

pgvector is fetched with `git clone`, and the `# syntax=` frontend is a parser directive, so neither
reaches a Dependabot ecosystem. The weekly scheduled CI run checks both, read-only:

- `pgvector-current` (`just pgvector-current` locally) runs an anonymous
  `git ls-remote --tags https://github.com/pgvector/pgvector.git`. It fails while a `vX.Y.Z` release
  newer than `PGVECTOR_VERSION` exists, naming that tag and its commit (pre-release tags such as
  `-rc1` don't count), and while `PGVECTOR_VERSION`'s tag is gone or no longer resolves to
  `PGVECTOR_COMMIT` (for an annotated tag, the commit its `^{}` line names). A red
  `pgvector-current` means a pgvector bump is waiting: set both `ARG`s, run `just image` and
  `just collation-proof`, and release it as the next revision.
- The same job then checks `release/18`'s pin (`just release-18-pgvector-current` locally), because
  GitHub runs schedules from `main` only. It fetches that branch and compares its pin with the newest
  pgvector 0.8 release only: v18 stays on 0.8, since a database updated to 1.0 cannot be downgraded. It
  fails for the same reasons, and when the branch or its pin cannot be read. After 2027-03-31, when v18
  support ends, it compares nothing and says so.
- `syntax-current` (`just syntax-current` locally) reads the index `docker/dockerfile:1` points to
  and fails while the `# syntax=` line pins any other build, naming both digests.

`just lint` refuses a `ci.yml` without these checks.
