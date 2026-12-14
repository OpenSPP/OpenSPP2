# Part of OpenSPP. See LICENSE file for full copyright and licensing details.
"""A submitted change request with no detail row must still be repairable.

``detail_res_id`` is frozen once a request leaves draft, so a substituted detail
cannot be attached after approval. The guard compared old against new without
distinguishing *binding* from *re-pointing*, so the legitimate False -> id
transition was refused too. ``_ensure_detail()`` performs exactly that
transition, and the guard has no sudo exemption, so a submitted request that
never got a detail row (a type whose ``detail_model`` was configured after the
request was created, a row lost to a cascade, a request created through the API
without one) could not be opened from any context.

Binding is now allowed, but only to a row that already points back at this
request, so it cannot be used to attach someone else's detail. Furthermore, a
detail reconstructed after submission is a snapshot of the registrant at repair
time rather than a user-authored proposal: it prefills inside ``create()`` so
the post-submit freeze stays absolute, refuses repair when prefill cannot match
every effective mapping, and is tracked so that an intervening registrant edit
between reconstruction and approval/apply can never be overwritten.
"""

from datetime import timedelta
from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import CRTestCase, get_or_create_cr_type

# The field mappings spp_cr_types_base ships for the two field_mapping types.
# The module's own test database has no spp_cr_types_base, so without these the
# test types carry no mappings, the detail-level freeze protects nothing but
# ``field_to_modify``, and the repair path passes here while failing on every
# real deployment.
EDIT_INDIVIDUAL_MAPPINGS = [
    ("given_name", "given_name"),
    ("family_name", "family_name"),
    ("birthdate", "birthdate"),
    ("gender_id", "gender_id"),
    ("phone", "phone"),
    ("email", "email"),
    ("address_line1", "street"),
    ("address_line2", "street2"),
    ("city", "city"),
    ("postal_code", "zip"),
]
EDIT_GROUP_MAPPINGS = [
    ("group_name", "name"),
    ("phone", "phone"),
    ("email", "email"),
    ("address_line1", "street"),
    ("address_line2", "street2"),
    ("city", "city"),
    ("postal_code", "zip"),
]


