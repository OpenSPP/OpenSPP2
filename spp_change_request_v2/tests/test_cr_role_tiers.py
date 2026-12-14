# Part of OpenSPP. See LICENSE file for full copyright and licensing details.
"""The shipped CR roles must not grant privileges above their own tier.

A role that links a group far above its stated tier is invisible in the group
definitions (the hierarchy looks correct), yet it silently hands every holder
the higher tier's rights, and it defeats any authorisation check written as
``has_group(<higher group>)``. The CR Requestor role linked
``group_cr_manager``, which implies ``group_cr_validator`` and through it
``spp_approval.group_approval_approver``.
"""

import importlib.util
from pathlib import Path

from odoo import Command
from odoo.tests.common import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestCRRoleTiers(TransactionCase):
    def _role(self, xmlid):
        return self.env.ref(f"spp_change_request_v2.{xmlid}")

    def _granted(self, role):
        """Every group a holder of this role ends up with (transitive closure)."""
        groups = role.implied_ids
        return groups | groups.all_implied_ids

    def _load_post_migration(self):
        migration_path = Path(__file__).parent.parent / "migrations" / "19.0.3.1.18" / "post-migration.py"
        spec = importlib.util.spec_from_file_location(
            "spp_change_request_v2_migration_19_0_3_1_18",
            migration_path,
        )
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        return migration

    def _user_with_roles(self, login, roles):
        user = self.env["res.users"].create(
            {
                "name": login,
                "login": login,
                "email": f"{login}@example.com",
            }
        )
        for role in roles:
            self.env["res.users.role.line"].create(
                {
                    "user_id": user.id,
                    "role_id": role.id,
                }
            )
        user.set_groups_from_roles()
        return user

    def test_requestor_role_does_not_grant_manager(self):
        """A requestor creates and submits; it must not be able to approve or delete."""
        granted = self._granted(self._role("global_role_cr_requestor"))

        manager = self.env.ref("spp_change_request_v2.group_cr_manager")
        self.assertNotIn(
            manager,
            granted,
            "CR Requestor must not grant the change-request manager group: it carries "
            "approval rights and model-wide unlink, and it defeats manager-gated "
            "authorisation checks.",
        )

        validator = self.env.ref("spp_change_request_v2.group_cr_validator")
        self.assertNotIn(
            validator,
            granted,
            "CR Requestor must not grant the change-request validator group.",
        )

        approver = self.env.ref("spp_approval.group_approval_approver", raise_if_not_found=False)
        if approver:
            self.assertNotIn(
                approver,
                granted,
                "CR Requestor must not grant approval-approver rights: a requestor "
                "could otherwise approve change requests, including their own.",
            )

    def test_requestor_role_still_grants_its_own_tier(self):
        """The de-escalation must preserve user-tier and Tier-3 registry read access."""
        granted = self._granted(self._role("global_role_cr_requestor"))
        self.assertIn(
            self.env.ref("spp_change_request_v2.group_cr_user"),
            granted,
            "CR Requestor must still grant the change-request user group.",
        )
        self.assertIn(
            self.env.ref("spp_registry.group_registry_read"),
            granted,
            "CR Requestor must preserve Tier-3 registry read.",
        )
        self.assertNotIn(
            self.env.ref("spp_registry.group_registry_viewer"),
            granted,
            "CR Requestor must not regain Tier-2 registry viewer.",
        )

    def test_validator_roles_do_not_grant_manager(self):
        """Validators approve; only managers administer. Pins the same class for them."""
        manager = self.env.ref("spp_change_request_v2.group_cr_manager")
        for xmlid in ("local_role_cr_validator", "global_role_cr_validator_hq"):
            with self.subTest(role=xmlid):
                self.assertNotIn(
                    manager,
                    self._granted(self._role(xmlid)),
                    f"{xmlid} must not grant the change-request manager group.",
                )

    def test_migration_deescalates_assigned_requestor_role_and_preserves_manager_role(self):
        """The 19.0.3.1.18 post-migration re-points the noupdate role and re-syncs users."""
        role = self._role("global_role_cr_requestor")
        manager = self.env.ref("spp_change_request_v2.group_cr_manager")
        validator = self.env.ref("spp_change_request_v2.group_cr_validator")
        user_group = self.env.ref("spp_change_request_v2.group_cr_user")
        registry_read = self.env.ref("spp_registry.group_registry_read")
        registry_viewer = self.env.ref("spp_registry.group_registry_viewer")

        # Recreate the pre-fix state (noupdate role linking group_cr_manager
        # while already holding Tier-3 group_registry_read from 19.0.3.1.5).
        role.implied_ids = [
            Command.unlink(user_group.id),
            Command.link(manager.id),
        ]
        role.action_update_users()
        self.assertIn(manager, role.implied_ids)
        self.assertIn(registry_read, role.implied_ids)
        self.assertNotIn(registry_viewer, role.implied_ids)

        manager_role = self.env["res.users.role"].create(
            {
                "name": "Test CR Manager Role",
                "role_type": "global",
                "implied_ids": [
                    Command.link(self.env.ref("base.group_user").id),
                    Command.link(manager.id),
                ],
            }
        )

        requestor_only = self._user_with_roles("mig_cr_requestor_only", [role])
        dual_role_manager = self._user_with_roles("mig_cr_dual_manager", [role, manager_role])

        # Precondition: before the upgrade both users hold manager rights.
        self.assertTrue(requestor_only.has_group("spp_change_request_v2.group_cr_manager"))
        self.assertTrue(requestor_only.has_group("spp_change_request_v2.group_cr_validator"))
        self.assertTrue(requestor_only.has_group("spp_approval.group_approval_approver"))
        self.assertTrue(requestor_only.has_group("spp_registry.group_registry_read"))
        self.assertTrue(dual_role_manager.has_group("spp_change_request_v2.group_cr_manager"))

        migration = self._load_post_migration()

        # Fresh install guard (falsy version) must leave the role untouched.
        migration.migrate(self.env.cr, "")
        role.invalidate_recordset()
        self.assertIn(manager, role.implied_ids)

        role.invalidate_recordset(["user_ids"])
        expected_affected = len(role.user_ids)
        self.assertGreaterEqual(expected_affected, 2)

        with self.assertLogs("spp_change_request_v2_migration_19_0_3_1_18", level="WARNING") as capture:
            migration.migrate(self.env.cr, "19.0.3.1.17")
        self.assertIn(
            "Removed the change-request manager grant from the CR Requestor role",
            capture.output[0],
        )
        self.assertIn(f"{expected_affected} user(s)", capture.output[0])

        role.invalidate_recordset()
        (requestor_only | dual_role_manager).invalidate_recordset()

        # Role definition is de-escalated while preserving Tier-3 registry read.
        self.assertNotIn(manager, role.implied_ids)
        self.assertNotIn(manager, self._granted(role))
        self.assertNotIn(validator, self._granted(role))
        self.assertIn(user_group, role.implied_ids)
        self.assertIn(registry_read, role.implied_ids)
        self.assertNotIn(registry_viewer, self._granted(role))

        # Requestor-only user loses manager/validator/approver rights and keeps user + registry read.
        self.assertFalse(requestor_only.has_group("spp_change_request_v2.group_cr_manager"))
        self.assertFalse(requestor_only.has_group("spp_change_request_v2.group_cr_validator"))
        self.assertFalse(requestor_only.has_group("spp_approval.group_approval_approver"))
        self.assertTrue(requestor_only.has_group("spp_change_request_v2.group_cr_user"))
        self.assertTrue(requestor_only.has_group("spp_registry.group_registry_read"))
        self.assertFalse(requestor_only.has_group("spp_registry.group_registry_viewer"))

        # User holding a separate manager role keeps manager rights.
        self.assertTrue(dual_role_manager.has_group("spp_change_request_v2.group_cr_manager"))
        self.assertTrue(dual_role_manager.has_group("spp_change_request_v2.group_cr_validator"))
        self.assertTrue(dual_role_manager.has_group("spp_approval.group_approval_approver"))

        # Idempotent: a second run makes no changes and emits no warning.
        with self.assertNoLogs("spp_change_request_v2_migration_19_0_3_1_18", level="WARNING"):
            migration.migrate(self.env.cr, "19.0.3.1.17")
