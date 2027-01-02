# The baseline of `just collation-proof`: the last RELEASED GrooveMap image, by tag and index digest.
# The proof seeds text indexes and pgvector rows (with an HNSW index) under it, opens the same data
# directory under the image just built, runs ALTER EXTENSION vector UPDATE and reads everything back,
# so a pgvector or base bump is checked against data the previous release wrote. It is never built
# and never ships; this file exists so the pin moves without a hand edit. Dependabot's docker
# ecosystem reads it (directory /baseline) and bumps the tag and index digest together once a new
# release is published; `just bump-baseline <tag>` does the same by hand, and moves README.md, whose
# commands name this release. pgvector 0.8 data is proven from baseline/pgvector-0.8/Dockerfile. The digest is the multi-platform index's, not one platform's.
# release/18 has no such file yet: its proof starts from the base it pins until a backport adds one.
FROM ghcr.io/groovemap-music/postgres:v19.0.5@sha256:80378c04e3f7426f8e51217b4607abcdd0303ef3056e544108c6a3fc43276748
