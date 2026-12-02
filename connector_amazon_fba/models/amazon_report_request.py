# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import models

FBA_REPORT_PAYLOAD_TYPES = {
    "GET_FBA_FULFILLMENT_CUSTOMER_RETURNS_DATA": "fba_returns_report",
    "GET_FBA_REIMBURSEMENTS_DATA": "fba_reimbursements_report",
}


class AmazonReportRequest(models.Model):
    _inherit = "amazon.report.request"

    def _payload_type(self):
        self.ensure_one()
        return FBA_REPORT_PAYLOAD_TYPES.get(self.report_type) or super()._payload_type()
