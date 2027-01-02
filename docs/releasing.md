# Releasing

## What a release commit changes

1. `pyproject.toml`'s version, and `uv.lock`'s entry for this project (`just bump-postgres` sets both for a
   new PostgreSQL minor; for a new revision, edit the version and run `uv lock`).
2. `CHANGELOG.md`: `## Unreleased` becomes `## vX.Y.Z`.

It does not touch the README or `baseline/Dockerfile`, which still name the previous release, because the
new one doesn't exist yet. If either is behind the previous release, `just check` fails and names the
command that fixes it.

## The release the README names

The README's commands name the release that `baseline/Dockerfile` pins, never the one about to be tagged.
That pin is a tag with its index digest from the registry, and CI downloads it for
`just collation-proof`, so it can only name a release that was published. The README is therefore true
before, during and after a release, and if a release fails to publish.

Once a release is published:

1. Dependabot's weekday run proposes the new tag and digest in `baseline/Dockerfile`.
2. `just check` fails on that pull request because the README still names the older release, and prints
   the fix: `just bump-baseline vX.Y.Z` (read-only network, downloads no image). It pins the index digest
   the registry serves for that tag and moves the README's commands to it. Commit both to the pull request.
   The same command works without a pull request.

If nobody does that, the next release can't be prepared: `just check` refuses a version whose previous
release tag is newer than the baseline. 
A release nobody should pull goes into `UNUSABLE` in `scripts/readme_usage.py`, with the reason: its image
was never published (`v19.0.4`), or it was published and failed its smoke test. Then neither the README nor the
baseline can name it and no release waits for it. Close Dependabot's pull request for such a release.

## What the tag runs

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

## The release smoke test

Once the index is published, the release's `smoke` job runs `scripts/smoke-image.sh` on each platform's
native runner (`ubuntu-24.04`, `ubuntu-24.04-arm`) against the exact platform image the tag's index points
to: it downloads that digest (a failed download fails the job), then runs the smoke script on it with
`SKIP_BUILD=1`. With `SKIP_BUILD=1` the script downloads nothing: the job also downloads the base image it
compares with, in a step of its own (a failed download fails the job with that message), and run by hand the
script stops naming `docker pull <base>` when the base is missing. When it builds (`just image`), it first
downloads the base if that is absent, and fails saying nothing was built or tested if it cannot. It is the
only automation that starts an arm64 image. A platform image that fails the smoke test fails the release;
the tag is already public by then, so do not pin that release, add it to `UNUSABLE` (above), and cut a fixed
one. `just lint` refuses a `release.yml` whose smoke job no longer downloads and runs every published
platform natively (`scripts/release_smoke.py`).

To smoke-test an already published tag by hand, run the `Publish image` workflow from `main`
(`workflow_dispatch`) with the `tag` input, e.g. `v19.0.3`. It builds, publishes, attests and moves
nothing: the publish job is skipped and the smoke job has read-only permissions. The tag must match
`vX.Y.Z` and is passed to steps only through an environment variable. The helper that finds the
digest comes from `main`, but the smoke script, Dockerfile and `pyproject.toml` come from the tag's
own checkout, so an older release is tested against the base it was built on and what it must contain,
not whatever `main` names later.

## Release history notes

`v19.0.3` was published without its smoke test (both jobs failed before testing anything). It was tested
afterwards by hand: the `Publish image` run 51891964726 (`workflow_dispatch` on `main`, 2026-12-26, tag
`v19.0.3`) passed on both platforms: [run
51891964726](https://github.com/groovemap-music/postgres/actions/runs/51891964726), images `linux/amd64`
`sha256:8243cb1f0624d277775bbc10b72e6c37db28e1f453901c84d8dda5921821a38e`, `linux/arm64`
`sha256:e72cf91ab0c7fa8357f442351c9ecb0675f9d4f7543261819067d7a6e3c6744b`.

`v19.0.4` was never published: its arm64 build failed (pgvector 1.0.0 needs `FLT16_MAX`, which musl's
`float.h` lacks), so the tag has no image. Use `v19.0.5`. Every CI run now also builds the image and
runs the smoke test on a native arm64 runner (the `arm64-image` job), so a change that only breaks
arm64 fails before a tag, not at release.
