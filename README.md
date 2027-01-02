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
or RUN layer, uses any instruction but `FROM`, `ARG`, `RUN` and `LABEL` (in any case), or lets the
one RUN differ from the pgvector build: each of its eight steps is written out in `image_inputs.py`, in
order and to the character, so any other command, separator, redirect or substitution is refused, and the
error names the Dockerfile line and the step. The rest of the file is held to one sequence too (the two pin `ARG`s once each before the RUN,
then three bare `ARG`s, then `LABEL`s with known keys), with no parser directive but the pinned `# syntax=`. It cannot see what the base's digest is under its tag (the weekly CI run compares it)
or what the build does to the filesystem; `just image` does, by checking that the built image is
the pinned base plus exactly one layer, with the base's config apart from its labels. The base's PostgreSQL release is in the version: `v19.0.0` is PostgreSQL 19.0, and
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
   entry for this project and in "Using it" below, and adds a `CHANGELOG.md` Unreleased entry naming
   the base digest, and sets the Dockerfile's two `org.opencontainers.image.base.*` labels to the
   new `FROM` line (what `just sync-base-labels` does). Then it checks the lock
   (`uv lock --check --offline`) and the README.
2. Commit the change to the same pull request and push. `just image` (CI's install step) passes once the version matches.
3. Release it as `v<MAJOR.MINOR>.0` (tagging needs operator approval).

The recipe refuses a new major (a `pg_upgrade` migration, not a bump), a minor no newer than the
current one, and a Dockerfile whose base is another major. A digest bump that stays on the same minor
needs only `just sync-base-labels`, committed to Dependabot's branch; it is released as the next revision. `release/18` has no recipe until it is
ported there, so on that branch make the same four edits by hand.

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
`release/18`'s pgvector pin (see "Pins Dependabot cannot see").
Branch protection is not set in this repository:
[groovemap-music/infra](https://github.com/groovemap-music/infra) manages it
(`tofu/repositories.tf`).

## Using it

The image is public. The current release is `v19.0.5`:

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

`just lint` refuses a README whose tag is not `v` + the `pyproject.toml` version, or is older than
the newest git tag of its major, so a release bumps it in the same change (`scripts/readme_usage.py`).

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

## Development

```bash
mise install
just setup            # fetches the pinned publication-hygiene script (network), then syncs dependencies
just check            # offline: formatting, lint, the Dockerfile pin policy, types, tests, publication hygiene
just base-current     # network, read-only: is the pinned base the build postgres:19-alpine points to now?
just image            # build locally (never pushed) and smoke-test a disposable container
just collation-proof  # needs `just image` first; proves collation is unchanged
just release-dry-run  # release evidence in dist/, without publishing
just bump-postgres 19.1  # offline: carry a base's new PostgreSQL minor into the version (see above)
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
`en_US.UTF-8`). It waits for the server over TCP, since the entrypoint's temporary init-time server
answers only on the unix socket. If the server doesn't come up, it prints the container's log and
fails. It checks that `vector` installs at the version the Dockerfile pins, that an HNSW index
is used and returns the same nearest rows as an exact sequential scan, and that
`pg_stat_statements` records an ordinary query while `track_utility=off` keeps
`ALTER ROLE ... PASSWORD` out of it. It also checks that text is ordered by musl's rules, that
pgvector's license is in the image, and that no compiler or git is left behind.

`just collation-proof` initialises a data directory and builds text indexes under the last released
GrooveMap image (`baseline/Dockerfile`, a tag and index digest that Dependabot moves once a release
is published; `BASELINE_IMAGE` overrides it), then opens that same directory with the new image. When
the new image is a newer major, it first carries the directory over with `pg_upgrade` (copy mode, on
Alpine, with the old image's binaries). Whenever the baseline ships pgvector (a released image does),
on any major move or none, it also seeds vector rows and an HNSW index under it; under the new image
it checks the index is used, runs `ALTER EXTENSION vector UPDATE`, checks pgvector reached the version
the image ships, and that the nearest-neighbour query returns the same rows. A pgvector bump is
therefore read against an index the previous release built. pgvector's upgrade notes (0.8.7 to 1.0)
ask for no `REINDEX`; after the update the proof checks the old index is still used, valid and takes a
write, so it would show the old index failing if a release required one. It compares sort order, `lower()` order and index
order over 50,000 mixed-script strings, and runs `amcheck` (`bt_index_parent_check` with
`heapallindexed`). As a control it loads the same rows into Debian's glibc `postgres` of the new major (pinned by digest in `control/Dockerfile`, which Dependabot bumps on `main`; `release/18` still floats its control until a backport adds that file), whose order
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

Once the index is published, the release's `smoke` job runs `scripts/smoke-image.sh` on each
platform's native runner (`ubuntu-24.04`, `ubuntu-24.04-arm`) against the exact platform image the
tag's index points to: it downloads that digest (a failed download fails the job), then runs the
smoke script on it with `SKIP_BUILD=1`. With `SKIP_BUILD=1` the script downloads nothing: the job also downloads the base image it
compares with, in a step of its own (a failed download fails the job with that message), and run by
hand the script stops naming `docker pull <base>` when the base is missing. When it builds (`just image`),
it first downloads the base if that is absent, and fails saying nothing was built or tested if it cannot. It is the only automation that starts an
arm64 image. A platform image that fails the smoke test fails the release; the tag is already
public by then, so do not pin that release, and cut a fixed one. `just lint` refuses a
`release.yml` whose smoke job no longer downloads and runs every published platform natively
(`scripts/release_smoke.py`).

To smoke-test an already published tag by hand, run the `Publish image` workflow from `main`
(`workflow_dispatch`) with the `tag` input, e.g. `v19.0.3`. It builds, publishes, attests and moves
nothing: the publish job is skipped and the smoke job has read-only permissions. The tag must match
`vX.Y.Z` and is passed to steps only through an environment variable. The helper that finds the
digest comes from `main`, but the smoke script, Dockerfile and `pyproject.toml` come from the tag's
own checkout, so an older release is tested against the base it was built on and what it must contain,
not whatever `main` names later.

`v19.0.3` was published without its smoke test (both jobs failed before testing anything). It was tested
afterwards by hand: the `Publish image` run 51891964726 (`workflow_dispatch` on `main`, 2026-12-26,
tag `v19.0.3`) passed on both platforms: [run 51891964726](https://github.com/groovemap-music/postgres/actions/runs/51891964726),
images `linux/amd64` `sha256:8243cb1f0624d277775bbc10b72e6c37db28e1f453901c84d8dda5921821a38e`, `linux/arm64`
`sha256:e72cf91ab0c7fa8357f442351c9ecb0675f9d4f7543261819067d7a6e3c6744b`.

After a release, deployment and the shared server each review the published index digest and pin it,
so each host pulls its native platform.

`v19.0.4` was never published: its arm64 build failed (pgvector 1.0.0 needs `FLT16_MAX`, which musl's
`float.h` lacks), so the tag has no image. Use `v19.0.5`. Every CI run now also builds the image and
runs the smoke test on a native arm64 runner (the `arm64-image` job), so a change that only breaks
arm64 fails before a tag, not at release.

## Security

Report vulnerabilities privately, as [SECURITY.md](SECURITY.md) describes. It also lists the supported
release lines and how a base-image or pgvector fix reaches a release.

## License

MIT, see [LICENSE](LICENSE). PostgreSQL and pgvector are under the PostgreSQL License, see
[NOTICE](NOTICE).
