import logging

import psycopg2

from odoo import models

_logger = logging.getLogger(__name__)


class IrModuleModule(models.Model):
    _inherit = "ir.module.module"

    # Map module technical names to menu xml_ids and icon paths
    MENU_APP = {
        "project_todo": {
            "menu_xml_id": "project_todo.menu_todo_todos",
        },
        "mail": {
            "menu_xml_id": "mail.menu_root_discuss",
        },
        "spreadsheet_dashboard": {
            "menu_xml_id": "spreadsheet_dashboard.spreadsheet_dashboard_menu_root",
        },
        "project": {
            "menu_xml_id": "project.menu_main_pm",
        },
        "mass_mailing": {
            "menu_xml_id": "mass_mailing.mass_mailing_menu_root",
        },
        "survey": {
            "menu_xml_id": "survey.menu_surveys",
        },
        "hr": {
            "menu_xml_id": "hr.menu_hr_root",
        },
        "calendar": {
            "menu_xml_id": "calendar.mail_menu_calendar",
        },
        "contacts": {
            "menu_xml_id": "contacts.menu_contacts",
        },
        "account": {
            "menu_xml_id": "account.menu_finance",
        },
        "event": {
            "menu_xml_id": "event.event_main_menu",
        },
        "stock": {
            "menu_xml_id": "stock.menu_stock_root",
        },
        "utm": {
            "menu_xml_id": "utm.menu_link_tracker_root",
        },
        "fastapi": {
            "menu_xml_id": "fastapi.menu_fastapi_root",
        },
        "job_worker": {
            "menu_xml_id": "job_worker.menu_queue_job_root",
        },
    }

    def hide_menus(self):
        """Hide the root menus of the stock apps listed in MENU_APP.

        Best-effort: this runs from ``_register_hook`` on registry loads that
        installed or updated modules (nonempty ``registry.updated_modules``,
        not plain restarts or worker reloads) and from ``next()`` on immediate
        install/upgrade. A database error escaping here would abort that load
        or module operation, whereas a menu left visible is recoverable, so
        the whole pass runs in its own savepoint and is logged and skipped on
        any ``psycopg2.Error``.

        The caller's pending ORM writes are flushed first so that only the
        hiding pass itself is covered by the guard; a failure in the caller's
        own writes stays the caller's error. If the cursor is already in an
        aborted transaction with no pending writes to flush, opening the
        savepoint fails and is logged and skipped without raising a secondary
        error, though a savepoint cannot repair an already-aborted
        transaction. Retryable errors (serialization failures, deadlocks) are
        deliberately swallowed too: the registry load has no retry loop, and
        on the ``next()`` path a retry would rebuild the registry for a menu
        write.

        Two deliberate limits. Only ``psycopg2.Error`` is caught: a Python
        exception raised here is a bug in this module and must fail loudly
        in tests rather than silently leave menus visible in production. And
        the pass is all-or-nothing, as in ``spp_base_common``: database
        errors are transaction-wide in practice, so a savepoint per catalog
        entry would add cost without adding recoverable cases.
        """
        self.env.cr.flush()
        try:
            with self.env.cr.savepoint():
                self._hide_catalog_menus()
        except psycopg2.Error:
            _logger.warning(
                "Skipping the OpenSPP menu hiding pass because the database reported an error; "
                "the menus keep their current visibility and this hook will not be the cause of a failed registry load",
                exc_info=True,
            )

    def _hide_catalog_menus(self):
        for module in self.search([]):
            menu_info = self.MENU_APP.get(module.name)
            if not menu_info:
                continue
            menu = self.env.ref(menu_info["menu_xml_id"], raise_if_not_found=False)
            if not menu:
                _logger.debug("Menu XML ID not found: %s", menu_info["menu_xml_id"])
                continue

            hidden_menus = self.env["spp.hide.menu"].search([("menu_id", "=", menu.id)])
            if not hidden_menus:
                hidden_menu = self.env["spp.hide.menu"].create(
                    {
                        "menu_id": menu.id,
                        "xml_id": menu_info["menu_xml_id"],
                    }
                )
                hidden_menu.hide_menu()
                continue

            # Read state off ONE row, never off the search result. This
            # method runs from _register_hook during module updates, so an
            # Expected singleton here aborts that registry load until the
            # extra row is deleted by hand. UNIQUE(menu_id) normally rules
            # that out, but a database that already held duplicates when the
            # constraint landed keeps them: the registry logs the failed
            # constraint and carries on.
            hidden_menu = hidden_menus._primary()
            if hidden_menu.state == "show":
                hidden_menu.hide_menu()
            elif hidden_menu.state == "hide":
                # Module upgrade may have reset group_ids via XML
                # (noupdate="0"). Re-apply hiding if stale.
                hidden_menu._reapply_hide()

    def next(self):
        # Call your menu hiding logic first
        self.hide_menus()
        # Then call the original Odoo logic
        return super().next()

    def _register_hook(self):
        # next() only runs on the immediate install/upgrade path
        # (button_immediate_*). Upgrades through the base.module.upgrade
        # wizard or the CLI (-u) reload menu XML — resetting group_ids via
        # noupdate="0" — but never call next(), leaving hidden menus visible.
        # Each of those paths ends in a registry load that installed or
        # updated modules, and _register_hook runs at the end of every
        # registry load, so re-applying hiding here keeps menus hidden
        # regardless of how the upgrade was triggered.
        #
        # The pass runs only in a registry that installed or updated modules,
        # which Odoo lists in registry.updated_modules: only that can have
        # reset group_ids. Every other load (a plain restart, or each HTTP and
        # cron worker and the job worker reloading after another process
        # signals a change) would repeat the same writes on the same
        # ir.ui.menu and spp.hide.menu rows, racing the upgrading process for
        # them while it may still be running.
        #
        # updated_modules lasts as long as that registry, so a later model
        # re-setup in the updating process (adding a custom field, say) runs
        # _register_hook again and repeats the pass. hide_menus() is
        # idempotent, so that is harmless.
        res = super()._register_hook()
        if self.env.registry.updated_modules:
            self.hide_menus()
        return res
