# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import fields, models

REGIONS = [("eu", "Europe"), ("na", "North America"), ("fe", "Far East")]


class AmazonMarketplace(models.Model):
    _name = "amazon.marketplace"
    _description = "Amazon Marketplace"
    _order = "region, name, id"

    name = fields.Char(required=True, translate=True)
    code = fields.Char(required=True, help="Country code used by Amazon (e.g. ES)")
    amazon_id = fields.Char(string="Marketplace ID", required=True)
    region = fields.Selection(REGIONS, required=True)
    country_id = fields.Many2one("res.country")
    currency_id = fields.Many2one("res.currency")
    active = fields.Boolean(default=True)
    tax_included = fields.Boolean(
        default=True,
        help="Amazon shows the prices of this marketplace with tax included. It "
        "is used when the order does not detail the tax separately.",
    )

    _amazon_id_uniq = models.Constraint(
        "unique(amazon_id)", "The marketplace ID must be unique."
    )
