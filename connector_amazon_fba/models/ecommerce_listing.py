# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import api, fields, models


class AmazonListing(models.Model):
    _inherit = "ecommerce.listing"

    is_fba = fields.Boolean(compute="_compute_is_fba", store=True)

    @api.depends("fulfillment_channel")
    def _compute_is_fba(self):
        for listing in self:
            listing.is_fba = (
                (listing.fulfillment_channel or "").upper().startswith("AMAZON")
            )
