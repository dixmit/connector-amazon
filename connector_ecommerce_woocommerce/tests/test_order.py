# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from .common import FakeResponse, WcCommon

BILLING = {
    "first_name": "Ann",
    "last_name": "Smith",
    "company": "",
    "email": "ann@example.com",
    "phone": "600000000",
    "address_1": "Main 1",
    "address_2": "",
    "postcode": "08001",
    "city": "Barcelona",
    "country": "ES",
    "state": "B",
}
SHIPPING = {
    **BILLING,
    "first_name": "Bob",
    "address_1": "Other 2",
    "postcode": "08002",
}


def make_order(order_id=100, status="processing", total="23.00", items=None):
    return {
        "id": order_id,
        "number": str(order_id),
        "status": status,
        "currency": "EUR",
        "date_created_gmt": "2026-12-01T10:00:00",
        "date_modified_gmt": "2026-12-01T10:05:00",
        "total": total,
        "billing": BILLING,
        "shipping": SHIPPING,
        "line_items": items
        or [
            {
                "product_id": 10,
                "variation_id": 0,
                "name": "Widget",
                "quantity": 2,
                "subtotal": "20.00",
                "total": "18.00",
            }
        ],
        "shipping_lines": [{"method_title": "Flat rate", "total": "5.00"}],
        "fee_lines": [],
    }


class TestOrder(WcCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.account._wc_ensure_shop()
        cls.account.state = "connected"
        cls.shop = cls.account.shop_ids
        cls.product = env["product.product"].create(
            {"name": "Widget", "default_code": "SKU1", "taxes_id": False}
        )
        cls.account.shipping_product_id = env["product.product"].create(
            {"name": "Delivery", "type": "service", "taxes_id": False}
        )
        cls.listing = env["ecommerce.listing"].create(
            {
                "shop_id": cls.shop.id,
                "external_id": "10",
                "sku": "SKU1",
                "product_id": cls.product.id,
            }
        )

    def _import(self, *orders):
        self._patch_http([FakeResponse(200, list(orders))])
        return self.account._schedule_task("woocommerce_orders")

    def _sale(self, order_id="100"):
        return self.env["sale.order"].search(
            [
                ("ecommerce_shop_id", "=", self.shop.id),
                ("ecommerce_order_id", "=", order_id),
            ]
        )

    def test_order_is_created_and_confirmed(self):
        run = self._import(make_order())
        self.assertEqual(run.state, "done", run.message)
        sale = self._sale()
        self.assertEqual(sale.state, "sale")
        self.assertEqual(sale.ecommerce_status, "processing")
        self.assertEqual(sale.client_order_ref, "100")
        product_line = sale.order_line.filtered(lambda r: r.product_id == self.product)
        self.assertEqual(product_line.product_uom_qty, 2)
        self.assertEqual(product_line.price_unit, 10.0)
        self.assertAlmostEqual(product_line.discount, 10.0)
        self.assertEqual(sale.amount_total, 23.0)
        self.assertFalse(self.account.run_ids.log_ids)
        self.assertTrue(self.shop.last_order_update)

    def test_customer_and_delivery_address(self):
        self._import(make_order())
        sale = self._sale()
        partner = sale.partner_id
        self.assertEqual(partner.email, "ann@example.com")
        self.assertEqual(partner.country_id.code, "ES")
        self.assertEqual(sale.partner_shipping_id.parent_id, partner)
        self.assertEqual(sale.partner_shipping_id.type, "delivery")
        self.assertEqual(sale.partner_shipping_id.street, "Other 2")
        # the customer is reused by the next order
        self._import(make_order(order_id=101))
        self.assertEqual(self._sale("101").partner_id, partner)

    def test_reimport_updates_without_duplicating(self):
        self._import(make_order())
        self._import(make_order(status="completed"))
        sale = self._sale()
        self.assertEqual(len(sale), 1)
        self.assertEqual(sale.ecommerce_status, "completed")
        self.assertEqual(sale.state, "sale")

    def test_not_imported_statuses(self):
        self._import(make_order(status="pending"))
        self.assertFalse(self._sale())

    def test_cancelled_order_is_cancelled(self):
        self._import(make_order())
        self._import(make_order(status="cancelled"))
        self.assertEqual(self._sale().state, "cancel")

    def test_unmapped_product_is_logged_and_retried(self):
        self.listing.product_id = False
        run = self._import(make_order())
        self.assertEqual(run.state, "done")
        self.assertFalse(self._sale())
        self.assertIn("not mapped", run.log_ids.message)
        # The watermark does not move: the order is imported once it is mapped
        self.assertFalse(self.shop.last_order_update)
        self.listing.product_id = self.product
        self._import(make_order())
        self.assertTrue(self._sale())
        self.assertTrue(self.shop.last_order_update)

    def test_product_missing_in_the_listings(self):
        item = {
            "product_id": 99,
            "variation_id": 0,
            "name": "Unknown",
            "quantity": 1,
            "subtotal": "5",
            "total": "5",
        }
        run = self._import(make_order(items=[item]))
        self.assertFalse(self._sale())
        self.assertIn("Import the listings", run.log_ids.message)

    def test_total_mismatch_warns(self):
        self._import(make_order(total="30.00"))
        sale = self._sale()
        self.assertEqual(sale.state, "sale")
        logs = self.account.run_ids.log_ids
        self.assertEqual(logs.level, "warning")
        self.assertIn("does not match WooCommerce", logs.message)
        self.assertIn("does not match WooCommerce", sale.message_ids[:1].body)

    def test_variation_line(self):
        variation = self.env["ecommerce.listing"].create(
            {
                "shop_id": self.shop.id,
                "external_id": "21",
                "sku": "V1",
                "product_id": self.product.id,
            }
        )
        item = {
            "product_id": 20,
            "variation_id": 21,
            "name": "Shirt - Red",
            "quantity": 1,
            "subtotal": "20",
            "total": "20",
        }
        self._import(make_order(items=[item], total="25.00"))
        line = self._sale().order_line.filtered(lambda r: r.product_id == self.product)
        self.assertEqual(line.price_unit, 20.0)
        self.assertEqual(variation.product_id, line.product_id)
