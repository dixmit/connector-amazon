# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import logging

from odoo import fields, models

_logger = logging.getLogger(__name__)


class AmazonInboundShipmentFba(models.Model):
    """Shipment as split by Amazon (one plan can create several)."""

    _name = "amazon.inbound.shipment.fba"
    _description = "Amazon FBA Shipment"

    inbound_id = fields.Many2one(
        "amazon.inbound.shipment", required=True, ondelete="cascade", index=True
    )
    company_id = fields.Many2one(related="inbound_id.company_id", store=True)
    amazon_shipment_id = fields.Char(required=True)
    confirmation_id = fields.Char(string="Shipment ID (FBA...)")
    status = fields.Char()
