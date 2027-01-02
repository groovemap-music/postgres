# Development checks

The commands are in the README's [Development](../README.md#development).

## Publication hygiene

`just hygiene` is a repository extension: automation's [Run publication hygiene
locally](https://github.com/groovemap-music/automation/blob/main/docs/interfaces.md#run-publication-hygiene-locally)
recipe, with one addition (the pin check below). It runs the scanner CI runs at the commit
`.github/workflows/ci.yml` pins `reusable-ci.yml` to. `just setup` fetches that script, and `just check`
runs it offline.

## The automation pin

Every `groovemap-music/automation` reference in `.github/workflows` reads exactly
`@<40 lowercase hex> # vX.Y.Z`, so Dependabot can move it release by release. `scripts/automation_pin.py`
checks the shape (`just check`, offline) and fails closed on anything else, including backslashes, carriage
returns, non-ASCII text and quoted, flow, anchored or multi-line `uses:`. Before `just hygiene --fetch`
fetches any automation code, `scripts/automation_pin.py verify` asks automation's own refs
(`git ls-remote ... refs/tags/vX.Y.Z` and its peeled `^{}` line) whether that tag points at the pinned
commit. It never resolves the SHA itself, which would also resolve fork commits.

CI repeats that check in the caller-owned `Automation pin` job (`contents: read`, no secrets, nothing routed
through the reusable workflow). `Automation pin` must stay a required status check: groovemap-music/infra's
ruleset for this repository requires it, and only the operator can change that. There is no CODEOWNERS file
here; add one covering `.github/workflows/` and `scripts/automation_pin.py` if the ruleset should require
review of them.

## What `just image` checks

`just image` initialises a cluster the way GrooveMap's servers are initialised (libc,
`en_US.UTF-8`). It waits for the server over TCP, since the entrypoint's temporary init-time server
answers only on the unix socket. If the server doesn't come up, it prints the container's log and
fails. It checks that `vector` installs at the version the Dockerfile pins, that an HNSW index
is used and returns the same nearest rows as an exact sequential scan, and that
`pg_stat_statements` records an ordinary query while `track_utility=off` keeps
`ALTER ROLE ... PASSWORD` out of it. It also checks that text is ordered by musl's rules, that
pgvector's license is in the image, and that no compiler or git is left behind.

## What `just collation-proof` proves

`just collation-proof` initialises a data directory and builds text indexes under the last released
GrooveMap image (`baseline/Dockerfile`, a tag and index digest; see [The release the README
names](releasing.md#the-release-the-readme-names) for how it moves; `BASELINE_IMAGE` overrides it), then
opens that same directory with the new image. When the new image is a newer major, it first carries the
directory over with `pg_upgrade` (copy mode, on Alpine, with the old image's binaries). Whenever the
baseline ships pgvector (a released image does), on any major move or none, it also seeds vector rows and an
HNSW index under it; under the new image it checks the index is used, runs `ALTER EXTENSION vector UPDATE`,
checks pgvector reached the version the image ships, and that the nearest-neighbour query returns the same
rows. A pgvector bump is therefore read against an index the previous release built. pgvector's upgrade
notes (0.8.7 to 1.0) ask for no `REINDEX`; after the update the proof checks the old index is still used,
valid and takes a write, so it would show the old index failing if a release required one. It compares sort
order, `lower()` order and index order over 50,000 mixed-script strings, and runs `amcheck`
(`bt_index_parent_check` with `heapallindexed`). As a control it loads the same rows into Debian's glibc
`postgres` of the new major (pinned by digest in `control/Dockerfile`, which Dependabot bumps on `main`;
`release/18` still floats its control until a backport adds that file), whose order must differ; that shows
the probe can detect a collation change.

The recipe runs the proof twice, and `BASELINE_IMAGE` changes the first run only. The second run starts from
`baseline/pgvector-0.8/Dockerfile`: `v19.0.3`, the last release with pgvector 0.8.7. Servers on that
release, and on the v18 line, still hold 0.8.7 data, and once the newest release ships the same pgvector as
the candidate, the first run no longer changes the extension's version. The second run sets
`REQUIRE_PGVECTOR_CHANGE=1`, so it fails if the extension's version did not change. Nothing bumps this pin,
on purpose: Dependabot reads `baseline/Dockerfile` only. Drop it, and the second run, when no supported
server can still be on pgvector 0.8 (v18 is supported until 2027-03-31).