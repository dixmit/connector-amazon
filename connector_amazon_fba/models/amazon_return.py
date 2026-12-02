# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import csv
import hashlib
import io

from odoo import api, fields, models

from odoo.addons.connector_amazon.models.amazon_client import parse_amazon_datetime
from odoo.addons.connector_amazon.models.amazon_listing import _to_float


def _read_tsv(text):
    return csv.DictReader(io.StringIO(text), delimiter="\t")


def _key(*parts):
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()


class AmazonReturn(models.Model):
    """Customer return received in the Amazon warehouse.

    Sellable units go back to the FBA location, the others to the account
    unfulfillable location.
    """

    _name = "amazon.return"
    _inherit = "amazon.stock.mixin"
    _description = "Amazon Customer Return"
    _order = "return_date desc, id desc"

    amazon_order_id = fields.Char(index=True)
    return_date = fields.Datetime()
    quantity = fields.Float()
    disposition = fields.Char(string="Detailed disposition")
    reason = fields.Char()
    license_plate = fields.Char()
    is_sellable = fields.Boolean(compute="_compute_is_sellable", store=True)

    _key_uniq = models.Constraint(
        "unique(account_id, key)", "This return has already been imported."
    )

    @api.depends("disposition")
    def _compute_is_sellable(self):
        for record in self:
            record.is_sellable = (record.disposition or "").upper() == "SELLABLE"

    def _apply_stock(self):
        self.ensure_one()
        account = self.account_id
        destination = (
            account.fba_location_id
            if self.is_sellable
            else account._get_fba_unfulfillable_location()
        )
        customers = self.env.ref("stock.stock_location_customers")
        self._stock_move(self.quantity, customers, destination)

    @api.model
    def _import_report(self, payload):
        # sudo: the records are created by the connector from the report;
        # operators run the synchronization but cannot create them by hand.
        records = self.sudo()
        created = 0
        for row in _read_tsv(payload._get_text()):
            quantity = _to_float(row.get("quantity"))
            sku = (row.get("sku") or "").strip()
            if not sku or quantity <= 0:
                continue
            key = _key(
                row.get("return-date"),
                row.get("order-id"),
                sku,
                row.get("license-plate-number"),
                quantity,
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
                    "amazon_order_id": row.get("order-id"),
                    "return_date": parse_amazon_datetime(row.get("return-date")),
                    "quantity": quantity,
                    "disposition": row.get("detailed-disposition"),
                    "reason": row.get("reason"),
                    "license_plate": row.get("license-plate-number"),
                }
            )
            record._apply_pending()
            created += 1
        return created
