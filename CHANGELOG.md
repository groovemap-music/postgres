# Changelog

## v18.7.0

- PostgreSQL 18.7: base bumped to
  postgres:18-alpine@sha256:0115267ab5a509022df9319c77be365cef335adb71556c75f60f5360ee247e71
  (Alpine 3.24.4), from 123b17998ccaf47e53b502e8c6a1e79afd8f579c6f3eec83c563da026f957395
  (PostgreSQL 18.6, Alpine 3.24.4). pgvector v0.8.7 unchanged. The collation proof ran against the
  released v18.6.1 image: indexes built under it read identically under the new image and amcheck is
  clean, so collation needs no REINDEX.
- First release cut from the `release/18` maintenance line. `main` has moved to PostgreSQL 19 (v19
  releases); this line keeps base updates coming for PostgreSQL 18. Its collation proof baselines on
  `origin/release/18`, and CI runs on this branch.

## v18.6.1

- Base image bumped to postgres:18-alpine@sha256:123b17998ccaf47e53b502e8c6a1e79afd8f579c6f3eec83c563da026f957395
  (Alpine 3.24.4; still PostgreSQL 18.6), from 77f585114c32fbca283dc835b0596f4e52b51b4c6662d7810b2f4084f60a1873
  (Alpine 3.24.2). pgvector v0.8.7 unchanged. The collation proof ran against the previous base: indexes built
  under 77f5851 read identically under the new image and amcheck is clean, so an existing data directory needs
  no REINDEX. The collation proof now always baselines on the base main pins (27b1c26).

## v18.6.0

- First release: the official postgres:18-alpine (PostgreSQL 18.6, Alpine 3.24,
  sha256:77f585114c32fbca283dc835b0596f4e52b51b4c6662d7810b2f4084f60a1873) plus pgvector v0.8.7
  (f37c13f68b57d2c3472b2214fbcff699d6d34876), built from source with the base's clang-21 toolchain.
