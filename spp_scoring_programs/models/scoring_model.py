from odoo import fields, models


class SppScoringModel(models.Model):
    """Extends scoring model with program relationships."""

    _inherit = "spp.scoring.model"

    program_ids = fields.Many2many(
        comodel_name="spp.program",
        relation="spp_scoring_model_program_rel",
        column1="scoring_model_id",
        column2="program_id",
        string="Programs",
        help="Programs that use this scoring model for eligibility",
    )
    program_count = fields.Integer(
        string="Program Count",
        compute="_compute_program_count",
    )

    def _compute_program_count(self):
        for record in self:
            record.program_count = len(record.program_ids)

    def action_view_programs(self):
        """View programs using this scoring model.

        Users with read access to ``spp.program.membership`` receive the normal
        program views. Users without membership read permission (such as
        scoring-only viewers) receive explicit read-only summary views using
        only public ``spp.program`` fields.
        """
        self.ensure_one()
        action = {
            "type": "ir.actions.act_window",
            "name": "Programs",
            "res_model": "spp.program",
            "view_mode": "list,form",
            "domain": [("id", "in", self.program_ids.ids)],
        }
        if not self.env["spp.program.membership"].has_access("read"):
            list_view = self.env.ref("spp_scoring_programs.view_spp_program_scoring_summary_list")
            form_view = self.env.ref("spp_scoring_programs.view_spp_program_scoring_summary_form")
            action["views"] = [
                (list_view.id, "list"),
                (form_view.id, "form"),
            ]
            action["context"] = {
                "create": False,
                "edit": False,
                "delete": False,
            }
        return action
