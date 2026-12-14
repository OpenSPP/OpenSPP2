# Part of OpenSPP. See LICENSE file for full copyright and licensing details.
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Mark ``tier_large_national`` noupdate before XML loads on upgrade.

    In 19.0.2.0.0 ``data/approval_config.xml`` loaded ``tier_large_national``
    without ``noupdate="1"``. Updating the existing ``ir_model_data`` row to
    ``noupdate = TRUE`` before XML import guarantees that operator-configured
    national approvers and SLA settings (including a removed demo approver
    assignment) survive upgrades intact, and prevents subsequent ``-u`` runs on
    non-demo databases from failing ``ApprovalTier._check_approver_config`` when
    the seeded demo national approver is archived.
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
    if cr.rowcount:
        _logger.info(
            "Marked spp_drims_sl.tier_large_national noupdate so operator-configured "
            "national approval settings survive module upgrades."
        )
