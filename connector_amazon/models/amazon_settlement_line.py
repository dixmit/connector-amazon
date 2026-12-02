# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import logging

from odoo import api, fields, models

_logger = logging.getLogger(__name__)


class AmazonSettlementLine(models.Model):
    _name = "amazon.settlement.line"
    _description = "Amazon Settlement Line"
    _order = "settlement_id, id"

    settlement_id = fields.Many2one(
        "amazon.settlement", required=True, ondelete="cascade", index=True
    )
    company_id = fields.Many2one(related="settlement_id.company_id", store=True)
    currency_id = fields.Many2one(related="settlement_id.currency_id")
    transaction_type = fields.Char(index=True)
    amount_type = fields.Char()
    amount_description = fields.Char()
    amount = fields.Monetary(currency_field="currency_id")
    order_ref = fields.Char(string="Amazon Order", index=True)
    amazon_order_id = fields.Many2one("sale.order", string="Order")
    adjustment_ref = fields.Char(string="Adjustment ID")
    sku = fields.Char()
    marketplace_name = fields.Char()
    posted_date = fields.Datetime()
    concept_id = fields.Many2one(
        "amazon.settlement.concept",
        compute="_compute_concept_id",
        store=True,
        readonly=False,
    )

    @api.depends("transaction_type", "amount_type", "amount_description")
    def _compute_concept_id(self):
        concepts = {}
        for line in self:
            company = line.company_id
            if company.id not in concepts:
                concepts[company.id] = self.env["amazon.settlement.concept"].search(
                    [("company_id", "=", company.id)]
                )
            line.concept_id = concepts[company.id]._match(
                line.transaction_type, line.amount_type, line.amount_description
            )
