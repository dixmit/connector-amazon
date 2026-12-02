# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import api, fields, models
from odoo.exceptions import UserError


class StockPicking(models.Model):
    _inherit = "stock.picking"

    fba_inbound_ids = fields.One2many(
        "amazon.inbound.shipment", "picking_id", string="Amazon FBA Shipments"
    )

    fba_account_id = fields.Many2one(
        "amazon.account",
        string="Amazon FBA Account",
        compute="_compute_fba_account_id",
        help="Amazon account this transfer sends stock to (its destination is "
        "the transit location of the account).",
    )

    @api.depends("location_dest_id")
    def _compute_fba_account_id(self):
        # sudo: only to know which account the destination belongs to
        accounts = (
            self.env["amazon.account"]
            .sudo()
            .search([("fba_transit_location_id", "in", self.location_dest_id.ids)])
        )
        by_location = {a.fba_transit_location_id: a for a in accounts}
        for picking in self:
            picking.fba_account_id = by_location.get(picking.location_dest_id)

    def action_create_amazon_inbound(self):
        self.ensure_one()
        accounts = self.fba_account_id
        if not accounts:
            raise UserError(
                self.env._(
                    "The destination of the transfer must be the transit location "
                    "of an Amazon account."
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
