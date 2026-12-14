#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 2 ]]; then
	printf 'Usage: %s OLD_IMAGE_REF NEW_IMAGE_REF\n' "$0" >&2
	exit 2
fi

old_image="$1"
new_image="$2"
volume_name="openspp-postgis-upgrade-$$"
old_container="${volume_name}-old"
new_container="${volume_name}-new"

cleanup() {
	for container_name in "$new_container" "$old_container"; do
		if docker container inspect "$container_name" >/dev/null 2>&1; then
			docker rm -f "$container_name" >/dev/null
		fi
	done
	if docker volume inspect "$volume_name" >/dev/null 2>&1; then
		docker volume rm "$volume_name" >/dev/null
	fi
}
trap cleanup EXIT

wait_for_database() {
	local container_name="$1"
	local initial_start="$2"
	local startup_log
	for _ in {1..60}; do
		if [[ "$initial_start" == yes ]]; then
			startup_log=$(docker logs "$container_name" 2>&1)
			if [[ "$startup_log" != *'PostgreSQL init process complete; ready for start up.'* ]]; then
				sleep 1
				continue
			fi
		fi
		if docker exec "$container_name" psql -U odoo -d openspp -Atqc 'SELECT 1' >/dev/null 2>&1; then
			return 0
		fi
		sleep 1
	done
	docker logs "$container_name" >&2
	printf 'PostGIS database did not become ready\n' >&2
	return 1
}

docker volume create "$volume_name" >/dev/null
docker run -d --platform linux/amd64 --name "$old_container" \
	--mount "type=volume,source=$volume_name,target=/var/lib/postgresql" \
	-e POSTGRES_USER=odoo -e POSTGRES_PASSWORD=test-password -e POSTGRES_DB=openspp \
	"$old_image" >/dev/null
wait_for_database "$old_container" yes

printf 'Creating indexed spatial data on PostGIS 3.6\n'
docker exec "$old_container" psql -v ON_ERROR_STOP=1 -U odoo -d openspp -q \
	-c 'CREATE TABLE upgrade_probe (id integer PRIMARY KEY, geom geometry(Point, 4326))' \
	-c 'INSERT INTO upgrade_probe VALUES (1, ST_SetSRID(ST_MakePoint(1, 2), 4326))' \
	-c 'CREATE INDEX upgrade_probe_geom_idx ON upgrade_probe USING gist (geom)' >/dev/null

tiger=$(docker exec "$old_container" psql -U odoo -d openspp -Atqc \
	"SELECT extname FROM pg_extension WHERE extname = 'postgis_tiger_geocoder'")
if [[ "$tiger" != postgis_tiger_geocoder ]]; then
	printf 'Expected the PostGIS 3.6 image to install the TIGER extension\n' >&2
	exit 1
fi

# This scratch database has no TIGER data. Real databases need a usage review.
docker exec "$old_container" psql -v ON_ERROR_STOP=1 -U odoo -d openspp -q \
	-c 'DROP EXTENSION postgis_tiger_geocoder RESTRICT' >/dev/null
docker exec "$old_container" psql -v ON_ERROR_STOP=1 -U odoo -d template_postgis -q \
	-c 'DROP EXTENSION postgis_tiger_geocoder RESTRICT' >/dev/null
docker stop "$old_container" >/dev/null

printf 'Starting the existing volume on official PostGIS 3.7\n'
docker run -d --platform linux/amd64 --name "$new_container" \
	--mount "type=volume,source=$volume_name,target=/var/lib/postgresql" \
	-e POSTGRES_USER=odoo -e POSTGRES_PASSWORD=test-password -e POSTGRES_DB=openspp \
	"$new_image" >/dev/null
wait_for_database "$new_container" no

update_output=$(docker exec "$new_container" update-postgis.sh 2>&1) || {
	printf '%s\n' "$update_output" >&2
	exit 1
}
if [[ "$update_output" == *WARNING* || "$update_output" == *ERROR* ]]; then
	printf 'PostGIS update reported a warning or error:\n%s\n' "$update_output" >&2
	exit 1
fi

postgis_version=$(docker exec "$new_container" psql -U odoo -d openspp -Atqc \
	'SELECT PostGIS_Lib_Version()')
if [[ ! "$postgis_version" =~ ^3\.7\.[0-9]+$ ]]; then
	printf 'Unexpected PostGIS version: %s\n' "$postgis_version" >&2
	exit 1
fi

extension_versions=$(docker exec "$new_container" psql -U odoo -d openspp -Atqc \
	"SELECT (SELECT extversion FROM pg_extension WHERE extname = 'postgis') || '|' || (SELECT extversion FROM pg_extension WHERE extname = 'postgis_topology')")
if [[ "$extension_versions" != "$postgis_version|$postgis_version" ]]; then
	printf 'PostGIS extensions were not upgraded: %s\n' "$extension_versions" >&2
	exit 1
fi

unsupported_extensions=$(docker exec "$new_container" psql -U odoo -d openspp -Atqc \
	"SELECT string_agg(extname, ',' ORDER BY extname) FROM pg_extension WHERE extname IN ('postgis_tiger_geocoder', 'address_standardizer', 'address_standardizer_data_us')")
if [[ -n "$unsupported_extensions" ]]; then
	printf 'Unsupported extensions remain installed: %s\n' "$unsupported_extensions" >&2
	exit 1
fi

restored_data=$(docker exec "$new_container" psql -U odoo -d openspp -Atqc \
	"SELECT ST_AsText(geom), (SELECT indisvalid FROM pg_index WHERE indexrelid = 'upgrade_probe_geom_idx'::regclass) FROM upgrade_probe WHERE id = 1")
if [[ "$restored_data" != 'POINT(1 2)|t' ]]; then
	printf 'Spatial row or index did not survive the upgrade: %s\n' "$restored_data" >&2
	exit 1
fi

printf 'Existing spatial data, index, and PostGIS extensions: passed\n'
