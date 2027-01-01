#!/usr/bin/env bash
# Builds the image locally (never pushed; it first downloads the pinned base if that is absent), or with SKIP_BUILD=1 runs IMAGE as it is
# and downloads nothing (the release's smoke job runs each published platform image by digest), and asserts what GrooveMap relies on, on a fresh cluster
# initialised the way GrooveMap's servers are (libc provider, en_US.UTF-8):
# the pinned pgvector release and pg_stat_statements install, an HNSW index is used and returns
# the same nearest rows as an exact sequential scan (for vector and halfvec), pg_stat_statements records ordinary statements
# while track_utility=off keeps utility statements (ALTER ROLE ... PASSWORD) out of it, text orders
# by musl's rules, pgvector's license ships, no build toolchain is left behind, the image is its
# pinned base plus one layer with the base's config, and its labels name that base. Removes its
# container on every exit.
set -euo pipefail

image="${IMAGE:-groovemap-postgres:local}"
container="groovemap-postgres-smoke-$$"
cleanup() { docker rm --force --volumes "${container}" >/dev/null 2>&1 || true; }
trap cleanup EXIT

if [[ "${SKIP_BUILD:-}" != 1 ]]; then
    # The build arguments the release passes, so a local build has no empty label: the commit's time
    # (not the clock's, so a rebuild of one commit is labelled the same) and the commit.
    revision="$(git rev-parse HEAD)"
    created="$(git show -s --format=%cI "${revision}")"
    # BuildKit uses the base without adding it to the image list, so the comparison below would not find
    # it afterwards: download it here, only when it is absent, and say so if that fails.
    base_to_build="$(python3 scripts/image_inputs.py base)"
    if ! docker image inspect "${base_to_build}" >/dev/null 2>&1 && ! docker pull --quiet "${base_to_build}" >/dev/null; then
        echo "FAIL: could not download the base image ${base_to_build}; nothing was built or tested" >&2
        exit 1
    fi
    docker build --tag "${image}" --build-arg BUILD_DATE="${created}" --build-arg VCS_REF="${revision}" --build-arg VERSION="local" .
fi

# The image is the pinned base plus the one pgvector layer, with the base's config: the Dockerfile
# policy cannot see what a RUN changes, so compare what was built with the base it names.
base="$(python3 scripts/image_inputs.py base)"
# With SKIP_BUILD=1 this script downloads nothing: a missing base is a clear failure that names the
# command (a build downloads the base above, in a step of its own, so a failed pull is not read as a bad image).
inspected="$(mktemp -d)"
trap 'rm -rf "${inspected}"; cleanup' EXIT
if ! docker image inspect "${base}" >"${inspected}/base.json" 2>/dev/null; then
    echo "FAIL: the base image ${base} is not present locally; download it first with \`docker pull ${base}\` (a build downloads it first)" >&2
    exit 1
fi
if ! docker image inspect "${image}" >"${inspected}/image.json" 2>/dev/null; then
    echo "FAIL: image ${image} is not present locally; build it first with \`just image\` (SKIP_BUILD=1 reuses an existing image)" >&2
    exit 1
fi
python3 scripts/image_inputs.py compare-base "${inspected}/base.json" "${inspected}/image.json"
# Its labels name that base and the project's license, and none of created, revision and version is empty.
python3 scripts/image_inputs.py image-labels "${inspected}/image.json"

docker run --detach --name "${container}" \
    --env POSTGRES_PASSWORD=smoke --env POSTGRES_DB=groovemap \
    --env POSTGRES_INITDB_ARGS="--locale-provider=libc --locale=en_US.UTF-8" \
    "${image}" -c shared_preload_libraries=pg_stat_statements -c pg_stat_statements.track_utility=off >/dev/null

# Wait for the server the entrypoint leaves running, over TCP. While it initialises the cluster the
# entrypoint runs a temporary server that listens only on the unix socket (listen_addresses=''),
# then stops it, so a check over the socket can pass before the real server starts. Only the final
# server answers on 127.0.0.1. A server that never answers, or a container that exits, fails here.
ready=false
for _ in $(seq 60); do
    if docker exec "${container}" pg_isready --quiet --host 127.0.0.1 --username postgres --dbname groovemap >/dev/null 2>&1; then
        ready=true
        break
    fi
    [[ "$(docker inspect --format '{{.State.Running}}' "${container}" 2>/dev/null)" == true ]] || break
    sleep 1
done
if [[ "${ready}" != true ]]; then
    echo "${image} never accepted TCP connections on 127.0.0.1 in ${container}; its log:" >&2
    docker logs "${container}" >&2 || true
    exit 1
