# syntax=docker/dockerfile:1@sha256:bde3983e9c939224420ddaf6b784cc30e09b035a4dea01f581230c50809f372e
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
FROM postgres:19-alpine@sha256:13bce259ad07db8cc889c7b393bcaef807dd1a3d0d858dfcbbd22d42ac12f357

# pgvector, built from source at a release tag and verified against that tag's commit, so a moved
# tag fails the build instead of shipping different code. OPTFLAGS="" drops pgvector's default
# -march=native, which would tie the binary to the build host's CPU. clang22/llvm22 match the
# base's own JIT toolchain (CLANG = clang-22 in its pgxs Makefile.global), so the bitcode it
# installs for JIT inlining is readable. Build tools are added and removed in the same layer.
ARG PGVECTOR_VERSION=v0.8.7
ARG PGVECTOR_COMMIT=f37c13f68b57d2c3472b2214fbcff699d6d34876

RUN apk add --no-cache --virtual .pgvector-build-deps git build-base clang22 llvm22 \
    && git clone --quiet --depth 1 --branch "${PGVECTOR_VERSION}" https://github.com/pgvector/pgvector.git /tmp/pgvector \
    && test "$(git -C /tmp/pgvector rev-parse HEAD)" = "${PGVECTOR_COMMIT}" \
    && make -C /tmp/pgvector OPTFLAGS="" \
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
      org.opencontainers.image.base.digest="sha256:13bce259ad07db8cc889c7b393bcaef807dd1a3d0d858dfcbbd22d42ac12f357" \
      org.opencontainers.image.created="${BUILD_DATE}" \
      org.opencontainers.image.revision="${VCS_REF}" \
      org.opencontainers.image.version="${VERSION}" \
      io.groovemap.pgvector.version="${PGVECTOR_VERSION}" \
      io.groovemap.pgvector.commit="${PGVECTOR_COMMIT}"
