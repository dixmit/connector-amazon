# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import fields, models


class AmazonPayload(models.Model):
    _inherit = "amazon.payload"

    payload_type = fields.Selection(
        selection_add=[
            ("fba_returns_report", "Returns Report"),
            ("fba_reimbursements_report", "Reimbursements Report"),
        ],
        ondelete={
            "fba_returns_report": "cascade",
            "fba_reimbursements_report": "cascade",
        },
    )

    def _process_fba_returns_report(self):
        self.ensure_one()
        self.env["amazon.return"]._import_report(self)

    def _process_fba_reimbursements_report(self):
        self.ensure_one()
        self.env["amazon.reimbursement"]._import_report(self)
