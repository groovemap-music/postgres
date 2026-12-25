# The baseline of `just collation-proof`: the last RELEASED GrooveMap image, by tag and index digest.
# The proof seeds text indexes and pgvector rows (with an HNSW index) under it, opens the same data
# directory under the image just built, runs ALTER EXTENSION vector UPDATE and reads everything back,
# so a pgvector or base bump is checked against data the previous release wrote. It is never built
# and never ships; this file exists so the pin moves without a hand edit. Dependabot's docker
# ecosystem reads it (directory /baseline) and bumps the tag and index digest together once a new
# release is published. The digest is the multi-platform index's, not one platform's.
# release/18 has no such file yet: its proof starts from the base it pins until a backport adds one.
FROM ghcr.io/groovemap-music/postgres:v19.0.2@sha256:254193c0b0eff66cce5c0327b8afd7427d7a20034c23238d581ba3009756bf72
