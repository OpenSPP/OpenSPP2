# Part of OpenSPP. See LICENSE file for full copyright and licensing details.
"""Security: GIS spatial stats must honor the GIS publication boundary.

`request.variables` is client-supplied and flows to the aggregation service,
which resolves names via sudo() against all indicators and all CEL variables.
Only names an admin published to GIS (`spp.indicator.is_published_gis`) may be
computed: supplying an unpublished indicator name, or a raw CEL variable name,
must not return an aggregate for it across single, batch, or proximity queries.
"""

import json

from odoo.tests.common import TransactionCase, tagged

# Isolated South Pacific polygons so test queries do not overlap demo areas.
PUB_LARGE_POLYGON = {
    "type": "Polygon",
    "coordinates": [[[-140.1, -30.1], [-139.9, -30.1], [-139.9, -29.9], [-140.1, -29.9], [-140.1, -30.1]]],
}
PUB_LARGE_CENTER = [{"longitude": -140.0, "latitude": -30.0}]

PUB_SMALL_A_POLYGON = {
    "type": "Polygon",
    "coordinates": [[[-142.1, -30.1], [-141.9, -30.1], [-141.9, -29.9], [-142.1, -29.9], [-142.1, -30.1]]],
}
PUB_SMALL_B_POLYGON = {
    "type": "Polygon",
    "coordinates": [[[-144.1, -30.1], [-143.9, -30.1], [-143.9, -29.9], [-144.1, -29.9], [-144.1, -30.1]]],
}


