# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import api, fields, models


class AmazonAccountMarketplace(models.Model):
    _name = "amazon.account.marketplace"
    _description = "Amazon Account Marketplace"
    _check_company_auto = True
    _order = "account_id, marketplace_id"

    account_id = fields.Many2one(
        "amazon.account", required=True, ondelete="cascade", index=True
    )
    marketplace_id = fields.Many2one(
        "amazon.marketplace", required=True, ondelete="restrict"
    )
    company_id = fields.Many2one(
        related="account_id.company_id", store=True, index=True
    )
    region = fields.Selection(related="marketplace_id.region")
    active = fields.Boolean(default=True)
    last_order_update = fields.Datetime(
        readonly=True, help="Orders updated up to this date have been imported."
    )
    partner_id = fields.Many2one(
        "res.partner",
        check_company=True,
        help="Generic customer used when Amazon returns no buyer data (the "
        "application has no PII roles).",
    )
    pricelist_id = fields.Many2one(
        "product.pricelist",
        check_company=True,
        help="Prices sent to Amazon for this marketplace. By default the sales "
        "price of the product is used.",
    )

    _account_marketplace_uniq = models.Constraint(
        "unique(account_id, marketplace_id)",
        "The marketplace is already configured for this account.",
    )

    @api.depends("marketplace_id.name", "account_id.name")
    def _compute_display_name(self):
        for record in self:
            record.display_name = (
                f"{record.account_id.name} / {record.marketplace_id.name}"
            )
