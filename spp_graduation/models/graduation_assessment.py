from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


class GraduationAssessment(models.Model):
    _name = "spp.graduation.assessment"
    _description = "Graduation Assessment"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "assessment_date desc"
    _check_company_auto = True

    name = fields.Char(
        compute="_compute_name",
        store=True,
    )

    partner_id = fields.Many2one(
        "res.partner",
        string="Beneficiary",
        required=True,
        tracking=True,
        domain=[("is_registrant", "=", True)],
    )
    pathway_id = fields.Many2one(
        "spp.graduation.pathway",
        required=True,
        tracking=True,
        check_company=True,
    )

    assessment_date = fields.Date(
        required=True,
        default=fields.Date.today,
        tracking=True,
    )
    assessor_id = fields.Many2one(
        "res.users",
        string="Assessor",
        default=lambda self: self.env.user,
        tracking=True,
        copy=False,
    )

    # Criteria responses
    response_ids = fields.One2many(
        "spp.graduation.criteria.response",
        "assessment_id",
        string="Responses",
    )

    # Computed scores
    readiness_score = fields.Float(
        compute="_compute_scores",
        store=True,
        help="Overall readiness score (0-1)",
    )
    is_required_criteria_met = fields.Boolean(
        compute="_compute_scores",
        store=True,
    )

    # Recommendation
    recommendation = fields.Selection(
        [
            ("graduate", "Ready to Graduate"),
            ("extend", "Extend Participation"),
            ("exit", "Exit (Non-graduation)"),
            ("defer", "Defer Assessment"),
        ],
        tracking=True,
    )

    recommendation_notes = fields.Text()

    # Approval workflow
    state = fields.Selection(
        [
            ("draft", "Draft"),
            ("submitted", "Submitted"),
            ("approved", "Approved"),
            ("rejected", "Rejected"),
        ],
        default="draft",
        tracking=True,
        copy=False,
    )

    approved_by_id = fields.Many2one("res.users", string="Approved By", copy=False)
    approved_date = fields.Datetime(copy=False)

    # Graduation outcome
    graduation_date = fields.Date(copy=False)
    monitoring_end_date = fields.Date(
        compute="_compute_monitoring_end",
        store=True,
    )

    can_approve = fields.Boolean(
        compute="_compute_can_approve",
    )

    company_id = fields.Many2one("res.company", default=lambda self: self.env.company)

    @api.depends("partner_id", "pathway_id")
    def _compute_name(self):
        for rec in self:
            if rec.partner_id and rec.pathway_id:
                rec.name = f"{rec.partner_id.name} - {rec.pathway_id.name}"
            else:
                rec.name = "New Assessment"

    @api.depends(
        "response_ids.score",
        "response_ids.criteria_id.weight",
        "response_ids.criteria_id.is_required",
    )
    def _compute_scores(self):
        for assessment in self:
            if not assessment.response_ids:
                assessment.readiness_score = 0
                assessment.is_required_criteria_met = False
                continue

            total_weight = sum(r.criteria_id.weight for r in assessment.response_ids)
            weighted_score = sum(r.score * r.criteria_id.weight for r in assessment.response_ids)

            assessment.readiness_score = (weighted_score / total_weight) if total_weight else 0

            # Check required criteria
            required_responses = assessment.response_ids.filtered(lambda r: r.criteria_id.is_required)
            assessment.is_required_criteria_met = all(r.is_met for r in required_responses)

    @api.depends("graduation_date", "pathway_id.post_graduation_monitoring_months")
    def _compute_monitoring_end(self):
        for rec in self:
            if rec.graduation_date and rec.pathway_id.post_graduation_monitoring_months:
                rec.monitoring_end_date = rec.graduation_date + relativedelta(
                    months=rec.pathway_id.post_graduation_monitoring_months
                )
            else:
                rec.monitoring_end_date = False

    # Cursor cache key tracking record IDs undergoing an internal workflow write.
    _WORKFLOW_WRITE_CACHE_KEY = "spp_graduation_workflow_write_ids"

    # Fields only the approval workflow (or system/su contexts) may set — they
    # record the approval outcome and must never be edited directly via RPC.
    _MANAGER_ONLY_FIELDS = ("approved_by_id", "approved_date", "graduation_date")

    # Assessment content, responses, and assignment. Once the assessment leaves
    # draft it is awaiting review or finalized, so interactive users (including
    # managers) must reset it to draft before making changes. Only business
    # fields are frozen — technical/chatter writes are unaffected.
    _LOCKED_CONTENT_FIELDS = (
        "partner_id",
        "pathway_id",
        "assessment_date",
        "assessor_id",
        "recommendation",
        "recommendation_notes",
        "response_ids",
        "company_id",
    )

    def _get_locked_content_fields(self):
        return self._LOCKED_CONTENT_FIELDS

    def _is_graduation_manager(self):
        """True for graduation managers and for superuser/sudo (system) contexts.

        Approve/reject/reset are manager-only. The superuser/sudo exemption keeps
        programmatic and system flows working; real end users are always checked
        against the manager group.
        """
        return self.env.su or self.env.user.has_group("spp_graduation.group_spp_graduation_manager")

    def _can_self_approve(self):
        """True when the caller is explicitly opted in to self-approval.

        Requires both the Graduation Manager role and the single-officer opt-in
        override group (assigned to nobody by default).
        """
        return self.env.su or (
            self.env.user.has_group("spp_graduation.group_spp_graduation_manager")
            and self.env.user.has_group("spp_graduation.group_spp_graduation_self_approve")
        )

    def _can_user_approve_record(self, rec):
        if not self._is_graduation_manager():
            return False
        if self.env.su:
            return True
        if not rec.assessor_id or rec.assessor_id == self.env.user:
            return self._can_self_approve()
        return True

    @api.depends("state", "assessor_id")
    @api.depends_context("uid")
    def _compute_can_approve(self):
        for rec in self:
            rec.can_approve = rec.state == "submitted" and self._can_user_approve_record(rec)

    def _ensure_graduation_manager(self):
        if not self._is_graduation_manager():
            raise AccessError(_("Only graduation managers can approve, reject, or reset graduation assessments."))

    def _write_workflow(self, vals):
        """Perform an internal state/outcome write from workflow action methods.

        Uses a transaction-local cursor cache marker instead of sudo() so record
        rules, multi-company rules, ACLs, chatter tracking, and audit hooks still
        execute as the real caller while remaining unforgeable from RPC.
        """
        if not self:
            return True
        allowed = self.env.cr.cache.setdefault(self._WORKFLOW_WRITE_CACHE_KEY, set())
        added = set(self.ids) - allowed
        allowed.update(added)
        try:
            return self.write(vals)
        finally:
            allowed.difference_update(added)

    def _is_workflow_write(self, vals):
        allowed = self.env.cr.cache.get(self._WORKFLOW_WRITE_CACHE_KEY)
        if not allowed or not self.ids:
            return False
        workflow_fields = {"state", *self._MANAGER_ONLY_FIELDS}
        return set(self.ids) <= allowed and set(vals) <= workflow_fields

    def action_submit(self):
        for rec in self:
            if rec.state != "draft":
                raise UserError(_("Only draft assessments can be submitted."))
        self._write_workflow({"state": "submitted"})

    def action_approve(self):
        self._ensure_graduation_manager()
        for rec in self:
            if rec.state != "submitted":
                raise UserError(_("Only submitted assessments can be approved."))
            if not self._can_user_approve_record(rec):
                if not rec.assessor_id:
                    raise AccessError(
                        _(
                            "An assessor must be assigned before a graduation assessment "
                            "can be approved without self-approval permission."
                        )
                    )
                raise AccessError(
                    _(
                        "You cannot approve a graduation assessment where you are the assessor. "
                        "Another graduation manager must approve it."
                    )
                )
        now = fields.Datetime.now()
        today = fields.Date.today()
        for rec in self:
            vals = {
                "state": "approved",
                "approved_by_id": self.env.user.id,
                "approved_date": now,
            }
            if rec.recommendation == "graduate":
                vals["graduation_date"] = today
            rec._write_workflow(vals)

    def action_reject(self):
        self._ensure_graduation_manager()
        for rec in self:
            if rec.state != "submitted":
                raise UserError(_("Only submitted assessments can be rejected."))
        self._write_workflow({"state": "rejected"})

    def action_reset_draft(self):
        self._ensure_graduation_manager()
        for rec in self:
            if rec.state not in ("submitted", "rejected"):
                raise UserError(_("Only submitted or rejected assessments can be reset to draft."))
        self._write_workflow({"state": "draft"})

    @api.model_create_multi
    def create(self, vals_list):
        # All interactive users (including managers) must create assessments in
        # draft and may not preset approval outcome fields via vals or context.
        if not self.env.su:
            default_state = self.env.context.get("default_state")
            has_default_state = "default_state" in self.env.context
            for vals in vals_list:
                forbidden = [
                    f
                    for f in self._MANAGER_ONLY_FIELDS
                    if vals.get(f) or (f not in vals and self.env.context.get(f"default_{f}"))
                ]
                if forbidden:
                    raise AccessError(
                        _("Assessment approval fields cannot be set on creation: %s.") % ", ".join(forbidden)
                    )
                if "state" in vals:
                    effective_state = vals["state"]
                elif has_default_state:
                    effective_state = default_state
                else:
                    effective_state = "draft"
                if effective_state != "draft":
                    raise AccessError(_("Graduation assessments must be created in draft state."))
        return super().create(vals_list)

    def write(self, vals):
        # Enforce workflow boundaries at the ORM for all interactive users
        # (including managers) so RPC calls cannot bypass workflow actions or
        # alter non-draft assessments without resetting them to draft.
        if not self.env.su:
            is_workflow_write = self._is_workflow_write(vals)
            if not is_workflow_write:
                forbidden = [f for f in self._MANAGER_ONLY_FIELDS if f in vals]
                if forbidden:
                    raise AccessError(
                        _("Assessment approval fields cannot be edited directly: %s.") % ", ".join(forbidden)
                    )
            locked_fields = self._get_locked_content_fields()
            if any(f in vals for f in locked_fields):
                for rec in self:
                    if rec.state != "draft":
                        raise AccessError(
                            _(
                                "A graduation assessment can only be edited while it is in draft. "
                                "A graduation manager must reset it to draft to make changes."
                            )
                        )
            if "state" in vals and not is_workflow_write:
                new_state = vals["state"]
                for rec in self:
                    if new_state != rec.state and (rec.state, new_state) != ("draft", "submitted"):
                        raise AccessError(
                            _(
                                "Use the graduation workflow actions to change an assessment's state; "
                                "direct state updates are only allowed when submitting a draft."
                            )
                        )
        return super().write(vals)


