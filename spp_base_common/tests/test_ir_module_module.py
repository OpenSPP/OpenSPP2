import contextlib
import functools
from unittest.mock import patch

import psycopg2
import psycopg2.extensions

from odoo.tests import TransactionCase
from odoo.tools import mute_logger

HOOK_LOGGER = "odoo.addons.spp_base_common.models.ir_module_module"
DISCUSS_ICON = "spp_base_common,static/description/icon-Discuss-White-line.png"


def _failing_lookup_for(menu_xml_id, original_lookup, before_failure=None):
    """Build an ``ir.model.data._xmlid_lookup`` stand-in that aborts the
    transaction for one menu and behaves normally for every other xmlid, so the
    other ``next()`` overrides in the MRO keep working."""

    @functools.wraps(original_lookup)
    def _xmlid_lookup(model, xmlid):
        if xmlid == menu_xml_id:
            if before_failure is not None:
                before_failure(model)
            model.env.cr.execute("SELECT 1 FROM spp_table_that_does_not_exist")
        return original_lookup(model, xmlid)

    return _xmlid_lookup


class TestIRModuleModule(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.IrModule = cls.env["ir.module.module"]

        cls.survey_module = cls.IrModule.search([("name", "=", "mail")], limit=1)
        cls.survey_module.button_install()

    def _first_and_last_module(self):
        """Two module names at opposite ends of the order update_menu_icons() walks,
        so a failure planted on the last one is reached after the first one has
        already written its icon regardless of module ordering."""
        modules = self.IrModule.search([])
        self.assertGreater(len(modules), 1)
        first, last = modules[0].name, modules[-1].name
        self.assertNotEqual(first, last)
        return first, last

    def test_01_update_menu_icons(self):
        # Verify that the icon was updated
        self.survey_module.next()
        menu = self.env.ref("mail.menu_root_discuss")
        self.assertEqual(menu.web_icon, DISCUSS_ICON)

    def test_02_missing_menu_xmlid_is_skipped(self):
        """An ICON_MAP entry whose menu does not exist neither raises nor blocks the others."""
        discuss_menu = self.env.ref("mail.menu_root_discuss")
        discuss_menu.write({"web_icon": False})
        broken_entry = {
            "base": {
                "menu_xml_id": "spp_base_common.menu_that_does_not_exist",
                "icon": "spp_base_common,static/description/icon-fast-api.png",
            }
        }

        with patch.dict(self.IrModule.ICON_MAP, broken_entry):
            self.IrModule.update_menu_icons()

        self.assertEqual(discuss_menu.web_icon, DISCUSS_ICON)

    def test_03_database_error_inside_hook_is_logged_and_skipped(self):
        """A SQL failure while decorating is logged, rolled back atomically, and
        the module operation still completes."""
        # Fail on a menu only this hook looks up, so the sibling next() override in
        # spp_hide_menus_base (which shares every real menu xmlid) is not affected.
        first, last = self._first_and_last_module()
        test_menu_xml_id = "spp_base_common.test_383_menu"
        icon_map = {
            first: {"menu_xml_id": "mail.menu_root_discuss", "icon": DISCUSS_ICON},
            last: {"menu_xml_id": test_menu_xml_id, "icon": DISCUSS_ICON},
        }
        IrModelData = type(self.env["ir.model.data"])
        discuss_menu = self.env.ref("mail.menu_root_discuss")
        discuss_menu.write({"web_icon": False})
        icons_before_failure = []

        def _record_persisted_icon(model):
            model.env.flush_all()
            model.env.cr.execute("SELECT web_icon FROM ir_ui_menu WHERE id = %s", (discuss_menu.id,))
            icons_before_failure.append(model.env.cr.fetchone()[0])

        failing_lookup = _failing_lookup_for(
            test_menu_xml_id,
            IrModelData._xmlid_lookup,
            before_failure=_record_persisted_icon,
        )

        with (
            patch.object(type(self.IrModule), "ICON_MAP", icon_map),
            patch.object(IrModelData, "_xmlid_lookup", failing_lookup),
            mute_logger("odoo.sql_db"),
            self.assertLogs(HOOK_LOGGER, level="WARNING") as captured,
        ):
            action = self.survey_module.next()

        # next() returned its action instead of raising (its type depends on open todos).
        self.assertIsInstance(action, dict)
        self.assertIn("type", action)
        self.assertTrue(
            any("menu icon" in message for message in captured.output),
            f"expected a skipped-decoration warning, got {captured.output}",
        )
        # Prove the first entry actually wrote the icon inside the savepoint
        # before the last entry triggered the SQL error.
        self.assertEqual(icons_before_failure, [DISCUSS_ICON])
        # The transaction is still usable: the failure was contained in a savepoint.
        self.env.cr.execute("SELECT 1")
        self.assertEqual(self.env.cr.fetchone(), (1,))
        # ...and the pass is atomic: the Discuss icon written before the failure was rolled back.
        self.assertFalse(discuss_menu.web_icon)

    def test_04_hook_survives_already_aborted_transaction(self):
        """On an already-aborted transaction, the hook logs and skips instead of raising.

        A savepoint cannot repair an existing failure: the guard suppresses the
        secondary error when opening its savepoint, while the outer transaction
        remains aborted until the caller rolls it back.
        """
        # Odoo's assertRaises runs its body in a savepoint and rolls it back, which
        # would un-poison the cursor; a bare try/except keeps the transaction aborted.
        self.env.cr.execute("SAVEPOINT test_383_poisoned_cursor")
        try:
            with mute_logger("odoo.sql_db"), contextlib.suppress(psycopg2.Error):
                self.env.cr.execute("SELECT 1 FROM spp_table_that_does_not_exist")
            self.assertEqual(
                self.env.cr.connection.get_transaction_status(),
                psycopg2.extensions.TRANSACTION_STATUS_INERROR,
                "precondition: the transaction must be aborted before the hook runs",
            )

            with mute_logger("odoo.sql_db"), self.assertLogs(HOOK_LOGGER, level="WARNING"):
                self.IrModule.update_menu_icons()
            self.assertEqual(
                self.env.cr.connection.get_transaction_status(),
                psycopg2.extensions.TRANSACTION_STATUS_INERROR,
                "a savepoint cannot repair a transaction that was already aborted",
            )
        finally:
            self.env.cr.execute("ROLLBACK TO SAVEPOINT test_383_poisoned_cursor")
            self.env.cr.execute("RELEASE SAVEPOINT test_383_poisoned_cursor")

    def test_05_callers_pending_writes_are_not_swallowed(self):
        """A failure flushing the caller's own pending writes is the caller's error.

        The guard covers only the decoration pass. Pending ORM writes queued by the
        caller are flushed before the guard, so their failure surfaces where it
        belongs instead of being logged as a menu icon problem.
        """
        discuss_menu = self.env.ref("mail.menu_root_discuss")
        self.env.cr.execute("SAVEPOINT test_383_pending_write")
        try:
            discuss_menu.write({"web_icon": False})  # queued, not flushed yet
            with mute_logger("odoo.sql_db"), contextlib.suppress(psycopg2.Error):
                self.env.cr.execute("SELECT 1 FROM spp_table_that_does_not_exist")
            self.assertEqual(
                self.env.cr.connection.get_transaction_status(),
                psycopg2.extensions.TRANSACTION_STATUS_INERROR,
                "precondition: the transaction must be aborted before the hook runs",
            )

            raised = None
            with mute_logger("odoo.sql_db"), self.assertNoLogs(HOOK_LOGGER, level="WARNING"):
                try:
                    self.IrModule.update_menu_icons()
                except psycopg2.Error as exc:
                    raised = exc
            self.assertIsInstance(raised, psycopg2.errors.InFailedSqlTransaction)
        finally:
            self.env.cr.execute("ROLLBACK TO SAVEPOINT test_383_pending_write")
            self.env.cr.execute("RELEASE SAVEPOINT test_383_pending_write")
