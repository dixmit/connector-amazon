# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import api, fields, models
from odoo.exceptions import UserError


class EcommerceSyncLog(models.Model):
    """Error, warning or information registered during a run."""

    _name = "ecommerce.sync.log"
    _inherit = "ecommerce.base"
    _description = "E-commerce Synchronization Log"
    _order = "id desc"

    run_id = fields.Many2one("ecommerce.sync.run", ondelete="cascade", index=True)
    account_id = fields.Many2one(
        "ecommerce.account",
        compute="_compute_account_id",
        store=True,
        readonly=False,
        index=True,
    )
    channel = fields.Selection(related="account_id.channel", store=True, index=True)
    company_id = fields.Many2one(
        related="account_id.company_id", store=True, index=True
    )
    level = fields.Selection(
        [("info", "Information"), ("warning", "Warning"), ("error", "Error")],
        default="info",
        required=True,
    )
    message = fields.Text(required=True)
    traceback = fields.Text()
    res_model = fields.Char(string="Related Model")
    res_id = fields.Many2oneReference(model_field="res_model", string="Related Record")
    date = fields.Datetime(default=fields.Datetime.now, required=True)

    @api.depends("run_id.account_id")
    def _compute_account_id(self):
        for log in self:
            log.account_id = log.run_id.account_id or log.account_id

    def action_retry(self):
        """Retry the run that originated the log."""
        self.ensure_one()
        if not self.run_id:
            raise UserError(self.env._("Nothing to retry for this log."))
        self.run_id._dispatch()
