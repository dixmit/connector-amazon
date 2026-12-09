# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from datetime import timedelta

from odoo import fields, models
from odoo.exceptions import UserError

from .wc_client import WcAuthError, WcClient, WcError

CREDENTIALS_GROUP = "base.group_system"


class EcommerceAccount(models.Model):
    """WooCommerce store.

    Business logic lives in ``_do_woocommerce_<task>`` methods, run through
    ``_schedule_task`` and ``ecommerce.sync.run._dispatch``.
    """

    _inherit = "ecommerce.account"

    channel = fields.Selection(
        selection_add=[("woocommerce", "WooCommerce")],
        ondelete={"woocommerce": "cascade"},
    )
    wc_url = fields.Char(
        string="Store URL", help="For example https://shop.example.com"
    )
    # Credentials: only visible and editable for the system administrators
    wc_consumer_key = fields.Char(string="Consumer Key", groups=CREDENTIALS_GROUP)
    wc_consumer_secret = fields.Char(string="Consumer Secret", groups=CREDENTIALS_GROUP)
    wc_verify_ssl = fields.Boolean(string="Verify SSL Certificate", default=True)
    wc_import_statuses = fields.Char(
        string="Orders to Import",
        default="processing,on-hold,completed",
        help="Comma separated statuses of WooCommerce. The orders in another "
        "status are not imported (an imported order is still cancelled when "
        "it is cancelled in WooCommerce).",
    )
    wc_orders_start_date = fields.Datetime(
        string="Orders Start Date",
        help="First import of orders: orders updated after this date. By "
        "default the last 7 days.",
    )

    # ------------------------------------------------------------------
    # Connection
    # ------------------------------------------------------------------
    def _get_client_woocommerce(self):
        self.ensure_one()
        # sudo: the credentials are restricted to the administrators, but every
        # user of the connector can run the synchronizations.
        account = self.sudo()
        return WcClient(
            account.wc_url,
            account.wc_consumer_key,
            account.wc_consumer_secret,
            verify_ssl=account.wc_verify_ssl,
        )

    def _test_connection_woocommerce(self):
        self.ensure_one()
        try:
            self._get_client().request("GET", "products", params={"per_page": 1})
        except WcError as error:
            if isinstance(error, WcAuthError):
                # Not raised: raising would roll back the error state we store
                self._set_auth_error(str(error))
            return self._notify(str(error), "danger")
        self._set_connected()
        self._wc_ensure_shop()
        return self._notify(self.env._("Connection successful."), "success")

    def _wc_ensure_shop(self):
        """A WooCommerce account has one shop: the store."""
        self.ensure_one()
        if not self.shop_ids:
            # sudo: users cannot create shops; the store needs one to work
            self.env["ecommerce.shop"].sudo().create(
                {"account_id": self.id, "name": self.name}
            )

    def _wc_get_shop(self):
        self.ensure_one()
        shop = self.shop_ids.filtered("active")[:1]
        if not shop:
            raise UserError(
                self.env._("The account has no shop. Test the connection first.")
            )
        return shop

    # ------------------------------------------------------------------
    # Listings
    # ------------------------------------------------------------------
    def action_wc_import_listings(self):
        return self._action_run_task("woocommerce_listings")

    def _do_woocommerce_listings(self):
        self.ensure_one()
        shop = self._wc_get_shop()
        counts = self.env["ecommerce.listing"]._wc_import(shop, self._get_client())
        return {
            "message": self.env._(
                "%(listings)s listings imported, %(archived)s archived.",
                listings=counts["listings"],
                archived=counts["archived"],
            )
        }

    def action_wc_push_prices(self):
        self._check_manager(
            self.env._("Only e-commerce administrators can update the prices.")
        )
        return self._action_run_task("woocommerce_push_prices")

    def _do_woocommerce_push_prices(self):
        self.ensure_one()
        listings = self.env["ecommerce.listing"].search(
            [("account_id", "=", self.id), ("push_price", "=", True)]
        )
        done = listings.action_push_prices() if listings else 0
        return {"message": self.env._("%s prices updated.", done)}

    # ------------------------------------------------------------------
    # Orders
    # ------------------------------------------------------------------
    def action_wc_import_orders(self):
        return self._action_run_task("woocommerce_orders")

    def _wc_import_statuses(self):
        self.ensure_one()
        return [
            s.strip() for s in (self.wc_import_statuses or "").split(",") if s.strip()
        ]

    def _do_woocommerce_orders(self):
        self.ensure_one()
        shop = self._wc_get_shop()
        client = self._get_client()
        until = fields.Datetime.now()
        since = (
            shop.last_order_update
            or self.wc_orders_start_date
            or (until - timedelta(days=7))
        )
        params = {
            "modified_after": since.strftime("%Y-%m-%dT%H:%M:%S"),
            "dates_are_gmt": "true",
            "orderby": "date",
            "order": "asc",
            "status": "any",
        }
        orders = errors = 0
        for order in client.iter_pages("orders", params):
            try:
                with self.env.cr.savepoint():
                    self.env["sale.order"]._wc_process_order(shop, order)
                orders += 1
            except UserError as error:
                errors += 1
                self._log(
                    "error",
                    self.env._(
                        "Order %(order)s not imported: %(error)s",
                        order=order.get("number") or order.get("id"),
                        error=str(error),
                    ),
                )
        if not errors:
            # sudo: technical watermark; operators run the synchronizations
            # but cannot edit the shops. With errors it does not move, so the
            # orders that failed are tried again.
            shop.sudo().last_order_update = until
        return {
            "message": self.env._(
                "%(orders)s orders processed, %(errors)s with errors.",
                orders=orders,
                errors=errors,
            )
        }
