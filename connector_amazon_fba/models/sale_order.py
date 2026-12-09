# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import models


class SaleOrder(models.Model):
    _inherit = "sale.order"

    def _ecommerce_deliver(self):
        """Amazon shipped the order: the stock leaves the FBA location."""
        result = super()._ecommerce_deliver()
        self.ensure_one()
        if self.ecommerce_channel != "amazon":
            return result
        pickings = self.picking_ids.filtered(
            lambda p: p.state not in ("done", "cancel")
        )
        for picking in pickings:
            picking.action_assign()
            for move in picking.move_ids:
                move.quantity = move.product_uom_qty
                move.picked = True
            picking.with_context(skip_backorder=True, skip_sms=True)._action_done()
        return result
