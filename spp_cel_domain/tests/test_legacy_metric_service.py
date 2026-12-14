# Part of OpenSPP. See LICENSE file for full copyright and licensing details.
"""The executor resolves the legacy metric evaluation service by capability.

``spp.indicator`` is a model name shared by two unrelated things: the retired
``spp_indicators`` evaluation service (``evaluate()`` and
``enqueue_refresh_from_domain()``) the executor was written against, and
OpenSPP2's ``spp_indicator`` configuration model. Only the former may be used
as the service; the latter must be treated as "no service", which is the
graceful path ``TestCELExecutorCacheLookup`` asserts and the path a full stack
with ``spp_indicator`` installed used to crash on.
"""

from unittest.mock import patch

from odoo.api import Environment
from odoo.tests import TransactionCase, tagged

from ..models.cel_queryplan import AggMetricCompare, MetricCompare

CEL_LOGGER = "odoo.addons.spp_cel_domain"


class _LegacyService:
    """The shape of the retired service: both methods, both callable."""

    def evaluate(self, *args, **kwargs):
        return {}, {}

    def enqueue_refresh_from_domain(self, *args, **kwargs):
        return None


class _EvaluateOnly:
    def evaluate(self, *args, **kwargs):
        return {}, {}


class _NonCallableAttributes:
    """Simulates a model whose fields/attributes share the method names."""

    evaluate = None
    enqueue_refresh_from_domain = "not callable"


