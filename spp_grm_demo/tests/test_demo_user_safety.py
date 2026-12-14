# Part of OpenSPP. See LICENSE file for full copyright and licensing details.
"""Safety tests for spp_grm_demo default-credential demo users.

``data/demo_users.xml`` creates GRM demo users with a shared default password.
On a production database (installed without demo data) they must be archived; on
a demo/evaluation database they must stay active.
"""

import importlib.util
from pathlib import Path

from odoo.modules.module import get_manifest
from odoo.tests import TransactionCase, tagged

from odoo.addons.spp_grm_demo import (
    DEFAULT_DEMO_USER_XMLIDS,
    deactivate_default_demo_users,
    demo_data_enabled,
    post_init_hook,
)


@tagged("post_install", "-at_install")
class TestGrmDemoUserSafety(TransactionCase):
    def _default_users(self):
        users = self.env["res.users"].browse()
        for xmlid in DEFAULT_DEMO_USER_XMLIDS:
            user = self.env.ref(xmlid, raise_if_not_found=False)
            if user:
                users |= user
        return users

    def _module_record(self):
        module = self.env["ir.module.module"].search([("name", "=", "spp_grm_demo")], limit=1)
        self.assertTrue(module, "spp_grm_demo module record must exist")
        return module

    def _load_post_migration(self):
        migration_path = Path(__file__).parent.parent / "migrations" / "19.0.2.0.1" / "post-migration.py"
        self.assertTrue(migration_path.is_file(), f"Missing migration script at {migration_path}")
        spec = importlib.util.spec_from_file_location(
            "spp_grm_demo_migration_19_0_2_0_1",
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
            "both GRM default demo users must resolve from XML IDs",
        )

    def test_default_users_deactivated_when_demo_disabled(self):
        users = self._default_users()
        self.assertTrue(users, "GRM demo users should exist in the test database")
        users.active = True
        admin_user = self.env.ref("base.user_admin")
        spp_demo_officer = self.env.ref("spp_demo.demo_officer", raise_if_not_found=False)
        if spp_demo_officer:
            spp_demo_officer.active = True

        with self.assertLogs("odoo.addons.spp_grm_demo", level="WARNING") as capture:
            deactivated = deactivate_default_demo_users(self.env, DEFAULT_DEMO_USER_XMLIDS, demo_enabled=False)

        self.assertEqual(set(deactivated.ids), set(users.ids))
        self.assertFalse(
            any(users.mapped("active")),
            "all GRM default-credential demo users must be inactive when demo is disabled",
        )
        self.assertTrue(admin_user.active)
        if spp_demo_officer:
            self.assertTrue(
                spp_demo_officer.active,
                "spp_grm_demo must not archive spp_demo users owned outside this module",
            )
        self.assertNotIn("password", "\n".join(capture.output).lower())

    def test_default_users_active_when_demo_enabled(self):
        users = self._default_users()
        users.active = True

        deactivated = deactivate_default_demo_users(self.env, DEFAULT_DEMO_USER_XMLIDS, demo_enabled=True)

        self.assertFalse(deactivated)
        self.assertTrue(
            all(users.mapped("active")),
            "GRM demo users must remain active when demo data is enabled",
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
            "post_init_hook must archive default-credential GRM users when demo is disabled",
        )

    def test_post_init_hook_keeps_users_active_when_demo_enabled(self):
        users = self._default_users()
        users.active = True
        module = self._module_record()
        module.sudo().write({"demo": True})
        self.env.flush_all()

        post_init_hook(self.env)

        self.assertTrue(
            all(users.mapped("active")),
            "post_init_hook must keep GRM demo users active when demo data is enabled",
        )

    def test_grm_demo_not_marked_production_stable(self):
        self.assertNotEqual(
            get_manifest("spp_grm_demo").get("development_status"),
            "Production/Stable",
        )

    def test_demo_data_enabled_matches_module_flag(self):
        module = self._module_record()
        self.assertEqual(demo_data_enabled(self.env, "spp_grm_demo"), bool(module.demo))

        module.sudo().write({"demo": False})
        self.assertFalse(demo_data_enabled(self.env, "spp_grm_demo"))

        module.sudo().write({"demo": True})
        self.assertTrue(demo_data_enabled(self.env, "spp_grm_demo"))

    def test_manifest_wires_post_init_hook_and_version(self):
        manifest = get_manifest("spp_grm_demo")
        self.assertEqual(manifest.get("post_init_hook"), "post_init_hook")
        self.assertEqual(manifest.get("version"), "19.0.2.0.1")

    def test_post_migration_archives_users_and_is_idempotent(self):
        users = self._default_users()
        users.active = True
        admin_user = self.env.ref("base.user_admin")
        spp_demo_officer = self.env.ref("spp_demo.demo_officer", raise_if_not_found=False)
        if spp_demo_officer:
            spp_demo_officer.active = True
        module = self._module_record()
        module.sudo().write({"demo": False})
        self.env.flush_all()

        migration = self._load_post_migration()

        # Fresh install guard (falsy version) must be a no-op
        migration.migrate(self.env.cr, "")
        users.invalidate_recordset(["active"])
        self.assertTrue(all(users.mapped("active")))

        # Upgrade from pre-fix version archives both GRM demo users
        with self.assertLogs("odoo.addons.spp_grm_demo", level="WARNING") as capture:
            migration.migrate(self.env.cr, "19.0.2.0.0")

        users.invalidate_recordset(["active"])
        admin_user.invalidate_recordset(["active"])
        self.assertFalse(
            any(users.mapped("active")),
            "19.0.2.0.1 post-migration must archive GRM demo users on non-demo DBs",
        )
        self.assertTrue(admin_user.active)
        if spp_demo_officer:
            spp_demo_officer.invalidate_recordset(["active"])
            self.assertTrue(spp_demo_officer.active)
        self.assertIn("archived", "\n".join(capture.output).lower())
        self.assertNotIn("password", "\n".join(capture.output).lower())

        # Repeated run must be strictly idempotent and quiet
        with self.assertNoLogs("odoo.addons.spp_grm_demo", level="WARNING"):
            migration.migrate(self.env.cr, "19.0.2.0.0")

        users.invalidate_recordset(["active"])
        self.assertFalse(any(users.mapped("active")))
        self.assertTrue(admin_user.active)

    def test_post_migration_noop_when_demo_enabled(self):
        users = self._default_users()
        users.active = True
        module = self._module_record()
        module.sudo().write({"demo": True})
        self.env.flush_all()

        migration = self._load_post_migration()

        with self.assertNoLogs("odoo.addons.spp_grm_demo", level="WARNING"):
            migration.migrate(self.env.cr, "19.0.2.0.0")
            migration.migrate(self.env.cr, "19.0.2.0.0")

        users.invalidate_recordset(["active"])
        self.assertTrue(
            all(users.mapped("active")),
            "19.0.2.0.1 post-migration must keep GRM demo users active when demo is enabled",
        )
