# Part of OpenSPP. See LICENSE file for full copyright and licensing details.
"""Regression coverage for approval review closure and same-transaction resubmission.

``spp.approval.review`` enforces a partial PostgreSQL exclusion constraint
(``spp_approval_review_unique_pending``) allowing only one pending review per
``(model, res_id, definition_id)``. Two bugs in ``spp.approval.mixin`` broke
resubmission:

1. ``ApprovalMixinMultitier._do_reject`` overrode ``_do_reject`` without
   calling ``super()`` and only rejected the review when ``is_multitier`` was
   True, leaving single-tier reviews stuck in ``pending`` permanently.
2. ``_do_request_revision`` (and ``_do_reject``) updated the review's
   ``status`` in the ORM write buffer without flushing before
   ``action_submit_for_approval`` inserted the next pending review row, and
   ``action_submit_for_approval`` did not invalidate the
   ``Many2oneReference``-backed ``approval_review_ids`` cache after create.
"""

from unittest.mock import patch

from odoo import Command
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestResubmissionReviewLifecycle(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.approver = cls.env["res.users"].create(
            {
                "name": "Resubmit Approver",
                "login": "resubmit_approver",
                "email": "resubmit_approver@example.com",
                "group_ids": [
                    Command.link(cls.env.ref("base.group_user").id),
                    Command.link(cls.env.ref("spp_approval.group_approval_approver").id),
                ],
            }
        )
        cls.partner_model = cls.env["ir.model"].search([("model", "=", "res.partner")], limit=1)
        cls.definition = cls.env["spp.approval.definition"].create(
            {
                "name": "Single-Tier Resubmission Test",
                "model_id": cls.partner_model.id,
                "approval_type": "user",
                "approval_user_ids": [Command.set([cls.approver.id])],
                "use_multitier": False,
                "is_respect_system_freeze": False,
                "notify_on_submit": False,
                "notify_on_approve": False,
                "notify_on_reject": False,
            }
        )
        cls.target = cls.env["res.partner"].create({"name": "Resubmission Target"})

    def _mixin_patches(self, state_holder):
        """Patch only the abstract-model storage/mail methods on spp.approval.mixin."""
        mixin_cls = type(self.env["spp.approval.mixin"])

        def _write_approval_fields(_rec, vals):
            state_holder.update(vals)

        return (
            patch.object(mixin_cls, "_write_approval_fields", _write_approval_fields),
            patch.object(mixin_cls, "_check_can_submit", lambda _rec: None),
            patch.object(mixin_cls, "_check_can_reject", lambda _rec: None),
            patch.object(mixin_cls, "_resolve_approval_definition", lambda _rec: self.definition),
            patch.object(mixin_cls, "_notify_approval_result", lambda _rec, *a, **kw: None),
            patch.object(mixin_cls, "activity_feedback", lambda _rec, *a, **kw: None, create=True),
        )

    def test_single_tier_reject_closes_review_and_allows_resubmit(self):
        """Single-tier _do_reject delegates to super, closes the review, and allows resubmission."""
        state = {}
        rec = self.env["spp.approval.mixin"].browse(self.target.id)
        patches = self._mixin_patches(state)

        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
            rec.action_submit_for_approval()
            first_pending = rec.approval_review_ids.filtered(lambda r: r.status == "pending")
            self.assertEqual(len(first_pending), 1)

            rec.with_user(self.approver)._do_reject("Needs corrections")
            self.assertEqual(state.get("approval_state"), "rejected")
            self.assertEqual(first_pending.status, "rejected")
            self.assertEqual(first_pending.comment, "Needs corrections")
            self.assertEqual(first_pending.reviewer_id, self.approver)
            self.assertFalse(rec.approval_review_ids.filtered(lambda r: r.status == "pending"))

            # Same-transaction resubmission must not hit spp_approval_review_unique_pending,
            # and approval_review_ids must immediately see the new pending review.
            rec.action_submit_for_approval()
            second_pending = rec.approval_review_ids.filtered(lambda r: r.status == "pending")
            self.assertEqual(len(second_pending), 1)
            self.assertNotEqual(second_pending, first_pending)

    def test_revision_request_flushes_closed_review_and_allows_resubmit(self):
        """_do_request_revision flushes the rejected review status so immediate resubmission succeeds."""
        state = {}
        rec = self.env["spp.approval.mixin"].browse(self.target.id)
        patches = self._mixin_patches(state)

        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
            rec.action_submit_for_approval()
            first_pending = rec.approval_review_ids.filtered(lambda r: r.status == "pending")
            self.assertEqual(len(first_pending), 1)

            rec.with_user(self.approver)._do_request_revision("Please revise")
            self.assertEqual(state.get("approval_state"), "revision")
            self.assertEqual(first_pending.status, "rejected")
            self.assertFalse(rec.approval_review_ids.filtered(lambda r: r.status == "pending"))

            rec.action_submit_for_approval()
            second_pending = rec.approval_review_ids.filtered(lambda r: r.status == "pending")
            self.assertEqual(len(second_pending), 1)
            self.assertNotEqual(second_pending, first_pending)
