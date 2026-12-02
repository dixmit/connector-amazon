# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import logging

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_round

from .amazon_client import parse_amazon_datetime

_logger = logging.getLogger(__name__)

# Statuses of Orders API v2026-01-01 (fulfillment.fulfillmentStatus)
CREATE_STATUSES = ("UNSHIPPED", "PARTIALLY_SHIPPED", "SHIPPED")
# Allowed difference between the taxes/total of Amazon and the ones of Odoo
TOLERANCE = 0.02


def _money(value):
    return float((value or {}).get("amount") or 0.0)


class SaleOrder(models.Model):
    """Amazon orders are regular sale orders.

    The order is created with the standard ``sale.order`` machinery: the
    fiscal position comes from the customer and its country, and the taxes
    from the products. Nothing is invoiced from here.
    """

    _inherit = "sale.order"

    amazon_account_id = fields.Many2one(
        "amazon.account", copy=False, index="btree_not_null", readonly=True
    )
    amazon_marketplace_id = fields.Many2one(
        "amazon.marketplace", copy=False, readonly=True
    )
    amazon_order_id = fields.Char(
        string="Amazon Order ID", copy=False, index="btree_not_null", readonly=True
    )
    amazon_status = fields.Char(copy=False, readonly=True)
    amazon_last_update = fields.Datetime(copy=False, readonly=True)
    amazon_payload_id = fields.Many2one("amazon.payload", copy=False, readonly=True)

    _amazon_order_uniq = models.Constraint(
        "unique(amazon_account_id, amazon_order_id)",
        "The Amazon order has already been imported.",
    )

    # Import ---------------------------------------------------------------
    @api.model
    def _amazon_process_payload(self, payload):
        """Create or update the sale order of an ``order`` payload."""
        order = payload._get_json()
        amazon_order_id = order["orderId"]
        status = (order.get("fulfillment") or {}).get("fulfillmentStatus")
        # sudo: Amazon orders are imported by the connector, whatever the sales
        # rights of the user.
        sale = self.sudo().search(
            [
                ("amazon_account_id", "=", payload.account_id.id),
                ("amazon_order_id", "=", amazon_order_id),
            ]
        )
        values = {
            "amazon_status": status,
            "amazon_last_update": parse_amazon_datetime(order.get("lastUpdatedTime")),
            "amazon_payload_id": payload.id,
        }
        if sale:
            sale.write(values)
        elif status in CREATE_STATUSES:
            sale = self.sudo()._amazon_create(payload, order, values)
        else:
            return sale  # pending orders are imported when they are confirmed
        sale._amazon_apply(order, status)
        return sale

    def _amazon_apply(self, order, status):
        self.ensure_one()
        if status == "CANCELLED":
            self._amazon_cancel()
            return
        if self.state in ("draft", "sent"):
            self.action_confirm()
        else:
            self._amazon_check_quantities(order)
        if status == "SHIPPED":
            self._amazon_deliver()

    @api.model
    def _amazon_create(self, payload, order, values):
        account = payload.account_id
        marketplace = payload.marketplace_id
        company = account.company_id
        contact, delivery = self.env["res.partner"]._amazon_get_partner(
            account, marketplace, order
        )
        currency = marketplace.currency_id
        pricelist = self.env["product.pricelist"].search(
            [
                ("currency_id", "=", currency.id),
                ("company_id", "in", (False, company.id)),
            ],
            limit=1,
        )
        # Without a warehouse of the account, Odoo applies the default one
        warehouse = account._get_order_warehouse()
        sale = (
            self.with_company(company)
            .with_context(mail_create_nosubscribe=True)
            .create(
                {
                    **values,
                    **({"warehouse_id": warehouse.id} if warehouse else {}),
                    "amazon_account_id": account.id,
                    "amazon_marketplace_id": marketplace.id,
                    "amazon_order_id": order["orderId"],
                    "partner_id": contact.id,
                    "partner_shipping_id": delivery.id,
                    "company_id": company.id,
                    "date_order": parse_amazon_datetime(order.get("createdTime")),
                    "client_order_ref": order["orderId"],
                    "origin": f"Amazon {order['orderId']}",
                    "pricelist_id": pricelist.id or False,
                    "user_id": account.user_id.id,
                    "team_id": account.team_id.id,
                    "order_line": [
                        (0, 0, vals)
                        for vals in self._amazon_line_values(
                            account, marketplace, order
                        )
                    ],
                }
            )
        )
        # Taxes are the ones Odoo computed (fiscal position and products): the
        # prices are converted to the base the taxes need and then compared.
        sale._amazon_set_prices(order, marketplace)
        sale._amazon_check_totals(order, marketplace)
        return sale

    @api.model
    def _amazon_get_product(self, account, marketplace, sku):
        listing = self.env["amazon.listing"].search(
            [
                ("account_id", "=", account.id),
                ("marketplace_id", "=", marketplace.id),
                ("seller_sku", "=", sku),
            ],
            limit=1,
        )
        if not listing.product_id:
            raise UserError(
                self.env._(
                    "SKU %(sku)s is not mapped to a product. Map it and process the "
                    "order again.",
                    sku=sku,
                )
            )
        return listing.product_id

    @api.model
    def _amazon_shipping_product(self, account):
        if not account.shipping_product_id:
            # sudo: technical product, created on demand
            account.sudo().shipping_product_id = (
                self.env["product.product"]
                .sudo()
                .with_company(account.company_id)
                .create(
                    {
                        "name": self.env._("Amazon Delivery Charges"),
                        "type": "service",
                        "company_id": account.company_id.id,
                    }
                )
            )
        return account.shipping_product_id

    @api.model
    def _amazon_line_values(self, account, marketplace, order):
        result = []
        for item in order.get("orderItems", []):
            product_data = item.get("product") or {}
            product = self._amazon_get_product(
                account, marketplace, product_data.get("sellerSku")
            )
            quantity = item.get("quantityOrdered", 0)
            result.append(
                {
                    "product_id": product.id,
                    "name": product_data.get("title") or product.display_name,
                    "product_uom_qty": quantity,
                    "amazon_item_id": item.get("orderItemId"),
                    "amazon_line_type": "item",
                }
            )
            if self._amazon_item_amounts(item, marketplace)["shipping"]["amount"]:
                result.append(
                    {
                        "product_id": self._amazon_shipping_product(account).id,
                        "name": self.env._(
                            "Delivery charges for %s", product.display_name
                        ),
                        "product_uom_qty": 1,
                        "amazon_item_id": item.get("orderItemId"),
                        "amazon_line_type": "shipping",
                    }
                )
        return result

    # Prices and taxes -----------------------------------------------------
    @staticmethod
    def _amazon_item_amounts(item, marketplace):
        """Amounts of an order item, as ``{"item": ..., "shipping": ...}``.

        Each one is ``{"amount", "tax", "discount", "gross"}``: ``amount`` is
        the price before discounts, ``tax`` its tax, ``discount`` the discount
        in the same base as ``amount`` and ``gross`` tells whether ``amount``
        includes the tax. ``ITEM`` and ``SHIPPING`` proceeds are tax-exclusive
        when Amazon shows the tax separately; otherwise the tax-included
        setting of the marketplace decides. Without proceeds the unit price
        is used.
        """
        quantity = item.get("quantityOrdered", 0)
        breakdowns = {
            b.get("type"): b for b in (item.get("proceeds") or {}).get("breakdowns", [])
        }

        def detailed(kind, subtype):
            return sum(
                _money(d.get("value"))
                for d in (breakdowns.get(kind) or {}).get("detailedBreakdowns") or []
                if d.get("subtype") == subtype
            )

        if "ITEM" not in breakdowns:
            price = ((item.get("product") or {}).get("price") or {}).get("unitPrice")
            zero = {"amount": 0.0, "tax": 0.0, "discount": 0.0, "gross": True}
            return {
                "item": {
                    **zero,
                    "amount": _money(price) * quantity,
                    "gross": marketplace.tax_included,
                },
                "shipping": zero,
            }
        separate = "TAX" in breakdowns

        def part(kind, subtype):
            amount = _money((breakdowns.get(kind) or {}).get("subtotal"))
            if kind == "SHIPPING":
                discount = abs(detailed("DISCOUNT", "SHIPPING"))
            else:
                discount = abs(
                    _money((breakdowns.get("DISCOUNT") or {}).get("subtotal"))
                )
                discount -= abs(detailed("DISCOUNT", "SHIPPING"))
            return {
                "amount": amount,
                "tax": detailed("TAX", subtype),
                "discount": max(discount, 0.0),
                "gross": False if separate else marketplace.tax_included,
            }

        return {"item": part("ITEM", "ITEM"), "shipping": part("SHIPPING", "SHIPPING")}

    def _amazon_set_prices(self, order, marketplace):
        """Set price and discount of each line on the base Odoo needs.

        The taxes are the ones Odoo applied (fiscal position and products).
        The amount charged by Amazon is converted with the standard tax
        computation so that the total of the line is the one of Amazon even if
        the taxes are not exactly the same.
        """
        self.ensure_one()
        items = {i.get("orderItemId"): i for i in order.get("orderItems", [])}
        for line in self.order_line:
            item = items.get(line.amazon_item_id)
            if not item or not line.product_uom_qty:
                continue
            data = self._amazon_item_amounts(item, marketplace)[line.amazon_line_type]
            # ``gross``: the price includes the tax; otherwise a separate tax
            # is added to get the amount charged to the customer
            includes_tax = data["gross"] or bool(data["tax"])
            gross = data["amount"] + (0.0 if data["gross"] else data["tax"])
            ratio = data["discount"] / data["amount"] if data["amount"] else 0.0
            price = gross / line.product_uom_qty
            taxes = line.tax_ids
            if includes_tax and taxes and not all(taxes.mapped("price_include")):
                price = taxes.with_context(force_price_include=True).compute_all(
                    price,
                    currency=self.currency_id,
                    quantity=1.0,
                    product=line.product_id,
                    partner=self.partner_id,
                )["total_excluded"]
            line.write({"price_unit": price, "discount": min(ratio * 100.0, 100.0)})

    def _amazon_check_totals(self, order, marketplace):
        """Warn when the total or the taxes differ from the ones of Amazon."""
        self.ensure_one()
        proceeds = order.get("proceeds") or {}
        total = _money(proceeds.get("grandTotal"))
        tax = 0.0
        for kind in ("TAX",):
            for b in proceeds.get("breakdowns", []):
                if b.get("type") == kind:
                    tax += _money(b.get("subtotal"))
        if not total or not tax:
            expected_total = expected_tax = 0.0
            for item in order.get("orderItems", []):
                for data in self._amazon_item_amounts(item, marketplace).values():
                    factor = 1 - (
                        data["discount"] / data["amount"] if data["amount"] else 0.0
                    )
                    expected_total += (
                        data["amount"] + (0.0 if data["gross"] else data["tax"])
                    ) * factor
                    expected_tax += data["tax"] * factor
            total = total or expected_total
            tax = tax or expected_tax
        tolerance = TOLERANCE * max(len(self.order_line), 1)
        problems = []
        if abs(self.amount_total - total) > tolerance:
            problems.append(
                self.env._(
                    "total %(odoo)s in Odoo and %(amazon)s in Amazon",
                    odoo=float_round(self.amount_total, 2),
                    amazon=float_round(total, 2),
                )
            )
        if tax and abs(self.amount_tax - tax) > tolerance:
            problems.append(
                self.env._(
                    "taxes %(odoo)s in Odoo and %(amazon)s in Amazon",
                    odoo=float_round(self.amount_tax, 2),
                    amazon=float_round(tax, 2),
                )
            )
        if problems:
            message = self.env._(
                "Order %(order)s does not match Amazon: %(problems)s. Check the "
                "taxes of the products and the fiscal positions.",
                order=self.amazon_order_id,
                problems="; ".join(problems),
            )
            self.amazon_account_id._log("warning", message, self)
            self.message_post(body=message)

    def _amazon_check_quantities(self, order):
        ordered = sum(i.get("quantityOrdered", 0) for i in order.get("orderItems", []))
        in_odoo = sum(self.order_line.mapped("product_uom_qty"))
        if ordered != in_odoo:
            self.amazon_account_id._log(
                "warning",
                self.env._(
                    "Order %(order)s changed in Amazon (%(new)s units, %(old)s in "
                    "Odoo). Review it manually.",
                    order=self.amazon_order_id,
                    new=ordered,
                    old=in_odoo,
                ),
                self,
            )

    # Delivery and cancellation --------------------------------------------
    def _amazon_deliver(self):
        """The order was shipped according to Amazon.

        Hook for the fulfillment modules: the stock is moved there (FBA) or
        the delivery is left to the warehouse operators (FBM).
        """
        self.ensure_one()

    def _amazon_cancel(self):
        self.ensure_one()
        if self.state == "cancel":
            return
        if any(p.state == "done" for p in self.picking_ids):
            self.amazon_account_id._log(
                "warning",
                self.env._(
                    "Order %s was cancelled in Amazon but its stock already left. "
                    "Register the return.",
                    self.amazon_order_id,
                ),
                self,
            )
            return
        self.with_context(disable_cancel_warning=True)._action_cancel()