class GraduationCriteriaResponse(models.Model):
    _name = "spp.graduation.criteria.response"
    _description = "Criteria Response"

    assessment_id = fields.Many2one(
        "spp.graduation.assessment",
        required=True,
        ondelete="cascade",
    )
    assessment_state = fields.Selection(
        related="assessment_id.state",
        readonly=True,
    )
    criteria_id = fields.Many2one(
        "spp.graduation.criteria",
        required=True,
    )

    score = fields.Float(
        help="Score from 0 to 1",
    )
    is_met = fields.Boolean()

    value = fields.Char(help="Actual value observed")
    notes = fields.Text()
    evidence_attachment_ids = fields.Many2many(
        "ir.attachment",
        relation="spp_graduation_response_attachment_rel",
        string="Evidence Attachments",
    )

    @api.constrains("score")
    def _check_score_range(self):
        for response in self:
            if response.score < 0 or response.score > 1:
                raise ValidationError(_("Score must be between 0 and 1. Got %(score)s.", score=response.score))

    def _ensure_assessment_editable(self, assessments):
        if self.env.su:
            return
        for assessment in assessments:
            if assessment.state != "draft":
                raise AccessError(
                    _(
                        "Criteria responses can only be modified while the graduation "
                        "assessment is in draft. A graduation manager must reset the "
                        "assessment to draft to make changes."
                    )
                )

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            default_assessment_id = self.env.context.get("default_assessment_id")
            assessment_ids = set()
            for vals in vals_list:
                assessment_id = vals["assessment_id"] if "assessment_id" in vals else default_assessment_id
                if assessment_id:
                    assessment_ids.add(assessment_id)
            if assessment_ids:
                assessments = self.env["spp.graduation.assessment"].browse(sorted(assessment_ids))
                self._ensure_assessment_editable(assessments)
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            assessments = self.mapped("assessment_id")
            target_assessment_id = vals.get("assessment_id")
            if target_assessment_id:
                assessments |= self.env["spp.graduation.assessment"].browse(target_assessment_id)
            self._ensure_assessment_editable(assessments)
        return super().write(vals)

    def unlink(self):
        if not self.env.su:
            self._ensure_assessment_editable(self.mapped("assessment_id"))
        return super().unlink()
