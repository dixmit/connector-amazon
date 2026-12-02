# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import api, fields, models
from odoo.exceptions import UserError


class AmazonInventoryAdjustWizard(models.TransientModel):
    """Review and confirm the adjustments before touching the stock."""

    _name = "amazon.inventory.adjust.wizard"
    _description = "Adjust Odoo stock to Amazon"

    line_ids = fields.One2many("amazon.inventory.adjust.line", "wizard_id")

    @api.model
    def default_get(self, fields_list):
        result = super().default_get(fields_list)
        lines = self.env["amazon.inventory.line"].browse(
            self.env.context.get("active_ids", [])
        )
        result["line_ids"] = [
            (0, 0, {"inventory_id": line.id})
            for line in lines.filtered(lambda r: r.state == "discrepancy")
        ]
        return result

    def action_apply(self):
        self.ensure_one()
        lines = self.line_ids.filtered("apply").inventory_id
        if not lines:
            raise UserError(self.env._("Nothing to adjust."))
        lines._adjust()
        return {"type": "ir.actions.act_window_close"}


class AmazonInventoryAdjustLine(models.TransientModel):
    _name = "amazon.inventory.adjust.line"
    _description = "Adjustment line"

    wizard_id = fields.Many2one("amazon.inventory.adjust.wizard", ondelete="cascade")
    inventory_id = fields.Many2one("amazon.inventory.line", required=True)
    apply = fields.Boolean(default=True)
    product_id = fields.Many2one(related="inventory_id.product_id")
    diff = fields.Float(related="inventory_id.diff")
    diff_unfulfillable = fields.Float(related="inventory_id.diff_unfulfillable")
