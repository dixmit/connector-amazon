# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import api, fields, models
from odoo.exceptions import UserError

from odoo.addons.connector_ecommerce_base.tools import to_float

from .wc_client import parse_wc_datetime

CANCEL_STATUSES = ("cancelled", "failed", "refunded")


class SaleOrder(models.Model):
    """WooCommerce orders are regular sale orders.

    The prices of WooCommerce are the ones without taxes: Odoo computes the
    taxes (fiscal position and products) and the total is compared with the one
    of WooCommerce.
    """

    _inherit = "sale.order"

    # Import ---------------------------------------------------------------
    @api.model
    def _wc_process_order(self, shop, order):
        """Create or update the sale order of an order of WooCommerce."""
        status = order.get("status")
        sale = self._ecommerce_find(shop.account_id, str(order["id"]))
        values = {
            "ecommerce_status": status,
            "ecommerce_last_update": parse_wc_datetime(order.get("date_modified_gmt")),
        }
        if sale:
            sale.write(values)
        elif status in shop.account_id._wc_import_statuses():
            sale = self.sudo()._wc_create(shop, order, values)
        else:
            return sale  # not imported until it reaches an imported status
        sale._ecommerce_apply(
            cancelled=status in CANCEL_STATUSES, delivered=status == "completed"
        )
        return sale

    @api.model
    def _wc_create(self, shop, order, values):
        contact, delivery = self.env["res.partner"]._wc_get_partner(shop, order)
        currency = self.env["res.currency"].search(
            [("name", "=", order.get("currency"))], limit=1
        )
        number = order.get("number") or order["id"]
        sale = self._ecommerce_create(
            shop,
            {
                **values,
                "ecommerce_order_id": str(order["id"]),
                "partner_id": contact.id,
                "partner_shipping_id": delivery.id,
                "date_order": parse_wc_datetime(order.get("date_created_gmt"))
                or fields.Datetime.now(),
                "client_order_ref": str(number),
                "origin": f"WooCommerce {number}",
                "pricelist_id": self._ecommerce_pricelist(shop, currency).id or False,
            },
            self._wc_line_values(shop, order),
        )
        sale._ecommerce_check_total(to_float(order.get("total")))
        return sale

    @api.model
    def _wc_get_product(self, shop, item):
        external_id = str(item.get("variation_id") or item["product_id"])
        listing = (
            self.env["ecommerce.listing"]
            .with_context(active_test=False)
            .search(
                [("shop_id", "=", shop.id), ("external_id", "=", external_id)],
                limit=1,
            )
        )
        if not listing:
            raise UserError(
                self.env._(
                    "Product %(name)s (%(id)s) is not in the listings. Import the "
                    "listings and process the order again.",
                    name=item.get("name"),
                    id=external_id,
                )
            )
        if not listing.product_id:
            raise UserError(
                self.env._(
                    "Product %(name)s (SKU %(sku)s) is not mapped to an Odoo "
                    "product. Map it and process the order again.",
                    name=item.get("name"),
                    sku=listing.sku or "-",
                )
            )
        return listing.product_id

    @api.model
    def _wc_line_values(self, shop, order):
        result = []
        for item in order.get("line_items") or []:
            product = self._wc_get_product(shop, item)
            quantity = to_float(item.get("quantity"))
            if not quantity:
                continue
            subtotal = to_float(item.get("subtotal"))
            total = to_float(item.get("total"))
            # subtotal is before the coupons, total after them (both without taxes)
            discount = (subtotal - total) / subtotal * 100.0 if subtotal else 0.0
            result.append(
                {
                    "product_id": product.id,
                    "name": item.get("name") or product.display_name,
                    "product_uom_qty": quantity,
                    "price_unit": subtotal / quantity,
                    "discount": min(max(discount, 0.0), 100.0),
                    "ecommerce_item_id": str(item.get("id") or ""),
                    "ecommerce_line_type": "item",
                }
            )
        shipping = self._ecommerce_shipping_product(shop.account_id)
        extras = [
            (line.get("id"), line.get("method_title"), line.get("total"))
            for line in order.get("shipping_lines") or []
        ]
        extras += [
            (line.get("id"), line.get("name"), line.get("total"))
            for line in order.get("fee_lines") or []
        ]
        for line_id, name, amount in extras:
            if to_float(amount):
                result.append(
                    {
                        "product_id": shipping.id,
                        "name": name or shipping.display_name,
                        "product_uom_qty": 1.0,
                        "price_unit": to_float(amount),
                        "ecommerce_item_id": str(line_id or ""),
                        "ecommerce_line_type": "shipping",
                    }
                )
        return result
