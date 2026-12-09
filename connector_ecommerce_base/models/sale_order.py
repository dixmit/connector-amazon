# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import api, fields, models


class SaleOrder(models.Model):
    """Orders imported from a channel are regular sale orders.

    The order is created with the standard ``sale.order`` machinery: the
    fiscal position comes from the customer and its country, and the taxes
    from the products.
    """

    _inherit = "sale.order"

    ecommerce_shop_id = fields.Many2one(
        "ecommerce.shop", copy=False, index="btree_not_null", readonly=True
    )
    ecommerce_account_id = fields.Many2one(
        related="ecommerce_shop_id.account_id", store=True, index="btree_not_null"
    )
    ecommerce_channel = fields.Selection(
        related="ecommerce_shop_id.channel", store=True
    )
    ecommerce_order_id = fields.Char(
        string="Channel Order ID", copy=False, index="btree_not_null", readonly=True
    )
    ecommerce_status = fields.Char(string="Channel Status", copy=False, readonly=True)
    ecommerce_last_update = fields.Datetime(
        string="Channel Last Update", copy=False, readonly=True
    )

    _ecommerce_order_uniq = models.Constraint(
        "unique(ecommerce_account_id, ecommerce_order_id)",
        "The order has already been imported.",
    )

    def _ecommerce_channel_name(self):
        self.ensure_one()
        channels = dict(
            self._fields["ecommerce_channel"]._description_selection(self.env)
        )
        return channels.get(self.ecommerce_channel, "")

    # Import ---------------------------------------------------------------
    @api.model
    def _ecommerce_find(self, account, order_id):
        # sudo: orders are imported by the connector, whatever the sales rights
        # of the user.
        return self.sudo().search(
            [
                ("ecommerce_account_id", "=", account.id),
                ("ecommerce_order_id", "=", order_id),
            ]
        )

    @api.model
    def _ecommerce_pricelist(self, shop, currency):
        """Pricelist of the shop or the first one in the currency of the order."""
        if shop.pricelist_id.currency_id == currency:
            return shop.pricelist_id
        return self.env["product.pricelist"].search(
            [
                ("currency_id", "=", currency.id),
                ("company_id", "in", (False, shop.company_id.id)),
            ],
            limit=1,
        )

    @api.model
    def _ecommerce_shipping_product(self, account):
        if not account.shipping_product_id:
            # sudo: technical product, created on demand
            account.sudo().shipping_product_id = (
                self.env["product.product"]
                .sudo()
                .with_company(account.company_id)
                .create(
                    {
                        "name": self.env._("Delivery Charges"),
                        "type": "service",
                        "company_id": account.company_id.id,
                    }
                )
            )
        return account.shipping_product_id

    @api.model
    def _ecommerce_create(self, shop, values, lines):
        """Create the order of ``shop`` with the values the channel computed
        (``ecommerce_order_id``, partners, dates, pricelist...) and the values
        of its lines."""
        account = shop.account_id
        company = account.company_id
        warehouse = shop._get_order_warehouse()
        return (
            self.with_company(company)
            .with_context(mail_create_nosubscribe=True)
            .create(
                {
                    **values,
                    **({"warehouse_id": warehouse.id} if warehouse else {}),
                    "ecommerce_shop_id": shop.id,
                    "company_id": company.id,
                    "user_id": account.user_id.id,
                    "team_id": account.team_id.id,
                    "order_line": [(0, 0, vals) for vals in lines],
                }
            )
        )

    def _ecommerce_apply(self, cancelled=False, delivered=False):
        """Bring the order to the state of the channel."""
        self.ensure_one()
        if cancelled:
            self._ecommerce_cancel()
            return
        if self.state in ("draft", "sent"):
            self.action_confirm()
        if delivered:
            self._ecommerce_deliver()

    # Checks and warnings --------------------------------------------------
    def _ecommerce_warn(self, message):
        """Warning in the log of the synchronization and in the order."""
        self.ensure_one()
        self.ecommerce_account_id._log("warning", message, self)
        self.message_post(body=message)

    def _ecommerce_check_total(self, total, tolerance=0.02):
        """Warn when the total differs from the one of the channel."""
        self.ensure_one()
        tolerance *= max(len(self.order_line), 1)
        if abs(self.amount_total - total) > tolerance:
            self._ecommerce_warn(
                self.env._(
                    "The total %(odoo)s in Odoo does not match %(channel)s "
                    "(%(total)s). Review the taxes and the fiscal position.",
                    odoo=self.amount_total,
                    channel=self._ecommerce_channel_name(),
                    total=total,
                )
            )

    # Delivery and cancellation --------------------------------------------
    def _ecommerce_deliver(self):
        """The order was shipped according to the channel.

        Hook for the modules that move the stock: by default the delivery is
        left to the warehouse operators.
        """
        self.ensure_one()

    def _ecommerce_cancel(self):
        self.ensure_one()
        if self.state == "cancel":
            return
        if any(p.state == "done" for p in self.picking_ids):
            self.ecommerce_account_id._log(
                "warning",
                self.env._(
                    "Order %(order)s was cancelled in %(channel)s but its stock "
                    "already left. Register the return.",
                    order=self.ecommerce_order_id,
                    channel=self._ecommerce_channel_name(),
                ),
                self,
            )
            return
        self.with_context(disable_cancel_warning=True)._action_cancel()
