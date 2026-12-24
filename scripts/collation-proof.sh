#!/usr/bin/env bash
# Proves the image leaves collation unchanged: initialises a cluster and builds text indexes under
# the base image main pins (the released one; on a base bump, the previous base), then reads the SAME
# data under the new image and compares text ordering (sort, lower(), index order) and runs amcheck
# with heapallindexed. When the new image is a newer PostgreSQL major, the data directory is carried
# over the way a server is upgraded: pg_upgrade (copy mode) run on Alpine with the old image's
# binaries, so the proof also covers pgvector data and its HNSW index across the upgrade. As a
# control it loads the same rows into Debian's glibc postgres image, whose ordering must differ, so
# the probe is shown to tell the two libcs apart. Disposable: removes its containers and volumes.
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
# The proof starts from the base main already pins (COLLATION_BASELINE_REF), so a base bump is read
# against the previous base, not against itself. On main, or without that ref, it is the current base.
old="${BASELINE_IMAGE:-$(python3 "${root}/scripts/image_inputs.py" baseline "${COLLATION_BASELINE_REF:-origin/main}")}"
new="${IMAGE:-groovemap-postgres:local}"
# The proof never builds: it reads the image `just image` built (CI builds it once, in the install step).
if ! docker image inspect "${new}" >/dev/null 2>&1; then
    echo "FAIL: image ${new} is not present locally; run \`just image\` first" >&2
    exit 1
fi
out="${COLLATION_PROOF_DIR:-${root}/dist/collation-proof}"
volume="groovemap-postgres-collation-$$"
mkdir -p "${out}"

major() { docker run --rm --entrypoint postgres "$1" --version | sed -E 's/.* ([0-9]+)[.a-z].*/\1/'; }
old_major="$(major "${old}")"
new_major="$(major "${new}")"
# The glibc control is pinned by digest in control/Dockerfile, where Dependabot bumps it with the
# base; CONTROL_IMAGE overrides it. A pin of another major is no control for this image.
control="${CONTROL_IMAGE:-$(python3 "${root}/scripts/image_inputs.py" control)}"
control_tag="${control%%@*}"
if [[ -z "${CONTROL_IMAGE:-}" && "${control_tag#*:}" != "${new_major}" ]]; then
    echo "FAIL: control/Dockerfile pins ${control}, not PostgreSQL ${new_major}; set CONTROL_IMAGE or fix the pin" >&2
    exit 1
fi

cleanup() {
    docker rm --force --volumes "${volume}-old" "${volume}-new" "${volume}-control" >/dev/null 2>&1 || true
    docker volume rm --force "${volume}" "${volume}-upgraded" >/dev/null 2>&1 || true
    docker image rm --force "${volume}-upgrade" >/dev/null 2>&1 || true
}
trap cleanup EXIT

start() {
    local name=$1 image=$2
    shift 2
    docker run --detach --name "${name}" --env POSTGRES_PASSWORD=probe --env POSTGRES_DB=groovemap \
        --env POSTGRES_INITDB_ARGS="--locale-provider=libc --locale=en_US.UTF-8" "$@" "${image}" >/dev/null
    for _ in $(seq 90); do
        docker exec "${name}" psql -U postgres -d groovemap -Atc 'SELECT 1' >/dev/null 2>&1 && return 0
        sleep 1
    done
    docker logs "${name}" >&2
    return 1
}
run_sql() { docker exec -i "$1" psql -X -v ON_ERROR_STOP=1 -U postgres -d groovemap -q; }
data_on() { echo --volume "$1:/var/lib/postgresql/data" --env PGDATA=/var/lib/postgresql/data/pgdata; }

# pgvector rows and an HNSW index, read back through the index: carried across a major upgrade, the
# vector data and the index must answer exactly as they did under the old image.
vector_seed() {
    run_sql "$1" <<'SQL'
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE vector_probe (id int PRIMARY KEY, embedding vector(3));
INSERT INTO vector_probe SELECT g, ARRAY[g % 97, (g * 7) % 89, (g * 13) % 83]::real[]::vector FROM generate_series(1, 5000) g;
CREATE INDEX vector_probe_hnsw ON vector_probe USING hnsw (embedding vector_l2_ops);
SQL
}
vector_probe() {
    run_sql "$1" <<'SQL'
\pset tuples_only on
\pset format unaligned
SELECT 'vector_rows=' || count(*) || ' vector_md5=' || md5(string_agg(embedding::text, ',' ORDER BY id)) FROM vector_probe;
SET enable_seqscan = off;
SELECT 'vector_knn=' || string_agg(id::text, ',') FROM (SELECT id FROM vector_probe ORDER BY embedding <-> '[40,40,40]' LIMIT 10) s;
SQL
}

