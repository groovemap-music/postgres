# GrooveMap PostgreSQL

`ghcr.io/groovemap-music/postgres` is the one PostgreSQL image GrooveMap runs: the official
`postgres:19-alpine` image, unmodified, with [pgvector](https://github.com/pgvector/pgvector)
added. `pg_stat_statements` already ships with PostgreSQL. The same image runs in the dedicated
stack in [groovemap-music/deployment](https://github.com/groovemap-music/deployment) and on a
shared PostgreSQL server that hosts GrooveMap alongside other databases.

## Using it

The image is public, and every release has one exact tag, `vX.Y.Z`. There is no floating tag: no `latest`, no `19`.
The commands below name a published release; the
[package page](https://github.com/groovemap-music/postgres/pkgs/container/postgres) lists any newer one.

```bash
docker pull ghcr.io/groovemap-music/postgres:v19.0.5
```

Pin what you deploy by the release's index digest, not the tag;
`docker buildx imagetools inspect ghcr.io/groovemap-music/postgres:v19.0.5` prints it. To check that
the image is the one this repository's tag built and attested (automation's reusable release
workflow signs the attestation, so name it as the signer):

```bash
gh attestation verify oci://ghcr.io/groovemap-music/postgres:v19.0.5 \
  --repo groovemap-music/postgres \
  --signer-workflow groovemap-music/automation/.github/workflows/reusable-release.yml \
  --source-ref refs/tags/v19.0.5
```

To run it, initialise the cluster the way GrooveMap's servers are (libc, `en_US.UTF-8`) and pass
the two settings below:

```bash
docker run --detach --name groovemap-postgres \
  --env POSTGRES_PASSWORD=change-me --env POSTGRES_DB=groovemap \
  --env POSTGRES_INITDB_ARGS="--locale-provider=libc --locale=en_US.UTF-8" \
  --volume groovemap-postgres:/var/lib/postgresql --publish 127.0.0.1:5432:5432 \
  ghcr.io/groovemap-music/postgres:v19.0.5 \
  -c shared_preload_libraries=pg_stat_statements -c pg_stat_statements.track_utility=off
```

The same in Compose:

```yaml
services:
  postgres:
    image: ghcr.io/groovemap-music/postgres:v19.0.5
    command: ["postgres", "-c", "shared_preload_libraries=pg_stat_statements", "-c", "pg_stat_statements.track_utility=off"]
    environment:
      POSTGRES_DB: groovemap
      POSTGRES_PASSWORD: change-me
      POSTGRES_INITDB_ARGS: "--locale-provider=libc --locale=en_US.UTF-8"
    volumes:
      - postgres-data:/var/lib/postgresql
    ports:
      - "127.0.0.1:5432:5432"
volumes:
  postgres-data:
```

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
shows both (see [what it proves](docs/development.md#what-just-collation-proof-proves)).

### Upgrading pgvector from 0.8.7 to 1.0.0 (images from v19.0.5)

pgvector 1.0.0 is a major version, and a database keeps the extension version it was created with
until told otherwise. Read upstream's [upgrade notes](https://github.com/pgvector/pgvector#upgrade-notes)
too; what matters for an existing database, from pgvector's changelog and its `0.8.7--1.0.0` update
script:

- **Back up first.** pgvector ships no downgrade script, so `ALTER EXTENSION vector UPDATE` cannot be
  undone. Take a backup (`pg_dumpall`, or a copy of the stopped data directory) before the update. To
  go back, restore it under the previous image (v19.0.3). Running the previous image on an already
  updated database is not tested here: it lacks the code behind the new `vector_dims(sparsevec)`, so
  that one function would fail, but this image makes no claim beyond that.
- **What you run, after the backup.** Pin the new index digest and swap the image (PostgreSQL stays
  19.0: no `pg_upgrade`). Then in every database that has the extension, `template1` included if it
  has it (`SELECT datname FROM pg_database WHERE datallowconn;` lists them): `ALTER EXTENSION vector UPDATE;`.
  Check with `SELECT extversion FROM pg_extension WHERE extname = 'vector';` (`1.0.0`).
- **No index rebuild.** The update script only adds `vector_dims(sparsevec)`. The upgrade notes name
  no change to the HNSW or IVFFlat on-disk format and ask for no `REINDEX`. `just collation-proof` checks
  it against an index the previous release built: the index answers the same nearest-neighbour query,
  is valid after the update and takes a new row.
- **Query behaviour that changes.** HNSW iterative index scans are now on by default; a query with a
  distance filter (`WHERE embedding <-> q < 5 ORDER BY embedding <-> q LIMIT 5`) can get slower.
  Before upgrading, rewrite it with a `MATERIALIZED` CTE and the filter outside it, or keep the old
  behaviour with `ALTER DATABASE dbname SET hnsw.iterative_scan = off;`. The IVFFlat default `probes`
  is now `sqrt(lists)`; `ALTER DATABASE dbname SET ivfflat.probes = 1;` restores the old value. Indexes
  use asynchronous I/O, so check `effective_io_concurrency`.
- **Nothing removed for PostgreSQL 19.** pgvector 1.0.0 dropped PostgreSQL 13 and 14; this image is on 19.

## Why it exists

database-schema's vector schema (ADR 0013: `public.artist_embeddings` and the `embedding_pipeline`
role) installs only where pgvector does, and the official image doesn't ship it. The
`pgvector/pgvector` images are Debian (glibc). GrooveMap databases use the libc collation provider
with `en_US.UTF-8`, and glibc and musl order text differently, so a data directory created under
the official Alpine image would need a full `REINDEX` under them. This image keeps the Alpine base, so the
order of every existing text index is unchanged.

## What is pinned

The Dockerfile is the lock file, and `just check` refuses one that loosens a pin or adds anything to the image.

| pin | held by | moved by |
|---|---|---|
| base `postgres:19-alpine` | manifest digest | Dependabot, weekly; released at most 14 days after upstream's build |
| pgvector | release tag and its commit, checked in the build | by hand; the weekly CI run fails while a newer release exists |
| BuildKit frontend `docker/dockerfile:1` | digest on the `# syntax=` line | by hand; the weekly CI run fails while another build is current |

In a version `vX.Y.Z`, `X.Y` is the PostgreSQL release and `Z` is this repository's own revision of it.
Every rule, and what to do when a check is red, is in [docs/pins.md](docs/pins.md):

- [What the Dockerfile pins](docs/pins.md#what-the-dockerfile-pins)
- [How long a base rebuild may wait](docs/pins.md#how-long-a-base-rebuild-may-wait)
- [A Dependabot bump to a new PostgreSQL minor](docs/pins.md#a-dependabot-bump-to-a-new-postgresql-minor)
- [Pins Dependabot cannot see](docs/pins.md#pins-dependabot-cannot-see)

## Release lines

Two PostgreSQL majors are maintained, each from its own branch:

| releases | branch | base |
|---|---|---|
| `v19.x.y` | `main` | `postgres:19-alpine` |
| `v18.x.y` | `release/18` | `postgres:18-alpine` |

`release/18` is for servers still on PostgreSQL 18, including a rollback target kept from before an
upgrade, so they keep getting base updates; it is supported until 2027-03-31.
Dependabot reads its configuration only from `main`,
whose `.github/dependabot.yml` has a second docker entry with `target-branch: release/18`. That
entry covers the base image only: other dependency updates on `release/18` are made by hand.
Neither line changes major by a bump. A major move needs `pg_upgrade`: that includes moving a
server from a v18 release to a v19 one, and putting a new major on either branch.

Both branches run CI on pushes and pull requests. The weekly scheduled CI run covers `main`, and
`release/18`'s pgvector pin (see [Pins Dependabot cannot see](docs/pins.md#pins-dependabot-cannot-see)).
Branch protection is not set in this repository:
[groovemap-music/infra](https://github.com/groovemap-music/infra) manages it
(`tofu/repositories.tf`).

## Development

```bash
mise install
just setup            # fetches the pinned publication-hygiene script (network), then syncs dependencies
just check            # offline: formatting, lint, the Dockerfile pin policy, types, tests, publication hygiene
just base-current     # network, read-only: is the pinned base the build postgres:19-alpine points to now?
just image            # build locally (never pushed) and smoke-test a disposable container
just collation-proof  # needs `just image` first; proves collation is unchanged
just release-dry-run  # release evidence in dist/, without publishing
just bump-postgres 19.1  # offline: carry a base's new PostgreSQL minor into the version (docs/pins.md)
just bump-baseline vX.Y.Z  # network, read-only: pin a published release as the proof's baseline and name it in the README
just hygiene --base origin/main  # publication hygiene on its own (a repository extension, docs/development.md)
```

[docs/development.md](docs/development.md) describes the automation pin, what `just image` checks and what
`just collation-proof` proves.

## Releasing

A pushed `v*` tag publishes the image; tagging needs operator approval. Cut `v19.x.y` from `main` and
`v18.x.y` from `release/18`. [docs/releasing.md](docs/releasing.md) says what a release commit changes, what
the tag runs, and how the release named in this README moves.

## Security

Report vulnerabilities privately, as [SECURITY.md](SECURITY.md) describes. It also lists the supported
release lines and how a base-image or pgvector fix reaches a release.

## License

MIT, see [LICENSE](LICENSE). PostgreSQL and pgvector are under the PostgreSQL License, see
[NOTICE](NOTICE).
