# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import logging

from odoo import fields, models

_logger = logging.getLogger(__name__)


class AmazonSettlementConcept(models.Model):
    """Accounting classification of a settlement line.

    Amazon does not publish the list of ``transaction-type``, ``amount-type``
    and ``amount-description`` values, so the mapping is configured by the
    user. An empty field matches any value; the most specific concept wins.
    """

    _name = "amazon.settlement.concept"
    _description = "Amazon Settlement Concept"
    _order = "sequence, id"
    _check_company_auto = True

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    company_id = fields.Many2one(
        "res.company", required=True, default=lambda s: s.env.company
    )
    transaction_type = fields.Char(help="Empty: any")
    amount_type = fields.Char(help="Empty: any")
    amount_description = fields.Char(help="Empty: any")
    account_id = fields.Many2one(
        "account.account",
        required=True,
        check_company=True,
        domain="[('account_type', 'not in', "
        "('asset_receivable', 'liability_payable'))]",
    )
    active = fields.Boolean(default=True)

    @staticmethod
    def _norm(value):
        return (value or "").strip().lower()

    def _specificity(self):
        self.ensure_one()
        return sum(
            1
            for field in ("transaction_type", "amount_type", "amount_description")
            if self[field]
        )

    def _match(self, transaction_type, amount_type, amount_description):
        """Return the most specific concept matching the values (or empty)."""
        values = {
            "transaction_type": self._norm(transaction_type),
            "amount_type": self._norm(amount_type),
            "amount_description": self._norm(amount_description),
        }
        candidates = self.filtered(
            lambda c: all(
                not c[field] or self._norm(c[field]) == value
                for field, value in values.items()
            )
        )
        if not candidates:
            return self.browse()
        return candidates.sorted(lambda c: (-c._specificity(), c.sequence, c.id))[:1]
