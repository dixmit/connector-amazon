# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import fields, models
from odoo.exceptions import UserError


class StockPicking(models.Model):
    _inherit = "stock.picking"

    fba_inbound_ids = fields.One2many(
        "amazon.inbound.shipment", "picking_id", string="Amazon FBA Shipments"
    )

    def action_create_amazon_inbound(self):
        self.ensure_one()
        accounts = self.env["amazon.account"].search(
            [("company_id", "=", self.company_id.id), ("fba_warehouse_id", "!=", False)]
        )
        if len(accounts) != 1:
            raise UserError(
                self.env._(
                    "Create the shipment from Amazon FBA > Inbound Shipments and "
                    "choose the account."
                )
            )
        marketplace = accounts.marketplace_ids.filtered("active")[:1].marketplace_id
        if not marketplace:
            raise UserError(self.env._("The account has no active marketplaces."))
        inbound = self.env["amazon.inbound.shipment"].create(
            {
                "picking_id": self.id,
                "account_id": accounts.id,
                "marketplace_id": marketplace.id,
            }
        )
        inbound.action_load_lines()
        return {
            "type": "ir.actions.act_window",
            "res_model": inbound._name,
            "res_id": inbound.id,
            "view_mode": "form",
        }
