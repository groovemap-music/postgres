# Repository instructions

- This repository publishes one image, ghcr.io/groovemap-music/postgres: the official
  postgres:18-alpine plus pgvector. Add nothing else to it without an operator decision.
- Stay on Alpine (musl) and PostgreSQL 18. GrooveMap databases use the libc collation provider with
  en_US.UTF-8; a glibc base or a major upgrade changes text ordering and is a migration, not a bump.
- Two release lines: v19.x.y from main (PostgreSQL 19), v18.x.y from release/18 (PostgreSQL 18).
  This is release/18: base changes and v18 tags go here, never from main. Neither line changes major
  by a bump; both a server's move from 18 to 19 and a new major on either branch need pg_upgrade.
  This line's Dependabot entry lives in main's .github/dependabot.yml.
- The Dockerfile is the lock file: the base by manifest digest, pgvector by tag and commit.
  `just check` refuses a loosened pin.
- Run `just check` before proposing a change, and `just image` plus `just collation-proof` for any
  change to the Dockerfile.
- Tagging, publishing and releasing need operator approval. Publication happens only through the
  tag-gated release workflow; never push an image by hand.
