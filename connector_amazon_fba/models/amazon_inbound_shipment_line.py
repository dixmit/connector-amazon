# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import api, fields, models


class AmazonInboundShipmentLine(models.Model):
    _name = "amazon.inbound.shipment.line"
    _description = "Amazon FBA Inbound Shipment Line"

    inbound_id = fields.Many2one(
        "amazon.inbound.shipment", required=True, ondelete="cascade", index=True
    )
    company_id = fields.Many2one(related="inbound_id.company_id", store=True)
    product_id = fields.Many2one("product.product", required=True)
    listing_id = fields.Many2one("ecommerce.listing", required=True)
    qty_sent = fields.Float(string="Sent", help="Quantity that left the warehouse.")
    qty_shipped = fields.Float(string="Shipped (Amazon)", readonly=True)
    qty_received = fields.Float(string="Received", readonly=True)
    qty_diff = fields.Float(
        string="Difference",
        compute="_compute_qty_diff",
        store=True,
        help="Sent minus received. Positive: missing in Amazon.",
    )

    @api.depends("qty_sent", "qty_received", "inbound_id.state")
    def _compute_qty_diff(self):
        for line in self:
            if line.inbound_id.state in ("receiving", "closed"):
                line.qty_diff = line.qty_sent - line.qty_received
            else:
                line.qty_diff = 0.0
