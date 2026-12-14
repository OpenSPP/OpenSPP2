# Part of OpenSPP. See LICENSE file for full copyright and licensing details.
"""Safety tests for spp_drims_sl default-credential demo users.

``data/demo_users.xml`` creates 14 DRIMS Sri Lanka users with a shared default
password (including ``user_admin_dmc``, which holds ``base.group_system``). On a
production database (installed without demo data) they must be archived; on a
demo/evaluation database they must stay active. This module does not depend on
spp_demo, so the archiving helper is self-contained here.
"""

import importlib.util
from pathlib import Path

from odoo import Command
from odoo.modules.module import get_manifest
from odoo.tests import TransactionCase, tagged
from odoo.tools import convert_file

from odoo.addons.spp_drims_sl import (
    DEFAULT_DEMO_USER_XMLIDS,
    NATIONAL_APPROVAL_TIER_XMLID,
    deactivate_default_demo_users,
    demo_data_enabled,
    post_init_hook,
    warn_if_national_tier_has_no_active_approvers,
)


@tagged("post_install", "-at_install")
class TestDrimsSlDemoUserSafety(TransactionCase):
    def _default_users(self):
        users = self.env["res.users"].browse()
        for xmlid in DEFAULT_DEMO_USER_XMLIDS:
            user = self.env.ref(xmlid, raise_if_not_found=False)
            if user:
                users |= user
        return users

    def _module_record(self):
        module = self.env["ir.module.module"].search([("name", "=", "spp_drims_sl")], limit=1)
        self.assertTrue(module, "spp_drims_sl module record must exist")
        return module

    def _load_pre_migration(self):
        migration_path = Path(__file__).parent.parent / "migrations" / "19.0.2.0.1" / "pre-migration.py"
        self.assertTrue(migration_path.is_file(), f"Missing migration script at {migration_path}")
        spec = importlib.util.spec_from_file_location(
            "spp_drims_sl_pre_migration_19_0_2_0_1",
            migration_path,
        )
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        return migration

    def _load_post_migration(self):
        migration_path = Path(__file__).parent.parent / "migrations" / "19.0.2.0.1" / "post-migration.py"
        self.assertTrue(migration_path.is_file(), f"Missing migration script at {migration_path}")
        spec = importlib.util.spec_from_file_location(
            "spp_drims_sl_migration_19_0_2_0_1",
            migration_path,
        )
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        return migration

    def _national_tier_imd(self):
        imd = self.env["ir.model.data"].search(
            [("module", "=", "spp_drims_sl"), ("name", "=", "tier_large_national")],
            limit=1,
        )
        self.assertTrue(imd, "spp_drims_sl.tier_large_national ir.model.data row must exist")
        return imd

    def _reload_approval_config_xml(self):
        convert_file(
            self.env,
            "spp_drims_sl",
            "data/approval_config.xml",
            idref={},
            mode="update",
            noupdate=False,
        )

    def test_all_default_users_present(self):
        users = self._default_users()
        self.assertEqual(
            len(users),
            len(DEFAULT_DEMO_USER_XMLIDS),
            "all 14 DRIMS-SL default demo users must resolve from XML IDs",
        )

    def test_default_users_deactivated_when_demo_disabled(self):
        users = self._default_users()
        self.assertTrue(users, "DRIMS-SL demo users should exist in the test database")
        users.active = True
        admin_user = self.env.ref("base.user_admin")
        non_demo_user = self.env["res.users"].create(
            {
                "name": "DRIMS Production Operator",
                "login": "drims_sl_prod_operator_safety_test",
                "email": "drims_sl_prod_operator@example.com",
            }
        )

        with self.assertLogs("odoo.addons.spp_drims_sl", level="WARNING") as capture:
            deactivated = deactivate_default_demo_users(self.env, DEFAULT_DEMO_USER_XMLIDS, demo_enabled=False)

        self.assertEqual(set(deactivated.ids), set(users.ids))
        self.assertFalse(
            any(users.mapped("active")),
            "all DRIMS-SL default-credential demo users must be inactive when demo is disabled",
        )
        self.assertTrue(admin_user.active, "base.user_admin must remain active")
        self.assertTrue(non_demo_user.active, "unrelated users must remain active")
        self.assertNotIn("password", "\n".join(capture.output).lower())

        # Repeated run must be a quiet no-op
        with self.assertNoLogs("odoo.addons.spp_drims_sl", level="WARNING"):
            deactivated_again = deactivate_default_demo_users(self.env, DEFAULT_DEMO_USER_XMLIDS, demo_enabled=False)
        self.assertFalse(deactivated_again)
        self.assertFalse(any(users.mapped("active")))

    def test_admin_user_is_covered(self):
        """The base.group_system super-admin demo account must be in the archive set."""
        self.assertIn("spp_drims_sl.user_admin_dmc", DEFAULT_DEMO_USER_XMLIDS)
        admin = self.env.ref("spp_drims_sl.user_admin_dmc", raise_if_not_found=False)
        self.assertTrue(admin, "user_admin_dmc should exist")
        self.assertTrue(admin.has_group("base.group_system"))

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
        self.assertEqual(demo_data_enabled(self.env, "spp_drims_sl"), bool(module.demo))

        module.sudo().write({"demo": False})
        self.assertFalse(demo_data_enabled(self.env, "spp_drims_sl"))

        module.sudo().write({"demo": True})
        self.assertTrue(demo_data_enabled(self.env, "spp_drims_sl"))

    def test_manifest_wires_post_init_hook_and_version(self):
        manifest = get_manifest("spp_drims_sl")
        self.assertEqual(manifest.get("post_init_hook"), "post_init_hook")
        self.assertEqual(manifest.get("version"), "19.0.2.0.1")

    def test_post_migration_archives_users_and_is_idempotent(self):
        users = self._default_users()
        users.active = True
        admin_user = self.env.ref("base.user_admin")
        non_demo_user = self.env["res.users"].create(
            {
                "name": "DRIMS Upgrade Operator",
                "login": "drims_sl_upgrade_operator_test",
                "email": "drims_sl_upgrade_operator@example.com",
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

        # Upgrade from pre-fix version archives all 14 demo users
        with self.assertLogs("odoo.addons.spp_drims_sl", level="WARNING") as capture:
            migration.migrate(self.env.cr, "19.0.2.0.0")

        users.invalidate_recordset(["active"])
        (admin_user | non_demo_user).invalidate_recordset(["active"])
        self.assertFalse(
            any(users.mapped("active")),
            "19.0.2.0.1 post-migration must archive all DRIMS-SL demo users on non-demo DBs",
        )
        self.assertTrue(admin_user.active)
        self.assertTrue(non_demo_user.active)
        self.assertIn("archived", "\n".join(capture.output).lower())
        self.assertNotIn("password", "\n".join(capture.output).lower())

        # Repeated migration run must be strictly idempotent and quiet
        with self.assertNoLogs("odoo.addons.spp_drims_sl", level="WARNING"):
            migration.migrate(self.env.cr, "19.0.2.0.0")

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
            migration.migrate(self.env.cr, "19.0.2.0.0")
            migration.migrate(self.env.cr, "19.0.2.0.0")

        users.invalidate_recordset(["active"])
        self.assertTrue(
            all(users.mapped("active")),
            "19.0.2.0.1 post-migration must keep DRIMS-SL demo users active when demo is enabled",
        )

    def test_only_national_tier_seed_is_marked_noupdate(self):
        """Only tier_large_national should be noupdate; sibling tiers remain managed XML."""
        self.assertTrue(
            self._national_tier_imd().noupdate,
            "spp_drims_sl.tier_large_national must be marked noupdate",
        )
        for xmlid_name in (
            "approval_def_large",
            "tier_medium_district",
            "tier_medium_provincial",
            "tier_large_district",
            "tier_large_provincial",
        ):
            imd = self.env["ir.model.data"].search(
                [("module", "=", "spp_drims_sl"), ("name", "=", xmlid_name)],
                limit=1,
            )
            self.assertTrue(imd, f"spp_drims_sl.{xmlid_name} ir.model.data row must exist")
            self.assertFalse(imd.noupdate, f"spp_drims_sl.{xmlid_name} should remain updatable")

    def test_second_upgrade_xml_reload_succeeds_with_archived_national_approver(self):
        """Reloading approval_config.xml on a non-demo DB must not fail with zero active approvers."""
        users = self._default_users()
        users.active = False
        self.env.flush_all()

        national_tier = self.env.ref(NATIONAL_APPROVAL_TIER_XMLID)
        district_tier = self.env.ref("spp_drims_sl.tier_large_district")
        national_approver = self.env.ref("spp_drims_sl.user_approver_national")

        # Confirm the pre-reload state matches a non-demo DB after #356 archiving
        national_tier.invalidate_recordset(["approval_user_ids"])
        self.assertFalse(national_tier.with_context(active_test=True).approval_user_ids)
        self.assertIn(national_approver, national_tier.with_context(active_test=False).approval_user_ids)

        # Mutate a non-noupdate sibling tier to prove convert_file runs a real update pass
        district_tier.sla_hours = 99
        self.env.flush_all()

        self._reload_approval_config_xml()
        self._reload_approval_config_xml()

        district_tier.invalidate_recordset(["sla_hours"])
        national_tier.invalidate_recordset(["active", "approval_type", "approval_user_ids"])
        national_approver.invalidate_recordset(["active"])

        self.assertEqual(district_tier.sla_hours, 24, "non-noupdate sibling tiers must still update on -u")
        self.assertTrue(national_tier.active, "national tier must remain active (never skipped)")
        self.assertEqual(national_tier.approval_type, "user")
        self.assertFalse(
            national_tier.with_context(active_test=True).approval_user_ids,
            "no fallback approver may be granted on the national tier",
        )
        self.assertFalse(national_approver.active, "archived demo national approver must not be reactivated")

    def test_pre_migration_and_upgrade_preserve_custom_national_approver_and_sla(self):
        """Upgrading an existing DB preserves a real national approver, custom SLA, and removed demo link."""
        national_tier = self.env.ref(NATIONAL_APPROVAL_TIER_XMLID)
        national_approver = self.env.ref("spp_drims_sl.user_approver_national")
        imd = self._national_tier_imd()

        real_national_approver = self.env["res.users"].create(
            {
                "name": "Real DMC National Approver",
                "login": "real_dmc_national_approver_test",
                "email": "real_dmc_national@example.com",
            }
        )
        # Recreate a pre-fix 19.0.2.0.0 database: demo users start active, then an
        # operator removes the demo approver and configures a real user and 55-hour SLA.
        users = self._default_users()
        users.active = True
        self.env.flush_all()
        national_tier.invalidate_recordset(["approval_user_ids"])

        national_tier.write(
            {
                "name": "Custom National Approval (DMC)",
                "approval_type": "user",
                "approval_user_ids": [Command.set([real_national_approver.id])],
                "sla_hours": 55,
            }
        )
        imd.sudo().write({"noupdate": False})
        module = self._module_record()
        module.sudo().write({"demo": False})
        self.env.flush_all()
        national_tier.invalidate_recordset(["approval_user_ids"])

        self.assertEqual(
            national_tier.with_context(active_test=False).approval_user_ids,
            real_national_approver,
            "pre-upgrade fixture must have only the real national approver linked (including inactive users)",
        )

        pre_migration = self._load_pre_migration()
        post_migration = self._load_post_migration()

        # Fresh install guard (falsy version) leaves noupdate untouched
        pre_migration.migrate(self.env.cr, "")
        imd.invalidate_recordset(["noupdate"])
        self.assertFalse(imd.noupdate)

        # Pre-migration flips existing ir_model_data row to noupdate before XML load
        pre_migration.migrate(self.env.cr, "19.0.2.0.0")
        pre_migration.migrate(self.env.cr, "19.0.2.0.0")
        imd.invalidate_recordset(["noupdate"])
        self.assertTrue(imd.noupdate)

        # XML upgrade pass must not overwrite the custom national tier or re-link the demo user
        self._reload_approval_config_xml()

        # Post-migration archives demo users without emitting a false missing-approver warning
        with self.assertLogs("odoo.addons.spp_drims_sl", level="WARNING") as capture:
            post_migration.migrate(self.env.cr, "19.0.2.0.0")
        combined_logs = "\n".join(capture.output)
        self.assertIn("archived", combined_logs.lower())
        self.assertNotIn(NATIONAL_APPROVAL_TIER_XMLID, combined_logs)

        # Subsequent -u XML reload must also preserve the custom tier intact
        self._reload_approval_config_xml()

        national_tier.invalidate_recordset(["name", "approval_type", "approval_user_ids", "sla_hours", "active"])
        national_approver.invalidate_recordset(["active"])
        real_national_approver.invalidate_recordset(["active"])

        self.assertEqual(national_tier.name, "Custom National Approval (DMC)")
        self.assertEqual(national_tier.approval_type, "user")
        self.assertEqual(national_tier.sla_hours, 55)
        self.assertEqual(national_tier.with_context(active_test=True).approval_user_ids, real_national_approver)
        self.assertEqual(
            national_tier.with_context(active_test=False).approval_user_ids,
            real_national_approver,
            "removed demo national approver must not be re-linked on upgrade",
        )
        self.assertTrue(national_tier.active)
        self.assertTrue(real_national_approver.active)
        self.assertFalse(national_approver.active)

    def test_upgrade_preserves_custom_group_national_tier_without_false_warning(self):
        """An operator who switched tier_large_national to group approval keeps it across upgrades."""
        national_tier = self.env.ref(NATIONAL_APPROVAL_TIER_XMLID)
        drims_manager_group = self.env.ref("spp_drims.group_drims_manager")
        imd = self._national_tier_imd()

        # Seed demo users active before clearing the M2M so Odoo unlinks the demo approver row.
        users = self._default_users()
        users.active = True
        self.env.flush_all()
        national_tier.invalidate_recordset(["approval_user_ids"])

        national_tier.write(
            {
                "approval_type": "group",
                "approval_group_id": drims_manager_group.id,
                "approval_user_ids": [Command.clear()],
                "sla_hours": 72,
            }
        )
        imd.sudo().write({"noupdate": False})
        module = self._module_record()
        module.sudo().write({"demo": False})
        self.env.flush_all()
        national_tier.invalidate_recordset(["approval_user_ids"])

        self.assertEqual(
            national_tier.with_context(active_test=False).approval_user_ids,
            self.env["res.users"],
            "pre-upgrade fixture must have zero linked users (including inactive users) on the group tier",
        )

        self._load_pre_migration().migrate(self.env.cr, "19.0.2.0.0")
        self._reload_approval_config_xml()
        with self.assertLogs("odoo.addons.spp_drims_sl", level="WARNING") as capture:
            self._load_post_migration().migrate(self.env.cr, "19.0.2.0.0")
        self.assertNotIn(NATIONAL_APPROVAL_TIER_XMLID, "\n".join(capture.output))

        self._reload_approval_config_xml()
        national_tier.invalidate_recordset(["approval_type", "approval_group_id", "approval_user_ids", "sla_hours"])
        self.assertEqual(national_tier.approval_type, "group")
        self.assertEqual(national_tier.approval_group_id, drims_manager_group)
        self.assertEqual(
            national_tier.with_context(active_test=False).approval_user_ids,
            self.env["res.users"],
            "removed demo national approver must not be re-linked on upgrade",
        )
        self.assertEqual(national_tier.sla_hours, 72)

    def test_post_init_hook_and_post_migration_warn_when_no_active_national_approver_remains(self):
        """Archiving demo users when tier_large_national has no other active approver logs actionable warning."""
        users = self._default_users()
        users.active = True
        imd = self._national_tier_imd()
        imd.sudo().write({"noupdate": False})
        module = self._module_record()
        module.sudo().write({"demo": False})
        self.env.flush_all()

        with self.assertLogs("odoo.addons.spp_drims_sl", level="WARNING") as hook_capture:
            post_init_hook(self.env)
        hook_logs = "\n".join(hook_capture.output)
        self.assertIn(NATIONAL_APPROVAL_TIER_XMLID, hook_logs)
        self.assertIn("appoints a real active national approver", hook_logs.lower())
        self.assertIn("approvals > configuration > approval definitions", hook_logs.lower())
        self.assertNotIn("password", hook_logs.lower())

        # Standalone post-migration also ensures noupdate=True and warns when zero active approvers remain
        users.active = True
        self.env.flush_all()
        post_migration = self._load_post_migration()
        with self.assertLogs("odoo.addons.spp_drims_sl", level="WARNING") as mig_capture:
            post_migration.migrate(self.env.cr, "19.0.2.0.0")
        mig_logs = "\n".join(mig_capture.output)
        self.assertIn(NATIONAL_APPROVAL_TIER_XMLID, mig_logs)
        self.assertIn("appoints a real active national approver", mig_logs.lower())
        self.assertIn("approvals > configuration > approval definitions", mig_logs.lower())
        self.assertNotIn("password", mig_logs.lower())

        imd.invalidate_recordset(["noupdate"])
        self.assertTrue(imd.noupdate)

        # Direct helper returns False once an operator appoints a real active approver
        real_approver = self.env["res.users"].create(
            {
                "name": "Appointed National Approver",
                "login": "appointed_national_approver_test",
                "email": "appointed_national@example.com",
            }
        )
        self.env.ref(NATIONAL_APPROVAL_TIER_XMLID).write({"approval_user_ids": [Command.set([real_approver.id])]})
        with self.assertNoLogs("odoo.addons.spp_drims_sl", level="WARNING"):
            warned = warn_if_national_tier_has_no_active_approvers(self.env)
        self.assertFalse(warned)

    def test_demo_enabled_keeps_national_approver_active_without_warning(self):
        """When demo data is enabled, tier_large_national retains its active demo approver quietly."""
        users = self._default_users()
        users.active = True
        module = self._module_record()
        module.sudo().write({"demo": True})
        self.env.flush_all()

        with self.assertNoLogs("odoo.addons.spp_drims_sl", level="WARNING"):
            post_init_hook(self.env)
            self._load_post_migration().migrate(self.env.cr, "19.0.2.0.0")

        national_tier = self.env.ref(NATIONAL_APPROVAL_TIER_XMLID)
        national_approver = self.env.ref("spp_drims_sl.user_approver_national")
        national_approver.invalidate_recordset(["active"])
        national_tier.invalidate_recordset(["approval_user_ids"])
        self.assertTrue(national_approver.active)
        self.assertIn(national_approver, national_tier.with_context(active_test=True).approval_user_ids)