@tagged("post_install", "-at_install")
class TestLegacyMetricService(TransactionCase):
    def setUp(self):
        super().setUp()
        self.executor = self.env["spp.cel.executor"]

    def _patch_non_service_indicator(self):
        """Simulate ``spp.indicator`` existing as a real Odoo model without the
        retired evaluation service methods (the ``spp_indicator`` collision).
        """
        real_get = Environment.get

        def _fake_get(env, *args, **kwargs):
            model_name = args[0] if args else kwargs.get("key", kwargs.get("model_name"))
            if model_name == "spp.indicator":
                return env["res.partner"]
            return real_get(env, *args, **kwargs)

        return patch.object(Environment, "get", autospec=True, side_effect=_fake_get)

    def _assert_indicator_probed(self, env_get):
        probed = any(
            (len(call.args) >= 2 and call.args[1] == "spp.indicator")
            or call.kwargs.get("key") == "spp.indicator"
            or call.kwargs.get("model_name") == "spp.indicator"
            for call in env_get.call_args_list
        )
        self.assertTrue(probed, "Expected executor to probe env.get('spp.indicator')")

    def _create_registrant(self, name, *, is_group=False):
        return self.env["res.partner"].create(
            {
                "name": name,
                "is_registrant": True,
                "is_group": is_group,
            }
        )

    def test_no_service_in_this_database(self):
        """No module in the repository provides the service, with or without
        spp_indicator installed, so the probe must report none either way."""
        self.assertIsNone(self.executor._legacy_metric_service())

    def test_real_model_without_the_methods_is_not_the_service(self):
        """A genuine Odoo model that merely carries the name is not the service."""
        with patch.object(Environment, "get", return_value=self.env["res.partner"]) as env_get:
            self.assertIsNone(self.executor._legacy_metric_service())
        env_get.assert_called_once_with("spp.indicator")

    def test_evaluate_alone_is_not_enough(self):
        """The executor also enqueues refreshes; both methods are required."""
        with patch.object(Environment, "get", return_value=_EvaluateOnly()):
            self.assertIsNone(self.executor._legacy_metric_service())

    def test_non_callable_attributes_are_not_the_service(self):
        """Non-callable descriptors/attributes sharing method names are rejected."""
        with patch.object(Environment, "get", return_value=_NonCallableAttributes()):
            self.assertIsNone(self.executor._legacy_metric_service())

    def test_model_with_both_methods_is_the_service(self):
        service = _LegacyService()
        with patch.object(Environment, "get", return_value=service) as env_get:
            self.assertIs(self.executor._legacy_metric_service(), service)
        env_get.assert_called_once_with("spp.indicator")

    def test_exec_metric_no_service_records_diagnostics(self):
        """_exec_metric returns no matches, logs a warning, and records no_service
        diagnostics in metrics_info when spp.indicator is not the legacy service."""
        partner = self._create_registrant("Legacy Metric No Service Partner")
        cfg = {
            "root_model": "res.partner",
            "base_domain": [("id", "=", partner.id)],
            "symbols": {"r": {"model": "res.partner"}},
        }

        with (
            self._patch_non_service_indicator() as env_get,
            self.assertLogs(CEL_LOGGER, level="WARNING") as logs,
        ):
            result = self.executor.with_context(cel_cfg=cfg).compile_and_preview(
                "res.partner",
                "metric('test.no_service.metric', me, '2026-Q4') >= 10",
            )

        self._assert_indicator_probed(env_get)
        self.assertEqual(result["count"], 0)
        self.assertEqual(result["ids"], [])
        self.assertEqual(result["preview_ids"], [])

        metrics = result["explain_struct"]["metrics"]
        self.assertEqual(len(metrics), 1)
        mi = metrics[0]
        self.assertEqual(mi["metric"], "test.no_service.metric")
        self.assertEqual(mi["period_key"], "2026-Q4")
        self.assertEqual(mi["path"], "no_service")
        self.assertEqual(mi["status"], "incomplete")
        self.assertEqual(mi["base"], 1)
        self.assertEqual(mi["have"], 0)
        self.assertEqual(mi["stale"], 0)
        self.assertIn("metric=test.no_service.metric", result["explain"])
        self.assertIn("period=2026-Q4", result["explain"])
        self.assertTrue(
            any("No evaluation service available for metric=test.no_service.metric" in msg for msg in logs.output),
            f"Expected no-service warning log, got: {logs.output}",
        )

    def test_exec_agg_metric_no_service_records_diagnostics(self):
        """_exec_agg_metric returns no matches, logs a warning, and records
        no_service diagnostics when spp.indicator is not the legacy service."""
        household = self._create_registrant("Legacy Agg No Service Household", is_group=True)
        member = self._create_registrant("Legacy Agg No Service Member")
        membership = self.env["spp.group.membership"].create(
            {
                "group": household.id,
                "individual": member.id,
            }
        )
        cfg = {
            "root_model": "res.partner",
            "base_domain": [("id", "=", household.id)],
            "symbols": {
                "r": {"model": "res.partner"},
                "members": {
                    "relation": "rel",
                    "through": "spp.group.membership",
                    "parent": "group",
                    "link_to": "individual",
                    "child_model": "res.partner",
                    "default_domain": [("id", "=", membership.id)],
                },
            },
        }

        with (
            self._patch_non_service_indicator() as env_get,
            self.assertLogs(CEL_LOGGER, level="WARNING") as logs,
        ):
            result = self.executor.with_context(cel_cfg=cfg).compile_and_preview(
                "res.partner",
                "avg_over(members, metric('test.no_service.agg', m, '2026-Q4')) >= 50",
            )

        self._assert_indicator_probed(env_get)
        self.assertEqual(result["count"], 0)
        self.assertEqual(result["ids"], [])
        self.assertEqual(result["preview_ids"], [])

        metrics = result["explain_struct"]["metrics"]
        self.assertEqual(len(metrics), 1)
        mi = metrics[0]
        self.assertEqual(mi["metric"], "test.no_service.agg")
        self.assertEqual(mi["period_key"], "2026-Q4")
        self.assertEqual(mi["path"], "no_service")
        self.assertIn("metric=test.no_service.agg", result["explain"])
        self.assertIn("period=2026-Q4", result["explain"])
        self.assertTrue(
            any(
                "No evaluation service available for aggregate metric=test.no_service.agg" in msg for msg in logs.output
            ),
            f"Expected aggregate no-service warning log, got: {logs.output}",
        )

    def test_no_service_paths_handle_default_period_and_omitted_metrics_info(self):
        """Both no_service branches work cleanly when metrics_info is None and
        normalize an omitted period_key for aggregate diagnostics."""
        household = self._create_registrant("Legacy Default Period Household", is_group=True)
        member = self._create_registrant("Legacy Default Period Member")
        membership = self.env["spp.group.membership"].create(
            {
                "group": household.id,
                "individual": member.id,
            }
        )

        metric_plan = MetricCompare(
            metric="test.no_service.none_info",
            subject_var="me",
            period_key=None,
            params=None,
            op=">=",
            rhs=1,
        )
        agg_plan = AggMetricCompare(
            through_model="spp.group.membership",
            parent_field="group",
            link_field="individual",
            child_model="res.partner",
            metric="test.no_service.agg_default",
            period_key=None,
            agg="avg",
            op=">=",
            rhs=1,
            default_domain=[("id", "=", membership.id)],
        )

        with (
            self._patch_non_service_indicator() as env_get,
            self.assertLogs(CEL_LOGGER, level="WARNING") as metric_logs,
        ):
            metric_ids = self.executor.with_context(cel_cfg={"base_domain": [("id", "=", member.id)]})._exec_metric(
                "res.partner", metric_plan, metrics_info=None
            )
        self._assert_indicator_probed(env_get)
        self.assertEqual(metric_ids, [])
        self.assertTrue(
            any(
                "No evaluation service available for metric=test.no_service.none_info" in msg
                for msg in metric_logs.output
            )
        )

        agg_info = []
        with (
            self._patch_non_service_indicator() as env_get,
            self.assertLogs(CEL_LOGGER, level="WARNING") as agg_logs,
        ):
            agg_ids = self.executor._exec_agg_metric("res.partner", agg_plan, metrics_info=agg_info)
        self._assert_indicator_probed(env_get)
        self.assertEqual(agg_ids, [])
        self.assertEqual(
            agg_info,
            [{"metric": "test.no_service.agg_default", "period_key": "default", "path": "no_service"}],
        )
        self.assertTrue(
            any(
                "No evaluation service available for aggregate metric=test.no_service.agg_default" in msg
                for msg in agg_logs.output
            )
        )

        with (
            self._patch_non_service_indicator(),
            self.assertLogs(CEL_LOGGER, level="WARNING") as agg_none_logs,
        ):
            agg_ids_none = self.executor._exec_agg_metric("res.partner", agg_plan, metrics_info=None)
        self.assertEqual(agg_ids_none, [])
        self.assertTrue(
            any(
                "No evaluation service available for aggregate metric=test.no_service.agg_default" in msg
                for msg in agg_none_logs.output
            )
        )
