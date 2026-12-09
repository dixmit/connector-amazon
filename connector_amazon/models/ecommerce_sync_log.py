# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import api, fields, models


class EcommerceSyncLog(models.Model):
    _inherit = "ecommerce.sync.log"

    payload_id = fields.Many2one("amazon.payload", ondelete="cascade", index=True)

    @api.depends("payload_id.account_id")
    def _compute_account_id(self):
        res = super()._compute_account_id()
        for log in self.filtered(lambda r: not r.account_id and r.payload_id):
            log.account_id = log.payload_id.account_id
        return res

    def action_retry(self):
        """Retry the payload or the run that originated the log."""
        self.ensure_one()
        if self.payload_id:
            return self.payload_id.action_process()
        return super().action_retry()
