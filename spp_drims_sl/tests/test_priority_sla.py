# Part of OpenSPP. See LICENSE file for full copyright and licensing details.
"""Overlay SLA configuration tests for Sri Lanka priority extensions.

``spp_drims`` ships three canonical priority levels (``routine``, ``urgent``,
``critical``) and their approval SLA defaults. ``spp_drims_sl`` legitimately
extends that vocabulary with the local ``life_threatening`` code without
shipping a new SLA policy or overriding the core defaults.

These tests verify that configuring an explicit
``drims.sla.hours.life_threatening`` system parameter is honored by both the
settings helper and pending DRIMS request SLA computation while leaving the
core three priority defaults unchanged.
"""

from datetime import timedelta

from odoo import fields
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestPrioritySlaOverlay(TransactionCase):
    """Verify explicit SLA configuration for the local ``life_threatening`` priority."""

    PARAM_KEY = "drims.sla.hours.life_threatening"
    CORE_DEFAULTS = {"routine": 24, "urgent": 8, "critical": 4}

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.settings = cls.env["res.config.settings"]
        cls.icp = cls.env["ir.config_parameter"].sudo()
        cls.life_threatening = cls.env.ref("spp_drims_sl.code_priority_life_threatening")

    def test_life_threatening_extension_keeps_core_defaults_without_seeded_policy(self):
        """Installing ``spp_drims_sl`` adds the local code without seeding a new SLA policy."""
        self.assertEqual(self.life_threatening.code, "life_threatening")
        self.assertTrue(self.life_threatening.is_local)
        self.assertEqual(
            self.life_threatening.vocabulary_id.namespace_uri,
            "urn:openspp:vocab:drims:priority-levels",
        )
        self.assertFalse(
            self.icp.get_param(self.PARAM_KEY),
            "spp_drims_sl must not seed an opinionated SLA parameter for life_threatening",
        )
        core_hours = {code: self.settings.get_approval_sla_hours(code) for code in self.CORE_DEFAULTS}
        self.assertEqual(core_hours, self.CORE_DEFAULTS)
        self.assertEqual(self.settings.get_approval_sla_hours(self.life_threatening.code), 24)

    def test_explicit_life_threatening_sla_hours_parameter_honored(self):
        """An explicit ``drims.sla.hours.life_threatening`` parameter is returned verbatim."""
        self.icp.set_param(self.PARAM_KEY, "2")

        self.assertEqual(self.settings.get_approval_sla_hours(self.life_threatening.code), 2)
        core_hours = {code: self.settings.get_approval_sla_hours(code) for code in self.CORE_DEFAULTS}
        self.assertEqual(core_hours, self.CORE_DEFAULTS)

    def test_pending_life_threatening_request_uses_explicit_sla_hours(self):
        """Pending requests with ``life_threatening`` priority compute ``sla_due_datetime`` from the parameter."""
        self.icp.set_param(self.PARAM_KEY, "2")

        category = self.env.ref("spp_drims_sl.category_natural")
        incident = self.env["spp.hazard.incident"].create(
            {
                "name": "Test SL Priority SLA Incident",
                "code": "SL-PRIORITY-SLA-TEST",
                "category_id": category.id,
                "start_date": fields.Date.today(),
                "status": "active",
            }
        )
        area = self.env["spp.area"].create(
            {
                "name": "Test SL Priority SLA Area",
                "draft_name": "Test SL Priority SLA Area",
            }
        )
        Request = self.env["spp.drims.request"]
        request = Request.create(
            {
                "incident_id": incident.id,
                "destination_area_id": area.id,
                "date_needed": fields.Date.context_today(Request) + timedelta(days=7),
                "priority_id": self.life_threatening.id,
            }
        )
        request.write({"approval_state": "pending"})

        self.assertTrue(request.create_date)
        self.assertEqual(request.sla_due_datetime, request.create_date + timedelta(hours=2))
        self.assertEqual(request.sla_status, "on_time")
