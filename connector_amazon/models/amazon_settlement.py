# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import csv
import io
import re

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_is_zero

from .amazon_client import parse_amazon_datetime

SETTLEMENT_REPORT_TYPE = "GET_V2_SETTLEMENT_REPORT_DATA_FLAT_FILE_V2"


def _to_amount(value):
    """Parse an amount written as ``1234.56``, ``1.234,56`` or ``1,234.56``."""
    value = re.sub(r"[^\d,.\-]", "", value or "")
    if not value:
        return 0.0
    comma, dot = value.rfind(","), value.rfind(".")
    if comma > dot:  # decimal comma
        value = value.replace(".", "").replace(",", ".")
    else:
        value = value.replace(",", "")
    try:
        return float(value)
    except ValueError:
        return 0.0


def _parse_date(value):
    """Settlement dates come as ISO 8601 or ``2026-11-01 00:00:00 UTC``."""
    value = (value or "").strip()
    if not value:
        return False
    value = value.replace(" UTC", "Z").replace(" ", "T", 1)
    if value.endswith("ZZ"):
        value = value[:-1]
    return parse_amazon_datetime(value)


class AmazonSettlement(models.Model):
    """Payment period of Amazon (settlement report V2).

    One accounting entry is generated for each settlement. The net amount is
    posted against a bridge account ("Amazon receivable") that the bank
    reconciliation of Odoo clears with the deposit of the bank statement.
    No customer invoice is created.
    """

    _name = "amazon.settlement"
    _description = "Amazon Settlement"
    _order = "date_end desc, id desc"
    _check_company_auto = True

    name = fields.Char(compute="_compute_name", store=True)
    account_id = fields.Many2one(
        "ecommerce.account", required=True, ondelete="restrict", index=True
    )
    company_id = fields.Many2one(related="account_id.company_id", store=True)
    settlement_id = fields.Char(required=True, index=True, readonly=True)
    date_start = fields.Datetime(readonly=True)
    date_end = fields.Datetime(readonly=True)
    deposit_date = fields.Datetime(readonly=True)
    currency_id = fields.Many2one("res.currency", required=True, readonly=True)
    total_amount = fields.Monetary(
        currency_field="currency_id", readonly=True, help="Total of the report"
    )
    lines_total = fields.Monetary(
        currency_field="currency_id", compute="_compute_totals", store=True
    )
    difference = fields.Monetary(
        currency_field="currency_id",
        compute="_compute_totals",
        store=True,
        help="Reported total minus the sum of the lines. It must be zero to post.",
    )
    unclassified_count = fields.Integer(compute="_compute_totals", store=True)
    state = fields.Selection(
        [
            ("imported", "Imported"),
            ("posted", "Posted"),
            ("reconciled", "Reconciled"),
        ],
        default="imported",
        readonly=True,
        index=True,
    )
    payload_id = fields.Many2one("amazon.payload", readonly=True)
    line_ids = fields.One2many("amazon.settlement.line", "settlement_id")
    move_id = fields.Many2one("account.move", readonly=True, copy=False)
    bridge_line_id = fields.Many2one("account.move.line", readonly=True, copy=False)

    _settlement_uniq = models.Constraint(
        "unique(account_id, settlement_id)", "This settlement already exists."
    )

    @api.depends("settlement_id", "date_end")
    def _compute_name(self):
        for settlement in self:
            settlement.name = settlement.settlement_id

    @api.depends("line_ids.amount", "line_ids.concept_id", "total_amount")
    def _compute_totals(self):
        for settlement in self:
            total = sum(settlement.line_ids.mapped("amount"))
            settlement.lines_total = total
            settlement.difference = settlement.currency_id.round(
                settlement.total_amount - total
            )
            settlement.unclassified_count = len(
                settlement.line_ids.filtered(lambda r: not r.concept_id)
            )

    # Import ------------------------------------------------------------
    @api.model
    def _import_report(self, payload):
        """Create the settlement of a settlement flat file."""
        rows = list(csv.DictReader(io.StringIO(payload._get_text()), delimiter="\t"))
        if not rows:
            return self.browse()
        header = next(
            (r for r in rows if (r.get("total-amount") or "").strip()), rows[0]
        )
        settlement_ref = (header.get("settlement-id") or "").strip()
        if not settlement_ref:
            raise UserError(self.env._("The report has no settlement ID."))
        currency = self.env["res.currency"].search(
            [("name", "=", (header.get("currency") or "").strip())], limit=1
        )
        if not currency:
            raise UserError(
                self.env._("Unknown or inactive currency %s.", header.get("currency"))
            )
        account = payload.account_id
        settlement = self.search(
            [("account_id", "=", account.id), ("settlement_id", "=", settlement_ref)]
        )
        if settlement.state != "imported" and settlement:
            # Already posted: never rewrite accounting data
            return settlement
        values = {
            "account_id": account.id,
            "settlement_id": settlement_ref,
            "date_start": _parse_date(header.get("settlement-start-date")),
            "date_end": _parse_date(header.get("settlement-end-date")),
            "deposit_date": _parse_date(header.get("deposit-date")),
            "currency_id": currency.id,
            "total_amount": _to_amount(header.get("total-amount")),
            "payload_id": payload.id,
        }
        if settlement:
            settlement.line_ids.unlink()
            settlement.write(values)
        else:
            settlement = self.create(values)
        orders = {
            o.ecommerce_order_id: o.id
            # sudo: link the lines with the orders, whatever the sales rights
            # of the user.
            for o in self.env["sale.order"]
            .sudo()
            .search([("ecommerce_account_id", "=", account.id)])
        }
        line_values = []
        for row in rows:
            transaction_type = (row.get("transaction-type") or "").strip()
            if row is header and not transaction_type:
                continue
            amount = _to_amount(row.get("amount"))
            if not transaction_type and not amount:
                continue
            order_ref = (row.get("order-id") or "").strip()
            line_values.append(
                {
                    "settlement_id": settlement.id,
                    "transaction_type": transaction_type,
                    "amount_type": (row.get("amount-type") or "").strip(),
                    "amount_description": (row.get("amount-description") or "").strip(),
                    "amount": amount,
                    "order_ref": order_ref,
                    "amazon_order_id": orders.get(order_ref),
                    "adjustment_ref": (row.get("adjustment-id") or "").strip(),
                    "sku": (row.get("sku") or "").strip(),
                    "marketplace_name": (row.get("marketplace-name") or "").strip(),
                    "posted_date": _parse_date(row.get("posted-date-time"))
                    or _parse_date(row.get("posted-date")),
                }
            )
        self.env["amazon.settlement.line"].create(line_values)
        return settlement

    # Classification and accounting -------------------------------------
    def action_classify(self):
        """Apply the concepts again (after changing the configuration)."""
        for settlement in self.filtered(lambda r: r.state == "imported"):
            settlement.line_ids._compute_concept_id()
        return True

    def _prepare_move_vals(self):
        self.ensure_one()
        account = self.account_id
        if not account.settlement_journal_id or not account.settlement_account_id:
            raise UserError(
                self.env._(
                    "Configure the settlement journal and the bridge account of "
                    "the Amazon account first."
                )
            )
        if self.unclassified_count:
            raise UserError(
                self.env._(
                    "Settlement %(name)s has %(count)s lines without concept. "
                    "Create the missing concepts and classify again.",
                    name=self.name,
                    count=self.unclassified_count,
                )
            )
        if not float_is_zero(
            self.difference, precision_rounding=self.currency_id.rounding
        ):
            raise UserError(
                self.env._(
                    "The lines of settlement %(name)s do not add up to the "
                    "reported total (difference %(diff)s).",
                    name=self.name,
                    diff=self.difference,
                )
            )
        company = self.company_id
        date = (self.deposit_date or self.date_end or fields.Datetime.now()).date()
        foreign = self.currency_id != company.currency_id
        grouped = {}
        for line in self.line_ids:
            key = line.concept_id.account_id
            grouped.setdefault(key, [line.concept_id.name, 0.0])
            grouped[key][1] += line.amount
        move_lines = []
        balance_total = 0.0
        for gl_account, (label, amount) in grouped.items():
            balance = (
                self.currency_id._convert(amount, company.currency_id, company, date)
                if foreign
                else amount
            )
            balance = company.currency_id.round(balance)
            balance_total += balance
            move_lines.append(
                (
                    0,
                    0,
                    {
                        "name": f"{label} - {self.name}",
                        "account_id": gl_account.id,
                        "debit": -balance if balance < 0 else 0.0,
                        "credit": balance if balance > 0 else 0.0,
                        **(
                            {
                                "currency_id": self.currency_id.id,
                                "amount_currency": -amount,
                            }
                            if foreign
                            else {}
                        ),
                    },
                )
            )
        move_lines.append(
            (
                0,
                0,
                {
                    "name": self.env._("Amazon settlement %s", self.name),
                    "account_id": account.settlement_account_id.id,
                    # The bridge line takes the remaining balance so the entry
                    # is balanced even after the currency conversion
                    "debit": balance_total if balance_total > 0 else 0.0,
                    "credit": -balance_total if balance_total < 0 else 0.0,
                    **(
                        {
                            "currency_id": self.currency_id.id,
                            "amount_currency": self.lines_total,
                        }
                        if foreign
                        else {}
                    ),
                },
            )
        )
        return {
            "move_type": "entry",
            "journal_id": account.settlement_journal_id.id,
            "company_id": company.id,
            "date": date,
            "ref": self.env._("Amazon settlement %s", self.name),
            "line_ids": move_lines,
        }

    def action_post(self):
        for settlement in self.filtered(lambda r: r.state == "imported"):
            move = (
                self.env["account.move"]
                .with_company(settlement.company_id)
                .create(settlement._prepare_move_vals())
            )
            move.action_post()
            bridge = move.line_ids.filtered(
                lambda line, s=settlement: (
                    line.account_id == s.account_id.settlement_account_id
                )
            )[:1]
            settlement.write(
                {"move_id": move.id, "bridge_line_id": bridge.id, "state": "posted"}
            )
        self._refresh_reconciliation()

    def action_unpost(self):
        """Cancel the entry of a settlement that is not reconciled yet."""
        for settlement in self.filtered(lambda r: r.state == "posted"):
            move = settlement.move_id
            settlement.write({"move_id": False, "bridge_line_id": False})
            if move:
                move.button_draft()
                move.unlink()
            settlement.state = "imported"

    def _refresh_reconciliation(self):
        for settlement in self.filtered(lambda r: r.state in ("posted", "reconciled")):
            line = settlement.bridge_line_id
            settlement.state = "reconciled" if line and line.reconciled else "posted"

    def action_refresh_reconciliation(self):
        self._refresh_reconciliation()

    def action_open_move(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "account.move",
            "res_id": self.move_id.id,
            "view_mode": "form",
        }

    def action_open_bridge_line(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Settlement balance"),
            "res_model": "account.move.line",
            "view_mode": "list,form",
            "domain": [("id", "=", self.bridge_line_id.id)],
        }

    @api.ondelete(at_uninstall=False)
    def _unlink_except_posted(self):
        if any(s.state != "imported" for s in self):
            raise UserError(self.env._("Only imported settlements can be deleted."))
