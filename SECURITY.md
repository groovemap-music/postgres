# Security policy

## Reporting a vulnerability

Report vulnerabilities privately through GitHub security advisories:
use the **Report a vulnerability** button on the repository's **Security** tab
(<https://github.com/groovemap-music/postgres/security/advisories/new>).

Please do not open a public issue, pull request or discussion for a vulnerability, and do not
include real credentials, connection strings, database contents or private hostnames in a report.
Describe the affected image tag or digest, the steps to reproduce it and the impact. We acknowledge
a report within a few days and tell you when a fix is released.

## Scope

This repository publishes one image, `ghcr.io/groovemap-music/postgres`: the official
`postgres:<major>-alpine` image, unmodified, with [pgvector](https://github.com/pgvector/pgvector)
added in one layer. Report here when the image is vulnerable because of how it is built or pinned:
the added layer, a pin that keeps a fixed upstream release out of the image, or the release
workflow.

A vulnerability in PostgreSQL itself belongs to the
[PostgreSQL project](https://www.postgresql.org/support/security/), one in pgvector to
[pgvector](https://github.com/pgvector/pgvector), and one in the base image's Alpine packages or
entrypoint to Alpine or [docker-library/postgres](https://github.com/docker-library/postgres).
Once upstream ships the fix, it reaches this image as described below.

## Supported versions

Two release lines are maintained, each from its own branch (see the README's "Release lines"):

| line | branch | base | supported |
|---|---|---|---|
| `v19.x.y` | `main` | `postgres:19-alpine` | yes |
| `v18.x.y` | `release/18` | `postgres:18-alpine` | until 2027-03-31 |

A fix is released as a new version on its line: the next revision (`v<MAJOR>.<MINOR>.<y+1>`), or
`v<MAJOR.MINOR>.0` when the base moves to a new PostgreSQL minor. Earlier releases do not get it, so
move to the newest release of your line and pin its index digest. Moving between lines is a
`pg_upgrade` migration, not an update.

`v18.x.y` is supported until 2027-03-31.

## How a fix reaches a release

**Base image (PostgreSQL and Alpine packages).** The Dockerfile pins the base by manifest digest, so
an upstream rebuild reaches this image only through a digest bump:

1. Dependabot checks the base every Monday, for `main` and for `release/18`, and opens a pull
   request that bumps the digest.
2. On `main`, the weekly scheduled CI run's `base-current` job fails while the Dockerfile pins any
   build but the one `postgres:19-alpine` points to now. It covers `main` only.
3. A maintainer merges the bump once `just image` and `just collation-proof` pass, and releases it.
   Tagging needs operator approval.

[How long a base rebuild may wait](docs/pins.md#how-long-a-base-rebuild-may-wait) sets the target: **at most 14 days** from upstream's
build to a published release (up to 7 days for Dependabot to propose the bump, then up to 7 days to
merge and release it). `release/18` keeps the same window for `postgres:18-alpine`.

**pgvector.** pgvector is pinned by release tag and commit and fetched with `git clone`, which no
Dependabot ecosystem reads. The weekly scheduled CI run's `pgvector-current` job fails while a newer
pgvector release exists; a maintainer then bumps both pins and releases it. Nothing opens that bump
automatically. The same job checks `release/18` until 2027-03-31: it fails while a pgvector 0.8 release
newer than that branch's pin exists, or while the pin cannot be read. It doesn't report a fix that
pgvector ships only in 1.0 or later, which `v18.x.y` does not move to.

A release of this image follows a pgvector security release within 14 days, counted from the pgvector
release that fixes the vulnerability.

**Image scanning.** CI does not scan the built image for known vulnerabilities. A fix in the base
image or in pgvector reaches this image only through the pin checks above.
