# GrooveMap PostgreSQL

`ghcr.io/groovemap-music/postgres` is the one PostgreSQL image GrooveMap runs: the official
`postgres:19-alpine` image, unmodified, with [pgvector](https://github.com/pgvector/pgvector)
added. `pg_stat_statements` already ships with PostgreSQL. The same image runs in the dedicated
stack in [groovemap-music/deployment](https://github.com/groovemap-music/deployment) and on a
shared PostgreSQL server that hosts GrooveMap alongside other databases.

## Why it exists

database-schema's vector schema (ADR 0013: `public.artist_embeddings` and the `embedding_pipeline`
role) installs only where pgvector does, and the official image doesn't ship it. The
`pgvector/pgvector` images are Debian (glibc). GrooveMap databases use the libc collation provider
with `en_US.UTF-8`, and glibc and musl order text differently, so a data directory created under
the official Alpine image would need a full `REINDEX` under them. This image keeps the Alpine base, so the
order of every existing text index is unchanged.

## What is pinned

The Dockerfile is the lock file:

- the base, `postgres:19-alpine`, by manifest digest. It matches the digest deployment reviews for
  its `postgres` service. Dependabot bumps the digest within the major; a new major is a deliberate migration.
- pgvector, by release tag, checked against that tag's commit during the build. A moved tag fails
  the build.

`just check` refuses a Dockerfile that drops either pin, leaves the base, or adds a second build
stage or layer. The base's PostgreSQL release is in the version: `v19.0.0` is PostgreSQL 19.0, and
the last number is this repository's own revision for that release (a base digest or pgvector bump).

## Release lines

Two PostgreSQL majors are maintained, each from its own branch:

| releases | branch | base |
|---|---|---|
| `v19.x.y` | `main` | `postgres:19-alpine` |
| `v18.x.y` | `release/18` | `postgres:18-alpine` |

`release/18` is for servers still on PostgreSQL 18, including a rollback target kept from before an
upgrade, so they keep getting base updates. Dependabot reads its configuration only from `main`,
whose `.github/dependabot.yml` has a second docker entry with `target-branch: release/18`. That
entry covers the base image only: other dependency updates on `release/18` are made by hand.
Neither line changes major by a bump. A major move needs `pg_upgrade`: that includes moving a
server from a v18 release to a v19 one, and putting a new major on either branch.

Both branches run CI on pushes and pull requests. The weekly scheduled CI run covers `main` only.
Branch protection is not set in this repository:
[groovemap-music/infra](https://github.com/groovemap-music/infra) manages it
(`tofu/repositories.tf`).

## Using it

A server running this image needs:

```text
shared_preload_libraries = 'pg_stat_statements'
pg_stat_statements.track_utility = off   # keeps ALTER ROLE ... PASSWORD out of pg_stat_statements
```

A superuser creates the extensions in the GrooveMap database:

```sql
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;
```

GrooveMap's role needs no `pg_read_all_stats`. Every GrooveMap service connects as that one login,
and a role sees the full text of its own statements; on a shared server the grant would also show
it other tenants' query text. Turning `track_utility` off does not purge statements already stored,
so afterwards a superuser removes any role-password entries and rotates those passwords:

```sql
SELECT pg_stat_statements_reset(userid, dbid, queryid)
FROM pg_stat_statements WHERE query ~* '\m(password|encrypted)\M';
```

Swapping the image of an existing `postgres:19-alpine` server is an image change only: the data
directory, PostgreSQL release and collation stay the same. A server on PostgreSQL 18 (this image's
v18 releases, or `postgres:18-alpine`) moves with `pg_upgrade`, run on Alpine with both majors'
binaries and pgvector so the text order and vector data carry over unchanged; `just collation-proof`
shows both (below).

## Development

```bash
mise install
just setup            # fetches the pinned publication-hygiene script (network), then syncs dependencies
just check            # offline: formatting, lint, the Dockerfile pin policy, types, tests, publication hygiene
just image            # build locally (never pushed) and smoke-test a disposable container
just collation-proof  # needs `just image` first; proves collation is unchanged
just release-dry-run  # release evidence in dist/, without publishing
just hygiene --base origin/main  # publication hygiene on its own (a repository extension, see below)
```

`just hygiene` is a repository extension: automation's
[Run publication hygiene locally](https://github.com/groovemap-music/automation/blob/main/docs/interfaces.md#run-publication-hygiene-locally)
recipe, with one addition (the pin check below). It runs the scanner CI runs at the commit
`.github/workflows/ci.yml` pins `reusable-ci.yml` to. `just setup` fetches that script, and `just check` runs it offline.

### The automation pin

Every `groovemap-music/automation` reference in `.github/workflows` reads exactly
`@<40 lowercase hex> # vX.Y.Z`, so Dependabot can move it release by release. `scripts/automation_pin.py`
checks the shape (`just check`, offline) and fails closed on anything else, including backslashes, carriage
returns, non-ASCII text and quoted, flow, anchored or multi-line `uses:`. Before `just hygiene --fetch`
fetches any automation code, `scripts/automation_pin.py verify` asks automation's own refs
(`git ls-remote ... refs/tags/vX.Y.Z` and its peeled `^{}` line) whether that tag points at the pinned
commit. It never resolves the SHA itself, which would also resolve fork commits.

CI repeats that check in the caller-owned `Automation pin` job (`contents: read`, no secrets, nothing routed
through the reusable workflow). **Make `Automation pin` a required status check in the repository ruleset**;
only the operator can. There is no CODEOWNERS file here; add one covering `.github/workflows/` and
`scripts/automation_pin.py` if the ruleset should require review of them.

`just image` initialises a cluster the way GrooveMap's servers are initialised (libc,
`en_US.UTF-8`). It checks that `vector` and `pg_stat_statements` install, that an HNSW index builds
and answers queries, and that `track_utility=off` keeps `ALTER ROLE ... PASSWORD` out of
`pg_stat_statements`. It also checks that text is ordered by musl's rules, that pgvector's license is
in the image, and that no compiler or git is left behind.

`just collation-proof` initialises a data directory and builds text indexes under the base main
pins, then opens that same directory with the new image. When the new image is a newer major, it
first carries the directory over with `pg_upgrade` (copy mode, on Alpine, with the old image's
binaries); with `BASELINE_IMAGE` set to a released image of this repository it also carries pgvector
rows and an HNSW index and checks they answer identically. It compares sort order, `lower()` order and index
order over 50,000 mixed-script strings, and runs `amcheck` (`bt_index_parent_check` with
`heapallindexed`). As a control it loads the same rows into Debian's glibc `postgres` of the new major, whose order
must differ; that shows the probe can detect a collation change.

## Releasing

A pushed `v*` tag runs `.github/workflows/release.yml`, which calls automation's reusable release
workflow. Cut a `v19.x.y` tag from `main` and a `v18.x.y` tag from `release/18`; the tag runs the
workflow files of the commit it points to. That workflow validates the tag, publishes
`ghcr.io/groovemap-music/postgres:<tag>` with BuildKit SBOM and provenance, and attests the image
and the release evidence (`dist/`). Tags must equal `v` + the `pyproject.toml` version. Tagging needs
operator approval.

From `main`, the tag is one multi-platform index with `linux/amd64` and `linux/arm64`. Each platform
builds on its own native runner, never under emulation, and the tag is pushed only after both build.
The index and each platform's image are attested. `release/18` runs its own copy of `release.yml`,
so this does not change what a v18 tag publishes.

After a release, deployment and the shared server each review the published index digest and pin it,
so each host pulls its native platform.

## License

MIT, see [LICENSE](LICENSE). PostgreSQL and pgvector are under the PostgreSQL License, see
[NOTICE](NOTICE).
