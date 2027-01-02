# Repository instructions

- This repository publishes one image, ghcr.io/groovemap-music/postgres: the official
  postgres:19-alpine plus pgvector. Add nothing else to it without an operator decision.
- Stay on Alpine (musl) and PostgreSQL 19. GrooveMap databases use the libc collation provider with
  en_US.UTF-8; a glibc base changes text ordering, and a new major needs pg_upgrade on every server:
  both are migrations, not bumps. `just collation-proof` proves a major move across pg_upgrade.
- Two release lines: v19.x.y from main (PostgreSQL 19), v18.x.y from release/18 (PostgreSQL 18).
  Cut each tag from its own branch, and send an 18 fix to release/18. Neither line changes major by
  a bump; both a server's move from 18 to 19 and a new major on either branch need pg_upgrade.
  release/18's Dependabot entry lives in main's .github/dependabot.yml.
- The Dockerfile is the lock file: the base by manifest digest, pgvector by tag and commit.
  `just check` refuses a loosened pin.
- README.md names the published release `baseline/Dockerfile` pins, never the next one: `just bump-baseline`
  moves both after a release, and a release commit leaves both alone (`docs/releasing.md`).
- Run `just check` before proposing a change, and `just image` plus `just collation-proof` for any
  change to the Dockerfile.
- Tagging, publishing and releasing need operator approval. Publication happens only through the
  tag-gated release workflow; never push an image by hand.
