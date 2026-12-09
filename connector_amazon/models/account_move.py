# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import csv
import io

from odoo import fields, models
from odoo.exceptions import UserError

from .amazon_settlement import _parse_date, _to_amount

# Allowed difference between the taxes of Amazon and the ones of Odoo (per line)
TOLERANCE = 0.02
# transaction types of the VAT report that are credit notes
REFUND_WORDS = ("REFUND", "RETURN")


def _read_rows(text):
    """Rows of the VAT report with lower-cased column names."""
    first = (text or "").split("\n", 1)[0]
    delimiter = "\t" if first.count("\t") > first.count(",") else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    for row in reader:
        yield {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}


def _amount(row, column):
    return abs(_to_amount(row.get(column)))


def _signed(row, column):
    return _to_amount(row.get(column))


class AccountMove(models.Model):
    """Invoices that Amazon issues in the name of the seller (VAT Calculation
    Service). They are the invoices of the seller, so they are recorded with the
    number of Amazon; Odoo never issues a second invoice for the same sale."""

    _inherit = "account.move"

    amazon_account_id = fields.Many2one(
        "ecommerce.account", copy=False, readonly=True, index=True
    )
    amazon_payload_id = fields.Many2one("amazon.payload", copy=False, readonly=True)

    # ------------------------------------------------------------------
    # Import of the VAT report
    # ------------------------------------------------------------------
    def _amazon_import_invoices(self, payload):
        """Create the invoices and credit notes of a ``vat_report`` payload."""
        account = payload.account_id
        groups = {}
        for row in _read_rows(payload._get_text()):
            number = row.get("vat invoice number")
            if not number or row.get("is amazon invoiced", "").upper() == "FALSE":
                continue  # not invoiced by Amazon: it is not an invoice of this report
            groups.setdefault(number, []).append(row)
        missing = []
        # sudo: invoices are recorded by the connector, whatever the accounting
        # rights of the user who runs the synchronization.
        moves = self.sudo()
        for number, rows in groups.items():
            if moves.search(
                [("amazon_account_id", "=", account.id), ("name", "=", number)],
                limit=1,
            ):
                continue
            order = self.env["sale.order"].search(
                [
                    ("ecommerce_account_id", "=", account.id),
                    ("ecommerce_order_id", "=", rows[0].get("order id")),
                ],
                limit=1,
            )
            if not order:
                missing.append(rows[0].get("order id"))
                continue
            moves._amazon_create_invoice(payload, order, number, rows)
        if missing:
            raise UserError(
                self.env._(
                    "Orders not imported yet: %s. Import them and process the "
                    "report again.",
                    ", ".join(sorted(set(missing))),
                )
            )

    def _amazon_create_invoice(self, payload, order, number, rows):
        account = payload.account_id
        first = rows[0]
        is_refund = any(
            word in (first.get("transaction type") or "").upper()
            for word in REFUND_WORDS
        )
        currency = self.env["res.currency"].search(
            [("name", "=", first.get("currency"))], limit=1
        )
        values = {
            "move_type": "out_refund" if is_refund else "out_invoice",
            "name": number,
            "journal_id": account.invoice_journal_id.id,
            "company_id": account.company_id.id,
            "partner_id": order.partner_invoice_id.id,
            "fiscal_position_id": order.fiscal_position_id.id,
            "currency_id": (currency or order.currency_id).id,
            "invoice_date": _parse_date(first.get("shipment date"))
            or order.date_order.date(),
            "invoice_origin": order.name,
            "ref": order.ecommerce_order_id,
            "amazon_account_id": account.id,
            "amazon_payload_id": payload.id,
            "invoice_line_ids": [
                (0, 0, line) for row in rows for line in self._amazon_lines(order, row)
            ],
        }
        original = first.get("original vat invoice number")
        if is_refund and original:
            values["reversed_entry_id"] = self.search(
                [("amazon_account_id", "=", account.id), ("name", "=", original)],
                limit=1,
            ).id
        move = self.create(values)
        expected = sum(
            _signed(row, f"{kind} tax amount")
            + _signed(row, f"{kind} tax amount promo")
            for row in rows
            for kind in ("our_price", "shipping", "giftwrap")
        )
        move.action_post()
        tolerance = TOLERANCE * max(len(move.invoice_line_ids), 1)
        if abs(move.amount_tax - abs(expected)) > tolerance:
            message = self.env._(
                "The tax of the invoice %(number)s is %(odoo)s in Odoo and %(amazon)s "
                "in Amazon.",
                number=number,
                odoo=move.amount_tax,
                amazon=abs(expected),
            )
            account._log("warning", message, record=move)
            move.message_post(body=message)
        return move

    def _amazon_lines(self, order, row):
        """Invoice lines of a row of the VAT report: item, delivery and gift wrap.

        The amounts are the ones of Amazon; the taxes are the ones of the
        sale order (Odoo computed them with the fiscal position).
        """
        account = order.ecommerce_account_id
        quantity = _amount(row, "quantity") or 1.0
        lines = []
        sale_line = order.order_line.filtered(
            lambda line: (
                line.ecommerce_line_type == "item"
                and line.product_id.default_code == row.get("sku")
            )
        )[:1]
        if not sale_line:
            marketplace = order.ecommerce_shop_id.marketplace_id
            product = self.env["sale.order"]._amazon_get_product(
                account, marketplace, row.get("sku")
            )
        else:
            product = sale_line.product_id
        item_net = _amount(row, "our_price tax exclusive selling price")
        item_promo = _amount(row, "our_price tax exclusive promo amount")
        lines.append(
            {
                "product_id": product.id,
                "name": sale_line.name or product.display_name,
                "quantity": quantity,
                "price_unit": item_net / quantity,
                "discount": item_promo / item_net * 100 if item_net else 0.0,
                "tax_ids": [
                    (6, 0, (sale_line.tax_ids or self._amazon_tax(row, order)).ids)
                ],
                "sale_line_ids": [(6, 0, sale_line.ids)],
            }
        )
        shipping = self.env["sale.order"]._ecommerce_shipping_product(account)
        shipping_sale_line = order.order_line.filtered(
            lambda line: line.ecommerce_line_type == "shipping"
        )[:1]
        for column, label in (
            ("shipping", self.env._("Delivery charges")),
            ("giftwrap", self.env._("Gift wrap")),
        ):
            net = _amount(row, f"{column} tax exclusive selling price")
            net -= _amount(row, f"{column} tax exclusive promo amount")
            if not net:
                continue
            lines.append(
                {
                    "product_id": shipping.id,
                    "name": label,
                    "quantity": 1.0,
                    "price_unit": net,
                    "tax_ids": [
                        (
                            6,
                            0,
                            (
                                shipping_sale_line.tax_ids
                                or self._amazon_tax(row, order)
                            ).ids,
                        )
                    ],
                    "sale_line_ids": [(6, 0, shipping_sale_line.ids)]
                    if column == "shipping"
                    else [],
                }
            )
        return lines

    def _amazon_tax(self, row, order):
        """Sales tax of the rate of the row, when the order has none."""
        rate = _to_amount(row.get("tax rate"))
        rate = rate * 100 if 0 < rate < 1 else rate
        return self.env["account.tax"].search(
            [
                ("type_tax_use", "=", "sale"),
                ("amount_type", "=", "percent"),
                ("amount", "=", rate),
                ("price_include", "=", False),
                ("company_id", "=", order.company_id.id),
            ],
            limit=1,
        )