fi

# The release version's MAJOR.MINOR is the PostgreSQL release the base actually ships.
want_postgres="$(python3 scripts/image_inputs.py postgres-version)"
have_postgres="$(docker exec "${container}" psql -U postgres -d groovemap -Atc 'SHOW server_version' | cut -d' ' -f1)"
# A base that moved to a new minor (Dependabot bumps only the digest) fails here until the version
# metadata follows: `just bump-postgres` makes that edit. A new major is a migration, not a bump.
if [[ "${have_postgres}" != "${want_postgres}" ]]; then
    echo "the image runs PostgreSQL ${have_postgres}, but pyproject's version says ${want_postgres}" >&2
    if [[ "${have_postgres%%.*}" == "${want_postgres%%.*}" ]]; then
        echo "run: just bump-postgres ${have_postgres}   (sets the version, uv.lock, README.md and a CHANGELOG.md entry)" >&2
    else
        echo "PostgreSQL ${have_postgres%%.*} is another major: a move between majors is a pg_upgrade migration, not a version bump (just collation-proof)" >&2
    fi
    exit 1
fi

# The extension a fresh CREATE EXTENSION installs is the release the Dockerfile pins.
want_vector="$(python3 scripts/image_inputs.py pgvector-version)"

# The nearest five rows to [3,1,2] by cosine distance are 94, 67, 81, 54 and 183, and the sixth
# (27) is 5% further than the fifth: no two of the first six are tied (ARRAY[g, 2g, g % 7] put six
# rows at one distance), so the HNSW scan and the exact scan must name the same rows in the same
# order. smoke_scan reports which plan the session's settings pick and the ids that plan returns.
actual="$(docker exec -i "${container}" psql -X -v ON_ERROR_STOP=1 -U postgres -d groovemap -Atq <<'SQL'
SELECT string_agg(name, ',' ORDER BY name) FROM pg_available_extensions WHERE name IN ('vector', 'pg_stat_statements');
CREATE EXTENSION vector;
CREATE EXTENSION pg_stat_statements;
SELECT extversion FROM pg_extension WHERE extname = 'vector';
SELECT '[1,2,3]'::vector <-> '[1,2,5]'::vector;
CREATE TABLE smoke (id int PRIMARY KEY, embedding vector(3));
INSERT INTO smoke SELECT g, ARRAY[g % 97 + 1, (g * 7) % 89 + 1, (g * 13) % 83 + 1]::real[]::vector FROM generate_series(1, 500) g;
CREATE INDEX smoke_hnsw ON smoke USING hnsw (embedding vector_cosine_ops);
ANALYZE smoke;
CREATE FUNCTION smoke_scan(OUT plan text, OUT ids text) LANGUAGE plpgsql AS $$
DECLARE
    nearest CONSTANT text := 'SELECT id FROM smoke ORDER BY embedding <=> ''[3,1,2]'' LIMIT 5';
BEGIN
    EXECUTE 'EXPLAIN (COSTS OFF, FORMAT JSON) ' || nearest INTO plan;
    plan := CASE
        WHEN plan LIKE '%"Index Name": "smoke_hnsw"%' THEN 'index smoke_hnsw'
        WHEN plan LIKE '%"Node Type": "Seq Scan"%' THEN 'seq scan'
        ELSE plan
    END;
    EXECUTE 'SELECT string_agg(id::text, '','') FROM (' || nearest || ') nearest' INTO ids;
END
$$;
SET enable_seqscan = off;
SELECT plan, ids FROM smoke_scan();
SET enable_seqscan = on;
SET enable_indexscan = off;
SELECT plan, ids FROM smoke_scan();
RESET enable_indexscan;
SELECT current_setting('pg_stat_statements.track_utility');
ALTER ROLE postgres PASSWORD 'never-recorded';
SELECT count(*) FROM pg_stat_statements WHERE query ILIKE '%never-recorded%' OR query ILIKE '%ALTER ROLE%';
SELECT count(*) FROM smoke WHERE id <= 250;
SELECT coalesce(sum(calls), 0) FROM pg_stat_statements WHERE query LIKE 'SELECT count(*) FROM smoke WHERE id <= $1%';
SELECT datlocprovider::text || ' ' || datcollate FROM pg_database WHERE datname = current_database();
SELECT ('a' < 'B')::text || ' ' || ('Z' < 'a')::text || ' ' || ('é' < 'f')::text;
SQL
)"
expected="pg_stat_statements,vector
${want_vector}
2
index smoke_hnsw|94,67,81,54,183
seq scan|94,67,81,54,183
off
0
250
1
c en_US.UTF-8
false true false"
if [[ "${actual}" != "${expected}" ]]; then
    printf 'smoke mismatch\n--- expected\n%s\n--- actual\n%s\n' "${expected}" "${actual}" >&2
    exit 1