@tagged("post_install", "-at_install")
class TestFrozenDetailBinding(CRTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.edit_type = get_or_create_cr_type(cls.env, "edit_individual")
        cls.edit_group_type = get_or_create_cr_type(cls.env, "edit_group")
        cls._ensure_mappings(cls.edit_type, EDIT_INDIVIDUAL_MAPPINGS)
        cls._ensure_mappings(cls.edit_group_type, EDIT_GROUP_MAPPINGS)

    @classmethod
    def _ensure_mappings(cls, cr_type, pairs):
        """Give a test-created type the mappings its shipped counterpart has.

        When the shipped type is present (a full stack), the constants must
        match it exactly, so a drift in ``spp_cr_types_base`` shows up here
        instead of silently narrowing what these tests clear and assert.
        """
        if cr_type.apply_mapping_ids:
            shipped = {(m.source_field, m.target_field) for m in cr_type.apply_mapping_ids}
            if shipped != set(pairs):
                raise AssertionError(f"{cr_type.code}: shipped mappings drifted from the test constants")
            return
        cls.env["spp.change.request.type.mapping"].create(
            [{"type_id": cr_type.id, "source_field": source, "target_field": target} for source, target in pairs]
        )

    def _plant_future_birthdate(self, registrant):
        """Store a future date of birth the way a legacy record holds one:
        the registry constraint refuses it on write, so go under the ORM."""
        future = fields.Date.context_today(registrant) + timedelta(days=30)
        self.env.cr.execute("UPDATE res_partner SET birthdate = %s WHERE id = %s", (future, registrant.id))
        registrant.invalidate_recordset(["birthdate"])
        return future

    def _submitted_cr_without_detail(self, cr_type=None, registrant=None):
        cr_type = cr_type or self.edit_type
        registrant = registrant or self.test_individual
        cr = self.CR.create({"request_type_id": cr_type.id, "registrant_id": registrant.id})
        cr.get_detail()  # materialise, then unbind while still in draft
        cr.write({"detail_res_id": False})
        cr.sudo().write({"approval_state": "pending"})
        return cr

    def _make_workflow_setup(self, code, auto_apply=True):
        """Create a dedicated field_mapping CR type with a real approval workflow."""
        approver = self.env["res.users"].create(
            {
                "name": f"Approver {code}",
                "login": f"approver_{code}",
                "email": f"approver_{code}@example.com",
                "group_ids": [
                    Command.link(self.env.ref("base.group_user").id),
                    Command.link(self.env.ref("spp_change_request_v2.group_cr_validator").id),
                ],
            }
        )
        cr_model = self.env["ir.model"].search([("model", "=", "spp.change.request")], limit=1)
        approval_def = self.env["spp.approval.definition"].create(
            {
                "name": f"Workflow {code}",
                "model_id": cr_model.id,
                "approval_type": "user",
                "approval_user_ids": [Command.set([approver.id])],
                "is_respect_system_freeze": False,
                "notify_on_submit": False,
                "notify_on_approve": False,
                "notify_on_reject": False,
            }
        )
        cr_type = self.CRType.create(
            {
                "name": f"Workflow Type {code}",
                "code": code,
                "target_type": "individual",
                "detail_model": "spp.cr.detail.edit_individual",
                "apply_strategy": "field_mapping",
                "approval_definition_id": approval_def.id,
                "auto_apply_on_approve": auto_apply,
                "document_validation_mode": "none",
                "enable_conflict_detection": False,
                "enable_duplicate_detection": False,
                "apply_mapping_ids": [
                    Command.create({"source_field": source, "target_field": target})
                    for source, target in EDIT_INDIVIDUAL_MAPPINGS
                ],
            }
        )
        return cr_type, approver

    def _reject(self, cr, approver, reason):
        """Reject a pending CR through the real approval rejection wizard."""
        wizard = (
            self.env["spp.approval.rejection.wizard"]
            .with_user(approver)
            .create(
                {
                    "res_model": "spp.change.request",
                    "res_id": cr.id,
                    "reason": reason,
                }
            )
        )
        wizard.action_reject()
        self.assertFalse(
            cr.approval_review_ids.filtered(lambda r: r.status == "pending"),
            "rejecting a CR must close pending approval reviews",
        )

    def _request_revision(self, cr, approver, notes):
        """Request revision through the real approval revision wizard."""
        wizard = (
            self.env["spp.approval.revision.wizard"]
            .with_user(approver)
            .create(
                {
                    "res_model": "spp.change.request",
                    "res_id": cr.id,
                    "notes": notes,
                }
            )
        )
        wizard.action_request_revision()
        self.assertFalse(
            cr.approval_review_ids.filtered(lambda r: r.status == "pending"),
            "requesting revision must close pending approval reviews",
        )

    # ------------------------------------------------------------------
    # The repair path must work
    # ------------------------------------------------------------------

    def test_ensure_detail_can_bind_after_submit(self):
        cr = self._submitted_cr_without_detail()
        with self.assertLogs("odoo.addons.spp_change_request_v2.models.change_request", level="WARNING") as logs:
            detail = cr._ensure_detail()
        self.assertTrue(
            any("detail record reconstructed after submission" in line for line in logs.output),
            "post-submit detail reconstruction must log a warning",
        )
        self.assertTrue(detail, "_ensure_detail must be able to repair a submitted CR")
        self.assertTrue(cr.detail_res_id)
        self.assertEqual(detail.change_request_id, cr)
        self.assertTrue(
            cr.is_detail_reconstructed,
            "post-submit reconstruction must be tracked on the change request",
        )
        # The repaired detail proposes what the registrant already holds, so an
        # approval applies nothing rather than clearing every mapped field.
        self.assertEqual(detail.given_name, self.test_individual.given_name)
        self.assertEqual(detail.family_name, self.test_individual.family_name)

    def test_get_detail_works_after_repair(self):
        cr = self._submitted_cr_without_detail()
        cr._ensure_detail()
        self.assertTrue(cr.get_detail())

    def test_edit_group_can_be_repaired_after_submit(self):
        """Edit Group has fully overlapping prefill and apply mappings too."""
        cr = self._submitted_cr_without_detail(self.edit_group_type, self.test_group)
        detail = cr._ensure_detail()
        self.assertTrue(detail)
        self.assertEqual(detail.group_name, self.test_group.name)
        self.assertTrue(cr.is_detail_reconstructed)

    # ------------------------------------------------------------------
    # The freeze stays absolute: the repair prefills inside create(), never by write()
    # ------------------------------------------------------------------

    def _submitted_cr_with_empty_detail(self):
        """A submitted request whose detail proposes clearing every mapped field.

        This is also the shape a repaired row would have if it were created
        empty, which is why the repair must prefill at creation: no write to a
        mapped field is accepted past submission, whatever value it carries.
        """
        cr = self.CR.create({"request_type_id": self.edit_type.id, "registrant_id": self.test_individual.id})
        detail = cr.get_detail()
        detail.write({source: False for source, _target in EDIT_INDIVIDUAL_MAPPINGS})
        cr.sudo().write({"approval_state": "pending"})
        return cr, detail

    def test_prefill_write_is_refused_after_submit(self):
        """Even the registrant's own values cannot be written onto an empty
        submitted detail: that would turn an approved 'clear these fields' into
        a no-op. The repair path does not need this write (see create-time prefill)."""
        _cr, detail = self._submitted_cr_with_empty_detail()
        with self.assertRaisesRegex(UserError, "already been submitted for approval"):
            detail.prefill_from_registrant()
        self.assertFalse(detail.given_name)

    def test_other_value_on_empty_detail_is_refused_after_submit(self):
        _cr, detail = self._submitted_cr_with_empty_detail()
        with self.assertRaises(UserError):
            detail.write({"given_name": "Someone Else"})

    def test_registrants_own_value_on_detail_with_content_is_refused(self):
        """A single cleared field cannot be restored to the registrant's value either."""
        cr = self.CR.create({"request_type_id": self.edit_type.id, "registrant_id": self.test_individual.id})
        detail = cr.get_detail()
        detail.write({"family_name": False})  # in draft: propose clearing the family name
        cr.sudo().write({"approval_state": "pending"})
        with self.assertRaises(UserError):
            detail.write({"family_name": self.test_individual.family_name})

    def test_repaired_detail_is_prefilled_without_a_write(self):
        """The repair creates the detail already populated, so a later approval
        applies nothing rather than clearing every mapped field."""
        gender = self.env["spp.vocabulary.code"].search([("namespace_uri", "ilike", "gender")], limit=1)
        if gender:
            # A Many2one value: create() takes an id where write() also took a recordset.
            self.test_individual.write({"gender_id": gender.id})
        cr = self._submitted_cr_without_detail()
        detail = cr._ensure_detail()
        expected = {
            source: getattr(self.test_individual, target)
            for source, target in EDIT_INDIVIDUAL_MAPPINGS
            if getattr(self.test_individual, target)
        }
        self.assertGreaterEqual(len(expected), 4, "fixture must hold enough values for this to assert anything")
        if gender:
            self.assertEqual(detail.gender_id, gender)
        for field_name, value in expected.items():
            self.assertEqual(detail[field_name], value, field_name)

    def test_approving_a_repaired_request_changes_nothing(self):
        """Immediate no-change apply: registrant is untouched and CR applies cleanly."""
        before = {target: getattr(self.test_individual, target) for _source, target in EDIT_INDIVIDUAL_MAPPINGS}
        cr = self._submitted_cr_without_detail()
        cr._ensure_detail()
        cr.sudo().write({"approval_state": "approved"})

        cr.sudo().request_type_id.get_apply_strategy().apply(cr.sudo())

        after = {target: getattr(self.test_individual, target) for _source, target in EDIT_INDIVIDUAL_MAPPINGS}
        self.assertEqual(after, before)

    def test_approving_a_repaired_request_via_action_apply_changes_nothing(self):
        """Immediate no-change apply via action_apply() stamps applied cleanly with no changes."""
        before = {target: getattr(self.test_individual, target) for _source, target in EDIT_INDIVIDUAL_MAPPINGS}
        cr = self._submitted_cr_without_detail()
        cr._ensure_detail()
        cr.sudo().write({"approval_state": "approved"})

        cr.sudo().action_apply()

        self.assertTrue(cr.is_applied)
        self.assertFalse(cr.apply_error)
        after = {target: getattr(self.test_individual, target) for _source, target in EDIT_INDIVIDUAL_MAPPINGS}
        self.assertEqual(after, before)

    def test_repair_refused_when_it_would_propose_a_change(self):
        """A value the prefill declines to offer would be applied as 'clear this
        field' because the field-mapping strategy writes empties on purpose. A legacy
        registrant holding a future date of birth is the shipped case: the
        prefill drops it, so the rebuilt row would clear the DOB on approval.
        The repair refuses instead, and the request keeps no detail row."""
        future = self._plant_future_birthdate(self.test_individual)
        cr = self._submitted_cr_without_detail()
        with self.assertRaisesRegex(UserError, "cannot be reconstructed without proposing a change"):
            cr._ensure_detail()
        self.assertFalse(cr.detail_res_id, "failed repair must not leave a bound detail row")
        self.assertFalse(cr.is_detail_reconstructed)
        self.assertEqual(self.test_individual.birthdate, future, "the registrant is untouched")

    def test_repair_in_draft_still_drops_a_future_birthdate(self):
        """Before submission the row is editable, so the birthdate is simply left
        empty for the user to correct (the 19.0.3.1.16 behaviour)."""
        self._plant_future_birthdate(self.test_individual)
        cr = self.CR.create({"request_type_id": self.edit_type.id, "registrant_id": self.test_individual.id})
        detail = cr.get_detail()
        self.assertFalse(detail.birthdate)
        self.assertEqual(detail.given_name, self.test_individual.given_name)
        self.assertFalse(cr.is_detail_reconstructed)

    def test_draft_creation_calls_prefill_from_registrant_hook(self):
        """Ordinary editable draft creation still calls prefill_from_registrant()
        after binding detail_res_id, while frozen post-submit repair uses
        _prefill_values() inside create() without calling that hook."""
        detail_cls = type(self.env["spp.cr.detail.edit_individual"])
        original = detail_cls.prefill_from_registrant
        calls = []

        def spy(rec):
            calls.append((rec.change_request_id.id, rec.change_request_id.detail_res_id, rec.id))
            return original(rec)

        with patch.object(detail_cls, "prefill_from_registrant", spy):
            draft_cr = self.CR.create(
                {
                    "request_type_id": self.edit_type.id,
                    "registrant_id": self.test_individual.id,
                }
            )
            draft_detail = draft_cr.get_detail()
            self.assertEqual(
                calls,
                [(draft_cr.id, draft_detail.id, draft_detail.id)],
                "draft creation must call prefill_from_registrant() after binding detail_res_id",
            )
            self.assertEqual(draft_detail.given_name, self.test_individual.given_name)
            self.assertFalse(draft_cr.is_detail_reconstructed)

            # Editable revision state also preserves the prefill_from_registrant() hook.
            draft_cr.write({"detail_res_id": False})
            draft_cr.sudo().write({"approval_state": "revision"})
            calls.clear()
            revision_detail = draft_cr._ensure_detail()
            self.assertEqual(
                calls,
                [(draft_cr.id, revision_detail.id, revision_detail.id)],
                "revision detail creation must call prefill_from_registrant() after binding detail_res_id",
            )
            self.assertEqual(revision_detail.given_name, self.test_individual.given_name)
            self.assertFalse(draft_cr.is_detail_reconstructed)

            # Frozen post-submit repair must NOT call prefill_from_registrant().
            draft_cr.write({"detail_res_id": False})
            draft_cr.sudo().write({"approval_state": "pending"})
            calls.clear()
            repaired_detail = draft_cr._ensure_detail()
            self.assertEqual(
                calls,
                [],
                "frozen post-submit repair must prefill inside create() via _prefill_values()",
            )
            self.assertEqual(repaired_detail.given_name, self.test_individual.given_name)
            self.assertTrue(draft_cr.is_detail_reconstructed)

    # ------------------------------------------------------------------
    # Intervening registrant edits must never be overwritten by a repaired snapshot
    # ------------------------------------------------------------------

    def test_intervening_registrant_edit_before_apply_is_not_overwritten(self):
        """An edit to the registrant after repair cannot be rolled back by applying the repaired snapshot."""
        cr = self._submitted_cr_without_detail()
        cr._ensure_detail()

        # Intervening corrections on the registrant: modify, populate, and clear mapped fields.
        self.test_individual.write(
            {
                "phone": "5550009999",
                "street": "42 Oak Avenue",
                "email": False,
            }
        )
        cr.sudo().write({"approval_state": "approved"})

        with self.assertRaisesRegex(UserError, "reconstructed after submission"):
            cr.sudo().request_type_id.get_apply_strategy().apply(cr.sudo())

        with self.assertLogs("odoo.addons.spp_change_request_v2.models.change_request", level="ERROR") as logs:
            with self.assertRaisesRegex(UserError, "reconstructed after submission"):
                cr.sudo().action_apply()
        self.assertTrue(
            any("Failed to apply change request" in line for line in logs.output),
            "expected _apply_change_request failure log",
        )

        self.assertFalse(cr.is_applied)
        self.assertTrue(cr.apply_error)
        self.assertEqual(self.test_individual.phone, "5550009999")
        self.assertEqual(self.test_individual.street, "42 Oak Avenue")
        self.assertFalse(self.test_individual.email)

    def test_intervening_registrant_edit_blocks_approval_workflow(self):
        """In a real approval workflow, an intervening correction blocks approval before state mutates."""
        cr_type, approver = self._make_workflow_setup("repaired_intervening_approve", auto_apply=True)
        cr = self.CR.create({"request_type_id": cr_type.id, "registrant_id": self.test_individual.id})
        cr.write({"detail_res_id": False})
        cr.action_submit_for_approval()
        self.assertEqual(cr.approval_state, "pending")

        cr._ensure_detail()
        self.assertTrue(cr.is_detail_reconstructed)

        self.test_individual.write({"given_name": "CorrectedBeforeApproval"})

        with self.assertRaisesRegex(UserError, "reconstructed after submission"):
            cr.with_user(approver).action_approve()

        cr.invalidate_recordset()
        self.assertEqual(cr.approval_state, "pending")
        self.assertFalse(cr.is_applied)
        self.assertEqual(self.test_individual.given_name, "CorrectedBeforeApproval")

    def test_intervening_edit_between_approval_and_manual_apply_is_not_overwritten(self):
        """When auto_apply is off, an edit after approval still cannot be overwritten at manual apply."""
        cr_type, approver = self._make_workflow_setup("repaired_intervening_manual", auto_apply=False)
        cr = self.CR.create({"request_type_id": cr_type.id, "registrant_id": self.test_individual.id})
        cr.write({"detail_res_id": False})
        cr.action_submit_for_approval()
        cr._ensure_detail()

        # No intervening edit yet: approval succeeds.
        cr.with_user(approver).action_approve()
        self.assertEqual(cr.approval_state, "approved")
        self.assertFalse(cr.is_applied)

        # Now an intervening registrant correction lands before manual apply.
        self.test_individual.write({"phone": "5558887777"})

        with self.assertLogs("odoo.addons.spp_change_request_v2.models.change_request", level="ERROR") as logs:
            with self.assertRaisesRegex(UserError, "reconstructed after submission"):
                cr.sudo().action_apply()
        self.assertTrue(
            any("Failed to apply change request" in line for line in logs.output),
            "expected _apply_change_request failure log",
        )

        self.assertFalse(cr.is_applied)
        self.assertTrue(cr.apply_error)
        self.assertEqual(self.test_individual.phone, "5558887777")

    def test_intervening_edit_on_group_repaired_cr_is_not_overwritten(self):
        """Group registrants get the same intervening-edit protection."""
        cr = self._submitted_cr_without_detail(self.edit_group_type, self.test_group)
        cr._ensure_detail()

        self.test_group.write({"name": "Corrected Group Name"})
        cr.sudo().write({"approval_state": "approved"})

        with self.assertLogs("odoo.addons.spp_change_request_v2.models.change_request", level="ERROR") as logs:
            with self.assertRaisesRegex(UserError, "reconstructed after submission"):
                cr.sudo().action_apply()
        self.assertTrue(
            any("Failed to apply change request" in line for line in logs.output),
            "expected _apply_change_request failure log",
        )

        self.assertFalse(cr.is_applied)
        self.assertTrue(cr.apply_error)
        self.assertEqual(self.test_group.name, "Corrected Group Name")

    def test_repaired_cr_reset_to_draft_and_edited_applies_legitimate_change(self):
        """Resetting a rejected repaired CR to draft and authoring real changes clears the repaired marker."""
        cr_type, approver = self._make_workflow_setup("repaired_reset_to_draft", auto_apply=True)
        cr = self.CR.create({"request_type_id": cr_type.id, "registrant_id": self.test_individual.id})
        cr.write({"detail_res_id": False})
        cr.action_submit_for_approval()
        cr._ensure_detail()
        self.assertTrue(cr.is_detail_reconstructed)

        self._reject(cr, approver, "Please re-enter details")
        self.assertEqual(cr.approval_state, "rejected")
        cr.action_reset_to_draft()
        self.assertEqual(cr.approval_state, "draft")
        self.assertFalse(cr.is_detail_reconstructed)

        cr.get_detail().write({"given_name": "Reauthored"})
        cr.action_submit_for_approval()
        cr.with_user(approver).action_approve()

        self.assertTrue(cr.is_applied)
        self.assertEqual(self.test_individual.given_name, "Reauthored")

    def test_repaired_cr_revision_without_edit_still_blocks_overwrite(self):
        """Requesting revision and resubmitting without editing the detail keeps the repaired guard."""
        cr_type, approver = self._make_workflow_setup("repaired_revision_noedit", auto_apply=True)
        cr = self.CR.create({"request_type_id": cr_type.id, "registrant_id": self.test_individual.id})
        cr.write({"detail_res_id": False})
        cr.action_submit_for_approval()
        cr._ensure_detail()

        self._request_revision(cr, approver, "Please review")
        self.assertEqual(cr.approval_state, "revision")
        self.assertTrue(cr.is_detail_reconstructed)

        # Resubmit without editing any content field on the detail.
        cr.action_submit_for_approval()
        self.assertTrue(cr.is_detail_reconstructed)

        self.test_individual.write({"phone": "5552223333"})
        with self.assertRaisesRegex(UserError, "reconstructed after submission"):
            cr.with_user(approver).action_approve()
        cr.invalidate_recordset()
        self.assertEqual(cr.approval_state, "pending")
        self.assertEqual(self.test_individual.phone, "5552223333")

    def test_repaired_cr_revision_with_edit_applies_legitimate_change(self):
        """Editing a protected detail field during revision clears the repaired marker."""
        cr_type, approver = self._make_workflow_setup("repaired_revision_edit", auto_apply=True)
        cr = self.CR.create({"request_type_id": cr_type.id, "registrant_id": self.test_individual.id})
        cr.write({"detail_res_id": False})
        cr.action_submit_for_approval()
        cr._ensure_detail()
        self.assertTrue(cr.is_detail_reconstructed)

        self._request_revision(cr, approver, "Enter the corrected name")
        cr.get_detail().write({"given_name": "RevisedName"})
        self.assertFalse(cr.is_detail_reconstructed)

        cr.action_submit_for_approval()
        cr.with_user(approver).action_approve()

        self.assertTrue(cr.is_applied)
        self.assertEqual(self.test_individual.given_name, "RevisedName")

    # ------------------------------------------------------------------
    # Ordinary legitimate changes must continue to work normally
    # ------------------------------------------------------------------

    def test_ordinary_legitimate_change_still_applies(self):
        """A normal draft edit (including intentional clearing) applies cleanly."""
        cr_type, approver = self._make_workflow_setup("ordinary_legit_apply", auto_apply=True)
        cr = self.CR.create({"request_type_id": cr_type.id, "registrant_id": self.test_individual.id})
        self.assertFalse(cr.is_detail_reconstructed)

        detail = cr.get_detail()
        detail.write(
            {
                "given_name": "Legitimate",
                "phone": "5551112222",
                "email": False,
            }
        )
        cr.action_submit_for_approval()
        cr.with_user(approver).action_approve()

        self.assertTrue(cr.is_applied)
        self.assertEqual(self.test_individual.given_name, "Legitimate")
        self.assertEqual(self.test_individual.phone, "5551112222")
        self.assertFalse(self.test_individual.email)

    def test_ordinary_legitimate_change_not_blocked_by_intervening_registrant_edit(self):
        """An ordinary user-authored CR is not mistakenly treated as a repaired snapshot."""
        cr_type, approver = self._make_workflow_setup("ordinary_intervening", auto_apply=True)
        cr = self.CR.create({"request_type_id": cr_type.id, "registrant_id": self.test_individual.id})
        cr.get_detail().write({"given_name": "ApprovedName"})
        cr.action_submit_for_approval()

        # Another edit touches the registrant before approval.
        self.test_individual.write({"given_name": "IntermediateName"})

        cr.with_user(approver).action_approve()
        self.assertTrue(cr.is_applied)
        self.assertEqual(self.test_individual.given_name, "ApprovedName")

    def test_pre_upgrade_null_marker_defaults_to_false_and_applies_normally(self):
        """An existing CR whose is_detail_reconstructed column is NULL defaults to False."""
        cr_type, approver = self._make_workflow_setup("legacy_null_marker", auto_apply=True)
        cr = self.CR.create({"request_type_id": cr_type.id, "registrant_id": self.test_individual.id})
        cr.get_detail().write({"given_name": "LegacyApproved"})
        cr.action_submit_for_approval()

        cr.flush_recordset(["is_detail_reconstructed"])
        self.env.cr.execute(
            "UPDATE spp_change_request SET is_detail_reconstructed = NULL WHERE id = %s",
            (cr.id,),
        )
        cr.invalidate_recordset(["is_detail_reconstructed"])
        self.assertFalse(cr.is_detail_reconstructed)

        cr.with_user(approver).action_approve()
        self.assertTrue(cr.is_applied)
        self.assertEqual(self.test_individual.given_name, "LegacyApproved")

    # ------------------------------------------------------------------
    # Substitution and flag tampering must still be refused
    # ------------------------------------------------------------------

    def test_cannot_bind_a_detail_belonging_to_another_request(self):
        other = self.CR.create({"request_type_id": self.edit_type.id, "registrant_id": self.test_individual.id})
        foreign_detail = other.get_detail()

        cr = self._submitted_cr_without_detail()
        with self.assertRaises(UserError):
            cr.write({"detail_res_id": foreign_detail.id})

    def test_cannot_repoint_an_already_bound_detail(self):
        other = self.CR.create({"request_type_id": self.edit_type.id, "registrant_id": self.test_individual.id})
        foreign_detail = other.get_detail()

        cr = self.CR.create({"request_type_id": self.edit_type.id, "registrant_id": self.test_individual.id})
        cr.get_detail()
        cr.sudo().write({"approval_state": "pending"})
        with self.assertRaises(UserError):
            cr.write({"detail_res_id": foreign_detail.id})

    def test_cannot_clear_an_already_bound_detail(self):
        cr = self.CR.create({"request_type_id": self.edit_type.id, "registrant_id": self.test_individual.id})
        cr.get_detail()
        cr.sudo().write({"approval_state": "pending"})
        with self.assertRaises(UserError):
            cr.write({"detail_res_id": False})

    def test_cannot_clear_reconstructed_flag_after_submit(self):
        """A caller cannot clear is_detail_reconstructed over RPC to bypass the guard."""
        cr = self._submitted_cr_without_detail()
        cr._ensure_detail()
        self.assertTrue(cr.is_detail_reconstructed)
        with self.assertRaises(UserError):
            cr.write({"is_detail_reconstructed": False})
        self.assertTrue(cr.is_detail_reconstructed)

    def test_cannot_set_reconstructed_flag_on_already_bound_submitted_cr(self):
        """A caller cannot flag an ordinary already-bound submitted CR as reconstructed."""
        cr = self.CR.create({"request_type_id": self.edit_type.id, "registrant_id": self.test_individual.id})
        cr.sudo().write({"approval_state": "pending"})
        with self.assertRaises(UserError):
            cr.write({"is_detail_reconstructed": True})
        self.assertFalse(cr.is_detail_reconstructed)

    def test_other_frozen_fields_are_unaffected(self):
        cr = self._submitted_cr_without_detail()
        with self.assertRaises(UserError):
            cr.write({"selected_field_name": "given_name"})
