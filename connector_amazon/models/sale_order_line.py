# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import logging

from odoo import fields, models

_logger = logging.getLogger(__name__)


class SaleOrderLine(models.Model):
    _inherit = "sale.order.line"

    amazon_item_id = fields.Char(copy=False, readonly=True)
    amazon_line_type = fields.Selection(
        [("item", "Item"), ("shipping", "Delivery charges")],
        copy=False,
        readonly=True,
    )

    def _compute_invoice_status(self):
        """Amazon orders are never invoiced from Odoo."""
        result = super()._compute_invoice_status()
        self.filtered("order_id.amazon_account_id").invoice_status = "no"
        return result
