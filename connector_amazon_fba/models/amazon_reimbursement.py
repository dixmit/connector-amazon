# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import logging

from odoo import api, fields, models

from odoo.addons.connector_amazon.models.amazon_client import parse_amazon_datetime
from odoo.addons.connector_amazon.models.amazon_listing import _to_float

from .amazon_return import _key, _read_tsv

_logger = logging.getLogger(__name__)


class AmazonReimbursement(models.Model):
    """Reimbursement for inventory lost or damaged in the Amazon warehouse.

    The units reimbursed in cash are gone from the FBA location: they are
    written off. The amount is kept for the settlement reconciliation.
    """

    _name = "amazon.reimbursement"
    _inherit = "amazon.stock.mixin"
    _description = "Amazon Reimbursement"
    _order = "approval_date desc, id desc"

    reimbursement_id = fields.Char(index=True)
    approval_date = fields.Datetime()
    reason = fields.Char()
    amazon_order_id = fields.Char()
    qty_cash = fields.Float(string="Qty reimbursed in cash")
    qty_inventory = fields.Float(string="Qty reimbursed in inventory")
    qty_total = fields.Float()
    amount_per_unit = fields.Float()
    amount_total = fields.Float()
    currency_name = fields.Char()

    _key_uniq = models.Constraint(
        "unique(account_id, key)", "This reimbursement has already been imported."
    )

    def _apply_stock(self):
        self.ensure_one()
        if self.qty_cash <= 0:
            return
        loss = self.product_id.with_company(self.company_id).property_stock_inventory
        self._stock_move(self.qty_cash, self.account_id.fba_location_id, loss)

    @api.model
    def _import_report(self, payload):
        # sudo: the records are created by the connector from the report;
        # operators run the synchronization but cannot create them by hand.
        records = self.sudo()
        created = 0
        for row in _read_tsv(payload._get_text()):
            sku = (row.get("sku") or "").strip()
            if not sku:
                continue
            key = _key(
                row.get("reimbursement-id"),
                sku,
                row.get("original-reimbursement-id"),
                row.get("amazon-order-id"),
            )
            if records.search_count(
                [("account_id", "=", payload.account_id.id), ("key", "=", key)]
            ):
                continue
            record = records.create(
                {
                    "account_id": payload.account_id.id,
                    "marketplace_id": payload.marketplace_id.id,
                    "key": key,
                    "sku": sku,
                    "reimbursement_id": row.get("reimbursement-id"),
                    "approval_date": parse_amazon_datetime(row.get("approval-date")),
                    "reason": row.get("reason"),
                    "amazon_order_id": row.get("amazon-order-id"),
                    "qty_cash": _to_float(row.get("quantity-reimbursed-cash")),
                    "qty_inventory": _to_float(
                        row.get("quantity-reimbursed-inventory")
                    ),
                    "qty_total": _to_float(row.get("quantity-reimbursed-total")),
                    "amount_per_unit": _to_float(row.get("amount-per-unit")),
                    "amount_total": _to_float(row.get("amount-total")),
                    "currency_name": row.get("currency-unit"),
                }
            )
            record._apply_pending()
            created += 1
        return created
