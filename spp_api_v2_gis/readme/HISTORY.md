### 19.0.2.0.4

- fix(security): apply k-anonymity suppression to registrant counts returned by the spatial-query, batch, and proximity endpoints. A client with `gis:read`/`statistics:read` could previously send tiny polygons or proximity buffers and read `total_count` (or the presence of accompanying `statistics`/`access_level`/`computed_at`/`query_method` metadata) to learn whether beneficiaries live at a precise location, even when the aggregate statistics were suppressed. When the count is below the caller's access-rule k-anonymity threshold (which includes genuinely empty areas), the response is now canonicalized: `total_count = 0`, a new `count_suppressed` flag is set, and every people-correlated field (`statistics`, `access_level`, `from_cache`, `computed_at`, `query_method`, `areas_matched`) is blanked to a fixed value, so a small region and an empty one are byte-identical and no field can be used as a presence oracle.

### 19.0.2.0.3

- fix(security): restrict spatial/proximity statistics to GIS-published indicators. Client-supplied `variables` were passed straight to the aggregation service, which resolves names via `sudo()` against all indicators and CEL variables, so a caller with only GIS/statistics read could request unpublished indicator or raw CEL variable names and receive their aggregates. Supplied variables are now filtered to the same GIS publication allowlist (`spp.indicator.is_published_gis`) already used for the default path. Unpublished names are dropped before aggregation.

### 19.0.2.0.2

- test(api_v2_gis): the "export with no data raises" test deactivates every `spp.gis.report` and `spp.gis.geofence` in the database, not only the ones it created. With an empty `layer_ids` the export collects all active reports, and a demo module in the same database (`spp_mis_demo_v2` ships four report records as data) supplied layers, so the expected error never came. No behaviour change (#443)

### 19.0.2.0.1

- fix: bind coordinate query parameters in the order the SQL expects
- fix: run the coordinate statistics query inside a savepoint so the area fallback stays reachable
- fix: run the coordinate proximity query inside a savepoint so the area fallback stays reachable
- fix: run the area fallback queries inside savepoints so a failed geometry cannot abort the transaction
- fix: run each batch geometry and the batch summary inside savepoints so one failed geometry cannot poison the rest of the batch
- fix: propagate statistics failures instead of mislabelling them as coordinate-query failures and retrying via the area fallback
- fix: add `geofence` and `incident` scope actions so geofence endpoints can be granted (`incident` prepares for the incidents API re-land)

### 19.0.2.0.0

- Initial migration to OpenSPP2
