# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import fields, models


class EcommerceShop(models.Model):
    _inherit = "ecommerce.shop"

    fba_location_id = fields.Many2one(
        "stock.location",
        check_company=True,
        domain="[('usage', '=', 'internal')]",
        help="Optional FBA location for this marketplace. By default the stock "
        "location of the account warehouse is used.",
    )
