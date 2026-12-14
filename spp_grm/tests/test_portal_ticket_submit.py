# Part of OpenSPP. See LICENSE file for full copyright and licensing details.
"""Portal grievance submission still works end to end with a read-only portal ACL.

The portal access-control entry on ``spp.grm.ticket`` grants read only (#380);
submission goes through the sudo'd ``/my/ticket/submit`` controller. This pins
that route: the form page loads for a portal user (non-sudo category/channel
lookups), the POST creates the ticket for the submitter's partner on the web
channel, and the submitter can read it back.
"""

import re

from odoo import Command
from odoo.tests import HttpCase, tagged

PORTAL_LOGGER = "odoo.addons.spp_grm.controllers.grm_portal"


@tagged("post_install", "-at_install")
class TestPortalTicketSubmit(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.portal = cls.env["res.users"].create(
            {
                "name": "Portal Submitter",
                "login": "grm_portal_submit",
                "password": "grm_portal_submit_pw",
                "group_ids": [Command.link(cls.env.ref("base.group_portal").id)],
            }
        )
        cls.category = cls.env["spp.grm.ticket.category"].create({"name": "Portal Cat"})
        cls.archived_category = cls.env["spp.grm.ticket.category"].create(
            {"name": "Archived Portal Cat", "active": False}
        )

    def _authenticate_and_get_csrf_token(self):
        self.authenticate("grm_portal_submit", "grm_portal_submit_pw")
        page = self.url_open("/my/ticket/new")
        self.assertEqual(page.status_code, 200, page.text[:500])
        match = re.search(r'name="csrf_token"\s+value="([^"]+)"', page.text)
        self.assertTrue(match, "csrf token not found in /my/ticket/new form")
        return match.group(1)

    def test_portal_submit_route_creates_own_ticket(self):
        self.authenticate("grm_portal_submit", "grm_portal_submit_pw")
        page = self.url_open("/my/ticket/new")
        self.assertEqual(page.status_code, 200, page.text[:500])
        match = re.search(r'name="csrf_token"\s+value="([^"]+)"', page.text)
        self.assertTrue(match, "csrf token not found in /my/ticket/new form")
        resp = self.url_open(
            "/my/ticket/submit",
            data={
                "csrf_token": match.group(1),
                "ticket_name": "Portal grievance",
                "description": "Submitted through the portal",
                "category_id": str(self.category.id),
            },
        )
        self.assertEqual(resp.status_code, 200, resp.text[:500])
        self.assertTrue(resp.url.endswith("/my/tickets"), resp.url)
        ticket = self.env["spp.grm.ticket"].search([("name", "=", "Portal grievance")])
        self.assertEqual(len(ticket), 1)
        self.assertEqual(ticket.partner_id, self.portal.partner_id)
        self.assertEqual(ticket.channel_id, self.env.ref("spp_grm.grm_ticket_channel_web"))
        self.assertEqual(ticket.category_id, self.category)
        # The submitter can read their own ticket back over the model layer.
        self.assertEqual(ticket.with_user(self.portal).name, "Portal grievance")

    def test_portal_submit_allows_empty_category(self):
        """Submitting the default blank category option leaves category_id empty."""
        csrf_token = self._authenticate_and_get_csrf_token()
        with self.assertNoLogs(PORTAL_LOGGER, level="WARNING"):
            resp = self.url_open(
                "/my/ticket/submit",
                data={
                    "csrf_token": csrf_token,
                    "ticket_name": "Portal grievance without category",
                    "description": "Optional category left blank",
                    "category_id": "",
                },
            )
        self.assertEqual(resp.status_code, 200, resp.text[:500])
        self.assertTrue(resp.url.endswith("/my/tickets"), resp.url)
        ticket = self.env["spp.grm.ticket"].search([("name", "=", "Portal grievance without category")])
        self.assertEqual(len(ticket), 1)
        self.assertEqual(ticket.partner_id, self.portal.partner_id)
        self.assertEqual(ticket.channel_id, self.env.ref("spp_grm.grm_ticket_channel_web"))
        self.assertFalse(ticket.category_id)

    def test_portal_submit_allows_omitted_category(self):
        """Omitting category_id from the POST body leaves category_id empty."""
        csrf_token = self._authenticate_and_get_csrf_token()
        with self.assertNoLogs(PORTAL_LOGGER, level="WARNING"):
            resp = self.url_open(
                "/my/ticket/submit",
                data={
                    "csrf_token": csrf_token,
                    "ticket_name": "Portal grievance omitted category",
                    "description": "Category field omitted",
                },
            )
        self.assertEqual(resp.status_code, 200, resp.text[:500])
        self.assertTrue(resp.url.endswith("/my/tickets"), resp.url)
        ticket = self.env["spp.grm.ticket"].search([("name", "=", "Portal grievance omitted category")])
        self.assertEqual(len(ticket), 1)
        self.assertEqual(ticket.partner_id, self.portal.partner_id)
        self.assertEqual(ticket.channel_id, self.env.ref("spp_grm.grm_ticket_channel_web"))
        self.assertFalse(ticket.category_id)

    def test_portal_submit_trims_whitespace_around_category_id(self):
        """Whitespace around a valid numeric category_id still links the category."""
        csrf_token = self._authenticate_and_get_csrf_token()
        with self.assertNoLogs(PORTAL_LOGGER, level="WARNING"):
            resp = self.url_open(
                "/my/ticket/submit",
                data={
                    "csrf_token": csrf_token,
                    "ticket_name": "Portal grievance padded category",
                    "description": "Category id has surrounding spaces",
                    "category_id": f" {self.category.id} ",
                },
            )
        self.assertEqual(resp.status_code, 200, resp.text[:500])
        self.assertTrue(resp.url.endswith("/my/tickets"), resp.url)
        ticket = self.env["spp.grm.ticket"].search([("name", "=", "Portal grievance padded category")])
        self.assertEqual(len(ticket), 1)
        self.assertEqual(ticket.category_id, self.category)

    def test_portal_submit_ignores_invalid_and_nonexistent_category(self):
        """Malformed, out-of-range, or nonexistent category IDs do not crash or attach."""
        csrf_token = self._authenticate_and_get_csrf_token()
        last_cat = (
            self.env["spp.grm.ticket.category"].with_context(active_test=False).search([], order="id desc", limit=1)
        )
        nonexistent_id = (last_cat.id if last_cat else 0) + 100000

        cases = [
            ("non_numeric", "not-a-category"),
            ("zero", "0"),
            ("negative", "-5"),
            ("overflow", "999999999999999999999"),
            ("nonexistent", str(nonexistent_id)),
        ]
        for label, raw_value in cases:
            ticket_name = f"Portal grievance invalid category {label}"
            with self.assertLogs(PORTAL_LOGGER, level="WARNING"):
                resp = self.url_open(
                    "/my/ticket/submit",
                    data={
                        "csrf_token": csrf_token,
                        "ticket_name": ticket_name,
                        "description": f"Invalid category case: {label}",
                        "category_id": raw_value,
                    },
                )
            self.assertEqual(resp.status_code, 200, resp.text[:500])
            self.assertTrue(resp.url.endswith("/my/tickets"), resp.url)
            ticket = self.env["spp.grm.ticket"].search([("name", "=", ticket_name)])
            self.assertEqual(len(ticket), 1, label)
            self.assertEqual(ticket.partner_id, self.portal.partner_id, label)
            self.assertFalse(ticket.category_id, label)

    def test_portal_submit_ignores_archived_category(self):
        """Portal users cannot attach an archived category through the sudo'd submit route."""
        csrf_token = self._authenticate_and_get_csrf_token()
        with self.assertLogs(PORTAL_LOGGER, level="WARNING"):
            resp = self.url_open(
                "/my/ticket/submit",
                data={
                    "csrf_token": csrf_token,
                    "ticket_name": "Portal grievance archived category",
                    "description": "Submitted with archived category id",
                    "category_id": str(self.archived_category.id),
                },
            )
        self.assertEqual(resp.status_code, 200, resp.text[:500])
        self.assertTrue(resp.url.endswith("/my/tickets"), resp.url)
        ticket = self.env["spp.grm.ticket"].search([("name", "=", "Portal grievance archived category")])
        self.assertEqual(len(ticket), 1)
        self.assertEqual(ticket.partner_id, self.portal.partner_id)
        self.assertFalse(ticket.category_id)
