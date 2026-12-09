# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import fields, models

from .wc_client import WcAuthError, WcError


class EcommerceSyncRun(models.Model):
    _inherit = "ecommerce.sync.run"

    task = fields.Selection(
        selection_add=[
            ("woocommerce_listings", "WooCommerce: import listings"),
            ("woocommerce_push_prices", "WooCommerce: update prices"),
            ("woocommerce_orders", "WooCommerce: import orders"),
        ],
        ondelete={
            "woocommerce_listings": "cascade",
            "woocommerce_push_prices": "cascade",
            "woocommerce_orders": "cascade",
        },
    )

    def _is_auth_error(self, error):
        return isinstance(error, WcAuthError) or super()._is_auth_error(error)

    def _is_expected_error(self, error):
        return isinstance(error, WcError) or super()._is_expected_error(error)
