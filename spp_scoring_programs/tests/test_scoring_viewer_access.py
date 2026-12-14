# Part of OpenSPP. See LICENSE file for full copyright and licensing details.
"""Security: a scoring viewer must not get broad program-membership PII access.

``spp.program.membership`` ``_inherits`` ``res.partner``, so read access to it
exposes registrant PII (names, addresses, contacts, IDs, bank details, etc.).
The bridge module must NOT grant ``spp_scoring.group_scoring_viewer`` direct
read on the membership model — membership access is governed by ``spp_programs``
ACLs. A scoring viewer keeps its own remit (scoring models/results) and program
read; it sees memberships only if it also holds a program/registry viewer role.
"""

import ast

from lxml import etree

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestScoringViewerMembershipAccess(TransactionCase):
    """A pure scoring viewer cannot read program memberships."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Program = cls.env["spp.program"]
        cls.Membership = cls.env["spp.program.membership"]
        cls.ScoringModel = cls.env["spp.scoring.model"]

        cls.registrant = cls.env["res.partner"].create(
            {
                "name": "Scoring PII Test Registrant",
                "given_name": "Scoring",
                "family_name": "Registrant",
                "is_registrant": True,
                "is_group": False,
            }
        )
        cls.program = cls.Program.create(
            {
                "name": "Scoring PII Test Program",
                "description": "Scoring summary test program",
            }
        )
        cls.membership = cls.Membership.create(
            {
                "partner_id": cls.registrant.id,
                "program_id": cls.program.id,
                "state": "enrolled",
            }
        )
        cls.scoring_model = cls.ScoringModel.create(
            {
                "name": "Scoring Viewer Program Test Model",
                "code": "SCORING_VIEWER_PROG_TEST",
                "is_active": True,
                "program_ids": [Command.link(cls.program.id)],
            }
        )

        # Internal user baseline so the AccessError is attributable to the
        # missing membership ACL, not to lacking internal-user status.
        base_user_group = cls.env.ref("base.group_user")
        scoring_viewer_group = cls.env.ref("spp_scoring.group_scoring_viewer")
        programs_viewer_group = cls.env.ref("spp_programs.group_programs_viewer")

        # Pure scoring viewer — scoring remit only, no program/registry role.
        cls.scoring_viewer = cls.env["res.users"].create(
            {
                "name": "Pure Scoring Viewer",
                "login": "scoring_viewer_pii_test",
                "group_ids": [(6, 0, [base_user_group.id, scoring_viewer_group.id])],
            }
        )
        # Scoring viewer who is ALSO a program viewer — membership access comes
        # from spp_programs and must be unaffected.
        cls.dual_viewer = cls.env["res.users"].create(
            {
                "name": "Scoring + Program Viewer",
                "login": "scoring_program_viewer_pii_test",
                "group_ids": [(6, 0, [base_user_group.id, scoring_viewer_group.id, programs_viewer_group.id])],
            }
        )

    @staticmethod
    def _top_level_fields(arch_node):
        return sorted({node.get("name") for node in arch_node.xpath("//field[@name and not(ancestor::field)]")})

    def _assert_view_readonly(self, root_node, label):
        for attr in ("create", "edit", "delete"):
            self.assertIn(
                root_node.get(attr),
                ("0", "false", "False"),
                f"{label} should disable {attr}",
            )

    def test_pure_scoring_viewer_cannot_read_membership(self):
        with self.assertRaises(AccessError):
            self.Membership.with_user(self.scoring_viewer).search_read(
                [("id", "=", self.membership.id)], ["partner_id"]
            )

    def test_scoring_viewer_can_still_read_program(self):
        # The spp.program read grant is retained (scoring viewers see which
        # programs use a scoring model).
        found = self.Program.with_user(self.scoring_viewer).search([("id", "=", self.program.id)])
        self.assertIn(self.program, found)

    def test_combined_viewer_can_read_membership(self):
        found = self.Membership.with_user(self.dual_viewer).search([("id", "=", self.membership.id)])
        self.assertIn(self.membership, found)

    def test_scoring_viewer_action_view_programs_list_reads_displayed_fields(self):
        """A scoring-only viewer opening action_view_programs reads displayed list fields cleanly."""
        self.assertFalse(self.Membership.with_user(self.scoring_viewer).has_access("read"))

        action = self.scoring_model.with_user(self.scoring_viewer).action_view_programs()
        self.assertEqual(action["type"], "ir.actions.act_window")
        self.assertEqual(action["res_model"], "spp.program")
        self.assertEqual(action["view_mode"], "list,form")

        views = {mode: vid or None for vid, mode in action.get("views", [])}
        program_model = self.Program.with_user(self.scoring_viewer).with_context(**(action.get("context") or {}))
        list_arch = etree.fromstring(program_model.get_view(view_id=views.get("list"), view_type="list")["arch"])
        list_fields = self._top_level_fields(list_arch)
        self.assertIn("name", list_fields)

        rows = program_model.search_read(action["domain"], list_fields)
        self.assertEqual([row["id"] for row in rows], [self.program.id])
        self.assertEqual(rows[0]["name"], self.program.name)
        self.assertNotIn("eligible_beneficiaries_count", list_fields)
        self._assert_view_readonly(list_arch, "scoring viewer program summary list")

        # Direct reads of membership-derived counts must remain denied (no ACL widening or sudo).
        with self.assertRaises(AccessError):
            self.program.with_user(self.scoring_viewer).read(["eligible_beneficiaries_count"])

    def test_scoring_viewer_action_view_programs_form_reads_displayed_fields(self):
        """A scoring-only viewer opening a program from action_view_programs reads the form cleanly."""
        action = self.scoring_model.with_user(self.scoring_viewer).action_view_programs()
        views = {mode: vid or None for vid, mode in action.get("views", [])}
        program_model = self.Program.with_user(self.scoring_viewer).with_context(**(action.get("context") or {}))
        form_arch = etree.fromstring(program_model.get_view(view_id=views.get("form"), view_type="form")["arch"])
        form_fields = self._top_level_fields(form_arch)
        self.assertIn("name", form_fields)

        rows = program_model.browse(self.program.id).read(form_fields)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["name"], self.program.name)
        self.assertEqual(rows[0]["description"], self.program.description)
        for forbidden_field in (
            "eligible_beneficiaries_count",
            "beneficiaries_count",
            "duplicate_membership_count",
            "cycle_ids",
        ):
            self.assertNotIn(forbidden_field, form_fields)
        self._assert_view_readonly(form_arch, "scoring viewer program summary form")

    def test_dual_viewer_action_view_programs_preserves_normal_views(self):
        """A program viewer keeps the normal program list and form views via action_view_programs."""
        self.assertTrue(self.Membership.with_user(self.dual_viewer).has_access("read"))

        action = self.scoring_model.with_user(self.dual_viewer).action_view_programs()
        self.assertNotIn("views", action)

        program_model = self.Program.with_user(self.dual_viewer).with_context(**(action.get("context") or {}))
        list_view = program_model.get_view(view_type="list")
        form_view = program_model.get_view(view_type="form")
        self.assertEqual(list_view["id"], self.env.ref("spp_programs.view_program_list_tree").id)
        self.assertEqual(form_view["id"], self.env.ref("spp_programs.view_program_list_form").id)

        list_fields = self._top_level_fields(etree.fromstring(list_view["arch"]))
        self.assertIn("eligible_beneficiaries_count", list_fields)
        list_rows = program_model.search_read(action["domain"], list_fields)
        self.assertEqual([row["id"] for row in list_rows], [self.program.id])
        self.assertEqual(list_rows[0]["eligible_beneficiaries_count"], 1)

        form_fields = self._top_level_fields(etree.fromstring(form_view["arch"]))
        form_rows = program_model.browse(self.program.id).read(form_fields)
        self.assertEqual(form_rows[0]["eligible_beneficiaries_count"], 1)

    def test_scoring_viewer_embedded_programs_tab_opens_safely(self):
        """The embedded Programs tab renders linked programs and resolves safe summary views."""
        model_arch = etree.fromstring(
            self.ScoringModel.with_user(self.scoring_viewer).get_view(view_type="form")["arch"]
        )
        program_ids_nodes = model_arch.xpath("//page[@name='programs']//field[@name='program_ids']")
        self.assertEqual(len(program_ids_nodes), 1)
        program_ids_node = program_ids_nodes[0]

        inline_fields = [node.get("name") for node in program_ids_node.xpath("./list/field[@name]")]
        self.assertIn("name", inline_fields)
        linked_rows = self.scoring_model.with_user(self.scoring_viewer).program_ids.read(inline_fields)
        self.assertEqual([row["id"] for row in linked_rows], [self.program.id])

        raw_context = program_ids_node.get("context")
        field_context = ast.literal_eval(raw_context) if raw_context else {}
        program_as_viewer = self.Program.with_user(self.scoring_viewer).with_context(**field_context)

        form_arch = etree.fromstring(program_as_viewer.get_view(view_type="form")["arch"])
        form_rows = program_as_viewer.browse(self.program.id).read(self._top_level_fields(form_arch))
        self.assertEqual(form_rows[0]["name"], self.program.name)
        self._assert_view_readonly(form_arch, "embedded programs tab form dialog")

        list_arch = etree.fromstring(program_as_viewer.get_view(view_type="list")["arch"])
        list_rows = program_as_viewer.search_read([("id", "=", self.program.id)], self._top_level_fields(list_arch))
        self.assertEqual([row["id"] for row in list_rows], [self.program.id])
        self._assert_view_readonly(list_arch, "embedded programs tab picker list")

    def test_dual_viewer_embedded_programs_tab_preserves_normal_views(self):
        """A program viewer keeps normal program views in the embedded Programs tab."""
        model_arch = etree.fromstring(self.ScoringModel.with_user(self.dual_viewer).get_view(view_type="form")["arch"])
        program_ids_nodes = model_arch.xpath("//page[@name='programs']//field[@name='program_ids']")
        self.assertEqual(len(program_ids_nodes), 1)
        program_ids_node = program_ids_nodes[0]

        inline_fields = [node.get("name") for node in program_ids_node.xpath("./list/field[@name]")]
        linked_rows = self.scoring_model.with_user(self.dual_viewer).program_ids.read(inline_fields)
        self.assertEqual([row["id"] for row in linked_rows], [self.program.id])

        raw_context = program_ids_node.get("context")
        field_context = ast.literal_eval(raw_context) if raw_context else {}
        self.assertNotIn("list_view_ref", field_context)
        self.assertNotIn("form_view_ref", field_context)

        program_as_dual = self.Program.with_user(self.dual_viewer).with_context(**field_context)
        list_view = program_as_dual.get_view(view_type="list")
        form_view = program_as_dual.get_view(view_type="form")
        self.assertEqual(list_view["id"], self.env.ref("spp_programs.view_program_list_tree").id)
        self.assertEqual(form_view["id"], self.env.ref("spp_programs.view_program_list_form").id)

        form_fields = self._top_level_fields(etree.fromstring(form_view["arch"]))
        form_rows = program_as_dual.browse(self.program.id).read(form_fields)
        self.assertEqual(form_rows[0]["eligible_beneficiaries_count"], 1)
