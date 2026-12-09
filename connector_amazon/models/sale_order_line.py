# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import models


class SaleOrderLine(models.Model):
    _inherit = "sale.order.line"

    def _compute_invoice_status(self):
        """Amazon orders are never invoiced from Odoo."""
        result = super()._compute_invoice_status()
        self.filtered(
            lambda line: line.order_id.ecommerce_channel == "amazon"
        ).invoice_status = "no"
        return result
