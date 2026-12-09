# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import api, fields, models
from odoo.exceptions import ValidationError


class EcommerceShop(models.Model):
    """An Amazon shop is a marketplace in which the seller participates."""

    _inherit = "ecommerce.shop"

    marketplace_id = fields.Many2one(
        "amazon.marketplace", ondelete="restrict", index=True
    )
    region = fields.Selection(related="marketplace_id.region")

    _amazon_marketplace_uniq = models.Constraint(
        "unique(account_id, marketplace_id)",
        "The marketplace is already configured for this account.",
    )

    @api.constrains("channel", "marketplace_id")
    def _check_amazon_marketplace(self):
        for shop in self.filtered(lambda r: r.channel == "amazon"):
            if not shop.marketplace_id:
                raise ValidationError(self.env._("Amazon shops need a marketplace."))

    @api.depends("marketplace_id.name")
    def _compute_name(self):
        res = super()._compute_name()
        for shop in self.filtered("marketplace_id"):
            shop.name = shop.marketplace_id.name
        return res

    def _get_order_warehouse(self):
        if self.channel == "amazon":
            return self.account_id._get_order_warehouse()
        return super()._get_order_warehouse()

    def _prepare_generic_partner_values(self):
        values = super()._prepare_generic_partner_values()
        if self.channel == "amazon":
            values.update(
                {
                    "is_company": True,
                    "country_id": self.marketplace_id.country_id.id,
                }
            )
        return values
