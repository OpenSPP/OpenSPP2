# Part of OpenSPP. See LICENSE file for full copyright and licensing details.
"""
Integration tests using MIS Demo V2 data.

These tests use the realistic demo data generator from spp_mis_demo_v2 to test
aggregation service functionality with real-world data patterns including:
- Hierarchical administrative areas (Philippines: Region -> Province -> Municipality)
- Realistic demographic distributions (gender, UNICEF/WHO age groups, registrant type)
- Multiple programs with enrollments
- GPS coordinates for spatial queries
"""

import json
import logging
import time
import unittest

from odoo import Command
from odoo.exceptions import ValidationError
from odoo.tests.common import TransactionCase, tagged

_logger = logging.getLogger(__name__)


@tagged("post_install", "-at_install")
class TestAggregationIntegrationDemo(TransactionCase):
    """Integration tests for aggregation service using MIS demo data."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()

        # Explicit module dependency guard for standalone spp_analytics test runs
        if "spp.mis.demo.generator" not in cls.env:
            raise unittest.SkipTest("spp_mis_demo_v2 module not installed - integration tests skipped")

        # Generate MIS demo data using current generator contract (PHL curated hierarchy + blueprints)
        _logger.info("Generating MIS demo data for integration tests...")
        cls.demo_wizard = cls.env["spp.mis.demo.generator"].create(
            {
                "name": "Integration Test Demo",
                "demo_mode": "testing",
                "install_logic_packs": False,
                "include_test_personas": False,
                "create_demo_programs": True,
                "enroll_demo_stories": True,
                "create_story_payments": False,
                "generate_volume": True,
                "create_cycles": False,
                "cycles_per_program": 0,
                "create_event_data": False,
                "create_change_requests": False,
                "create_fairness_analysis": False,
                "load_geographic_data": True,
                "country_code": "phl",
                "generate_grm_demo": False,
                "generate_case_demo": False,
                "generate_claim169_demo": False,
                "generate_credentials_for_stories": False,
            }
        )

        cls.demo_wizard.action_generate()
        _logger.info("MIS demo data generation complete")

        # Get references to key models
        cls.service = cls.env["spp.analytics.service"]
        cls.scope_model = cls.env["spp.analytics.scope"]
        cls.access_rule_model = cls.env["spp.analytics.access.rule"]
        cls.area_model = cls.env["spp.area"]
        cls.partner_model = cls.env["res.partner"]
        cls.dimension_model = cls.env["spp.demographic.dimension"]

        # Scope loaded areas to Philippines demo data (PHL hierarchy: 0=region, 1=province, 2=municipality)
        phl_prefix = "area_phl_"
        phl_area_imd = (
            cls.env["ir.model.data"]
            .search(
                [
                    ("module", "=", "spp_demo"),
                    ("model", "=", "spp.area"),
                    ("name", "=like", f"{phl_prefix}%"),
                ]
            )
            .filtered(lambda rec: rec.name.startswith(phl_prefix))
        )
        cls.phl_areas = cls.area_model.browse(phl_area_imd.mapped("res_id")).exists().sorted("id")
        cls.region_areas = cls.phl_areas.filtered(lambda a: a.area_level == 0)
        cls.province_areas = cls.phl_areas.filtered(lambda a: a.area_level == 1)
        cls.municipality_areas = cls.phl_areas.filtered(lambda a: a.area_level == 2)

        # Demo registrant references
        cls.all_registrants = cls.partner_model.search([("is_registrant", "=", True)])
        cls.all_individuals = cls.partner_model.search([("is_registrant", "=", True), ("is_group", "=", False)])
        cls.all_groups = cls.partner_model.search([("is_registrant", "=", True), ("is_group", "=", True)])

        # Active built-in dimension records
        cls.dim_gender = cls.dimension_model.get_by_name("gender")
        cls.dim_area = cls.dimension_model.get_by_name("area")
        cls.dim_age_group = cls.dimension_model.get_by_name("age_group")
        cls.dim_registrant_type = cls.dimension_model.get_by_name("registrant_type")

        _logger.info(
            "Test setup complete: %d registrants (%d groups, %d individuals), %d PHL areas "
            "(%d regions, %d provinces, %d municipalities)",
            len(cls.all_registrants),
            len(cls.all_groups),
            len(cls.all_individuals),
            len(cls.phl_areas),
            len(cls.region_areas),
            len(cls.province_areas),
            len(cls.municipality_areas),
        )

    def _create_user_access_rule(self, user, access_level="aggregate", minimum_k_anonymity=5, **extra):
        vals = {
            "name": f"Test Rule ({user.login}, {access_level}, k={minimum_k_anonymity})",
            "user_id": user.id,
            "access_level": access_level,
            "minimum_k_anonymity": minimum_k_anonymity,
        }
        vals.update(extra)
        return self.access_rule_model.create(vals)

    def _create_restricted_user(self, name, login, minimum_k_anonymity=5, access_level="aggregate", **rule_extra):
        user = self.env["res.users"].create(
            {
                "name": name,
                "login": login,
                "email": f"{login}@example.com",
                "group_ids": [Command.set([self.env.ref("base.group_user").id])],
            }
        )
        self._create_user_access_rule(
            user,
            access_level=access_level,
            minimum_k_anonymity=minimum_k_anonymity,
            **rule_extra,
        )
        return user

    def _find_populated_area(self, areas, include_children=True, min_count=1, max_count=None, individuals_only=False):
        area_op = "child_of" if include_children else "="
        for area in areas:
            domain = [("is_registrant", "=", True), ("area_id", area_op, area.id)]
            if individuals_only:
                domain.append(("is_group", "=", False))
            count = self.partner_model.search_count(domain)
            if count >= min_count and (max_count is None or count <= max_count):
                return area
        return self.area_model.browse()

    def test_area_based_aggregation_region_level(self):
        """Test aggregation at top-level PHL region (area_level=0) with hierarchical rollup."""
        self.assertEqual(self.demo_wizard.state, "completed")
        self.assertTrue(self.region_areas, "PHL demo data should load top-level regions (area_level=0)")
        self.assertTrue(self.province_areas, "PHL demo data should load provinces (area_level=1)")
        self.assertTrue(self.municipality_areas, "PHL demo data should load municipalities (area_level=2)")

        region = self.env.ref("spp_demo.area_phl_ph13")
        self.assertIn(region, self.region_areas)

        scope = self.scope_model.create(
            {
                "name": f"Test Region: {region.draft_name}",
                "scope_type": "area",
                "area_id": region.id,
                "include_child_areas": True,
            }
        )

        # Default access level without an explicit rule is aggregate-only
        result = self.service.compute_aggregation(scope)

        self.assertGreater(result["total_count"], 0, "Should have registrants in NCR region")
        self.assertEqual(result["access_level"], "aggregate", "Default access level should be aggregate")
        self.assertIn("computed_at", result)
        self.assertFalse(result["from_cache"], "First query should not be cached")

        region_registrants = self.partner_model.search(
            [
                ("is_registrant", "=", True),
                ("area_id", "child_of", region.id),
            ]
        )
        self.assertEqual(
            result["total_count"],
            len(region_registrants),
            "Region scope should include all descendant areas",
        )

        # Explicit individual access rule elevates access_level to individual
        self._create_user_access_rule(self.env.user, access_level="individual", minimum_k_anonymity=1)
        result_individual = self.service.compute_aggregation(scope, use_cache=False)
        self.assertEqual(result_individual["access_level"], "individual")
        self.assertEqual(result_individual["total_count"], len(region_registrants))

    def test_area_based_aggregation_province_level(self):
        """Test aggregation at province level (area_level=1) rolling up child municipalities."""
        self.assertTrue(self.province_areas, "PHL demo data should load provinces")
        province = self.env.ref("spp_demo.area_phl_ph04034")  # Laguna
        self.assertIn(province, self.province_areas)

        scope = self.scope_model.create(
            {
                "name": f"Test Province: {province.draft_name}",
                "scope_type": "area",
                "area_id": province.id,
                "include_child_areas": True,
            }
        )

        result = self.service.compute_aggregation(scope)
        self.assertGreater(result["total_count"], 0, "Should have registrants in Laguna province")

        province_registrants = self.partner_model.search(
            [
                ("is_registrant", "=", True),
                ("area_id", "child_of", province.id),
            ]
        )
        self.assertEqual(result["total_count"], len(province_registrants))

        # Parent region count must be at least the child province count
        parent_region = province.parent_id
        self.assertTrue(parent_region, "Province should have a parent region")
        region_result = self.service.compute_for_area(parent_region.id, include_children=True)
        self.assertGreaterEqual(region_result["total_count"], result["total_count"])

    def test_multi_dimensional_breakdown_gender_x_area(self):
        """Test 2D breakdown: gender x area with group-to-individual expansion."""
        self.assertTrue(self.dim_gender, "Built-in gender dimension should be active")
        self.assertTrue(self.dim_area, "Built-in area dimension should be active")

        self._create_user_access_rule(self.env.user, access_level="individual", minimum_k_anonymity=1)
        region = self.env.ref("spp_demo.area_phl_ph13")

        scope = self.scope_model.create(
            {
                "name": "Test 2D: Gender x Area",
                "scope_type": "area",
                "area_id": region.id,
                "include_child_areas": True,
            }
        )

        result = self.service.compute_aggregation(
            scope,
            group_by=["gender", "area"],
        )

        self.assertIn("breakdown", result, "Should have breakdown cells")
        self.assertGreater(len(result["breakdown"]), 0, "Should have breakdown cells")

        for cell_key, cell in result["breakdown"].items():
            self.assertEqual(len(cell_key.split("|")), 2, "2D breakdown key should have 2 parts")
            self.assertIsInstance(cell["count"], int)
            self.assertGreater(cell["count"], 0)
            self.assertIn("labels", cell)
            self.assertEqual(list(cell["labels"].keys()), ["gender", "area"])
            self.assertIn("value", cell["labels"]["gender"])
            self.assertIn("display", cell["labels"]["gender"])
            self.assertIn("value", cell["labels"]["area"])
            self.assertIn("display", cell["labels"]["area"])
            self.assertNotEqual(
                cell["labels"]["area"]["value"],
                "unknown",
                "Expanded individual members should inherit area_id from their household",
            )

        # gender applies_to='individuals', so groups expand to unique individual members
        expected_individuals = self.partner_model.search(
            [
                ("is_registrant", "=", True),
                ("is_group", "=", False),
                ("area_id", "child_of", region.id),
            ]
        )
        total_from_cells = sum(cell["count"] for cell in result["breakdown"].values())
        self.assertEqual(
            total_from_cells,
            len(expected_individuals),
            "Individual-scoped breakdown should match unique individual count in region",
        )
        self.assertLess(
            total_from_cells,
            result["total_count"],
            "Scope total_count includes household groups in addition to individuals",
        )

    def test_multi_dimensional_breakdown_three_dimensions(self):
        """Test 3D breakdown (max dimensions): gender x age_group x area, plus dimension guards."""
        self.assertTrue(self.dim_gender, "Built-in gender dimension should be active")
        self.assertTrue(self.dim_age_group, "Built-in age_group dimension should be active")
        self.assertTrue(self.dim_area, "Built-in area dimension should be active")

        self._create_user_access_rule(self.env.user, access_level="individual", minimum_k_anonymity=1)
        province = self.env.ref("spp_demo.area_phl_ph04034")  # Laguna

        scope = self.scope_model.create(
            {
                "name": "Test 3D: Gender x Age Group x Area",
                "scope_type": "area",
                "area_id": province.id,
                "include_child_areas": True,
            }
        )

        result = self.service.compute_aggregation(
            scope,
            group_by=["gender", "age_group", "area"],
        )

        self.assertIn("breakdown", result)
        self.assertGreater(len(result["breakdown"]), 0)

        for cell_key, cell in result["breakdown"].items():
            self.assertEqual(len(cell_key.split("|")), 3)
            self.assertEqual(list(cell["labels"].keys()), ["gender", "age_group", "area"])
            self.assertIsInstance(cell["count"], int)

        expected_individuals = self.partner_model.search(
            [
                ("is_registrant", "=", True),
                ("is_group", "=", False),
                ("area_id", "child_of", province.id),
            ]
        )
        self.assertEqual(
            sum(cell["count"] for cell in result["breakdown"].values()),
            len(expected_individuals),
        )

        # More than MAX_GROUP_BY_DIMENSIONS (3) must be rejected
        with self.assertRaises(ValidationError):
            self.service.compute_aggregation(
                scope,
                group_by=["gender", "age_group", "area", "registrant_type"],
            )

        # Inactive disability_status dimension must be rejected by default
        self.assertFalse(self.dimension_model.get_by_name("disability_status"))
        with self.assertRaises(ValidationError):
            self.service.compute_aggregation(scope, group_by=["disability_status"])

    def test_k_anonymity_suppression_with_realistic_data(self):
        """Test k-anonymity suppression with real demographic distributions."""
        restricted_user = self._create_restricted_user(
            "Test Researcher",
            "test_analytics_researcher",
            minimum_k_anonymity=5,
            access_level="aggregate",
        )

        # Pick a populated municipality where gender x age_group produces small (<5) cells
        small_area = self._find_populated_area(
            self.municipality_areas,
            include_children=False,
            min_count=4,
            max_count=14,
            individuals_only=True,
        )
        if not small_area:
            small_area = self._find_populated_area(
                self.municipality_areas,
                include_children=False,
                min_count=1,
                max_count=20,
                individuals_only=True,
            )
        self.assertTrue(small_area, "Demo data should have a small populated PHL municipality for k-anonymity testing")

        scope = self.scope_model.create(
            {
                "name": f"Test K-Anonymity: {small_area.draft_name}",
                "scope_type": "area",
                "area_id": small_area.id,
                "include_child_areas": False,
            }
        )

        result = self.service.with_user(restricted_user).compute_aggregation(
            scope,
            group_by=["gender", "age_group"],
        )

        self.assertEqual(result["access_level"], "aggregate")
        self.assertNotIn("registrant_ids", result)
        self.assertNotIn("partner_ids", result)
        self.assertGreater(len(result["breakdown"]), 0)

        suppressed_cells = 0
        visible_cells = 0
        for cell in result["breakdown"].values():
            if cell.get("suppressed"):
                suppressed_cells += 1
                self.assertEqual(cell["count"], "<5", "Suppressed cell count must be masked as '<5'")
                self.assertEqual(cell["statistics"], {})
                self.assertIn("original_key", cell)
            else:
                visible_cells += 1
                self.assertIsInstance(cell["count"], int)
                self.assertGreaterEqual(cell["count"], 5)

        _logger.info(
            "K-anonymity test (%s): %d visible cells, %d suppressed cells",
            small_area.draft_name,
            visible_cells,
            suppressed_cells,
        )

        self.assertGreater(
            suppressed_cells,
            0,
            "Should have suppressed small cells with minimum_k_anonymity=5",
        )

    def test_cache_behavior_repeated_queries(self):
        """Test that repeated queries use cache and action_refresh_cache invalidates it."""
        region = self.env.ref("spp_demo.area_phl_ph13")

        scope = self.scope_model.create(
            {
                "name": "Test Cache",
                "scope_type": "area",
                "area_id": region.id,
                "include_child_areas": True,
            }
        )

        # First query - should not be cached
        result1 = self.service.compute_aggregation(scope)
        self.assertFalse(result1["from_cache"])
        computed_at_1 = result1["computed_at"]

        # Second query - should be cached
        result2 = self.service.compute_aggregation(scope)
        self.assertTrue(result2["from_cache"])
        self.assertEqual(result2["computed_at"], computed_at_1)
        self.assertEqual(result2["total_count"], result1["total_count"])

        # Query with use_cache=False - should recompute
        result3 = self.service.compute_aggregation(scope, use_cache=False)
        self.assertFalse(result3["from_cache"])
        self.assertNotEqual(result3["computed_at"], computed_at_1)
        self.assertEqual(result3["total_count"], result1["total_count"])

        # Explicit cache invalidation forces recomputation on next cached query
        scope.action_refresh_cache()
        result4 = self.service.compute_aggregation(scope)
        self.assertFalse(result4["from_cache"])
        self.assertEqual(result4["total_count"], result1["total_count"])

    def test_cache_invalidation_different_breakdowns(self):
        """Test that cache properly differentiates breakdown dimensions."""
        region = self.env.ref("spp_demo.area_phl_ph13")

        scope = self.scope_model.create(
            {
                "name": "Test Cache Breakdown",
                "scope_type": "area",
                "area_id": region.id,
                "include_child_areas": True,
            }
        )

        # Query with gender breakdown
        result1 = self.service.compute_aggregation(scope, group_by=["gender"])
        self.assertFalse(result1["from_cache"])

        # Query with age_group breakdown - should NOT hit gender cache
        result2 = self.service.compute_aggregation(scope, group_by=["age_group"])
        self.assertFalse(result2["from_cache"])

        # Repeat gender query - SHOULD hit cache
        result3 = self.service.compute_aggregation(scope, group_by=["gender"])
        self.assertTrue(result3["from_cache"])

    def test_performance_larger_dataset(self):
        """Test performance with larger PHL regional dataset (Calabarzon)."""
        region = self.env.ref("spp_demo.area_phl_ph04")  # Region IV-A (Calabarzon)

        scope = self.scope_model.create(
            {
                "name": "Test Performance - Large Dataset",
                "scope_type": "area",
                "area_id": region.id,
                "include_child_areas": True,
            }
        )

        start = time.time()
        result = self.service.compute_aggregation(
            scope,
            group_by=["gender", "age_group"],
        )
        duration = time.time() - start

        _logger.info(
            "Performance test: aggregated %d registrants with 2D breakdown in %.2fs",
            result["total_count"],
            duration,
        )

        self.assertGreater(result["total_count"], 50, "Should have substantial dataset")
        self.assertLess(duration, 10.0, "Should complete within 10 seconds")
        self.assertIn("breakdown", result)
        self.assertGreater(len(result["breakdown"]), 0)

    def test_privacy_differencing_attack_prevention(self):
        """Test that differencing attacks are prevented through complementary suppression."""
        restricted_user = self._create_restricted_user(
            "Test Attacker",
            "test_analytics_attacker",
            minimum_k_anonymity=10,
            access_level="aggregate",
        )

        # Build a realistic scope from demo individuals where one gender is below k=10 (3)
        # and the sibling gender is above k=10 (12), creating a classic differencing vector.
        males = self.all_individuals.filtered(lambda p: p.gender_id.code == "1")[:12]
        females = self.all_individuals.filtered(lambda p: p.gender_id.code == "2")[:3]
        self.assertEqual(len(males), 12, "Demo data should provide at least 12 male individuals")
        self.assertEqual(len(females), 3, "Demo data should provide at least 3 female individuals")

        sample_registrants = males | females
        scope = self.scope_model.create(
            {
                "name": "Privacy Test - Differencing Attack",
                "scope_type": "explicit",
                "explicit_partner_ids": [Command.set(sample_registrants.ids)],
            }
        )

        result = self.service.with_user(restricted_user).compute_aggregation(
            scope,
            group_by=["gender"],
        )

        self.assertEqual(result["access_level"], "aggregate")
        self.assertEqual(result["total_count"], 15)
        self.assertEqual(len(result["breakdown"]), 2)

        suppressed_count = sum(1 for cell in result["breakdown"].values() if cell.get("suppressed"))
        self.assertEqual(
            suppressed_count,
            2,
            "Both sibling cells must be suppressed to prevent differencing (15 - 12 = 3)",
        )
        for cell in result["breakdown"].values():
            self.assertTrue(cell["suppressed"])
            self.assertEqual(cell["count"], "<10")

    def test_spatial_aggregation_with_gps_coordinates(self):
        """Test spatial scope contract and PostGIS coordinate aggregation with demo GPS data."""
        self.assertIn("coordinates", self.partner_model._fields, "spp_registrant_gis should provide coordinates")
        registrants_with_gps = self.partner_model.search(
            [
                ("is_registrant", "=", True),
                ("coordinates", "!=", False),
            ]
        )
        self.assertTrue(registrants_with_gps, "MIS demo generator should populate GPS coordinates on PHL registrants")

        # Prefer a registrant in Santa Rosa (Santos household area) for deterministic density
        santa_rosa = self.env.ref("spp_demo.area_phl_ph0403428")
        sample_registrant = registrants_with_gps.filtered(lambda r: r.area_id == santa_rosa)[:1]
        if not sample_registrant:
            sample_registrant = registrants_with_gps[0]

        point = sample_registrant.coordinates
        self.assertTrue(point and not point.is_empty)
        self.assertEqual(point.geom_type, "Point")
        lon, lat = point.x, point.y
        self.assertAlmostEqual(sample_registrant.gis_longitude, lon, places=5)
        self.assertAlmostEqual(sample_registrant.gis_latitude, lat, places=5)

        # Build a valid GeoJSON polygon (~16km half-width) around the sample registrant
        delta = 0.15
        polygon_geojson = {
            "type": "Polygon",
            "coordinates": [
                [
                    [lon - delta, lat - delta],
                    [lon + delta, lat - delta],
                    [lon + delta, lat + delta],
                    [lon - delta, lat + delta],
                    [lon - delta, lat - delta],
                ]
            ],
        }

        # Verify spp.analytics.scope spatial_polygon contract (GeoJSON validation + no-cache)
        scope = self.scope_model.create(
            {
                "name": "Test Spatial Polygon Scope",
                "scope_type": "spatial_polygon",
                "geometry_geojson": json.dumps(polygon_geojson),
            }
        )
        resolved_ids = self.env["spp.analytics.scope.resolver"].resolve(scope)
        scope_result = self.service.compute_aggregation(scope)
        self.assertFalse(scope_result["from_cache"], "Spatial polygon scopes must not be cached")
        if self.env.get("spp.analytics.spatial.resolver"):
            self.assertIn(sample_registrant.id, resolved_ids)
            self.assertGreater(scope_result["total_count"], 0)
        else:
            self.assertEqual(resolved_ids, [])
            self.assertEqual(scope_result["total_count"], 0)

        # Verify real end-to-end PostGIS coordinate spatial aggregation via GIS API service
        # (spp_mis_demo_v2 depends on spp_api_v2_gis, which delegates statistics to spp.analytics.service
        # and enforces the GIS publication allowlist on spp.indicator.is_published_gis)
        from odoo.addons.spp_api_v2_gis.services.spatial_query_service import SpatialQueryService

        published_indicator = self.env.ref("spp_mis_demo_v2.stat_total_households")
        self.assertEqual(published_indicator.name, "total_households")
        self.assertTrue(published_indicator.is_published_gis)

        spatial_service = SpatialQueryService(self.env)
        spatial_result = spatial_service.query_statistics(
            polygon_geojson,
            variables=[published_indicator.name],
        )

        self.assertEqual(
            spatial_result["query_method"],
            "coordinates",
            "Spatial query should resolve directly via PostGIS ST_Intersects on res.partner.coordinates",
        )
        self.assertFalse(spatial_result["count_suppressed"])
        self.assertGreater(spatial_result["total_count"], 0, "Should find registrants inside polygon")
        self.assertIn(
            sample_registrant.id,
            spatial_result["registrant_ids"],
            "Sample registrant should be within spatial polygon",
        )
        self.assertEqual(spatial_result["access_level"], "aggregate")
        self.assertFalse(spatial_result["from_cache"])
        self.assertTrue(spatial_result["computed_at"])

        expected_households = self.partner_model.search_count(
            [
                ("id", "in", spatial_result["registrant_ids"]),
                ("is_registrant", "=", True),
                ("is_group", "=", True),
            ]
        )
        self.assertGreater(expected_households, 0, "Polygon around Santa Rosa should include household groups")
        self.assertEqual(
            spatial_result["statistics"].get("total_households"),
            expected_households,
            "GIS-published total_households indicator should match household count in polygon",
        )
        grouped_entry = spatial_result["statistics"]["_grouped"]["demographics"]["total_households"]
        self.assertEqual(grouped_entry["value"], expected_households)
        self.assertEqual(grouped_entry["format"], "count")
        self.assertEqual(grouped_entry["label"], published_indicator.label)
        self.assertFalse(grouped_entry["suppressed"])

        # Unpublished variable names (such as built-in 'count') are dropped by the GIS allowlist
        unpublished_result = spatial_service.query_statistics(polygon_geojson, variables=["count"])
        self.assertEqual(unpublished_result["query_method"], "coordinates")
        self.assertFalse(unpublished_result["count_suppressed"])
        self.assertEqual(unpublished_result["total_count"], spatial_result["total_count"])
        self.assertEqual(unpublished_result["statistics"], {})
        self.assertIsNone(unpublished_result["access_level"])
        self.assertIsNone(unpublished_result["computed_at"])

    def test_breakdown_with_area_hierarchy(self):
        """Test breakdown by area shows proper PHL hierarchy codes and descendant membership."""
        self._create_user_access_rule(self.env.user, access_level="individual", minimum_k_anonymity=1)
        region = self.env.ref("spp_demo.area_phl_ph13")

        scope = self.scope_model.create(
            {
                "name": "Test Area Hierarchy",
                "scope_type": "area",
                "area_id": region.id,
                "include_child_areas": True,
            }
        )

        result = self.service.compute_aggregation(scope, group_by=["area"])
        self.assertIn("breakdown", result)
        self.assertGreater(len(result["breakdown"]), 0)

        area_codes_in_breakdown = set()
        for cell_key, cell in result["breakdown"].items():
            area_meta = cell["labels"]["area"]
            self.assertIn("value", area_meta)
            self.assertIn("display", area_meta)
            self.assertEqual(area_meta["value"], cell_key)
            self.assertNotEqual(area_meta["value"], "unknown", "All regional registrants should have an area_id")
            area_codes_in_breakdown.add(area_meta["value"])

        # area dimension applies_to='all' (no expansion), so cell counts reconcile with total_count
        self.assertEqual(
            sum(cell["count"] for cell in result["breakdown"].values()),
            result["total_count"],
        )

        # Every area code in the breakdown must be the region itself or a descendant via parent_path
        matched_areas = self.area_model.search([("code", "in", list(area_codes_in_breakdown))])
        self.assertEqual(len(matched_areas), len(area_codes_in_breakdown))
        for area in matched_areas:
            ancestor_ids = [part for part in (area.parent_path or "").split("/") if part]
            self.assertTrue(
                area.id == region.id or str(region.id) in ancestor_ids,
                f"Area {area.draft_name} ({area.code}) should be descendant of {region.draft_name}",
            )

    def test_age_group_dimension_with_realistic_data(self):
        """Test UNICEF/WHO age_group dimension with realistic birth dates from demo data."""
        self.assertTrue(self.dim_age_group, "Built-in age_group dimension should be active")
        region = self.env.ref("spp_demo.area_phl_ph13")

        scope = self.scope_model.create(
            {
                "name": "Test Age Groups",
                "scope_type": "area",
                "area_id": region.id,
                "include_child_areas": True,
            }
        )

        result = self.service.compute_aggregation(scope, group_by=["age_group"])
        self.assertIn("breakdown", result)
        self.assertGreater(len(result["breakdown"]), 0)

        age_groups = set(result["breakdown"].keys())
        for cell_key, cell in result["breakdown"].items():
            if not cell.get("suppressed"):
                self.assertEqual(cell["labels"]["age_group"]["value"], cell_key)
                self.assertTrue(cell["labels"]["age_group"]["display"])

        _logger.info("Age groups found in demo data: %s", age_groups)

        self.assertGreaterEqual(
            len(age_groups),
            3,
            "Should have at least 3 UNICEF/WHO age groups in realistic demo data",
        )
        expected_groups = {"under_5", "child", "adolescent", "adult", "elderly", "unknown"}
        self.assertTrue(
            age_groups.issubset(expected_groups),
            f"Age groups {age_groups} should be subset of {expected_groups}",
        )

    def test_complementary_suppression_across_dimensions(self):
        """Test 2D complementary suppression protects both gender and age_group marginals."""
        restricted_user = self._create_restricted_user(
            "Test Complement User",
            "test_analytics_complement",
            minimum_k_anonymity=8,
            access_level="aggregate",
        )

        # Select real demo individuals forming a 2x2 table with one small cell (<8):
        # 1|adult=10, 1|child=3 (primary), 2|adult=10, 2|child=10.
        targets = {
            ("1", "adult"): 10,
            ("1", "child"): 3,
            ("2", "adult"): 10,
            ("2", "child"): 10,
        }
        buckets = {k: [] for k in targets}
        for ind in self.all_individuals:
            if all(len(buckets[k]) >= limit for k, limit in targets.items()):
                break
            key = (
                self.dim_gender.evaluate_for_record(ind),
                self.dim_age_group.evaluate_for_record(ind),
            )
            if key in buckets and len(buckets[key]) < targets[key]:
                buckets[key].append(ind.id)

        for key, limit in targets.items():
            self.assertEqual(
                len(buckets[key]),
                limit,
                f"Demo data should provide {limit} individuals for cohort {key}",
            )

        selected_ids = [pid for ids in buckets.values() for pid in ids]
        scope = self.scope_model.create(
            {
                "name": "Test 2D Complementary Suppression",
                "scope_type": "explicit",
                "explicit_partner_ids": [Command.set(selected_ids)],
            }
        )

        result = self.service.with_user(restricted_user).compute_aggregation(
            scope,
            group_by=["gender", "age_group"],
        )

        self.assertEqual(result["access_level"], "aggregate")
        breakdown = result["breakdown"]
        self.assertEqual(set(breakdown.keys()), {"1|adult", "1|child", "2|adult", "2|child"})

        # Primary small cell (3 < 8) and both its gender and age_group siblings must be suppressed
        for suppressed_key in ("1|child", "1|adult", "2|child"):
            self.assertTrue(
                breakdown[suppressed_key].get("suppressed"),
                f"Cell {suppressed_key} must be suppressed for 2D complementary protection",
            )
            self.assertEqual(breakdown[suppressed_key]["count"], "<8")

        # Remaining large cell (10 >= 8) stays visible
        self.assertFalse(breakdown["2|adult"].get("suppressed", False))
        self.assertEqual(breakdown["2|adult"]["count"], 10)

    def test_explicit_scope_with_demo_registrants(self):
        """Test explicit scope using Santos demo story registrants."""
        story_registrants = self.partner_model.search(
            [
                ("is_registrant", "=", True),
                ("name", "ilike", "Santos"),
            ]
        )
        self.assertTrue(story_registrants, "Santos demo story registrants should exist")

        self._create_user_access_rule(self.env.user, access_level="individual", minimum_k_anonymity=1)

        scope = self.scope_model.create(
            {
                "name": "Test Explicit Scope - Story Registrants",
                "scope_type": "explicit",
                "explicit_partner_ids": [Command.set(story_registrants.ids)],
            }
        )

        result = self.service.compute_aggregation(scope)
        self.assertEqual(result["total_count"], len(story_registrants))

        # applies_to='all' dimension (registrant_type) reconciles directly with total_count
        result_by_type = self.service.compute_aggregation(scope, group_by=["registrant_type"])
        self.assertIn("breakdown", result_by_type)
        self.assertEqual(
            sum(cell["count"] for cell in result_by_type["breakdown"].values()),
            len(story_registrants),
        )

        # applies_to='individuals' dimension (gender) expands groups to unique active members
        expected_individuals = self.env["spp.metric.breakdown"]._expand_groups_to_members(story_registrants.ids)
        result_by_gender = self.service.compute_aggregation(scope, group_by=["gender"])
        self.assertIn("breakdown", result_by_gender)
        self.assertEqual(
            sum(cell["count"] for cell in result_by_gender["breakdown"].values()),
            len(expected_individuals),
        )

    def test_empty_scope_handling(self):
        """Test empty scope validation and zero-registrant aggregation results."""
        # Persisted explicit scopes require at least one registrant
        with self.assertRaises(ValidationError):
            self.scope_model.create(
                {
                    "name": "Test Invalid Empty Explicit Scope",
                    "scope_type": "explicit",
                    "explicit_partner_ids": [Command.clear()],
                }
            )

        # Empty area scope resolves to zero registrants
        empty_area = self.area_model.create(
            {
                "draft_name": "Empty Analytics Test Area",
                "code": "EMPTY_ANALYTICS_TEST_AREA",
            }
        )
        area_scope = self.scope_model.create(
            {
                "name": "Test Empty Area Scope",
                "scope_type": "area",
                "area_id": empty_area.id,
                "include_child_areas": True,
            }
        )
        result_no_breakdown = self.service.compute_aggregation(area_scope)
        self.assertEqual(result_no_breakdown["total_count"], 0)
        self.assertNotIn("breakdown", result_no_breakdown)

        result_with_breakdown = self.service.compute_aggregation(area_scope, group_by=["gender"])
        self.assertEqual(result_with_breakdown["total_count"], 0)
        self.assertEqual(result_with_breakdown["breakdown"], {})

        # Inline empty explicit scope also resolves cleanly to zero
        inline_result = self.service.compute_aggregation(
            {"scope_type": "explicit", "explicit_partner_ids": []},
            group_by=["gender"],
        )
        self.assertEqual(inline_result["total_count"], 0)
        self.assertEqual(inline_result["breakdown"], {})

    def test_program_enrollment_correlation(self):
        """Test aggregation correlates with program enrollments from demo data."""
        enrolled_registrants = self.partner_model.search(
            [
                ("is_registrant", "=", True),
                ("program_membership_ids", "!=", False),
            ]
        )
        self.assertTrue(enrolled_registrants, "MIS demo generator should enroll registrants in programs")

        scope = self.scope_model.create(
            {
                "name": "Test Enrolled Registrants",
                "scope_type": "explicit",
                "explicit_partner_ids": [Command.set(enrolled_registrants.ids)],
            }
        )

        result = self.service.compute_aggregation(scope)
        self.assertEqual(result["total_count"], len(enrolled_registrants))

        result_breakdown = self.service.compute_aggregation(
            scope,
            group_by=["gender", "age_group"],
        )
        self.assertGreater(
            len(result_breakdown["breakdown"]),
            1,
            "Enrolled registrants should have varied demographics",
        )

        _logger.info(
            "Program enrollment test: %d enrolled registrants with %d demographic cells",
            result["total_count"],
            len(result_breakdown["breakdown"]),
        )
