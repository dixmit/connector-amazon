# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import fields, models

from .amazon_client import AmazonAuthError, AmazonError


class EcommerceSyncRun(models.Model):
    _inherit = "ecommerce.sync.run"

    task = fields.Selection(
        selection_add=[
            ("amazon_marketplaces", "Amazon: marketplaces"),
            ("amazon_listings", "Amazon: import listings"),
            ("amazon_poll_reports", "Amazon: check reports"),
            ("amazon_push_prices", "Amazon: update prices"),
            ("amazon_orders", "Amazon: import orders"),
            ("amazon_settlements", "Amazon: import settlements"),
            ("amazon_invoices", "Amazon: import invoices"),
        ],
        ondelete={
            "amazon_marketplaces": "cascade",
            "amazon_listings": "cascade",
            "amazon_poll_reports": "cascade",
            "amazon_push_prices": "cascade",
            "amazon_orders": "cascade",
            "amazon_settlements": "cascade",
            "amazon_invoices": "cascade",
        },
    )

    def _is_auth_error(self, error):
        return isinstance(error, AmazonAuthError) or super()._is_auth_error(error)

    def _is_expected_error(self, error):
        return isinstance(error, AmazonError) or super()._is_expected_error(error)
