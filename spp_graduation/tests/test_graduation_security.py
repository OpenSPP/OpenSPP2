"""Security tests for graduation module."""

from datetime import timedelta

from lxml import etree

from odoo import Command, fields
from odoo.exceptions import AccessError
from odoo.tests import Form, TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestGraduationSecurity(TransactionCase):
    """Test access control for graduation records."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = cls.env["res.users"].create(
            {
                "name": "Graduation User",
                "login": "test_graduation_user",
                "group_ids": [
                    Command.link(cls.env.ref("base.group_user").id),
                    Command.link(cls.env.ref("spp_graduation.group_spp_graduation_user").id),
                ],
            }
        )
        cls.manager = cls.env["res.users"].create(
            {
                "name": "Graduation Manager",
                "login": "test_graduation_manager",
                "group_ids": [
                    Command.link(cls.env.ref("base.group_user").id),
                    Command.link(cls.env.ref("spp_graduation.group_spp_graduation_manager").id),
                ],
            }
        )
        cls.manager2 = cls.env["res.users"].create(
            {
                "name": "Graduation Manager Two",
                "login": "test_graduation_manager_two",
                "group_ids": [
                    Command.link(cls.env.ref("base.group_user").id),
                    Command.link(cls.env.ref("spp_graduation.group_spp_graduation_manager").id),
                ],
            }
        )
        # Create test beneficiaries for assessments
        cls.beneficiary = cls.env["res.partner"].create(
            {
                "name": "Test Beneficiary",
                "is_registrant": True,
            }
        )
        cls.beneficiary2 = cls.env["res.partner"].create(
            {
                "name": "Test Beneficiary Two",
                "is_registrant": True,
            }
        )
        cls.pathway = cls.env["spp.graduation.pathway"].create(
            {
                "name": "Workflow Pathway",
                "post_graduation_monitoring_months": 12,
            }
        )
        cls.pathway2 = cls.env["spp.graduation.pathway"].create(
            {
                "name": "Alternate Pathway",
                "post_graduation_monitoring_months": 6,
            }
        )
        cls.criteria1 = cls.env["spp.graduation.criteria"].create(
            {
                "pathway_id": cls.pathway.id,
                "name": "Income Criterion",
                "weight": 1.0,
                "is_required": True,
            }
        )
        cls.criteria2 = cls.env["spp.graduation.criteria"].create(
            {
                "pathway_id": cls.pathway.id,
                "name": "Savings Criterion",
                "weight": 1.0,
                "is_required": False,
            }
        )

    def test_group_hierarchy_manager_has_user(self):
        """Test manager inherits user permissions."""
        self.assertTrue(
            self.manager.has_group("spp_graduation.group_spp_graduation_user"), "Manager should have user permissions"
        )

    def test_admin_has_manager(self):
        """Test OpenSPP admin has graduation manager access."""
        admin = self.env["res.users"].create(
            {
                "name": "Admin Test",
                "login": "test_admin_graduation",
                "group_ids": [
                    Command.link(self.env.ref("spp_security.group_spp_admin").id),
                ],
            }
        )
        self.assertTrue(
            admin.has_group("spp_graduation.group_spp_graduation_manager"),
            "Admin should have graduation manager access",
        )

    def test_user_sees_own_assessments(self):
        """Test user sees own assessments."""
        pathway = self.env["spp.graduation.pathway"].create(
            {
                "name": "Test Pathway",
            }
        )
        assessment = self.env["spp.graduation.assessment"].create(
            {
                "pathway_id": pathway.id,
                "partner_id": self.beneficiary.id,
                "assessor_id": self.user.id,
            }
        )
        assessments_as_user = self.env["spp.graduation.assessment"].with_user(self.user).search([])
        self.assertIn(assessment, assessments_as_user, "User should see own assessments")

    def test_manager_sees_all_assessments(self):
        """Test manager sees all assessments."""
        pathway = self.env["spp.graduation.pathway"].create(
            {
                "name": "Test Pathway",
            }
        )
        assessment1 = self.env["spp.graduation.assessment"].create(
            {
                "pathway_id": pathway.id,
                "partner_id": self.beneficiary.id,
                "assessor_id": self.user.id,
            }
        )
        assessment2 = self.env["spp.graduation.assessment"].create(
            {
                "pathway_id": pathway.id,
                "partner_id": self.beneficiary.id,
                "assessor_id": self.manager.id,
            }
        )
        assessments_as_manager = self.env["spp.graduation.assessment"].with_user(self.manager).search([])
        self.assertIn(assessment1, assessments_as_manager, "Manager should see all assessments")
        self.assertIn(assessment2, assessments_as_manager, "Manager should see all assessments")

    def test_user_can_read_pathways(self):
        """Test user can read pathways."""
        pathway = self.env["spp.graduation.pathway"].create(
            {
                "name": "Test Pathway",
            }
        )
        pathway_as_user = pathway.with_user(self.user)
        self.assertEqual(pathway_as_user.name, "Test Pathway")

    def test_user_cannot_write_pathways(self):
        """Test user cannot write pathways."""
        pathway = self.env["spp.graduation.pathway"].create(
            {
                "name": "Test Pathway",
            }
        )
        with self.assertRaises(AccessError):
            pathway.with_user(self.user).write({"name": "Modified"})

    def test_manager_can_write_pathways(self):
        """Test manager can write pathways."""
        pathway = self.env["spp.graduation.pathway"].create(
            {
                "name": "Test Pathway",
            }
        )
        pathway.with_user(self.manager).write({"name": "Modified by Manager"})
        self.assertEqual(pathway.name, "Modified by Manager")

    def test_user_workflow_as_user(self):
        """Test user can submit own assessments."""
        pathway = self.env["spp.graduation.pathway"].create(
            {
                "name": "Test Pathway",
            }
        )
        assessment = (
            self.env["spp.graduation.assessment"]
            .with_user(self.user)
            .create(
                {
                    "pathway_id": pathway.id,
                    "partner_id": self.beneficiary.id,
                }
            )
        )
        assessment.action_submit()
        self.assertEqual(assessment.state, "submitted")

    def test_manager_can_approve(self):
        """Test manager can approve submitted assessments."""
        pathway = self.env["spp.graduation.pathway"].create(
            {
                "name": "Test Pathway",
            }
        )
        assessment = self.env["spp.graduation.assessment"].create(
            {
                "pathway_id": pathway.id,
                "partner_id": self.beneficiary.id,
                "assessor_id": self.user.id,
            }
        )
        assessment.action_submit()
        assessment.with_user(self.manager).action_approve()
        self.assertEqual(assessment.state, "approved")
        self.assertEqual(assessment.approved_by_id, self.manager)

    def test_manager_can_reject(self):
        """Test manager can reject submitted assessments."""
        pathway = self.env["spp.graduation.pathway"].create(
            {
                "name": "Test Pathway",
            }
        )
        assessment = self.env["spp.graduation.assessment"].create(
            {
                "pathway_id": pathway.id,
                "partner_id": self.beneficiary.id,
                "assessor_id": self.user.id,
            }
        )
        assessment.action_submit()
        assessment.with_user(self.manager).action_reject()
        self.assertEqual(assessment.state, "rejected")

    # ──────────────────────────────────────────────────────────────────────────
    # Approval boundary — a graduation USER must not approve (or otherwise drive
    # the approval workflow of) their own assessment, via the action methods OR
    # via direct RPC write/create of the workflow fields.
    # ──────────────────────────────────────────────────────────────────────────

    def _submitted_assessment_owned_by_user(self):
        pathway = self.env["spp.graduation.pathway"].create({"name": "Test Pathway"})
        assessment = (
            self.env["spp.graduation.assessment"]
            .with_user(self.user)
            .create(
                {
                    "pathway_id": pathway.id,
                    "partner_id": self.beneficiary.id,
                    "recommendation": "graduate",
                }
            )
        )
        assessment.action_submit()
        self.assertEqual(assessment.state, "submitted")
        return assessment

    def test_user_cannot_approve_own_assessment(self):
        """Reported self-approval: a user must not approve their own assessment."""
        assessment = self._submitted_assessment_owned_by_user()
        with self.assertRaises(AccessError):
            assessment.action_approve()
        self.assertEqual(assessment.state, "submitted")
        self.assertFalse(assessment.graduation_date)

    def test_user_cannot_reject_or_reset_own_assessment(self):
        assessment = self._submitted_assessment_owned_by_user()
        with self.assertRaises(AccessError):
            assessment.action_reject()
        with self.assertRaises(AccessError):
            assessment.action_reset_draft()
        self.assertEqual(assessment.state, "submitted")

    def test_user_cannot_write_approved_state_directly(self):
        """Raw-RPC bypass of the action methods must also be blocked."""
        assessment = self._submitted_assessment_owned_by_user()
        with self.assertRaises(AccessError):
            assessment.write({"state": "approved"})
        self.assertEqual(assessment.state, "submitted")

    def test_user_cannot_write_approval_fields_directly(self):
        assessment = self._submitted_assessment_owned_by_user()
        with self.assertRaises(AccessError):
            assessment.write({"graduation_date": fields.Date.today()})
        with self.assertRaises(AccessError):
            assessment.write({"approved_by_id": self.user.id})

    def test_user_cannot_create_non_draft_assessment(self):
        """Creating an already-approved assessment via RPC must be blocked."""
        pathway = self.env["spp.graduation.pathway"].create({"name": "Test Pathway"})
        with self.assertRaises(AccessError):
            self.env["spp.graduation.assessment"].with_user(self.user).create(
                {
                    "pathway_id": pathway.id,
                    "partner_id": self.beneficiary.id,
                    "state": "approved",
                    "graduation_date": fields.Date.today(),
                }
            )

    def test_manager_approve_sets_graduation_date(self):
        """Regression: a manager can still approve, and graduation_date is set for
        a 'graduate' recommendation."""
        assessment = self._submitted_assessment_owned_by_user()
        assessment.with_user(self.manager).action_approve()
        self.assertEqual(assessment.state, "approved")
        self.assertEqual(assessment.approved_by_id, self.manager)
        self.assertTrue(assessment.graduation_date)

    def test_user_can_edit_own_draft_content(self):
        """The guard must not over-block: a user can still edit non-workflow
        content on their own draft assessment."""
        pathway = self.env["spp.graduation.pathway"].create({"name": "Test Pathway"})
        assessment = (
            self.env["spp.graduation.assessment"]
            .with_user(self.user)
            .create({"pathway_id": pathway.id, "partner_id": self.beneficiary.id})
        )
        assessment.write({"recommendation": "graduate", "recommendation_notes": "ready"})
        self.assertEqual(assessment.recommendation, "graduate")

    def test_user_cannot_modify_submitted_assessment_content(self):
        """A user must not change assessment content once it is submitted — else
        they could flip the recommendation the manager is about to approve."""
        assessment = self._submitted_assessment_owned_by_user()
        with self.assertRaises(AccessError):
            assessment.write({"recommendation": "extend"})
        with self.assertRaises(AccessError):
            assessment.write({"recommendation_notes": "changed after submit"})
        self.assertEqual(assessment.recommendation, "graduate")

    def test_user_cannot_unsubmit_own_assessment(self):
        """A user may only move draft -> submitted; un-submitting is manager-only."""
        assessment = self._submitted_assessment_owned_by_user()
        with self.assertRaises(AccessError):
            assessment.write({"state": "draft"})
        self.assertEqual(assessment.state, "submitted")

    def test_user_cannot_create_assessment_for_another_assessor(self):
        """A user cannot create an assessment attributed to a different assessor
        (record-rule protection; documents the boundary)."""
        pathway = self.env["spp.graduation.pathway"].create({"name": "Test Pathway"})
        with self.assertRaises(AccessError):
            self.env["spp.graduation.assessment"].with_user(self.user).create(
                {
                    "pathway_id": pathway.id,
                    "partner_id": self.beneficiary.id,
                    "assessor_id": self.manager.id,
                }
            )

    # ──────────────────────────────────────────────────────────────────────────
    # Defensive workflow integration (#267): independent manager approval with
    # opt-out group, draft-only creation, submitted/terminal immutability
    # (content, assignment, responses), duplication as draft, and Form alignment.
    # ──────────────────────────────────────────────────────────────────────────

    def _create_draft_assessment(self, user, **extra_vals):
        vals = {
            "pathway_id": self.pathway.id,
            "partner_id": self.beneficiary.id,
            "recommendation": "graduate",
            "recommendation_notes": "Initial draft notes",
        }
        vals.update(extra_vals)
        return self.env["spp.graduation.assessment"].with_user(user).create(vals)

    def _create_response(self, user, assessment, criteria=None, score=0.8, is_met=True):
        return (
            self.env["spp.graduation.criteria.response"]
            .with_user(user)
            .create(
                {
                    "assessment_id": assessment.id,
                    "criteria_id": (criteria or self.criteria1).id,
                    "score": score,
                    "is_met": is_met,
                    "value": "Verified",
                    "notes": "Initial response",
                }
            )
        )

    def _create_self_approve_manager(self, login="test_grad_self_approve_mgr"):
        return self.env["res.users"].create(
            {
                "name": "Solo Graduation Manager",
                "login": login,
                "group_ids": [
                    Command.link(self.env.ref("base.group_user").id),
                    Command.link(self.env.ref("spp_graduation.group_spp_graduation_manager").id),
                    Command.link(self.env.ref("spp_graduation.group_spp_graduation_self_approve").id),
                ],
            }
        )

    def _create_user_with_self_approve_only(self, login="test_grad_user_self_approve_only"):
        return self.env["res.users"].create(
            {
                "name": "Graduation User Self-Approve Only",
                "login": login,
                "group_ids": [
                    Command.link(self.env.ref("base.group_user").id),
                    Command.link(self.env.ref("spp_graduation.group_spp_graduation_user").id),
                    Command.link(self.env.ref("spp_graduation.group_spp_graduation_self_approve").id),
                ],
            }
        )

    def test_self_approve_group_assigned_to_nobody_by_default(self):
        """Single-officer self-approval opt-out group must be unassigned and
        unimplied by default (including by manager and OpenSPP admin)."""
        group_self_approve = self.env.ref("spp_graduation.group_spp_graduation_self_approve")
        group_manager = self.env.ref("spp_graduation.group_spp_graduation_manager")
        group_admin = self.env.ref("spp_security.group_spp_admin")

        self.assertFalse(group_self_approve.user_ids)
        self.assertFalse(group_self_approve.implied_ids)
        self.assertNotIn(group_self_approve, group_manager.implied_ids)
        self.assertNotIn(group_self_approve, group_admin.implied_ids)
        self.assertFalse(self.user.has_group("spp_graduation.group_spp_graduation_self_approve"))
        self.assertFalse(self.manager.has_group("spp_graduation.group_spp_graduation_self_approve"))

    def test_user_with_self_approve_group_only_still_cannot_approve(self):
        """The self-approval opt-out group does not grant manager rights on its own."""
        user_opt = self._create_user_with_self_approve_only()
        assessment = self._create_draft_assessment(user_opt)
        assessment.with_user(user_opt).action_submit()

        self.assertFalse(assessment.with_user(user_opt).can_approve)
        with self.assertRaises(AccessError):
            assessment.with_user(user_opt).action_approve()
        self.assertEqual(assessment.state, "submitted")
        self.assertFalse(assessment.approved_by_id)
        self.assertFalse(assessment.graduation_date)

    def test_manager_cannot_approve_own_assessment(self):
        """Without the opt-out group, a graduation manager cannot approve an
        assessment where they are the assessor."""
        assessment = self._create_draft_assessment(self.manager)
        assessment.with_user(self.manager).action_submit()

        self.assertFalse(assessment.with_user(self.manager).can_approve)
        with self.assertRaises(AccessError):
            assessment.with_user(self.manager).action_approve()
        self.assertEqual(assessment.state, "submitted")
        self.assertFalse(assessment.approved_by_id)
        self.assertFalse(assessment.graduation_date)

    def test_independent_manager_can_approve_other_managers_assessment(self):
        """A second graduation manager independent of the assessor can approve."""
        assessment = self._create_draft_assessment(self.manager)
        assessment.with_user(self.manager).action_submit()

        self.assertTrue(assessment.with_user(self.manager2).can_approve)
        assessment.with_user(self.manager2).action_approve()
        self.assertEqual(assessment.state, "approved")
        self.assertEqual(assessment.approved_by_id, self.manager2)
        self.assertTrue(assessment.approved_date)
        self.assertEqual(assessment.graduation_date, fields.Date.today())

    def test_manager_with_self_approve_opt_out_can_approve_own_assessment(self):
        """A graduation manager explicitly granted the single-officer opt-out
        group can approve their own submitted assessment."""
        solo_manager = self._create_self_approve_manager()
        assessment = self._create_draft_assessment(solo_manager)
        assessment.with_user(solo_manager).action_submit()

        self.assertTrue(assessment.with_user(solo_manager).can_approve)
        assessment.with_user(solo_manager).action_approve()
        self.assertEqual(assessment.state, "approved")
        self.assertEqual(assessment.approved_by_id, solo_manager)
        self.assertEqual(assessment.graduation_date, fields.Date.today())

    def test_admin_without_self_approve_opt_out_cannot_approve_own_assessment(self):
        """OpenSPP admin inherits manager rights, not self-approval opt-out."""
        admin = self.env["res.users"].create(
            {
                "name": "Ordinary SPP Admin",
                "login": "test_ordinary_spp_admin_grad",
                "group_ids": [
                    Command.link(self.env.ref("base.group_user").id),
                    Command.link(self.env.ref("spp_security.group_spp_admin").id),
                ],
            }
        )
        self.assertTrue(admin.has_group("spp_graduation.group_spp_graduation_manager"))
        self.assertFalse(admin.has_group("spp_graduation.group_spp_graduation_self_approve"))

        own_assessment = self._create_draft_assessment(admin)
        own_assessment.with_user(admin).action_submit()
        self.assertFalse(own_assessment.with_user(admin).can_approve)
        with self.assertRaises(AccessError):
            own_assessment.with_user(admin).action_approve()
        self.assertEqual(own_assessment.state, "submitted")

        other_assessment = self._create_draft_assessment(self.user)
        other_assessment.with_user(self.user).action_submit()
        other_assessment.with_user(admin).action_approve()
        self.assertEqual(other_assessment.state, "approved")
        self.assertEqual(other_assessment.approved_by_id, admin)

    def test_manager_cannot_approve_unassigned_assessment_without_opt_out(self):
        """Clearing assessor_id in draft must not bypass independent approval."""
        assessment = self._create_draft_assessment(self.manager, assessor_id=False)
        assessment.with_user(self.manager).action_submit()

        self.assertFalse(assessment.with_user(self.manager2).can_approve)
        with self.assertRaises(AccessError):
            assessment.with_user(self.manager2).action_approve()
        self.assertEqual(assessment.state, "submitted")

        solo_manager = self._create_self_approve_manager("test_grad_solo_unassigned")
        self.assertTrue(assessment.with_user(solo_manager).can_approve)
        assessment.with_user(solo_manager).action_approve()
        self.assertEqual(assessment.state, "approved")

    def test_manager_can_reject_and_reset_own_submitted_assessment(self):
        """Rejection and reset-to-draft remain manager-only (allowed for any manager)."""
        assessment = self._create_draft_assessment(self.manager)
        assessment.with_user(self.manager).action_submit()

        assessment.with_user(self.manager).action_reset_draft()
        self.assertEqual(assessment.state, "draft")

        assessment.with_user(self.manager).action_submit()
        assessment.with_user(self.manager).action_reject()
        self.assertEqual(assessment.state, "rejected")

        assessment.with_user(self.manager).action_reset_draft()
        self.assertEqual(assessment.state, "draft")

    def test_manager_cannot_create_non_draft_or_preset_approval_fields(self):
        """Interactive creation must start in draft for managers as well as users."""
        Assessment = self.env["spp.graduation.assessment"].with_user(self.manager)
        for bad_state in ("submitted", "approved", "rejected", False):
            with self.assertRaises(AccessError):
                Assessment.create(
                    {
                        "pathway_id": self.pathway.id,
                        "partner_id": self.beneficiary.id,
                        "state": bad_state,
                    }
                )
        for field_vals in (
            {"approved_by_id": self.manager2.id},
            {"approved_date": fields.Datetime.now()},
            {"graduation_date": fields.Date.today()},
        ):
            with self.assertRaises(AccessError):
                Assessment.create(
                    {
                        "pathway_id": self.pathway.id,
                        "partner_id": self.beneficiary.id,
                        **field_vals,
                    }
                )

    def test_default_context_cannot_bypass_draft_creation(self):
        """Passing default_state or default approval fields in context must not bypass draft creation."""
        for actor in (self.user, self.manager):
            with self.assertRaises(AccessError):
                self.env["spp.graduation.assessment"].with_user(actor).with_context(default_state="approved").create(
                    {
                        "pathway_id": self.pathway.id,
                        "partner_id": self.beneficiary.id,
                    }
                )
            with self.assertRaises(AccessError):
                self.env["spp.graduation.assessment"].with_user(actor).with_context(
                    default_graduation_date=fields.Date.today()
                ).create(
                    {
                        "pathway_id": self.pathway.id,
                        "partner_id": self.beneficiary.id,
                    }
                )

    def test_manager_cannot_bypass_workflow_actions_via_direct_write(self):
        """Managers must use workflow actions rather than direct state/approval writes."""
        assessment = self._create_draft_assessment(self.manager)
        with self.assertRaises(AccessError):
            assessment.with_user(self.manager).write({"state": "approved"})

        assessment.with_user(self.manager).action_submit()
        for bad_vals in (
            {"state": "approved"},
            {"state": "rejected"},
            {"state": "draft"},
            {"approved_by_id": self.manager2.id},
            {"approved_date": fields.Datetime.now()},
            {"graduation_date": fields.Date.today()},
        ):
            with self.assertRaises(AccessError):
                assessment.with_user(self.manager2).write(bad_vals)
        self.assertEqual(assessment.state, "submitted")

        assessment.with_user(self.manager2).action_approve()
        with self.assertRaises(AccessError):
            assessment.with_user(self.manager2).write({"state": "draft"})
        self.assertEqual(assessment.state, "approved")

    def test_draft_editing_and_reset_to_draft_preserved_for_user_and_manager(self):
        """Drafts remain editable (content, responses, and manager assignment),
        including after a manager resets a submitted assessment back to draft."""
        assessment = self._create_draft_assessment(self.user)
        response = self._create_response(self.user, assessment, criteria=self.criteria1, score=0.6, is_met=False)

        assessment.with_user(self.user).write(
            {
                "recommendation": "extend",
                "recommendation_notes": "Updated draft notes",
                "response_ids": [
                    Command.create(
                        {
                            "criteria_id": self.criteria2.id,
                            "score": 0.7,
                            "is_met": True,
                        }
                    )
                ],
            }
        )
        response.with_user(self.user).write({"score": 0.9, "is_met": True, "notes": "Updated response"})
        self.assertEqual(len(assessment.response_ids), 2)
        extra_response = assessment.response_ids - response
        extra_response.with_user(self.user).unlink()
        self.assertEqual(len(assessment.response_ids), 1)

        # Submit, then reset to draft so editing is restored
        assessment.with_user(self.user).action_submit()
        assessment.with_user(self.manager).action_reset_draft()

        assessment.with_user(self.user).write({"recommendation": "graduate"})
        response.with_user(self.user).write({"score": 1.0})
        assessment.with_user(self.manager).write({"assessor_id": self.manager.id})
        self.assertEqual(assessment.recommendation, "graduate")
        self.assertEqual(response.score, 1.0)
        self.assertEqual(assessment.assessor_id, self.manager)

    def _assert_non_draft_locked_for_actor(self, assessment, response, draft_assessment, actor):
        """Assert content, assignment, and direct/O2M response mutations are blocked."""
        other_date = fields.Date.today() - timedelta(days=1)
        for blocked_vals in (
            {"partner_id": self.beneficiary2.id},
            {"pathway_id": self.pathway2.id},
            {"assessment_date": other_date},
            {"assessor_id": self.manager2.id},
            {"recommendation": "defer"},
            {"recommendation_notes": "Tampered after submit"},
            {"company_id": self.env.company.id},
            {"response_ids": [Command.create({"criteria_id": self.criteria2.id, "score": 0.5})]},
            {"response_ids": [Command.update(response.id, {"score": 0.1})]},
            {"response_ids": [Command.delete(response.id)]},
        ):
            with self.assertRaises(AccessError):
                assessment.with_user(actor).write(blocked_vals)

        # Direct response create (explicit & context default), write, unlink, and re-parenting
        Response = self.env["spp.graduation.criteria.response"].with_user(actor)
        with self.assertRaises(AccessError):
            Response.create(
                {
                    "assessment_id": assessment.id,
                    "criteria_id": self.criteria2.id,
                    "score": 0.5,
                }
            )
        with self.assertRaises(AccessError):
            Response.with_context(default_assessment_id=assessment.id).create(
                {
                    "criteria_id": self.criteria2.id,
                    "score": 0.5,
                }
            )
        with self.assertRaises(AccessError):
            response.with_user(actor).write({"score": 0.1, "is_met": False, "notes": "Tampered"})
        with self.assertRaises(AccessError):
            response.with_user(actor).write({"assessment_id": draft_assessment.id})
        with self.assertRaises(AccessError):
            response.with_user(actor).unlink()

        # Re-parenting a draft response onto a locked assessment must also fail
        draft_response = self._create_response(actor, draft_assessment, criteria=self.criteria2, score=0.4)
        with self.assertRaises(AccessError):
            draft_response.with_user(actor).write({"assessment_id": assessment.id})
        draft_response.with_user(actor).unlink()

    def test_submitted_rejected_approved_immutability_for_user_and_manager(self):
        """Content, assignment, and responses are immutable outside draft for both
        users and managers across submitted, rejected, and approved states."""
        user_draft = self._create_draft_assessment(self.user)
        mgr_draft = self._create_draft_assessment(self.manager)

        # Submitted
        submitted = self._create_draft_assessment(self.user)
        submitted_resp = self._create_response(self.user, submitted)
        submitted.with_user(self.user).action_submit()
        self._assert_non_draft_locked_for_actor(submitted, submitted_resp, user_draft, self.user)
        self._assert_non_draft_locked_for_actor(submitted, submitted_resp, mgr_draft, self.manager)

        # Rejected
        rejected = self._create_draft_assessment(self.user)
        rejected_resp = self._create_response(self.user, rejected)
        rejected.with_user(self.user).action_submit()
        rejected.with_user(self.manager).action_reject()
        self._assert_non_draft_locked_for_actor(rejected, rejected_resp, user_draft, self.user)
        self._assert_non_draft_locked_for_actor(rejected, rejected_resp, mgr_draft, self.manager)

        # Approved
        approved = self._create_draft_assessment(self.user)
        approved_resp = self._create_response(self.user, approved)
        approved.with_user(self.user).action_submit()
        approved.with_user(self.manager).action_approve()
        self._assert_non_draft_locked_for_actor(approved, approved_resp, user_draft, self.user)
        self._assert_non_draft_locked_for_actor(approved, approved_resp, mgr_draft, self.manager)

    def test_chatter_still_allowed_on_submitted_and_approved_assessments(self):
        """Non-content chatter writes continue to work on submitted and approved records."""
        assessment = self._create_draft_assessment(self.user)
        assessment.with_user(self.user).action_submit()
        assessment.with_user(self.user).message_post(body="Submitted for manager review")
        assessment.with_user(self.manager).message_post(body="Reviewed by manager")
        assessment.with_user(self.manager).action_approve()
        assessment.with_user(self.manager).message_post(body="Post-approval follow-up")

    def test_duplication_starts_as_draft_for_user_and_manager(self):
        """Duplicating a submitted or approved assessment produces a clean draft."""
        assessment = self._create_draft_assessment(self.user)
        self._create_response(self.user, assessment)
        assessment.with_user(self.user).action_submit()

        user_copy_submitted = assessment.with_user(self.user).copy()
        self.assertEqual(user_copy_submitted.state, "draft")
        self.assertEqual(user_copy_submitted.assessor_id, self.user)
        self.assertFalse(user_copy_submitted.approved_by_id)
        self.assertFalse(user_copy_submitted.approved_date)
        self.assertFalse(user_copy_submitted.graduation_date)
        self.assertFalse(user_copy_submitted.monitoring_end_date)
        self.assertFalse(user_copy_submitted.response_ids)
        user_copy_submitted.with_user(self.user).write({"recommendation_notes": "Editable duplicate"})

        assessment.with_user(self.manager).action_approve()
        self.assertTrue(assessment.approved_by_id)
        self.assertTrue(assessment.graduation_date)
        self.assertTrue(assessment.monitoring_end_date)

        user_copy_approved = assessment.with_user(self.user).copy()
        self.assertEqual(user_copy_approved.state, "draft")
        self.assertEqual(user_copy_approved.assessor_id, self.user)
        self.assertFalse(user_copy_approved.approved_by_id)
        self.assertFalse(user_copy_approved.approved_date)
        self.assertFalse(user_copy_approved.graduation_date)
        self.assertFalse(user_copy_approved.monitoring_end_date)

        manager_copy_approved = assessment.with_user(self.manager).copy()
        self.assertEqual(manager_copy_approved.state, "draft")
        self.assertEqual(manager_copy_approved.assessor_id, self.manager)
        self.assertFalse(manager_copy_approved.approved_by_id)
        self.assertFalse(manager_copy_approved.approved_date)
        self.assertFalse(manager_copy_approved.graduation_date)
        self.assertFalse(manager_copy_approved.monitoring_end_date)

        for actor in (self.user, self.manager):
            with self.assertRaises(AccessError):
                assessment.with_user(actor).copy(default={"state": "approved"})
            with self.assertRaises(AccessError):
                assessment.with_user(actor).copy(default={"graduation_date": fields.Date.today()})

    def test_form_draft_creation_and_editing_by_user(self):
        """Ordinary user can create and edit a draft assessment and its responses via Form."""
        form = Form(self.env["spp.graduation.assessment"].with_user(self.user))
        form.partner_id = self.beneficiary
        form.pathway_id = self.pathway
        form.recommendation = "graduate"
        form.recommendation_notes = "Created via form"
        with form.response_ids.new() as line:
            line.criteria_id = self.criteria1
            line.score = 0.85
            line.is_met = True
            line.value = "Above threshold"
            line.notes = "Form response"
        assessment = form.save()

        self.assertEqual(assessment.state, "draft")
        self.assertEqual(assessment.assessor_id, self.user)
        self.assertEqual(len(assessment.response_ids), 1)
        self.assertAlmostEqual(assessment.readiness_score, 0.85, places=2)

        edit_form = Form(assessment.with_user(self.user))
        edit_form.recommendation_notes = "Edited via form"
        with edit_form.response_ids.edit(0) as line:
            line.score = 0.95
        with edit_form.response_ids.new() as line:
            line.criteria_id = self.criteria2
            line.score = 0.75
            line.is_met = True
        edit_form.save()
        self.assertEqual(assessment.recommendation_notes, "Edited via form")
        self.assertEqual(len(assessment.response_ids), 2)

        trim_form = Form(assessment.with_user(self.user))
        trim_form.response_ids.remove(1)
        trim_form.save()
        self.assertEqual(len(assessment.response_ids), 1)

        resp_form = Form(assessment.response_ids[0].with_user(self.user))
        resp_form.score = 0.9
        resp_form.notes = "Updated via standalone response form"
        resp_form.save()
        self.assertAlmostEqual(assessment.response_ids[0].score, 0.9, places=2)

    def _assert_form_readonly_for_actor(self, assessment, response, actor):
        other_date = fields.Date.today() - timedelta(days=2)
        form = Form(assessment.with_user(actor))
        with self.assertRaises(AssertionError):
            form.partner_id = self.beneficiary2
        with self.assertRaises(AssertionError):
            form.pathway_id = self.pathway2
        with self.assertRaises(AssertionError):
            form.assessment_date = other_date
        with self.assertRaises(AssertionError):
            form.assessor_id = self.manager2
        with self.assertRaises(AssertionError):
            form.recommendation = "defer"
        with self.assertRaises(AssertionError):
            form.recommendation_notes = "Blocked in form"
        with self.assertRaises(AssertionError):
            with form.response_ids.new() as line:
                line.criteria_id = self.criteria2
        with self.assertRaises(AssertionError):
            with form.response_ids.edit(0) as line:
                line.score = 0.1
        with self.assertRaises(AssertionError):
            form.response_ids.remove(0)

        resp_form = Form(response.with_user(actor))
        with self.assertRaises(AssertionError):
            resp_form.score = 0.1
        with self.assertRaises(AssertionError):
            resp_form.is_met = False
        with self.assertRaises(AssertionError):
            resp_form.value = "Tampered"
        with self.assertRaises(AssertionError):
            resp_form.notes = "Tampered"

    def test_form_readonly_states_aligned_with_orm_and_reset_workflow(self):
        """Form readonly states match ORM across submitted, rejected, approved,
        and become editable again after manager reset to draft."""
        assessment = self._create_draft_assessment(self.user)
        response = self._create_response(self.user, assessment)

        # Submitted: readonly for both user and manager
        assessment.with_user(self.user).action_submit()
        self._assert_form_readonly_for_actor(assessment, response, self.user)
        self._assert_form_readonly_for_actor(assessment, response, self.manager)

        # Reset to draft: editable again via Form (including manager assignment)
        assessment.with_user(self.manager).action_reset_draft()
        user_draft_form = Form(assessment.with_user(self.user))
        user_draft_form.recommendation_notes = "Edited after reset"
        with user_draft_form.response_ids.edit(0) as line:
            line.score = 0.95
        user_draft_form.save()
        self.assertEqual(assessment.recommendation_notes, "Edited after reset")

        mgr_draft_form = Form(assessment.with_user(self.manager))
        mgr_draft_form.assessor_id = self.user
        mgr_draft_form.save()

        # Rejected: readonly for both user and manager
        assessment.with_user(self.user).action_submit()
        assessment.with_user(self.manager).action_reject()
        self._assert_form_readonly_for_actor(assessment, response, self.user)
        self._assert_form_readonly_for_actor(assessment, response, self.manager)

        # Reset from rejected -> resubmit -> approve: readonly in approved
        assessment.with_user(self.manager).action_reset_draft()
        assessment.with_user(self.user).action_submit()
        assessment.with_user(self.manager).action_approve()
        self._assert_form_readonly_for_actor(assessment, response, self.user)
        self._assert_form_readonly_for_actor(assessment, response, self.manager)

    def test_form_can_approve_and_view_definition_aligned(self):
        """Form can_approve state, Approve button visibility, field readonly
        modifiers, and status banners match the workflow rules."""
        solo_manager = self._create_self_approve_manager("test_grad_form_solo_mgr")

        # Assessment by ordinary user
        user_assessment = self._create_draft_assessment(self.user)
        self.assertFalse(Form(user_assessment.with_user(self.user)).can_approve)
        self.assertFalse(Form(user_assessment.with_user(self.manager)).can_approve)

        user_assessment.with_user(self.user).action_submit()
        self.assertFalse(Form(user_assessment.with_user(self.user)).can_approve)
        self.assertTrue(Form(user_assessment.with_user(self.manager)).can_approve)

        # Assessment by manager: cannot self-approve without opt-out, other manager can
        mgr_assessment = self._create_draft_assessment(self.manager)
        mgr_assessment.with_user(self.manager).action_submit()
        self.assertFalse(Form(mgr_assessment.with_user(self.manager)).can_approve)
        self.assertTrue(Form(mgr_assessment.with_user(self.manager2)).can_approve)

        # Assessment by solo manager with opt-out group
        solo_assessment = self._create_draft_assessment(solo_manager)
        solo_assessment.with_user(solo_manager).action_submit()
        self.assertTrue(Form(solo_assessment.with_user(solo_manager)).can_approve)

        # Approved assessment: can_approve becomes False
        user_assessment.with_user(self.manager).action_approve()
        self.assertFalse(Form(user_assessment.with_user(self.manager)).can_approve)

        # Inspect compiled form view arch for ordinary user vs manager
        user_arch = etree.fromstring(
            self.env["spp.graduation.assessment"].with_user(self.user).get_view(view_type="form")["arch"]
        )
        self.assertFalse(user_arch.xpath("//button[@name='action_approve']"))

        mgr_arch = etree.fromstring(
            self.env["spp.graduation.assessment"].with_user(self.manager).get_view(view_type="form")["arch"]
        )
        approve_btns = mgr_arch.xpath("//button[@name='action_approve']")
        self.assertEqual(len(approve_btns), 1)
        self.assertEqual(approve_btns[0].get("invisible"), "state != 'submitted' or not can_approve")

        for field_name in (
            "partner_id",
            "pathway_id",
            "assessment_date",
            "assessor_id",
            "response_ids",
            "recommendation",
            "recommendation_notes",
        ):
            nodes = mgr_arch.xpath(f"//field[@name='{field_name}']")
            self.assertTrue(nodes, f"Missing field {field_name} in assessment form view")
            self.assertEqual(nodes[0].get("readonly"), "state != 'draft'")

        submitted_banner_text = " ".join(mgr_arch.xpath("//div[@invisible=\"state != 'submitted'\"]//text()"))
        self.assertIn("independent graduation manager", submitted_banner_text.lower())
        self.assertIn("reset it to draft", submitted_banner_text.lower())