echo "== ${old} (PostgreSQL ${old_major}): initdb, load, index"
read -ra old_data <<<"$(data_on "${volume}")"
start "${volume}-old" "${old}" "${old_data[@]}"
run_sql "${volume}-old" < "${root}/sql/collation-seed.sql"
run_sql "${volume}-old" < "${root}/sql/collation-probe.sql" | tee "${out}/old.txt"
# pgvector is checked across a major upgrade when the old image ships it (the released GrooveMap
# image does; the official base does not): BASELINE_IMAGE=ghcr.io/groovemap-music/postgres:<tag>.
with_vector=false
if [[ "${old_major}" != "${new_major}" ]] && docker exec "${volume}-old" test -f /usr/local/share/postgresql/extension/vector.control; then
    with_vector=true
fi
if [[ "${with_vector}" == true ]]; then
    vector_seed "${volume}-old"
    vector_probe "${volume}-old" | tee -a "${out}/old.txt"
fi
docker stop --timeout 30 "${volume}-old" >/dev/null

new_volume="${volume}"
if [[ "${old_major}" != "${new_major}" ]]; then
    echo "== pg_upgrade ${old_major} -> ${new_major} on Alpine, copy mode"
    new_volume="${volume}-upgraded"
    # The new image with the old image's /usr/local beside it: PostgreSQL binaries find their
    # libraries and extensions (pgvector included) relative to their own location.
    docker build --quiet --tag "${volume}-upgrade" --build-arg OLD="${old}" --build-arg NEW="${new}" - >/dev/null <<'DOCKERFILE'
ARG OLD
ARG NEW
FROM ${OLD} AS old
FROM ${NEW}
COPY --from=old /usr/local /opt/pg-old
DOCKERFILE
    docker volume create "${new_volume}" >/dev/null
    docker run --rm --volume "${new_volume}:/new" --entrypoint sh "${volume}-upgrade" -c \
        'install -d -o postgres -g postgres -m 0700 /new/pgdata && chown postgres:postgres /new'
    docker run --rm --user postgres --volume "${volume}:/old" --volume "${new_volume}:/new" --workdir /new \
        --entrypoint sh "${volume}-upgrade" -euc '
            checksums=--data-checksums
            /opt/pg-old/bin/pg_controldata /old/pgdata | grep -q "^Data page checksum version: *0$" && checksums=--no-data-checksums
            initdb --username=postgres --encoding=UTF8 --locale-provider=libc --locale=en_US.UTF-8 "${checksums}" -D /new/pgdata >/dev/null
            pg_upgrade --old-bindir=/opt/pg-old/bin --new-bindir=/usr/local/bin \
                --old-datadir=/old/pgdata --new-datadir=/new/pgdata --username=postgres --copy
            cp /old/pgdata/pg_hba.conf /old/pgdata/pg_ident.conf /new/pgdata/'
fi

echo "== ${new} (PostgreSQL ${new_major}): the same data"
read -ra new_data <<<"$(data_on "${new_volume}")"
start "${volume}-new" "${new}" "${new_data[@]}"
if docker exec "${volume}-new" test -f /var/lib/postgresql/data/update_extensions.sql; then
    docker exec "${volume}-new" psql -X -v ON_ERROR_STOP=1 -U postgres -d groovemap -q -f /var/lib/postgresql/data/update_extensions.sql
fi
run_sql "${volume}-new" < "${root}/sql/collation-probe.sql" | tee "${out}/new.txt"
if [[ "${with_vector}" == true ]]; then
    vector_probe "${volume}-new" | tee -a "${out}/new.txt"
fi

echo "== control ${control}: the same rows on glibc"
start "${volume}-control" "${control}"
run_sql "${volume}-control" < "${root}/sql/collation-seed.sql"
run_sql "${volume}-control" < "${root}/sql/collation-probe.sql" | tee "${out}/control.txt"

if ! diff <(grep -v '^server=' "${out}/old.txt") <(grep -v '^server=' "${out}/new.txt"); then
    echo "FAIL: ordering, index or vector checks differ between ${old} and ${new}" >&2
    exit 1
fi
if diff -q <(grep _md5= "${out}/old.txt" | grep -v '^vector') <(grep _md5= "${out}/control.txt") >/dev/null; then
    echo "FAIL: the glibc control ordered text like musl, so this probe cannot detect a collation change" >&2
    exit 1
fi
echo "ok: collation unchanged from ${old} (PostgreSQL ${old_major}) to ${new} (PostgreSQL ${new_major}); amcheck clean; the glibc control differs as expected"
