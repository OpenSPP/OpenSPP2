# Part of OpenSPP. See LICENSE file for full copyright and licensing details.
"""Safety tests for spp_drims_sl_demo default-credential demo users.

``data/demo_users.xml`` creates six DRIMS Sri Lanka demo users with a shared
default password. On a production database (installed without demo data) they
must be archived; on a demo/evaluation database they must stay active. The
archiving helper is reused from spp_drims_sl (this module's dependency).
"""

import importlib.util
from pathlib import Path

from odoo.modules.module import get_manifest
from odoo.tests import TransactionCase, tagged

from odoo.addons.spp_drims_sl import deactivate_default_demo_users, demo_data_enabled
from odoo.addons.spp_drims_sl_demo import DEFAULT_DEMO_USER_XMLIDS, post_init_hook


@tagged("post_install", "-at_install")
class TestDrimsSlDemoDemoUserSafety(TransactionCase):
    def _default_users(self):
        users = self.env["res.users"].browse()
        for xmlid in DEFAULT_DEMO_USER_XMLIDS:
            user = self.env.ref(xmlid, raise_if_not_found=False)
            if user:
                users |= user
        return users

    def _module_record(self):
        module = self.env["ir.module.module"].search([("name", "=", "spp_drims_sl_demo")], limit=1)
        self.assertTrue(module, "spp_drims_sl_demo module record must exist")
        return module

    def _load_post_migration(self):
        migration_path = Path(__file__).parent.parent / "migrations" / "19.0.2.1.1" / "post-migration.py"
        self.assertTrue(migration_path.is_file(), f"Missing migration script at {migration_path}")
        spec = importlib.util.spec_from_file_location(
            "spp_drims_sl_demo_migration_19_0_2_1_1",
            migration_path,
        )
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        return migration

    def test_all_default_users_present(self):
        users = self._default_users()
        self.assertEqual(
            len(users),
            len(DEFAULT_DEMO_USER_XMLIDS),
            "all six DRIMS-SL demo users must resolve from XML IDs",
        )

    def test_default_users_deactivated_when_demo_disabled(self):
        users = self._default_users()
        self.assertTrue(users, "DRIMS-SL demo users should exist in the test database")
        users.active = True
        admin_user = self.env.ref("base.user_admin")

        deactivated = deactivate_default_demo_users(self.env, DEFAULT_DEMO_USER_XMLIDS, demo_enabled=False)

        self.assertEqual(set(deactivated.ids), set(users.ids))
        self.assertFalse(
            any(users.mapped("active")),
            "all DRIMS-SL demo default-credential users must be inactive when demo is disabled",
        )
        self.assertTrue(admin_user.active)

    def test_default_users_active_when_demo_enabled(self):
        users = self._default_users()
        users.active = True

        deactivated = deactivate_default_demo_users(self.env, DEFAULT_DEMO_USER_XMLIDS, demo_enabled=True)

        self.assertFalse(deactivated)
        self.assertTrue(
            all(users.mapped("active")),
            "DRIMS-SL demo users must remain active when demo data is enabled",
        )

    def test_post_init_hook_archives_users_on_production(self):
        users = self._default_users()
        users.active = True
        module = self._module_record()
        module.sudo().write({"demo": False})
        self.env.flush_all()

        post_init_hook(self.env)

        self.assertFalse(
            any(users.mapped("active")),
            "post_init_hook must archive default-credential users when demo is disabled",
        )
        self.assertTrue(self.env.ref("base.user_admin").active)

    def test_post_init_hook_keeps_users_active_when_demo_enabled(self):
        users = self._default_users()
        users.active = True
        module = self._module_record()
        module.sudo().write({"demo": True})
        self.env.flush_all()

        post_init_hook(self.env)

        self.assertTrue(
            all(users.mapped("active")),
            "post_init_hook must keep demo users active when demo data is enabled",
        )

    def test_demo_data_enabled_matches_module_flag(self):
        module = self._module_record()
        self.assertEqual(demo_data_enabled(self.env, "spp_drims_sl_demo"), bool(module.demo))

        module.sudo().write({"demo": False})
        self.assertFalse(demo_data_enabled(self.env, "spp_drims_sl_demo"))

        module.sudo().write({"demo": True})
        self.assertTrue(demo_data_enabled(self.env, "spp_drims_sl_demo"))

    def test_manifest_wires_post_init_hook_and_version(self):
        manifest = get_manifest("spp_drims_sl_demo")
        self.assertEqual(manifest.get("post_init_hook"), "post_init_hook")
        self.assertEqual(manifest.get("version"), "19.0.2.1.1")

    def test_post_migration_archives_users_and_is_idempotent(self):
        users = self._default_users()
        users.active = True
        admin_user = self.env.ref("base.user_admin")
        non_demo_user = self.env["res.users"].create(
            {
                "name": "DRIMS Demo Upgrade Operator",
                "login": "drims_sl_demo_upgrade_operator_test",
                "email": "drims_sl_demo_upgrade_operator@example.com",
            }
        )
        module = self._module_record()
        module.sudo().write({"demo": False})
        self.env.flush_all()

        migration = self._load_post_migration()

        # Fresh install guard (falsy version) must be a no-op
        migration.migrate(self.env.cr, "")
        users.invalidate_recordset(["active"])
        self.assertTrue(all(users.mapped("active")))

        # Upgrade from shipped 19.0.2.1.0 archives all six demo users
        with self.assertLogs("odoo.addons.spp_drims_sl", level="WARNING") as capture:
            migration.migrate(self.env.cr, "19.0.2.1.0")

        users.invalidate_recordset(["active"])
        (admin_user | non_demo_user).invalidate_recordset(["active"])
        self.assertFalse(
            any(users.mapped("active")),
            "19.0.2.1.1 post-migration must archive all DRIMS-SL demo users on non-demo DBs",
        )
        self.assertTrue(admin_user.active)
        self.assertTrue(non_demo_user.active)
        self.assertIn("archived", "\n".join(capture.output).lower())
        self.assertNotIn("password", "\n".join(capture.output).lower())

        # Repeated run must be strictly idempotent and quiet
        with self.assertNoLogs("odoo.addons.spp_drims_sl", level="WARNING"):
            migration.migrate(self.env.cr, "19.0.2.1.0")

        users.invalidate_recordset(["active"])
        (admin_user | non_demo_user).invalidate_recordset(["active"])
        self.assertFalse(any(users.mapped("active")))
        self.assertTrue(admin_user.active)
        self.assertTrue(non_demo_user.active)

    def test_post_migration_noop_when_demo_enabled(self):
        users = self._default_users()
        users.active = True
        module = self._module_record()
        module.sudo().write({"demo": True})
        self.env.flush_all()

        migration = self._load_post_migration()

        with self.assertNoLogs("odoo.addons.spp_drims_sl", level="WARNING"):
            migration.migrate(self.env.cr, "19.0.2.1.0")
            migration.migrate(self.env.cr, "19.0.2.1.0")

        users.invalidate_recordset(["active"])
        self.assertTrue(
            all(users.mapped("active")),
            "19.0.2.1.1 post-migration must keep DRIMS-SL demo users active when demo is enabled",
        )

    def test_intentional_demo_generation_works_with_archived_users(self):
        """Running the DRIMS demo wizard succeeds while default demo users stay archived."""
        users = self._default_users()
        users.active = False

        wizard = self.env["spp.drims.demo.generator"].create(
            {
                "name": "Safety Check Quick Demo",
                "demo_mode": "quick",
                "is_import_areas": False,
                "incident_count": 1,
                "donations_per_incident": 1,
                "requests_per_incident": 1,
                "is_populate_stock": False,
                "create_personnel": False,
            }
        )
        wizard.action_generate()

        self.assertEqual(wizard.state, "completed")
        users.invalidate_recordset(["active"])
        self.assertFalse(any(users.mapped("active")))
