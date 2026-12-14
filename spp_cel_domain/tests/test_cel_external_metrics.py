# Part of OpenSPP. See LICENSE file for full copyright and licensing details.
"""A missing external answer must not look like a completed decision."""

import json
from datetime import timedelta

from odoo import fields
from odoo.tests import TransactionCase, tagged
from odoo.tests.common import new_test_user

from ..exceptions import CELError


@tagged("post_install", "-at_install")
class TestExternalMetrics(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.service = cls.env["spp.cel.service"]
        cls.people = cls.env["res.partner"].create(
            [{"name": name, "is_registrant": True, "is_group": False} for name in ("One", "Two", "Three")]
        )
        cls.provider = cls.env["spp.data.provider"].create({"name": "Registry", "code": "registry_test"})
        cls.variable = cls.env["spp.cel.variable"].create(
            {
                "name": "registry_status",
                "cel_accessor": "verified_status",
                "source_type": "external",
                "external_provider_id": cls.provider.id,
                "value_type": "boolean",
                "cache_strategy": "manual",
            }
        )
        cls.env["spp.cel.variable.resolver"].invalidate_variable_cache()

    def _cache(self, values, **extra):
        self.env["spp.data.value"].upsert_values(
            [
                {
                    "variable_name": self.variable.cel_accessor,
                    "subject_model": "res.partner",
                    "subject_id": person.id,
                    "period_key": "current",
                    "provider": self.provider.code,
                    "value_json": {"value": value},
                    "value_type": self.variable.value_type,
                    "source_type": "external",
                    **extra,
                }
                for person, value in zip(self.people, values, strict=False)
            ]
        )

    def _compile(self, expression="verified_status == true", people=None):
        cohort = self.people if people is None else people
        return self.service.compile_expression(
            expression, profile="registry_individuals", base_domain=[("id", "in", cohort.ids)]
        )

    def _assert_incomplete(self, result):
        self.assertFalse(result["valid"])
        self.assertEqual(result.get("error_code"), "incomplete_external_data", result["error"])
        self.assertIn("verified_status", result["error"])
        self.assertFalse(self.env["res.partner"].search(result["domain"]))

    def test_missing_subject_stops_both_comparisons_and_composition(self):
        self._cache([1, 0])
        for expression in (
            "verified_status == true",
            "verified_status == false",
            "verified_status == true or verified_status == false",
        ):
            with self.subTest(expression=expression):
                self._assert_incomplete(self._compile(expression))
        self.assertEqual(self._compile(people=self.people[:2])["ids"], self.people[:1].ids)

    def test_expired_or_failed_row_stops_decision(self):
        self._cache([1, 0, 1])
        row = self.env["spp.data.value"].search(
            [("variable_name", "=", "verified_status"), ("subject_id", "=", self.people[2].id)]
        )
        row.expires_at = fields.Datetime.now() - timedelta(days=1)
        self._assert_incomplete(self._compile())
        row.write({"expires_at": False, "error_code": "unavailable"})
        self._assert_incomplete(self._compile())

    def test_zero_matches_and_empty_cohort_are_valid(self):
        self._cache([0, 0, 0])
        for cohort in (self.people, self.people[:0]):
            result = self._compile(people=cohort)
            self.assertTrue(result["valid"], result["error"])
            self.assertEqual(result["count"], 0)
            self.assertFalse(result["ids"])

    def test_wrong_or_untagged_source_cannot_fill_gap_or_add_matches(self):
        self._cache([1, 0])
        self._cache([0, 1, 1], provider="other")
        self._cache([0, 1, 1], provider="")
        self._assert_incomplete(self._compile())
        self._cache([1, 0, 0])
        self.assertEqual(self._compile()["ids"], self.people[:1].ids)

    def test_parameter_must_match_even_with_complete_unparameterized_cache(self):
        self._cache([1, 1, 1])
        expression = "metric('verified_status', me, arg='birth') == true"
        self._assert_incomplete(self._compile(expression))
        self._cache([0, 1, 0], params={"arg": "birth"})
        self.assertEqual(self._compile(expression)["ids"], self.people[1:2].ids)

    def test_json_booleans_and_numeric_flags_use_the_same_accessor(self):
        self._cache([True, False, 1])
        self.assertCountEqual(self._compile()["ids"], self.people[::2].ids)
        self.assertEqual(self._compile("registry_status == false")["ids"], self.people[1:2].ids)

    def test_explicit_period_does_not_fall_back_to_current(self):
        self._cache([1, 1, 1])
        for period in ("0", "''"):
            with self.subTest(period=period):
                self._assert_incomplete(self._compile(f"metric('verified_status', me, {period}) == true"))
        self._cache([0, 1, 0], period_key="0")
        self.assertEqual(self._compile("metric('verified_status', me, 0) == true")["ids"], self.people[1:2].ids)

    def test_date_metric_cannot_compare_unvalidated_text(self):
        self.variable.value_type = "date"
        self._cache(["unknown", "2026-02-30", "2026-01-01"], value_type="string")
        result = self._compile("verified_status > '2026-01-01'")
        self.assertFalse(result["valid"])
        self.assertEqual(result.get("error_code"), "unsupported_external_metric", result["error"])

    def test_unknown_and_malformed_flags_do_not_count_as_answers(self):
        for bad in (None, 2, "false", {}):
            with self.subTest(value=bad):
                self._cache([0, 1, bad])
                self._assert_incomplete(self._compile())

    def test_inactive_or_other_company_provider_cannot_supply_answer(self):
        self._cache([1, 1, 1])
        self.provider.active = False
        self._assert_incomplete(self._compile())
        other = self.env["res.company"].create({"name": "Other company"})
        self.provider.write({"active": True, "company_id": other.id})
        self._assert_incomplete(self._compile())

    def test_helpers_cannot_consume_incomplete_results_as_lists(self):
        self._cache([1, 0])
        for helper in (self.service.get_domain, self.service.get_matching_ids):
            with self.assertRaises(CELError):
                helper("verified_status == true", "registry_individuals", [("id", "in", self.people.ids)])

    def test_numeric_and_text_values_are_checked_before_comparing(self):
        for kind, values, expression in (
            ("number", [2, 4, 1], "verified_status >= 3"),
            ("string", ["no", "yes", "no"], "verified_status == 'yes'"),
        ):
            with self.subTest(kind=kind):
                self.variable.value_type = kind
                self._cache(values)
                self.assertEqual(self._compile(expression)["ids"], self.people[1:2].ids)
                self._cache([{}])
                self._assert_incomplete(self._compile(expression))

    def test_legacy_sql_setting_never_triggers_external_refresh(self):
        self.env["ir.config_parameter"].set_param("cel.enable_sql_metrics", "0")
        self._cache([0, 1, 0])
        self.assertEqual(self._compile()["ids"], self.people[1:2].ids)

    def test_member_metrics_cannot_use_the_parent_cohort_or_legacy_service(self):
        group = self.env["res.partner"].create({"name": "Household", "is_group": True, "is_registrant": True})
        for expression in (
            "avg_over(members, metric('verified_status', me)) >= 1",
            "members.exists(m, metric('verified_status', m) == true)",
            "count(members, m, metric('verified_status', m) == true) == 0",
        ):
            with self.subTest(expression=expression):
                result = self.service.compile_expression(
                    expression, profile="registry_groups", base_domain=[("id", "=", group.id)]
                )
                self.assertFalse(result["valid"])
                self.assertEqual(result.get("error_code"), "unsupported_external_metric", result["error"])
                self.assertFalse(self.env["res.partner"].search(result["domain"]))

    def test_viewer_preview_returns_a_serializable_domain(self):
        viewer = new_test_user(
            self.env, login="external_viewer", groups="base.group_user,spp_cel_domain.group_cel_domain_viewer"
        )
        self._cache([True, False, True])
        result = self.service.with_user(viewer).compile_expression(
            "verified_status == true",
            "registry_individuals",
            base_domain=[("id", "in", self.people.ids)],
            materialize_sql=True,
        )
        self.assertTrue(result["valid"], result["error"])
        domain = json.loads(json.dumps(result["domain"]))
        self.assertCountEqual(self.env["res.partner"].with_user(viewer).search(domain).ids, self.people[::2].ids)

    def test_provider_hidden_by_company_rules_is_incomplete(self):
        viewer = new_test_user(
            self.env, login="company_viewer", groups="base.group_user,spp_cel_domain.group_cel_domain_viewer"
        )
        self.provider.company_id = self.env["res.company"].create({"name": "Separate company"})
        self.service = self.service.with_user(viewer)
        self._assert_incomplete(self._compile())
