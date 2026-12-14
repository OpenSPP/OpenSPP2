# Part of OpenSPP. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Neutralize default-credential demo users on upgrade from a pre-fix release.

    The install-time ``post_init_hook`` only runs on a fresh install, not on ``-u``.
    A production database that installed a released version of this module before
    the fix has the well-known-password demo users active (including
    ``user_admin_dmc`` which holds ``base.group_system``), so upgrading would leave
    a system-admin login vector open. Re-run the same archiving here so the upgrade
    path is covered, ensure ``tier_large_national`` is marked ``noupdate`` on
    existing databases, and warn if archiving leaves the national approval tier
    without any active approver. Idempotent: on a demo/evaluation database
    (module.demo True) demo users are untouched, and repeated runs only touch
    users that are still active.
    """
    if not version:
        return
    cr.execute(
        """
        UPDATE ir_model_data
           SET noupdate = TRUE
         WHERE module = 'spp_drims_sl'
           AND name = 'tier_large_national'
           AND noupdate IS NOT TRUE
        """
    )
    env = api.Environment(cr, SUPERUSER_ID, {})
    from odoo.addons.spp_drims_sl import (
        DEFAULT_DEMO_USER_XMLIDS,
        deactivate_default_demo_users,
        demo_data_enabled,
        warn_if_national_tier_has_no_active_approvers,
    )

    deactivated = deactivate_default_demo_users(
        env,
        DEFAULT_DEMO_USER_XMLIDS,
        demo_data_enabled(env, "spp_drims_sl"),
    )
    if deactivated:
        warn_if_national_tier_has_no_active_approvers(env)
