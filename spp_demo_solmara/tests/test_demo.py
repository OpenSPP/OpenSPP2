# Part of OpenSPP. See LICENSE file for full copyright and licensing details.
from datetime import date
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

from .. import atlas
from ..wizard import solmara_demo
from ..wizard.solmara_demo import _is_demo_database


@tagged("post_install", "-at_install")
class TestSolmaraDemo(TransactionCase):
    def setUp(self):
        super().setUp()
        self.wizards = self.env["spp.demo.solmara.wizard"].with_user(self.env.ref("base.user_admin"))
        self.wizard = self.wizards.create({})
        self.registrants = self.env["res.partner"].with_context(active_test=False)
        self.domain = [("is_registrant", "=", True)]
        # The test runner chooses its own database name.
        self.enterContext(patch.object(solmara_demo, "_is_demo_database", return_value=True))

    def test_database_names(self):
        for name in ("solmara_demo", "solmara_demo_training_2"):
            self.assertTrue(_is_demo_database(name))
        for name in ("other", "solmara", "solmara_demo_", "solmara_demo2", "demo_solmara_demo"):
            self.assertFalse(_is_demo_database(name))

    def test_explicit_and_repeatable(self):
        self.assertFalse(self.registrants.search(self.domain))
        with self.assertRaises(UserError):
            self.wizard.action_intake()
        january = self.wizard.action_baseline()
        self.assertEqual(self.wizard.action_baseline()["res_id"], january["res_id"])
        home = self.registrants.browse(january["res_id"])
        self.assertEqual(home.area_id.code, "ST-0516")
        self.assertEqual(len(home.group_membership_ids), 4)
        self.assertEqual(self.registrants.search_count(self.domain), 30)
        self.assertEqual(self.env["spp.registry.id"].search_count([]), 30)
        self.assertFalse(self.env["spp.program.membership"].search([]))
        grant = self.env["spp.program"].search([]).ensure_one()
        self.assertEqual(grant.currency_id.name, "XSL")
        self.assertFalse(any(grant[field] for field in grant._configuration_fields()))
        march = self.wizard.action_intake()
        self.assertEqual(march["res_model"], "spp.program.membership")
        self.assertEqual(self.wizard.action_intake()["res_id"], march["res_id"])
        self.assertEqual(self.wizard.action_baseline()["res_id"], home.id)
        draft = self.env["spp.program.membership"].search([]).ensure_one()
        self.assertEqual(draft.program_id, grant)
        self.assertEqual(draft.state, "draft")
        self.assertFalse(draft.enrollment_date)
        child = draft.partner_id
        self.assertEqual(child.birthdate, date(2026, 3, 12))
        self.assertEqual(child.registration_date, date(2026, 3, 24))
        self.assertIn(child, home.group_membership_ids.individual)
        self.assertEqual(len(home.group_membership_ids), 5)
        self.assertEqual(self.registrants.search_count(self.domain), 31)
        self.assertEqual(self.env["spp.registry.id"].search_count([]), 30)
        for model in ("spp.cycle", "spp.entitlement", "spp.payment"):
            self.assertFalse(self.env[model].search([]))

    def test_denies_direct_calls_and_creation(self):
        officer = new_test_user(self.env, login="solmara_officer", groups="spp_registry.group_registry_officer")
        with self.assertRaises(AccessError):
            self.wizards.with_user(officer).create({})
        for user in (officer, self.env.ref("base.public_user")):
            wizard = self.wizard.with_user(user)
            for action in (wizard.action_baseline, wizard.action_intake):
                with self.assertRaises(AccessError):
                    action()
        self.assertFalse(self.registrants.search(self.domain))

    def test_reject_other_database(self):
        with patch.object(solmara_demo, "_is_demo_database", return_value=False), self.assertRaises(UserError):
            self.wizard.with_context(demo=True).action_baseline()
        self.assertFalse(self.env["spp.program"].search([]))

    def test_refuse_unrelated_archived_registrant(self):
        self.registrants.create({"name": "Unrelated", "is_registrant": True, "active": False})
        with self.assertRaises(UserError):
            self.wizard.action_baseline()
        self.assertFalse(self.env["spp.area"].search([]))

    def test_refuse_existing_currency(self):
        self.env["res.currency"].create({"name": "XSL", "symbol": "X", "active": False})
        with self.assertRaises(UserError):
            self.wizard.action_baseline()
        self.assertFalse(self.registrants.search(self.domain))

    def test_refuse_modified_registry_and_grant(self):
        self.wizard.action_baseline()
        with self.assertRaises(UserError), self.env.cr.savepoint():
            self.env["spp.program"].search([]).write({"target_type": "group"})
            self.wizard.action_intake()
        person = self.registrants.search(self.domain + [("is_group", "=", False)], limit=1)
        person.given_name = "Different"
        with self.assertRaises(UserError):
            self.wizard.action_intake()
        self.assertEqual(self.registrants.search_count(self.domain), 30)
        self.assertFalse(self.env["spp.program.membership"].search([]))

    def test_bad_timeline_stops_before_writes(self):
        with patch.object(atlas, "_DIGESTS", {**atlas._DIGESTS, "timeline.csv": "changed"}):
            with self.assertRaises(UserError):
                self.wizard.action_baseline()
        self.assertFalse(self.env["spp.program"].search([]))
        self.assertFalse(self.env["spp.area"].search([]))

    def test_reject_inconsistent_march(self):
        self.wizard.action_baseline()
        self.wizard.with_context(default_state="enrolled").action_intake()
        draft = self.env["spp.program.membership"].search([]).ensure_one()
        self.assertEqual(draft.state, "draft")
        draft.partner_id.active = False
        with self.assertRaises(UserError):
            self.wizard.action_intake()
        self.assertEqual(self.registrants.search_count(self.domain), 31)

    def test_refuse_another_company(self):
        self.env["res.company"].create({"name": "Second training company"})
        with self.assertRaises(UserError):
            self.wizard.action_baseline()
        self.assertFalse(self.registrants.search(self.domain))

    def test_refuse_marker_mismatch(self):
        self.wizard.action_baseline()
        self.env["ir.config_parameter"].set_param(solmara_demo.MARKER, "0:0")
        with self.assertRaises(UserError):
            self.wizard.action_intake()
        self.assertEqual(self.registrants.search_count(self.domain), 30)
        self.assertFalse(self.env["spp.program.membership"].search([]))