@tagged("post_install", "-at_install")
class TestGisPublishedVariables(TransactionCase):
    """Supplied variables are restricted to the GIS-published allowlist."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Partner = cls.env["res.partner"]
        Indicator = cls.env["spp.indicator"]
        CelVariable = cls.env["spp.cel.variable"]

        cls.group = Partner.create({"name": "GIS Pub Group", "is_registrant": True, "is_group": True})
        cls.member = Partner.create({"name": "GIS Pub Member", "is_registrant": True, "is_group": False})
        if "spp.group.membership" in cls.env:
            cls.env["spp.group.membership"].create({"group": cls.group.id, "individual": cls.member.id})
        cls.registrant_ids = [cls.group.id, cls.member.id]

        def _make_var(name):
            return CelVariable.create(
                {
                    "name": name,
                    "cel_accessor": name,
                    "source_type": "aggregate",
                    "aggregate_type": "count",
                    "aggregate_target": "members",
                    "aggregate_filter": "true",
                    "value_type": "number",
                    "applies_to": "group",
                    "state": "active",
                }
            )

        # Published-to-GIS indicator (allowed).
        cls.published_var = _make_var("gis_pub_var")
        cls.published = Indicator.create(
            {
                "name": "gis_published_stat",
                "label": "GIS Published Stat",
                "variable_id": cls.published_var.id,
                "format": "count",
                "is_published_gis": True,
            }
        )
        # Indicator NOT published to GIS (must be denied).
        cls.unpublished_var = _make_var("gis_unpub_var")
        cls.unpublished = Indicator.create(
            {
                "name": "gis_unpublished_stat",
                "label": "GIS Unpublished Stat",
                "variable_id": cls.unpublished_var.id,
                "format": "count",
                "is_published_gis": False,
            }
        )
        # Raw CEL variable, never surfaced as a GIS indicator (must be denied).
        cls.raw_var = _make_var("gis_raw_cel_var")

        # Populated areas for end-to-end single, batch, and proximity tests.
        # Large area holds >= k registrants so k-anonymity suppression does not
        # blank statistics; small A + small B are each < k but combine to >= k.
        k = cls.env["spp.metric.privacy"].DEFAULT_K_THRESHOLD
        cls.large_area_count = max(k, 5)
        cls.small_area_count = max(1, (cls.large_area_count + 1) // 2)

        cls.area_large = cls._create_area_with_registrants(
            "GIS Pub Large Area", "GIS-PUB-LARGE-001", PUB_LARGE_POLYGON, cls.large_area_count
        )
        cls.area_small_a = cls._create_area_with_registrants(
            "GIS Pub Small Area A", "GIS-PUB-SMALL-A", PUB_SMALL_A_POLYGON, cls.small_area_count
        )
        cls.area_small_b = cls._create_area_with_registrants(
            "GIS Pub Small Area B", "GIS-PUB-SMALL-B", PUB_SMALL_B_POLYGON, cls.small_area_count
        )

    @classmethod
    def _create_area_with_registrants(cls, name, code, polygon, count):
        area = cls.env["spp.area"].create({"draft_name": name, "code": code})
        cls.env.cr.execute(
            """
            UPDATE spp_area
            SET geo_polygon = ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326)
            WHERE id = %s
            """,
            [json.dumps(polygon), area.id],
        )
        Partner = cls.env["res.partner"]
        group = Partner.create(
            {
                "name": f"{name} Group",
                "is_registrant": True,
                "is_group": True,
                "area_id": area.id,
            }
        )
        for idx in range(count - 1):
            member = Partner.create(
                {
                    "name": f"{name} Member {idx}",
                    "is_registrant": True,
                    "is_group": False,
                    "area_id": area.id,
                }
            )
            if "spp.group.membership" in cls.env:
                cls.env["spp.group.membership"].create({"group": group.id, "individual": member.id})
        return area

    def _service(self):
        from ..services.spatial_query_service import SpatialQueryService

        return SpatialQueryService(self.env)

    def _flat_stat_keys(self, result):
        return {k for k in result.get("statistics", {}) if k != "_grouped"}

    def test_unpublished_indicator_name_is_not_computed(self):
        result = self._service()._compute_statistics(self.registrant_ids, ["gis_unpublished_stat"])
        self.assertNotIn("gis_unpublished_stat", self._flat_stat_keys(result))

    def test_raw_cel_variable_name_is_not_computed(self):
        result = self._service()._compute_statistics(self.registrant_ids, ["gis_raw_cel_var"])
        self.assertNotIn("gis_raw_cel_var", self._flat_stat_keys(result))

    def test_published_indicator_name_is_computed(self):
        result = self._service()._compute_statistics(self.registrant_ids, ["gis_published_stat"])
        self.assertIn("gis_published_stat", self._flat_stat_keys(result))

    def test_default_path_uses_published_only(self):
        result = self._service()._compute_statistics(self.registrant_ids, [])
        keys = self._flat_stat_keys(result)
        self.assertIn("gis_published_stat", keys)
        self.assertNotIn("gis_unpublished_stat", keys)

    def test_mixed_list_keeps_published_drops_unpublished(self):
        # Smuggling an unpublished name alongside a published one must not leak
        # the unpublished aggregate; the published one is still returned.
        result = self._service()._compute_statistics(
            self.registrant_ids, ["gis_published_stat", "gis_unpublished_stat", "gis_raw_cel_var"]
        )
        keys = self._flat_stat_keys(result)
        self.assertIn("gis_published_stat", keys)
        self.assertNotIn("gis_unpublished_stat", keys)
        self.assertNotIn("gis_raw_cel_var", keys)

    def test_query_statistics_filters_unpublished_and_raw_variables(self):
        """Single spatial query enforces the GIS publication allowlist."""
        service = self._service()
        mixed = service.query_statistics(
            geometry=PUB_LARGE_POLYGON,
            variables=["gis_published_stat", "gis_unpublished_stat", "gis_raw_cel_var"],
        )
        self.assertFalse(mixed["count_suppressed"])
        self.assertEqual(mixed["total_count"], self.large_area_count)
        keys = self._flat_stat_keys(mixed)
        self.assertIn("gis_published_stat", keys)
        self.assertNotIn("gis_unpublished_stat", keys)
        self.assertNotIn("gis_raw_cel_var", keys)

        denied = service.query_statistics(
            geometry=PUB_LARGE_POLYGON,
            variables=["gis_unpublished_stat", "gis_raw_cel_var"],
        )
        self.assertFalse(denied["count_suppressed"])
        self.assertEqual(denied["statistics"], {})

    def test_query_statistics_batch_filters_unpublished_and_raw_variables(self):
        """Batch spatial query enforces the GIS publication allowlist on items and summary."""
        service = self._service()
        mixed_vars = ["gis_published_stat", "gis_unpublished_stat", "gis_raw_cel_var"]

        large_batch = service.query_statistics_batch(
            geometries=[{"id": "large", "geometry": PUB_LARGE_POLYGON}],
            variables=mixed_vars,
        )
        item = large_batch["results"][0]
        self.assertFalse(item["count_suppressed"])
        item_keys = self._flat_stat_keys(item)
        self.assertIn("gis_published_stat", item_keys)
        self.assertNotIn("gis_unpublished_stat", item_keys)
        self.assertNotIn("gis_raw_cel_var", item_keys)

        summary = large_batch["summary"]
        self.assertFalse(summary["count_suppressed"])
        summary_keys = self._flat_stat_keys(summary)
        self.assertIn("gis_published_stat", summary_keys)
        self.assertNotIn("gis_unpublished_stat", summary_keys)
        self.assertNotIn("gis_raw_cel_var", summary_keys)

        # Two small geometries that are each suppressed still filter the
        # unsuppressed deduplicated summary through the GIS publication allowlist.
        combined_batch = service.query_statistics_batch(
            geometries=[
                {"id": "small_a", "geometry": PUB_SMALL_A_POLYGON},
                {"id": "small_b", "geometry": PUB_SMALL_B_POLYGON},
            ],
            variables=mixed_vars,
        )
        for small_item in combined_batch["results"]:
            self.assertTrue(small_item["count_suppressed"])
            self.assertEqual(small_item["statistics"], {})
        combined_summary = combined_batch["summary"]
        self.assertFalse(combined_summary["count_suppressed"])
        combined_keys = self._flat_stat_keys(combined_summary)
        self.assertIn("gis_published_stat", combined_keys)
        self.assertNotIn("gis_unpublished_stat", combined_keys)
        self.assertNotIn("gis_raw_cel_var", combined_keys)

    def test_query_proximity_filters_unpublished_and_raw_variables(self):
        """Proximity query enforces the GIS publication allowlist."""
        service = self._service()
        mixed = service.query_proximity(
            reference_points=PUB_LARGE_CENTER,
            radius_km=20.0,
            relation="within",
            variables=["gis_published_stat", "gis_unpublished_stat", "gis_raw_cel_var"],
        )
        self.assertFalse(mixed["count_suppressed"])
        self.assertEqual(mixed["total_count"], self.large_area_count)
        keys = self._flat_stat_keys(mixed)
        self.assertIn("gis_published_stat", keys)
        self.assertNotIn("gis_unpublished_stat", keys)
        self.assertNotIn("gis_raw_cel_var", keys)

        denied = service.query_proximity(
            reference_points=PUB_LARGE_CENTER,
            radius_km=20.0,
            relation="within",
            variables=["gis_unpublished_stat", "gis_raw_cel_var"],
        )
        self.assertFalse(denied["count_suppressed"])
        self.assertEqual(denied["statistics"], {})
