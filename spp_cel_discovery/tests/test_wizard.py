# Part of OpenSPP. See LICENSE file for full copyright and licensing details.
from copy import deepcopy
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, tagged
from odoo.tests.common import TransactionCase, new_test_user

from ..wizard import discover


@tagged("post_install", "-at_install")
class TestProviderDiscovery(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = new_test_user(
            cls.env, login="directory_manager", groups="base.group_user,spp_cel_domain.group_cel_domain_manager"
        )
        cls.viewer = new_test_user(
            cls.env, login="directory_viewer", groups="base.group_user,spp_cel_domain.group_cel_domain_viewer"
        )
        cls.Wizard = cls.env["spp.cel.discovery.wizard"].with_user(cls.manager)
        cls.Provider = cls.env["spp.data.provider"].with_user(cls.manager).with_context(active_test=False)
        cls.parameter = cls.env["ir.config_parameter"]

    def setUp(self):
        super().setUp()
        self.parameter.set_param("spp_cel_discovery.directory_url", "https://directory.example.org")
        self.service = {
            "recordId": "urn:example:record:1",
            "originId": "social",
            "originUrl": "https://social.example.org/catalog.json",
            "originContentDigest": "sha256:" + "a" * 64,
            "participantId": "https://social.example.org/office",
            "publisher": "Social Registry Office",
            "serviceKind": "data-service",
            "serviceId": "https://social.example.org/services/openspp",
            "title": "Individual status",
            "endpointUrl": "https://adapter.example.org/govstack/registries",
            "endpointDescription": "https://social.example.org/openapi.json",
        }
        revision = "sha256:" + "b" * 64
        self.catalog = {"catalogRevision": revision, "items": [self.service]}
        self.operations = {
            "recordId": self.service["recordId"],
            "serviceId": self.service["serviceId"],
            "catalogRevision": revision,
            "originContentDigest": self.service["originContentDigest"],
            "contractUrl": self.service["endpointDescription"],
            "openapiDigest": "sha256:" + "c" * 64,
            "items": [
                {"operationId": "lookupIndividuals", "method": "POST", "path": "/v1/collections/individuals/lookup"}
            ],
        }
        directory = patch.object(discover, "Directory", autospec=True)
        self.factory = directory.start()
        self.addCleanup(directory.stop)
        self.client = self.factory.return_value
        self.client.catalog.return_value = self.catalog
        self.client.operations.return_value = self.operations

    def _search(self):
        wizard = self.Wizard.create({"origin_id": "social"})
        wizard.action_find()
        return wizard.service_ids

    def test_manager_reviews_before_opening_an_unsaved_form(self):
        count = self.Provider.search_count([])
        item = self._search()
        self.client.catalog.assert_called_once_with(origin_id="social")
        self.client.operations.assert_not_called()
        self.assertEqual(item.publisher, self.service["publisher"])
        self.assertEqual(item.action_review()["res_id"], item.id)
        self.assertIn("lookupIndividuals", item.operations)
        self.client.operations.assert_called_once_with(item.record_id)
        with self.assertRaises(UserError):
            item.action_prepare()
        item.approved_url = item.endpoint_url
        action = item.action_prepare()
        self.assertEqual(action["res_model"], "spp.data.provider")
        self.assertFalse(action.get("res_id"))
        self.assertEqual(self.Provider.search_count([]), count)
        defaults = action["context"]
        self.assertEqual(defaults["default_company_id"], item.env.company.id)
        self.assertFalse(defaults["default_active"])
        self.assertEqual(defaults["default_base_url"], self.service["endpointUrl"])
        self.assertEqual(defaults["default_auth_type"], "none")
        self.assertNotIn("default_api_key", defaults)
        self.factory.assert_called_with("https://directory.example.org")
        form = Form(self.Provider.with_context(**defaults))
        form.code = "social_lookup"
        provider = form.save()
        self.assertFalse(provider.active)
        self.assertEqual(provider.base_url, item.endpoint_url)
        self.assertFalse(provider.variable_ids)

    def test_viewer_cannot_browse_or_prepare_by_rpc(self):
        item = self._search()
        self.factory.reset_mock()
        with self.assertRaises(AccessError):
            self.Wizard.with_user(self.viewer).create({})
        with self.assertRaises(AccessError):
            item.with_user(self.viewer).action_review()
        with self.assertRaises(AccessError):
            item.with_user(self.viewer).action_prepare()
        self.factory.assert_not_called()

    def test_dcat_without_participant_or_publisher_uses_method_and_path(self):
        self.service.pop("participantId")
        self.service.pop("publisher")
        self.operations["items"] = [
            {"method": "POST", "path": "/lookup"},
            {"method": "GET", "path": "/lookup"},
            {"method": "GET", "path": "/lookup/{id}", "operationId": "getIndividual"},
        ]
        item = self._search()
        item.action_review()
        self.assertFalse(item.participant_id)
        self.assertFalse(item.publisher)
        self.assertFalse(item.publisher_id)
        self.assertEqual(item.contract_url, self.operations["contractUrl"])
        self.assertEqual(item.operations, "GET /lookup\ngetIndividual   GET /lookup/{id}\nPOST /lookup")
        item.approved_url = item.endpoint_url
        self.operations["items"].reverse()
        self.assertFalse(item.action_prepare()["context"]["default_active"])
        self.operations["items"][0].pop("operationId")
        with self.assertRaises(UserError):
            item.action_prepare()

    def test_publisher_id_alone_is_not_a_name_or_participant(self):
        self.service.pop("participantId")
        self.service.pop("publisher")
        self.service["publisherId"] = "urn:example:publisher:1"
        item = self._search()
        item.action_review()
        self.assertFalse(item.participant_id)
        self.assertFalse(item.publisher)
        self.assertEqual(item.publisher_id, self.service["publisherId"])
        with Form(item) as review:
            self.assertEqual(review.publisher_id, self.service["publisherId"])
            self.assertEqual(review.record_id, self.service["recordId"])
            self.assertEqual(review.contract_url, self.operations["contractUrl"])
            review.approved_url = "https://adapter.example.org/govstack/registries"
        self.assertFalse(item.action_prepare()["context"]["default_active"])
        self.service["publisherId"] = "urn:example:publisher:2"
        with self.assertRaises(UserError):
            item.action_prepare()
        self.service.pop("publisherId")
        with self.assertRaises(UserError):
            item.action_prepare()

    def test_malformed_optional_metadata_is_not_absent(self):
        for key in ("participantId", "publisher", "publisherId", "endpointUrl", "endpointDescription"):
            for value in (None, False, 0, [], "", "  ", "control\n"):
                self.catalog["items"] = [{**self.service, key: value}]
                with self.subTest(key=key, value=value), self.assertRaises(UserError):
                    self._search()
        for value in ("relative", "https://", "https://[bad", "https://social.example.org:bad"):
            self.catalog["items"] = [dict(self.service, publisherId=value)]
            with self.subTest(publisher=value), self.assertRaises(UserError):
                self._search()
        self.catalog["items"] = [self.service]
        item = self._search()
        for value in (None, False, 0, [], "", "  ", "control\n"):
            self.operations["items"][0]["operationId"] = value
            with self.subTest(value=value), self.assertRaises(UserError):
                item.action_review()

    def test_duplicate_route_or_identifier_cannot_mask_an_operation(self):
        item = self._search()
        first = self.operations["items"][0]
        for second in (
            dict(first, path="/another"),
            dict(first, operationId="another"),
            {"method": first["method"], "path": first["path"]},
        ):
            self.operations["items"] = [first, second]
            with self.subTest(second=second), self.assertRaises(UserError):
                item.action_review()

    def test_ambiguous_path_templates_are_not_reviewable(self):
        item = self._search()
        for paths in (["/people/{id}/{id}"], ["/people/{id}", "/people/{name}"]):
            self.operations["items"] = [{"method": "GET", "path": path} for path in paths]
            with self.subTest(paths=paths), self.assertRaises(UserError):
                item.action_review()

    def test_service_cannot_offer_a_dsp_profile(self):
        for profiles in (["https://w3id.org/dspace/2025/1"], "invalid", [None], None):
            self.service["conformsTo"] = profiles
            with self.subTest(profiles=profiles), self.assertRaises(UserError):
                self._search()
        self.client.operations.assert_not_called()

    def test_malformed_contract_url_cannot_match_by_equality(self):
        for value in ("relative", "https://", "http://insecure.example.org", "https://user@example.org"):
            self.service["endpointDescription"] = value
            self.operations["contractUrl"] = value
            with self.subTest(contract=value), self.assertRaises(UserError):
                self._search().action_review()

    def test_contract_source_must_still_match_at_handoff(self):
        item = self._search()
        item.action_review()
        item.approved_url = item.endpoint_url
        self.operations["contractUrl"] = "https://other.example.org/openapi.json"
        with self.assertRaises(UserError):
            item.action_prepare()
        self.service["endpointDescription"] = self.operations["contractUrl"]
        with self.assertRaises(UserError):
            item.action_prepare()
        item = self._search()
        self.operations.pop("contractUrl")
        with self.assertRaises(UserError):
            item.action_review()

    def test_cannot_reuse_another_managers_review(self):
        item = self._search()
        peer = new_test_user(
            self.env, login="directory_peer", groups="base.group_user,spp_cel_domain.group_cel_domain_manager"
        )
        with self.assertRaises(AccessError):
            item.with_user(peer).action_review()

    def test_empty_or_malformed_publication_cannot_be_selected(self):
        for rows in (
            [],
            [self.service, self.service],
            [dict(self.service, originId="different")],
            [dict(self.service, serviceKind="evidence")],
            [dict(self.service, serviceKind="dsp-connector")],
            [dict(self.service, originContentDigest="bad")],
        ):
            self.catalog["items"] = rows
            with self.assertRaises(UserError):
                self._search()

    def test_two_sources_claiming_same_service_stay_separate(self):
        self.service.pop("participantId")
        self.service["publisherId"] = "urn:example:publisher:1"
        wizard = self.Wizard.create({})
        self.catalog["items"].append(dict(self.service, originId="other", recordId="urn:example:record:2"))
        wizard.action_find()
        self.assertEqual(set(wizard.service_ids.mapped("origin_id")), {"social", "other"})
        item = wizard.service_ids.filtered(lambda service: service.origin_id == "social")
        self.catalog["items"] = [self.catalog["items"][1]]
        with self.assertRaises(UserError):
            item.action_review()
        self.client.operations.assert_not_called()

    def test_changed_approval_or_directory_stops_handoff(self):
        item = self._search()
        item.action_review()
        item.approved_url = "https://another.example.org"
        with self.assertRaises(UserError):
            item.action_prepare()
        item.approved_url = item.endpoint_url
        self.operations["openapiDigest"] = "sha256:" + "d" * 64
        with self.assertRaises(UserError):
            item.action_prepare()
        self.operations["openapiDigest"] = "sha256:" + "c" * 64
        self.parameter.set_param("spp_cel_discovery.directory_url", "https://other.example.org")
        with self.assertRaises(UserError):
            item.action_prepare()

    def test_missing_and_unsafe_endpoints_cannot_seed_a_provider(self):
        for url in ("", "http://adapter.example.org", "https://user@example.org/", "https://example.org/a?page=1"):
            self.service["endpointUrl"] = url
            with self.assertRaises(UserError):
                self._search().action_review()

    def test_drift_retries_once_then_stops(self):
        item = self._search()
        stale = deepcopy(self.operations)
        stale["catalogRevision"] = "sha256:" + "1" * 64
        self.client.operations.side_effect = [stale, self.operations]
        item.action_review()
        self.client.operations.side_effect = [stale, stale]
        with self.assertRaises(UserError):
            item.action_review()
        self.assertEqual(self.client.operations.call_count, 4)

    def test_changed_record_does_not_receive_the_original_approval(self):
        item = self._search()
        item.action_review()
        item.approved_url = item.endpoint_url
        self.service["participantId"] = "https://other.example.org/office"
        with self.assertRaises(UserError):
            item.action_prepare()

    def test_directory_failure_is_bounded(self):
        self.client.catalog.side_effect = discover.DirectoryError("INTERNAL-CANARY")
        with self.assertRaises(UserError) as failure:
            self._search()
        self.assertNotIn("INTERNAL-CANARY", str(failure.exception))

    def test_no_operation_is_not_an_access_decision(self):
        item = self._search()
        self.operations.pop("openapiDigest")
        self.operations.pop("contractUrl")
        self.operations["items"] = []
        item.action_review()
        self.assertFalse(item.openapi_digest)
        self.assertTrue(item.operations)

    def test_malformed_operation_or_duplicate_id_fails_closed(self):
        item = self._search()
        self.operations["items"] *= 2
        with self.assertRaises(UserError):
            item.action_review()

    def test_missing_operator_url_makes_no_request(self):
        self.parameter.set_param("spp_cel_discovery.directory_url", False)
        with self.assertRaises(UserError):
            self._search()
        self.factory.assert_not_called()

    def test_cross_company_switch_requires_fresh_search(self):
        item = self._search()
        other = self.env["res.company"].create({"name": "Another Company"})
        self.manager.write({"company_ids": [Command.link(other.id)]})
        self.factory.reset_mock()
        with self.assertRaises(AccessError):
            item.with_company(other).action_review()
        self.factory.assert_not_called()

    def test_recheck_catches_changed_operation_under_same_contract(self):
        item = self._search()
        item.action_review()
        item.approved_url = item.endpoint_url
        self.operations["items"][0]["path"] = "/other"
        with self.assertRaises(UserError):
            item.action_prepare()

    def test_review_rejects_ambiguous_operation_display(self):
        for key, value in (("operationId", "lookup GET"), ("path", "//host/path"), ("path", "/path?field=name")):
            self.operations["items"] = [{"operationId": "lookup", "method": "POST", "path": "/lookup", key: value}]
            with self.assertRaises(UserError):
                self._search().action_review()

    def test_managers_can_open_discovery_without_technical_settings(self):
        entry = self.env.ref("spp_cel_discovery.menu_find_data_provider")
        menus = self.env["ir.ui.menu"]
        self.assertIn(entry.id, menus.with_user(self.manager).load_menus(False))
        self.assertNotIn(entry.id, menus.with_user(self.viewer).load_menus(False))

    def test_separate_local_mapping_uses_cel_cache_with_directory_offline(self):
        item = self._search()
        item.action_review()
        item.approved_url = item.endpoint_url
        defaults = item.action_prepare()["context"]
        self.factory.reset_mock()
        self.factory.side_effect = AssertionError("Discovery is for configuration only")
        form = Form(self.Provider.with_context(**defaults))
        form.code = "local_status"
        provider = form.save()
        self.assertFalse(provider.variable_ids)
        self.assertFalse(provider.active)
        # A separate local approval and mapping decision, outside the wizard.
        provider.active = True
        self.env["spp.cel.variable"].create(
            {
                "name": "registration_status",
                "cel_accessor": "local_registration",
                "source_type": "external",
                "value_type": "boolean",
                "cache_strategy": "manual",
                "external_provider_id": provider.id,
            }
        )
        resolver = self.env["spp.cel.variable.resolver"]
        resolver.invalidate_variable_cache()
        # Only the first two individuals have a value from the approved provider.
        people = self.env["res.partner"].create(
            [{"name": label, "is_registrant": True, "is_group": False} for label in ("Active", "Inactive", "Unknown")]
        )
        self.env["spp.data.value"].upsert_values(
            [
                {
                    "variable_name": "local_registration",
                    "subject_model": "res.partner",
                    "subject_id": person.id,
                    "period_key": "current",
                    "source_type": "external",
                    "provider": source,
                    "value_json": {"value": value},
                    "value_type": "boolean",
                    "ttl_seconds": 3600,
                }
                for person, value, source in (
                    (people[0], True, provider.code),
                    (people[1], False, provider.code),
                    (people[2], True, "other_source"),
                )
            ]
        )
        service = self.env["spp.cel.service"]
        for literal, expected in (("true", people[0]), ("false", people[1])):
            rule = f"local_registration == {literal}"
            expression = resolver.expand_expression(rule, context_type="individual")
            self.assertIn("metric('local_registration', me)", expression["expression"])
            incomplete = service.compile_expression(
                rule,
                profile="registry_individuals",
                base_domain=[("id", "in", people.ids)],
                materialize_sql=True,
            )
            self.assertFalse(incomplete["valid"])
            self.assertEqual(incomplete["error_code"], "incomplete_external_data")
            self.assertTrue(incomplete["error"])
            match = service.compile_expression(
                rule,
                profile="registry_individuals",
                base_domain=[("id", "in", people[:2].ids)],
                materialize_sql=True,
            )
            self.assertTrue(match.get("valid"), match.get("error"))
            self.assertEqual(self.env["res.partner"].search(match["domain"]), expected)
        self.factory.assert_not_called()

    def test_multilingual_labels_survive_review(self):
        self.service.update(title="ทะเบียน\u200bบุคคล", publisher="Bureau\u00a0social")
        item = self._search()
        item.action_review()
        self.assertEqual(item.name, self.service["title"])
        self.assertEqual(item.publisher, self.service["publisher"])
