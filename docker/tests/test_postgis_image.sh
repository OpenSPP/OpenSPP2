#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 1 ]]; then
	printf 'Usage: %s IMAGE_REF\n' "$0" >&2
	exit 2
fi

image_ref="$1"
container_name="openspp-postgis-smoke-$$"

cleanup() {
	if docker container inspect "$container_name" >/dev/null 2>&1; then
		docker stop "$container_name" >/dev/null
	fi
}
trap cleanup EXIT

printf 'Checking PostgreSQL binary version\n'
postgres_version=$(docker run --rm --platform linux/amd64 --entrypoint postgres "$image_ref" --version)
if [[ "$postgres_version" != 'postgres (PostgreSQL) 18.6' ]]; then
	printf 'Unexpected PostgreSQL version: %s\n' "$postgres_version" >&2
	exit 1
fi

docker run -d --rm --platform linux/amd64 \
	--name "$container_name" \
	-e POSTGRES_USER=odoo \
	-e POSTGRES_PASSWORD=test-password \
	-e POSTGRES_DB=openspp \
	"$image_ref" >/dev/null

printf 'Waiting for PostgreSQL startup\n'
ready=0
for _ in {1..60}; do
	# The entrypoint first runs a temporary server to install PostGIS. Wait for
	# that initialization to finish before querying the final server.
	startup_log=$(docker logs "$container_name" 2>&1)
	if [[ "$startup_log" == *'PostgreSQL init process complete; ready for start up.'* ]] &&
		docker exec "$container_name" psql -U odoo -d openspp -Atqc 'SELECT 1' >/dev/null 2>&1; then
		ready=1
		break
	fi
	sleep 1
done
if [[ "$ready" -ne 1 ]]; then
	docker logs "$container_name" >&2
	printf 'PostGIS database did not become ready\n' >&2
	exit 1
fi

printf 'Checking PostGIS extensions and spatial functions\n'
extensions=$(docker exec "$container_name" psql -U odoo -d openspp -Atqc \
	"SELECT string_agg(name, ',' ORDER BY name) FROM pg_available_extensions WHERE name IN ('address_standardizer', 'postgis', 'postgis_tiger_geocoder')")
if [[ "$extensions" != 'address_standardizer,postgis,postgis_tiger_geocoder' ]]; then
	printf 'Expected PostGIS 3.6 extensions are unavailable: %s\n' "$extensions" >&2
	exit 1
fi

installed_postgis=$(docker exec "$container_name" psql -U odoo -d openspp -Atqc \
	"SELECT extname FROM pg_extension WHERE extname = 'postgis'")
if [[ "$installed_postgis" != 'postgis' ]]; then
	printf 'PostGIS was not installed by database initialization\n' >&2
	exit 1
fi

docker exec "$container_name" psql -v ON_ERROR_STOP=1 -U odoo -d openspp -q \
	-c 'CREATE TABLE postgis_smoke (id integer PRIMARY KEY, geom geometry(Point, 4326))' \
	-c 'INSERT INTO postgis_smoke VALUES (1, ST_SetSRID(ST_MakePoint(1, 2), 4326))' >/dev/null

postgis_version=$(docker exec "$container_name" psql -U odoo -d openspp -Atqc \
	'SELECT PostGIS_Lib_Version()')
if [[ "$postgis_version" != '3.6.4' ]]; then
	printf 'Unexpected PostGIS version: %s\n' "$postgis_version" >&2
	exit 1
fi

printf 'Checking spatial backup and restore\n'
docker exec "$container_name" sh -ec \
	'pg_dump -U odoo -Fc -t public.postgis_smoke -f /tmp/postgis-smoke.dump openspp && psql -v ON_ERROR_STOP=1 -U odoo -d openspp -q -c "DROP TABLE postgis_smoke" && pg_restore -e -U odoo --no-owner -d openspp /tmp/postgis-smoke.dump'

restored_point=$(docker exec "$container_name" psql -U odoo -d openspp -Atqc \
	'SELECT ST_AsText(geom) FROM postgis_smoke WHERE id = 1')
if [[ "$restored_point" != 'POINT(1 2)' ]]; then
	printf 'Spatial backup/restore check failed: %s\n' "$restored_point" >&2
	exit 1
fi

printf 'PostgreSQL %s, PostGIS %s, spatial backup/restore: passed\n' \
	"$postgres_version" "$postgis_version"
