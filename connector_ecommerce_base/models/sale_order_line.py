# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import fields, models


class SaleOrderLine(models.Model):
    _inherit = "sale.order.line"

    ecommerce_item_id = fields.Char(copy=False, readonly=True)
    ecommerce_line_type = fields.Selection(
        [("item", "Item"), ("shipping", "Delivery charges")],
        copy=False,
        readonly=True,
    )