fi

# halfvec is where the arm64 build of pgvector 1.0.0 broke (HALF_MAX is FLT16_MAX), and the vector checks
# above never touch it. Three thousand generated rows, an HNSW index the plan must use, the same five
# nearest rows as an exact scan made with index scans off, and the half-precision range: 65504 is
# accepted and 70000 is refused. The checks are a DO block that raises (a constant 1 / 0 would be folded
# while the statement is planned, not run), so psql's ON_ERROR_STOP fails the script with the reason.
docker exec -i "${container}" psql -X -v ON_ERROR_STOP=1 -U postgres -d groovemap -Atq >/dev/null <<'SQL'
CREATE TABLE smoke_half (id int PRIMARY KEY, embedding halfvec(4));
INSERT INTO smoke_half
SELECT g, ARRAY[(g * 37) % 1009, (g * 91) % 997, (g * 53) % 991, (g * 17) % 983]::real[]::halfvec
FROM generate_series(1, 3000) g;
CREATE INDEX smoke_half_hnsw ON smoke_half USING hnsw (embedding halfvec_l2_ops);
ANALYZE smoke_half;
DO $$
DECLARE
    nearest CONSTANT text := 'SELECT id FROM smoke_half ORDER BY embedding <-> ''[500,400,300,200]'' LIMIT 5';
    plan text;
    by_index text;
    by_scan text;
    accepted text;
BEGIN
    SET LOCAL hnsw.ef_search = 200;
    SET LOCAL enable_seqscan = off;
    EXECUTE 'EXPLAIN (COSTS OFF, FORMAT JSON) ' || nearest INTO plan;
    IF plan NOT LIKE '%"Index Name": "smoke_half_hnsw"%' THEN
        RAISE EXCEPTION 'the halfvec nearest-neighbour query did not use the HNSW index: %', plan;
    END IF;
    EXECUTE 'SELECT string_agg(id::text, '','') FROM (' || nearest || ') n' INTO by_index;
    SET LOCAL enable_seqscan = on;
    SET LOCAL enable_indexscan = off;
    EXECUTE 'EXPLAIN (COSTS OFF, FORMAT JSON) ' || nearest INTO plan;
    IF plan NOT LIKE '%"Node Type": "Seq Scan"%' THEN
        RAISE EXCEPTION 'the exact halfvec scan was not a sequential scan: %', plan;
    END IF;
    EXECUTE 'SELECT string_agg(id::text, '','') FROM (' || nearest || ') n' INTO by_scan;
    IF by_index IS DISTINCT FROM by_scan OR by_index IS NULL THEN
        RAISE EXCEPTION 'the halfvec HNSW index returned % but an exact scan returned %', by_index, by_scan;
    END IF;
    -- 65504 is the largest finite half-precision value (HALF_MAX) and is accepted; 70000 is refused (65505 rounds down to 65504, so it is accepted too).
    SELECT '[65504]'::halfvec::text INTO accepted;
    IF accepted IS DISTINCT FROM '[65504]' THEN
        RAISE EXCEPTION 'halfvec did not accept 65504: %', accepted;
    END IF;
    BEGIN
        PERFORM '[70000]'::halfvec;
        RAISE EXCEPTION 'halfvec accepted 70000, above the half-precision maximum';
    EXCEPTION WHEN numeric_value_out_of_range THEN
        NULL;
    END;
END
$$;
SQL

docker exec "${container}" test -s /usr/local/share/licenses/pgvector/LICENSE
if docker exec "${container}" sh -c 'command -v git || command -v gcc || command -v make'; then
    echo "a build tool was left in the image" >&2
    exit 1
fi
# The build tools are one apk virtual package, whatever compiler the Dockerfile names: it must be gone.
if docker exec "${container}" apk info --installed .pgvector-build-deps >/dev/null 2>&1; then
    echo "the .pgvector-build-deps packages were left in the image" >&2
    exit 1
fi
echo "ok: ${image} has pgvector ${want_vector} (HNSW agrees with an exact scan, for vector and halfvec) and pg_stat_statements (records queries, track_utility off), musl en_US.UTF-8 ordering, no toolchain"
