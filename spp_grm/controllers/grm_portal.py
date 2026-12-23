import logging

from odoo import http
from odoo.http import request

from odoo.addons.portal.controllers.portal import CustomerPortal

_logger = logging.getLogger(__name__)
_MAX_PG_INT4 = 2_147_483_647


class SPPGrmPortal(CustomerPortal):
    def _resolve_category_id(self, raw_category_id):
        """Normalize an optional portal form category_id into an active visible category ID.

        HTTP form values arrive as strings, while Odoo 19's Many2one cache
        conversion ignores string inputs and stores None. Parse positive 32-bit
        integers and verify the category is active and readable by the current
        user before the sudo'd ticket creation.
        """
        if raw_category_id is None or raw_category_id is False:
            return False

        category_id = None
        if isinstance(raw_category_id, int) and not isinstance(raw_category_id, bool):
            category_id = raw_category_id
        elif isinstance(raw_category_id, str):
            stripped = raw_category_id.strip()
            if not stripped:
                return False
            if stripped.isascii() and stripped.isdigit():
                try:
                    category_id = int(stripped)
                except ValueError:
                    category_id = None

        if category_id is None or not 1 <= category_id <= _MAX_PG_INT4:
            _logger.warning("Ignoring invalid portal ticket category_id parameter")
            return False

        category = request.env["spp.grm.ticket.category"].search([("id", "=", category_id)], limit=1)
        if not category:
            _logger.warning("Ignoring unavailable portal ticket category_id=%d", category_id)
            return False
        return category.id

    @http.route(["/my/tickets", "/my/tickets/page/<int:page>"], type="http", auth="user", website=True)
    def portal_my_tickets(self, page=1, **kw):
        partner = request.env.user.partner_id
        ticket = request.env["spp.grm.ticket"]
        domain = [("partner_id", "=", partner.id)]

        # Pagination logic
        tickets = ticket.search(domain)
        values = {
            "tickets": tickets,
            "page_name": "tickets",
        }
        return request.render("spp_grm.portal_my_tickets", values)

    @http.route(["/my/ticket/new"], type="http", auth="user", website=True)
    def portal_ticket_new(self, **kw):
        categories = request.env["spp.grm.ticket.category"].search([])
        channels = request.env["spp.grm.ticket.channel"].search([])
        return request.render(
            "spp_grm.portal_create_ticket",
            {
                "categories": categories,
                "channels": channels,
                "page_name": "tickets",
                "ticket": "new",
            },
        )

    @http.route(["/my/ticket/submit"], type="http", auth="user", website=True, csrf=True)
    def portal_ticket_submit(self, **kw):
        partner = request.env.user.partner_id
        vals = {
            "name": kw.get("ticket_name"),
            "description": kw.get("description"),
            "category_id": self._resolve_category_id(kw.get("category_id")),
            "channel_id": request.env.ref("spp_grm.grm_ticket_channel_web").id,
            "partner_id": partner.id,
        }
        # nosemgrep: semgrep.odoo-sudo-without-context -- portal users need sudo to create tickets
        ticket = request.env["spp.grm.ticket"].sudo().create(vals)

        ticket.send_ticket_confirmation_email(ticket)

        # nosemgrep: semgrep.odoo-unvalidated-redirect -- fixed internal URL
        return request.redirect("/my/tickets")
