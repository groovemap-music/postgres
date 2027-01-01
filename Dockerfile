# syntax=docker/dockerfile:1@sha256:572cebbc2b15e6f84c077742952674889cb63cd5e9b80abdffcbe587b6f19183
#
# GrooveMap PostgreSQL: the official postgres:19-alpine image, unmodified, plus pgvector.
#
# It stays on Alpine (musl) on purpose. GrooveMap databases use the libc collation provider with
# en_US.UTF-8, and musl and glibc order text differently, so moving to a Debian-based pgvector
# image would silently change the order of every text index and need a full REINDEX. This image
# keeps the base's musl, so text indexes in a data directory initialised under postgres:18-alpine and
# carried over with pg_upgrade read unchanged.
#
# The base is pinned by the manifest digest groovemap-music/deployment reviewed for its postgres
# service; Dependabot's docker ecosystem bumps the tag and digest together.
FROM postgres:19-alpine@sha256:6b82e2d3451fb17269ec8993e3aaad8e02f8d729c8c207a0a3cb83a3e938b6b8

# pgvector, built from source at a release tag and verified against that tag's commit, so a moved
# tag fails the build instead of shipping different code. OPTFLAGS="" drops pgvector's default
# -march=native, which would tie the binary to the build host's CPU. clang22/llvm22 match the
# base's own JIT toolchain (CLANG = clang-22 in its pgxs Makefile.global), so the bitcode it
# installs for JIT inlining is readable. Build tools are added and removed in the same layer.
#
# PG_CPPFLAGS defines FLT16_MAX, which src/halfvec.h uses and musl's float.h lacks, so v1.0.0 does
# not compile on arm64 (pgvector issue 1087; fixed after 1.0.0 in commit 59989d2a, unreleased). It
# reaches both the gcc objects and the clang bitcode. Never pass PG_CFLAGS: it replaces the
# Makefile's own. Drop this when a pinned release carries that fix.
ARG PGVECTOR_VERSION=v1.0.0
ARG PGVECTOR_COMMIT=5ffa949c3f286ec8fe3b37ec4c17dd24d2522afc

RUN apk add --no-cache --virtual .pgvector-build-deps git build-base clang22 llvm22 \
    && git clone --quiet --depth 1 --branch "${PGVECTOR_VERSION}" https://github.com/pgvector/pgvector.git /tmp/pgvector \
    && test "$(git -C /tmp/pgvector rev-parse HEAD)" = "${PGVECTOR_COMMIT}" \
    && make -C /tmp/pgvector OPTFLAGS="" PG_CPPFLAGS="-DFLT16_MAX=__FLT16_MAX__" \
    && make -C /tmp/pgvector install \
    && install -D -m 0644 /tmp/pgvector/LICENSE /usr/local/share/licenses/pgvector/LICENSE \
    && rm -rf /tmp/pgvector \
    && apk del --no-network .pgvector-build-deps

ARG BUILD_DATE
ARG VCS_REF
ARG VERSION

# base.name and base.digest restate the FROM line, which Dependabot bumps alone: `just check` fails
# until they match it again, naming the values. licenses is this project's own license (LICENSE,
# pyproject.toml); PostgreSQL's, pgvector's and the Alpine packages' are in NOTICE and the SBOMs.
LABEL org.opencontainers.image.title="groovemap-postgres" \
      org.opencontainers.image.description="Official postgres:19-alpine with pgvector, for GrooveMap" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.base.name="docker.io/library/postgres:19-alpine" \
      org.opencontainers.image.base.digest="sha256:6b82e2d3451fb17269ec8993e3aaad8e02f8d729c8c207a0a3cb83a3e938b6b8" \
      org.opencontainers.image.created="${BUILD_DATE}" \
      org.opencontainers.image.revision="${VCS_REF}" \
      org.opencontainers.image.version="${VERSION}" \
      io.groovemap.pgvector.version="${PGVECTOR_VERSION}" \
      io.groovemap.pgvector.commit="${PGVECTOR_COMMIT}"
