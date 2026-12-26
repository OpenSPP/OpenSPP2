# Part of OpenSPP. See LICENSE file for full copyright and licensing details.
import logging

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from . import constants

_logger = logging.getLogger(__name__)


class SPPProgram(models.Model):
    _inherit = [
        "mail.thread",
        "mail.activity.mixin",
        "spp.job.relate.mixin",
        "spp.refreshable.mixin",
        # "disable.edit.mixin",
    ]
    _name = "spp.program"
    _description = "Program"
    _order = "id desc"
    _check_company_auto = True

    MANAGER_ELIGIBILITY = constants.MANAGER_ELIGIBILITY
    MANAGER_CYCLE = constants.MANAGER_CYCLE
    MANAGER_PROGRAM = constants.MANAGER_PROGRAM
    MANAGER_ENTITLEMENT = constants.MANAGER_ENTITLEMENT
    MANAGER_DEDUPLICATION = constants.MANAGER_DEDUPLICATION
    MANAGER_NOTIFICATION = constants.MANAGER_NOTIFICATION
    MANAGER_PAYMENT = constants.MANAGER_PAYMENT
    MANAGER_COMPLIANCE = constants.MANAGER_COMPLIANCE

    MANAGER_MODELS = constants.MANAGER_MODELS
    # DISABLE_EDIT_DOMAIN = [("state", "=", "ended")]

    # TODO: Associate a Wallet to each program using the accounting module
    # TODO: (For later) Associate a Warehouse to each program using the stock module for in-kind programs

    @api.model
    def _default_journal_id(self):
        journals = self.env["account.journal"].search(
            [("is_beneficiary_disb", "=", True), ("type", "in", ("bank", "cash"))]
        )
        if journals:
            return journals[0].id
        else:
            return None

    name = fields.Char(required=True)
    description = fields.Text(string="description")
    company_id = fields.Many2one("res.company", default=lambda self: self.env.company)
    target_type = fields.Selection(selection=[("group", "Group"), ("individual", "Individual")], default="group")

    # Access control fields
    can_edit_configuration = fields.Boolean(
        compute="_compute_can_edit_configuration",
        help="Whether the current user can edit program configuration",
    )

    # delivery_mechanism = fields.Selection([("mobile", "Mobile"), ("bank_account", "Bank Account"),
    # ("id", "ID Document"), ("biometric", "Biometrics")], default='id')

    # Pre-cycle steps
    # TODO: for those, we should allow to have multiple managers and
    #  the order of the steps should be defined by the user
    eligibility_manager_ids = fields.Many2many("spp.eligibility.manager")  # All will be run
    deduplication_manager_ids = fields.Many2many("spp.deduplication.manager")  # All will be run
    # for each beneficiary, their preferred will be used or the first one that works.
    notification_manager_ids = fields.Many2many("spp.program.notification.manager")
    program_manager_ids = fields.Many2many("spp.program.manager")
    # Cycle steps
    cycle_manager_ids = fields.Many2many("spp.cycle.manager")
    entitlement_manager_ids = fields.Many2many("spp.program.entitlement.manager")
    # Payment management
    payment_manager_ids = fields.Many2many("spp.program.payment.manager")
    # Compliance management - defines ongoing conditions beneficiaries must meet
    compliance_manager_ids = fields.One2many(
        comodel_name="spp.compliance.manager",
        inverse_name="program_id",
        string="Compliance Managers",
    )
    # Computed field to check if compliance filtering is configured
    has_compliance_criteria = fields.Boolean(
        compute="_compute_has_compliance_criteria",
        string="Has Compliance Criteria",
        help="True if any compliance manager is configured for this program.",
    )

    reconciliation_managers = fields.Selection([])

    # Email notifications
    send_email_notifications = fields.Boolean(
        string="Send email notifications",
        default=False,
        tracking=True,
        help=(
            "When enabled, approval workflows on this program (entitlement and cycle "
            "submit-for-approval, approval result, revision requests) will send email "
            "notifications through Odoo's mail framework. Requires a configured outgoing "
            "mail server."
        ),
    )
    has_outgoing_mail_server = fields.Boolean(
        compute="_compute_has_outgoing_mail_server",
        help="True when at least one ir.mail_server record is configured.",
    )

    program_membership_ids = fields.One2many("spp.program.membership", "program_id", "Program Memberships")
    has_members = fields.Boolean(
        string="Have Beneficiaries",
        compute="_compute_has_members",
        default=False,
        store=True,
    )
    cycle_ids = fields.One2many("spp.cycle", "program_id", "Cycles")

    date_ended = fields.Date()
    state = fields.Selection(
        [("active", "Active"), ("ended", "Ended")],
        "Status",
        default="active",
        readonly=True,
    )

    # Accounting config
    currency_id = fields.Many2one(
        "res.currency",
        "Currency",
        default=lambda self: self.env.company.currency_id,
        required=True,
        help="Currency used for this program's financial transactions",
    )
    journal_id = fields.Many2one(
        "account.journal",
        "Disbursement Journal",
        domain=[("is_beneficiary_disb", "=", True), ("type", "in", ("bank", "cash"))],
        default=_default_journal_id,
    )

    # Statistics
    eligible_beneficiaries_count = fields.Integer(
        string="Enrolled",
        readonly=True,
        compute="_compute_eligible_beneficiary_count",
    )
    beneficiaries_count = fields.Integer(string="All Memberships", readonly=True, compute="_compute_beneficiary_count")

    cycles_count = fields.Integer(string="# Cycles", compute="_compute_cycle_count", store=True)
    duplicate_membership_count = fields.Integer(
        string="# Membership Duplicates", compute="_compute_duplicate_membership_count"
    )
    active = fields.Boolean(default=True)

    # This is used to prevent any issue while some background tasks are happening
    #  such as importing beneficiaries
    is_locked = fields.Boolean(default=False)
    locked_reason = fields.Char()

    # OpenSPP-specific fields
    is_one_time_distribution = fields.Boolean("One-time Distribution")

    view_id = fields.Many2one(
        "ir.ui.view",
        "Program UI Template",
        domain="[('model', '=', 'spp.program'), ('type', '=', 'form'),('inherit_id', '=', False),]",
        default=lambda self: self._get_default_program_ui(),
    )

    def _get_default_program_ui(self):
        return self.env.ref("spp_programs.view_program_list_form")

    def toggle_active(self):
        """
        Overrides the default :meth:`toggle_active` to cancel
        all `draft`, `to_approve`, and `approved` associated cycles and
        'draft' and 'pending_validation' entitlements.

        :return: toggle_active function of parent class
        """
        for rec in self:
            # Cancel cycles and entitlements only if the program is active (for archiving)
            if rec.active:
                _logger.debug("Archive Program: cancel cycles and entitlements.")
                if rec.cycle_ids:
                    entitlement_manager = rec.get_manager(self.MANAGER_ENTITLEMENT)
                    # Get only `draft`, `to_approve`, and `approved` cycles
                    cycles = rec.cycle_ids.filtered(lambda a: a.state in ("draft", "to_approve", "approved"))
                    if cycles:
                        for cycle in cycles:
                            entitlement_manager.cancel_entitlements(cycle)
                        # Set the cycle_ids state to 'cancelled'
                        cycles.update({"state": "cancelled"})
        return super().toggle_active()

    @api.constrains("name")
    def _check_unique_program_name(self):
        """Validate that program name is unique."""
        for rec in self:
            if rec.name:
                domain = [("name", "=", rec.name), ("id", "!=", rec.id)]
                existing = self.search(domain, limit=1)
                if existing:
                    raise UserError(_("A program with this name already exists. Program names must be unique."))

    # ------------------------------------------------------------------
    # configuration isolation (OP#1172)
    # ------------------------------------------------------------------

    @staticmethod
    def _configuration_fields():
        """The Configuration tab's fields, in one place for the rules below."""
        return [info["field"] for info in constants.MANAGER_CATEGORIES.values()]

    def _check_configuration_is_own(self, field, wrappers):
        """Refuse configuration that belongs to another program.

        Every manager names the program it was created for and runs against
        that program, so linking one into a second program does not configure
        the second — it only makes the form lie about what will happen. The
        Configuration tab no longer offers a picker that can do this; this
        covers the API, data imports and duplicated programs.

        Only what is being linked now is checked. A database that already holds
        a cross-program link from the old picker stays loadable, and the row's
        ✕ can still take it off.
        """
        self.ensure_one()
        for wrapper in wrappers:
            concrete = wrapper.manager_ref_id
            owner = wrapper.program_id or (
                concrete.program_id if concrete and "program_id" in concrete._fields else False
            )
            if owner and owner != self:
                raise ValidationError(
                    _(
                        "%(method)s belongs to the program %(owner)s, so it cannot be used by "
                        "%(program)s as well. Each program's configuration is its own — add a "
                        "method to this program instead."
                    )
                    % {
                        "method": wrapper.display_name or self.env[wrapper._name]._description,
                        "owner": owner.display_name,
                        "program": self.display_name,
                    }
                )

    def copy(self, default=None):
        """Duplicate the program with its own copy of the configuration.

        These fields are mostly Many2many, so a plain copy would link the
        source's managers into the duplicate — the sharing this ticket removes.
        Each method is copied instead: the duplicate starts configured the same
        way and owns what it runs.
        """
        default = dict(default or {})
        fields_to_copy = [field for field in self._configuration_fields() if field in self._fields]
        for field in fields_to_copy:
            default.setdefault(field, False)
        new_programs = super().copy(default)
        for source, new_program in zip(self, new_programs, strict=False):
            for field in fields_to_copy:
                context = {
                    "_spp_wrapper_model": source._fields[field].comodel_name,
                    "default_program_id": new_program.id,
                }
                if source._fields[field].type == "many2many":
                    # A Many2many does not resolve from the wrapper's program_id,
                    # so the copy has to be linked explicitly — see the source mixin.
                    context["_spp_program_m2m_field"] = field
                for wrapper in source[field]:
                    concrete = wrapper.manager_ref_id
                    if concrete and concrete.exists():
                        concrete.with_context(**context).copy({"program_id": new_program.id})
        return new_programs

    @api.depends("program_membership_ids")
    def _compute_has_members(self):
        if self.env.context.get("skip_program_statistics"):
            return
        if not self.ids:
            for rec in self:
                rec.has_members = False
            return
        self.env.cr.execute(
            """
            SELECT program_id FROM spp_program_membership
            WHERE program_id IN %s
            GROUP BY program_id
            """,
            (tuple(self.ids),),
        )
        programs_with_members = {row[0] for row in self.env.cr.fetchall()}
        for rec in self:
            rec.has_members = rec.id in programs_with_members

    @api.depends("compliance_manager_ids", "compliance_manager_ids.manager_ref_id")
    def _compute_has_compliance_criteria(self):
        """Check if any compliance manager is configured."""
        for rec in self:
            rec.has_compliance_criteria = bool(rec.compliance_manager_ids)

    def _compute_has_outgoing_mail_server(self):
        # sudo is required: non-admin users can't read ir.mail_server but need to
        # know whether email notifications are sendable. We only return a bool,
        # no server details leak.
        has_server = bool(
            self.env["ir.mail_server"].sudo().search_count([], limit=1)  # nosemgrep: odoo-sudo-without-context
        )
        for rec in self:
            rec.has_outgoing_mail_server = has_server

    def _should_send_email_notifications(self):
        """Gate for approval-workflow email notifications.

        Returns True only when this program has the toggle enabled AND the
        environment has at least one configured outgoing mail server.
        """
        self.ensure_one()
        return bool(self.send_email_notifications and self.has_outgoing_mail_server)

    def _get_compliance_managers(self):
        """Get compliance managers with their implementations.

        Returns a list of manager_ref_id records (spp.compliance.manager.default)
        that have compliance criteria configured.
        """
        self.ensure_one()
        managers = []
        for compliance_manager in self.compliance_manager_ids:
            manager_ref = compliance_manager.manager_ref_id
            if manager_ref:
                managers.append(manager_ref)
        return managers

    def _compute_can_edit_configuration(self):
        """Check if current user can edit program configuration.

        Only Admin and Program Managers can edit configuration.
        Validators can view but not edit.
        """
        for rec in self:
            rec.can_edit_configuration = self.env.user.has_group(
                "spp_security.group_spp_admin"
            ) or self.env.user.has_group("spp_programs.group_programs_manager")

    @api.model
    def create(self, vals):
        # ``vals`` is a single dict here (this override predates
        # ``model_create_multi``), but tolerate a list so the guard cannot be
        # sidestepped if the signature is ever widened.
        for one in vals if isinstance(vals, list) else [vals]:
            self._assert_operation_lock_writable(one)
        res = super().create(vals)
        # Everything linked at creation is being linked now, so all of it is
        # checked. Reading `vals` instead would miss it: base create() is
        # model_create_multi, so what arrives here is a list of dicts.
        for record in res:
            for field in record._configuration_fields():
                if record[field]:
                    record._check_configuration_is_own(field, record[field])
        if self.env.context.get("skip_default_managers"):
            return res
        if self.env.context.get("create_default_managers"):
            program_id = res.id
            man_ids = self.create_default_managers(program_id)
            for man in man_ids:
                res.update({man: [(4, man_ids[man])]})
        return res

    def write(self, vals):
        """Refuse configuration linked in from another program (OP#1172), and
        keep the operation lock admin-writable only.

        Both guards live here on purpose. They arrived from different branches
        as two separate `write` methods on this one class, where the later
        definition silently replaced the earlier -- no error, no conflict when
        the branches merged, just one guard quietly gone. Anything else that
        needs to hook writes belongs in this method too.

        For the configuration check, only the links this write adds are
        examined, so a database that already holds a cross-program link stays
        editable and the link can be removed.
        """
        self._assert_operation_lock_writable(vals)
        touched = [field for field in self._configuration_fields() if field in vals]
        before = {(rec.id, field): set(rec[field].ids) for rec in self for field in touched}
        result = super().write(vals)
        for rec in self:
            for field in touched:
                added = set(rec[field].ids) - before[(rec.id, field)]
                if added:
                    rec._check_configuration_is_own(field, rec[field].browse(sorted(added)))
        return result

    @api.model
    def create_default_managers(self, program_id):
        ret_vals = {}
        for mgr_fld in self.MANAGER_MODELS:
            for mgr_obj in self.MANAGER_MODELS[mgr_fld]:
                # Add a new record to default manager models. The concrete
                # model's default_get() supplies a method-specific name (e.g.
                # "CEL Eligibility Criteria") so we don't pass the placeholder
                # "Default" anymore — see #941 round 2.
                def_mgr_obj = self.MANAGER_MODELS[mgr_fld][mgr_obj]
                _logger.debug("DEBUG: %s", def_mgr_obj)
                def_mgr = self.env[def_mgr_obj].create(
                    {
                        "program_id": program_id,
                    }
                )
                # Add a new record to manager parent models
                man_obj = self.env[mgr_obj]
                mgr = man_obj.create(
                    {
                        "program_id": program_id,
                        "manager_ref_id": f"{def_mgr_obj},{str(def_mgr.id)}",
                    }
                )
                ret_vals.update({mgr_fld: mgr.id})
        return ret_vals

    def _compute_duplicate_membership_count(self):
        for rec in self:
            count = rec.count_beneficiaries(["duplicated"])["value"]
            rec.update({"duplicate_membership_count": count})

    def _compute_eligible_beneficiary_count(self):
        for rec in self:
            count = rec.count_beneficiaries(["enrolled"])["value"]
            rec.update({"eligible_beneficiaries_count": count})

    def _compute_beneficiary_count(self):
        for rec in self:
            count = rec.count_beneficiaries(None)["value"]
            rec.update({"beneficiaries_count": count})

    def refresh_beneficiary_counts(self):
        """Refresh all beneficiary statistics after bulk operations.

        Call this after raw SQL inserts that bypass ORM dependency tracking
        (e.g. bulk_create_memberships with skip_duplicates=True).
        """
        self._compute_beneficiary_count()
        self._compute_eligible_beneficiary_count()
        self._compute_has_members()

    @api.depends("cycle_ids")
    def _compute_cycle_count(self):
        for rec in self:
            domain = [("program_id", "=", rec.id)]
            count = self.env["spp.cycle"].search_count(domain)
            rec.update({"cycles_count": count})

    @api.model
    def get_manager(self, kind):
        self.ensure_one()
        for rec in self:
            if kind == self.MANAGER_CYCLE:
                managers = rec.cycle_manager_ids
            elif kind == self.MANAGER_PROGRAM:
                managers = rec.program_manager_ids
            elif kind == self.MANAGER_ENTITLEMENT:
                managers = rec.entitlement_manager_ids
            elif kind == self.MANAGER_PAYMENT:
                managers = rec.payment_manager_ids
            else:
                raise NotImplementedError("Manager not supported")
            if managers:
                managers.ensure_one()
                for el in managers:
                    return el.manager_ref_id

    @api.model
    def get_managers(self, kind):
        self.ensure_one()
        for rec in self:
            if kind == self.MANAGER_ELIGIBILITY:
                managers = rec.eligibility_manager_ids
            elif kind == self.MANAGER_DEDUPLICATION:
                managers = rec.deduplication_manager_ids
            elif kind == self.MANAGER_NOTIFICATION:
                managers = rec.notification_manager_ids
            else:
                raise NotImplementedError("Manager not supported")
            return [el.manager_ref_id for el in managers]

    @api.model
    def get_beneficiaries(
        self, state=None, offset=0, limit=None, order=None, count=False, last_id=None, min_id=None, max_id=None
    ):
        """
        Get program beneficiaries with pagination support.

        :param state: State(s) to filter by
        :param offset: Row offset for pagination (WARNING: causes O(n) scaling issues with large datasets)
        :param limit: Maximum number of records to return
        :param order: Sort order
        :param count: If True, return count instead of records
        :param last_id: For cursor-based pagination - ID of last record from previous batch (more efficient)
        :param min_id: For ID-range pagination - minimum record ID (inclusive)
        :param max_id: For ID-range pagination - maximum record ID (inclusive)
        :return: Recordset or count

        Note: For large datasets, prefer min_id/max_id (ID-range) or last_id (cursor)
        pagination over offset-based pagination.
        """
        self.ensure_one()
        if isinstance(state, str):
            state = [state]
        domain = [("program_id", "=", self.id)]
        if state is not None:
            domain.append(("state", "in", state))
        if count:
            return self.env["spp.program.membership"].search_count(domain, limit=limit)

        # ID-range pagination (best for parallel job dispatch)
        if min_id is not None and max_id is not None:
            domain = domain + [("id", ">=", min_id), ("id", "<=", max_id)]
            return self.env["spp.program.membership"].search(domain, order=order or "id")

        # Cursor-based pagination (good for sequential iteration)
        if last_id is not None:
            domain = domain + [("id", ">", last_id)]
            return self.env["spp.program.membership"].search(domain, limit=limit, order=order or "id")

        # Fall back to offset-based pagination (less efficient for large datasets)
        return self.env["spp.program.membership"].search(domain, offset=offset, limit=limit, order=order)

    # TODO: JJ - Review
    def count_beneficiaries(self, state=None):
        domain = [("program_id", "=", self.id)]
        if state is not None:
            domain += [("state", "in", state)]

        return {"value": self.env["spp.program.membership"].search_count(domain)}

    # TODO: JJ - Add a way to link reports/Dashboard about this program.

    def enroll_eligible_registrants(self):
        if self.beneficiaries_count <= 0:
            raise UserError(_("No Registrants Added to Program"))
        for rec in self:
            program_manager = rec.get_manager(self.MANAGER_PROGRAM)
            if program_manager:
                return program_manager.enroll_eligible_registrants()
            else:
                raise UserError(_("No Program Manager defined."))

    def verify_eligibility(self):
        for rec in self:
            program_manager = rec.get_manager(self.MANAGER_PROGRAM)
            if program_manager:
                return program_manager.enroll_eligible_registrants(["enrolled", "not_eligible"])

            else:
                raise UserError(_("No Program Manager defined."))

    def _duplicated_memberships(self):
        """The memberships this program currently has flagged as duplicates."""
        self.ensure_one()
        return self.env["spp.program.membership"].search([("program_id", "=", self.id), ("state", "=", "duplicated")])

    def _reset_duplicate_flags(self):
        """Clear every duplicate flag so a run can re-apply it (OP#796).

        Deduplication only ever added the flag. A membership marked duplicated
        stayed that way even once the clash behind it was fixed — correct the
        ID or the phone number, run Deduplicate again, and nothing happened,
        because a membership already in ``duplicated`` is never re-evaluated
        out of it.

        Clearing first turns the run into a recompute: whoever still clashes is
        flagged again by the managers a moment later, and whoever no longer does
        is simply left in draft. The whole thing is one transaction, so a run
        that fails part-way leaves the flags as they were.

        Returns the memberships that were flagged going in, so the caller can
        report what the run actually resolved.
        """
        self.ensure_one()
        flagged = self._duplicated_memberships()
        if flagged:
            flagged.back_to_draft()
        return flagged

    def deduplicate_beneficiaries(self):
        for rec in self:
            deduplication_managers = rec.get_managers(self.MANAGER_DEDUPLICATION)
            message = None
            kind = "success"
            if len(deduplication_managers):
                # Flagged going in — cleared now, and re-applied below to
                # whoever is still a duplicate.
                previously_flagged = rec._reset_duplicate_flags()

                states = ["draft", "enrolled", "eligible", "paused", "duplicated"]
                duplicates = 0
                for el in deduplication_managers:
                    duplicates += el.deduplicate_beneficiaries(states)

                currently_flagged = rec._duplicated_memberships()
                total_duplicated = len(currently_flagged)
                still_flagged = len(previously_flagged & currently_flagged)
                new_duplicates = len(currently_flagged - previously_flagged)
                resolved = len(previously_flagged - currently_flagged)

                if total_duplicated > 0 or resolved:
                    parts = []
                    if new_duplicates > 0:
                        parts.append(_("%(new)s new duplicate(s) found", new=new_duplicates))
                    if still_flagged > 0:
                        parts.append(_("%(existing)s still flagged", existing=still_flagged))
                    if resolved > 0:
                        parts.append(_("%(resolved)s no longer duplicate(s)", resolved=resolved))
                    message = ", ".join(parts) + "."
                    kind = "warning" if total_duplicated else "success"
                elif duplicates > 0:
                    message = _(
                        "Found %(count)s duplicate beneficiaries.",
                        count=duplicates,
                    )
                    kind = "warning"
                else:
                    message = _("No duplicates found.")
            else:
                raise UserError(_("No Deduplication Manager defined."))

            if message:
                return {
                    "type": "ir.actions.client",
                    "tag": "display_notification",
                    "params": {
                        "message": message,
                        "sticky": False,
                        "type": kind,
                        "next": {
                            "type": "ir.actions.act_window_close",
                        },
                    },
                }

    def notify_eligible_beneficiaries(self):
        # 1. Notify the beneficiaries using notification_manager.enrolled_in_program()
        pass

    def create_new_cycle(self):
        # 1. Create the next cycle using cycles_manager.new_cycle()
        # 2. Import the beneficiaries from the previous cycle to this one.
        #  If it is the first one, import from the
        # program memberships.
        if self.beneficiaries_count <= 0:
            raise UserError(_("No enrolled registrants. Enroll registrants to program to create new cycle."))
        for rec in self:
            message = None
            kind = "success"
            cycle_manager = rec.get_manager(self.MANAGER_CYCLE)
            program_manager = rec.get_manager(self.MANAGER_PROGRAM)
            if cycle_manager is None:
                raise UserError(_("No Cycle Manager defined."))
            elif program_manager is None:
                raise UserError(_("No Program Manager defined."))
            if message is not None:
                return {
                    "type": "ir.actions.client",
                    "tag": "display_notification",
                    "params": {
                        "title": _("Cycle"),
                        "message": message,
                        "sticky": False,
                        "type": kind,
                        "next": {
                            "type": "ir.actions.act_window_close",
                        },
                    },
                }

            _logger.debug("-" * 80)
            _logger.debug("pm: %s", program_manager)
            new_cycle = program_manager.new_cycle()
            message = _("New cycle %s created.", new_cycle.name)
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": _("Cycle"),
                    "message": message,
                    "sticky": False,
                    "type": kind,
                    "next": {
                        "type": "ir.actions.act_window_close",
                    },
                },
            }

    def create_journal(self):
        for rec in self:
            program_name = rec.name.split(" ")
            code = ""
            for pn in program_name:
                if pn:
                    code += pn[0].upper()
            if len(code) == 0:
                code = program_name[3].strip().upper()
            account_model = self.env["account.account"]
            company_domain = []
            # account.company_id replaced by company_ids in newer Odoo versions.
            if "company_id" in account_model._fields:
                company_domain = [("company_id", "=", self.env.company.id)]
            elif "company_ids" in account_model._fields:
                company_domain = [("company_ids", "in", self.env.company.id)]

            account_chart = account_model.search(
                company_domain + [("account_type", "=", "asset_cash")],
                limit=1,
            )
            default_account_id = account_chart.id if account_chart else None
            new_journal = self.env["account.journal"].create(
                {
                    "name": rec.name,
                    "is_beneficiary_disb": True,
                    "type": "bank",
                    "default_account_id": default_account_id,
                    "code": code,
                    "currency_id": rec.currency_id.id if rec.currency_id else rec.company_id.currency_id.id,
                }
            )
            rec.update({"journal_id": new_journal.id})

    def end_program(self):
        for rec in self.env.context.get("active_ids"):
            program = self.env["spp.program"].search(
                [
                    ("id", "=", rec),
                ]
            )
            if program.state == "active":
                program.update({"state": "ended", "date_ended": fields.Date.today()})
            else:
                message = _("Ony 'active' programs can be ended.")
                kind = "danger"

                return {
                    "type": "ir.actions.client",
                    "tag": "display_notification",
                    "params": {
                        "title": _("Program"),
                        "message": message,
                        "sticky": False,
                        "type": kind,
                        "next": {
                            "type": "ir.actions.act_window_close",
                        },
                    },
                }

    def reactivate_program(self):
        for rec in self.env.context.get("active_ids"):
            program = self.env["spp.program"].search(
                [
                    ("id", "=", rec),
                ]
            )
            if program.state == "ended":
                program.update({"state": "active", "date_ended": None})
            else:
                message = _("Ony 'ended' programs can be re-activated.")
                kind = "danger"

                return {
                    "type": "ir.actions.client",
                    "tag": "display_notification",
                    "params": {
                        "title": _("Project"),
                        "message": message,
                        "sticky": False,
                        "type": kind,
                        "next": {
                            "type": "ir.actions.act_window_close",
                        },
                    },
                }

    def open_eligible_beneficiaries_form(self):
        self.ensure_one()

        # Use stored action for proper URL/refresh handling
        # nosemgrep: odoo-sudo-without-context
        action = self.env.ref("spp_programs.action_program_membership").sudo().read()[0]
        action.update(
            {
                "name": _("Beneficiaries - %s", self.name),
                "context": {
                    "create": False,
                    "edit": False,
                    "default_program_id": self.id,
                    "active_id": self.id,
                    "active_model": "spp.program",
                    "search_default_enrolled_state": 1,
                    "search_default_program_id": self.id,
                },
                "domain": [("program_id", "=", self.id)],
            }
        )
        return action

    def open_duplicate_membership_form(self):
        self.ensure_one()

        action = {
            "name": _("Beneficiaries Duplicates"),
            "type": "ir.actions.act_window",
            "res_model": "spp.program.membership",
            "context": {
                "create": False,
                "edit": False,
                "default_program_id": self.id,
            },
            "view_mode": "list,form",
            "domain": [("program_id", "=", self.id), ("state", "=", "duplicated")],
            "path": f"programs/{self.id}/duplicates",
        }
        return action

    def open_cycles_form(self):
        self.ensure_one()

        # Use stored action for proper URL/refresh handling
        action = self.env.ref("spp_programs.action_cycle_list").sudo().read()[0]  # nosemgrep: odoo-sudo-without-context
        action.update(
            {
                "name": _("Cycles - %s", self.name),
                "context": {
                    "create": False,
                    "default_program_id": self.id,
                    "active_id": self.id,
                    "active_model": "spp.program",
                    "search_default_program_id": self.id,
                },
                "domain": [("program_id", "=", self.id)],
            }
        )
        return action

    def open_program_form(self):
        for rec in self:
            view_id = self.env.ref("spp_programs.view_program_list_form")
            if rec.view_id:
                view_id = rec.view_id

            # Use stored action for proper URL/refresh handling
            # nosemgrep: odoo-sudo-without-context
            action = self.env.ref("spp_programs.action_program_list").sudo().read()[0]
            action.update(
                {
                    "name": rec.name,
                    "view_mode": "form",
                    "views": [[view_id.id, "form"]],
                    "res_id": rec.id,
                    "target": "current",
                }
            )
            return action

    def import_eligible_registrants(self, state="draft"):
        eligibility_managers = self.get_managers(self.MANAGER_ELIGIBILITY)
        if eligibility_managers:
            manager = eligibility_managers[0]
            _logger.debug(
                "spp_programs: Importing eligible registrants using manager: %s",
                manager,
            )
            new_beneficiaries_count = manager.import_eligible_registrants()

            if new_beneficiaries_count < 1000:
                message = _("%s Imported Beneficiaries") % new_beneficiaries_count
                kind = "success"
            else:
                message = _("Started importing %s beneficiaries") % new_beneficiaries_count
                kind = "warning"
        else:
            message = _("No Eligibility Manager defined.")
            kind = "danger"

        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Import"),
                "message": message,
                "sticky": True,
                "type": kind,
                "next": {
                    "type": "ir.actions.act_window_close",
                },
            },
        }

    def _get_related_job_domain(self):
        jobs = self.env["queue.job"].search([("model_name", "like", self._name)])
        related_jobs = jobs.filtered(lambda r: self in r.records.program_id)
        return [("id", "in", related_jobs.ids)]

    def _assert_operation_lock_writable(self, vals):
        """Reject out-of-band changes to the operation lock fields.

        ``is_locked`` / ``locked_reason`` form an operation lock protecting
        in-flight async pipelines (enrollment, eligibility). Clearing or
        setting it out of band lets conflicting operations run, so direct
        changes to these fields are restricted to system administrators. The
        pipeline manages the lock through ``_acquire_operation_lock`` /
        ``_release_operation_lock`` (which ``sudo()``), and Force Unlock is the
        admin-only manual override.

        Enforced on create as well as write: a record created already locked
        would otherwise skip the guard entirely, and its creator could not
        clear the lock afterwards without a system administrator.
        """
        if self.env.su:
            return
        if "is_locked" not in vals and "locked_reason" not in vals:
            return
        if not self.env.user.has_group("base.group_system"):
            raise AccessError(
                _(
                    "Changing the operation lock is restricted to system "
                    "administrators. The lock is managed automatically by "
                    "the async pipeline; use Force Unlock only in an emergency."
                )
            )

    # NOTE(#337): these helpers sudo the lock write, so any PUBLIC method that
    # calls them (e.g. the async mark_*_as_done / mark_*_as_failed completion
    # callbacks) is an RPC-reachable lock-clearing path that the write() guard
    # above does not cover. Closing that needs authorization on those
    # callbacks and is tracked separately in issue #337.
    def _acquire_operation_lock(self, reason):
        """Set the async-operation lock. Written via ``sudo()`` because direct
        writes to ``is_locked`` / ``locked_reason`` are restricted to system
        administrators (see ``write``); the pipeline runs as the initiating
        non-admin user and must bypass that guard for the two lock fields only."""
        # nosemgrep: odoo-sudo-without-context - lock fields admin-write-only (see write()); sudo scoped
        self.sudo().write({"is_locked": True, "locked_reason": reason})

    def _release_operation_lock(self):
        """Clear the async-operation lock (see ``_acquire_operation_lock``)."""
        # nosemgrep: odoo-sudo-without-context - lock fields admin-write-only (see write()); sudo scoped
        self.sudo().write({"is_locked": False, "locked_reason": False})

    def action_force_unlock(self):
        """System-administrator-only escape hatch: clear a stuck "Operation
        in progress" lock.

        Use when an async pipeline died without firing its on_done/on_error
        callback. Posts an audit line to chatter for traceability.

        The view button is gated to base.group_system, but object methods are
        reachable via RPC regardless of button visibility, so the same
        restriction is enforced here: clearing an active operation lock while
        jobs may still be running is an emergency control reserved for system
        administrators. Trusted server-side sudo() flows are exempt.
        """
        if not self.env.su and not self.env.user.has_group("base.group_system"):
            raise AccessError(
                _(
                    "Force unlock is restricted to system administrators. It is an "
                    "emergency control for clearing a stuck operation lock; ask a "
                    "system administrator to confirm the async job has actually "
                    "stopped before the lock is cleared."
                )
            )
        for rec in self:
            if not rec.is_locked:
                continue
            previous_reason = rec.locked_reason
            rec.write({"is_locked": False, "locked_reason": False})
            rec.message_post(
                body=_(
                    "Lock manually cleared by %(user)s. Previous reason: %(reason)s",
                    user=self.env.user.display_name,
                    reason=previous_reason or _("(none)"),
                )
            )

    @api.constrains(
        "entitlement_manager_ids",
        "program_manager_ids",
        "cycle_manager_ids",
        "payment_manager_ids",
    )
    def check_managers_limit(self):
        for record in self:
            error_messages = []

            if len(record.entitlement_manager_ids) > 1:
                error_messages.append("Entitlement Managers")

            if len(record.program_manager_ids) > 1:
                error_messages.append("Program Managers")

            if len(record.cycle_manager_ids) > 1:
                error_messages.append("Cycle Managers")

            if len(record.payment_manager_ids) > 1:
                error_messages.append("Payment Managers")

            if error_messages:
                combined_message = ", ".join(error_messages)
                raise UserError(
                    f"Only one manager can be configured under {combined_message}."
                    f"Please delete any new manager(s) before saving your changes."
                )

    def _pre_enrollment_hook(self, partner):
        """
        Hook called before a registrant is enrolled in the program.

        Override this method in extensions to add custom validation
        before enrollment. Raise ValidationError to prevent enrollment.

        :param partner: The partner (registrant) being enrolled
        """
        pass

    def _post_enrollment_hook(self, partner):
        """
        Hook called after a registrant is enrolled in the program.

        Override this method in extensions to perform actions after
        enrollment, such as triggering notifications or calculations.

        :param partner: The partner (registrant) that was enrolled
        """
        pass

    def unlink(self):
        managers_to_delete = [
            self.eligibility_manager_ids,
            self.deduplication_manager_ids,
            self.notification_manager_ids,
            self.program_manager_ids,
            self.cycle_manager_ids,
            self.entitlement_manager_ids,
            self.payment_manager_ids,
            self.reconciliation_managers,
        ]
        for managers in managers_to_delete:
            if managers:
                for manager in managers:
                    # First remove the underlying default manager record to avoid
                    # foreign key issues, then clean up the relation itself.
                    manager.manager_ref_id.unlink()
                managers.unlink()

        return super().unlink()
