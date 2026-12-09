# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo.exceptions import AccessError
from odoo.tests import new_test_user

from .common import FakeResponse, WcCommon

SIMPLE = {
    "id": 10,
    "name": "Widget",
    "type": "simple",
    "sku": "SKU1",
    "regular_price": "12.50",
    "stock_quantity": 5,
    "stock_status": "instock",
}
VARIABLE = {"id": 20, "name": "Shirt", "type": "variable", "sku": ""}
VARIATION = {
    "id": 21,
    "sku": "SHIRT-R",
    "regular_price": "20",
    "stock_quantity": None,
    "stock_status": "instock",
    "attributes": [{"name": "Color", "option": "Red"}],
}
GROUPED = {"id": 30, "name": "Pack", "type": "grouped"}


class TestListing(WcCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.account._wc_ensure_shop()
        cls.account.state = "connected"
        cls.shop = cls.account.shop_ids
        cls.product = cls.env["product.product"].create(
            {"name": "Widget", "default_code": "SKU1", "list_price": 15.0}
        )

    def _import(self, products=(SIMPLE, VARIABLE, GROUPED), variations=(VARIATION,)):
        responses = [FakeResponse(200, list(products))]
        if VARIABLE in products:
            responses.append(FakeResponse(200, list(variations)))
        self._patch_http(responses)
        return self.account._schedule_task("woocommerce_listings")

    def _listings(self):
        return (
            self.env["ecommerce.listing"]
            .with_context(active_test=False)
            .search([("shop_id", "=", self.shop.id)])
        )

    def test_import_and_mapping(self):
        run = self._import()
        self.assertEqual(run.state, "done", run.message)
        listings = self._listings()
        # the variable product and the grouped one are not listed
        self.assertEqual(set(listings.mapped("external_id")), {"10", "21"})
        simple = listings.filtered(lambda r: r.external_id == "10")
        self.assertEqual(simple.sku, "SKU1")
        self.assertEqual(simple.price, 12.5)
        self.assertEqual(simple.quantity, 5)
        self.assertEqual(simple.product_id, self.product)
        self.assertEqual(simple.state, "mapped")
        variation = listings.filtered(lambda r: r.external_id == "21")
        self.assertEqual(variation.name, "Shirt - Red")
        self.assertEqual(variation.wc_parent_id, "20")
        self.assertEqual(variation.state, "unmapped")

    def test_reimport_is_idempotent_and_archives(self):
        self._import()
        self._import(products=(SIMPLE,))
        listings = self._listings()
        self.assertEqual(len(listings), 2)
        self.assertTrue(listings.filtered(lambda r: r.external_id == "10").active)
        self.assertFalse(listings.filtered(lambda r: r.external_id == "21").active)

    def test_create_products_is_for_managers(self):
        self._import()
        operator = new_test_user(
            self.env,
            login="wc_operator",
            groups="connector_ecommerce_base.res_groups_group_user",
        )
        with self.assertRaises(AccessError):
            self._listings().with_user(operator).action_create_products()
        self._listings().action_create_products()
        self.assertFalse(self._listings().filtered(lambda r: not r.product_id))

    def test_push_prices(self):
        self._import()
        simple = self._listings().filtered(lambda r: r.external_id == "10")
        simple.push_price = True
        http = self._patch_http([FakeResponse(200, {})])
        run = self.account._schedule_task("woocommerce_push_prices")
        self.assertEqual(run.state, "done", run.message)
        args, kwargs = http.call_args
        self.assertEqual(args[0], "PUT")
        self.assertTrue(args[1].endswith("/products/10"))
        self.assertEqual(kwargs["json"], {"regular_price": "15.0"})
        self.assertEqual(simple.price, 15.0)

    def test_push_price_of_a_variation(self):
        self._import()
        variation = self._listings().filtered(lambda r: r.external_id == "21")
        variation.product_id = self.product
        variation.push_price = True
        http = self._patch_http([FakeResponse(200, {})])
        variation.action_push_prices()
        self.assertTrue(http.call_args.args[1].endswith("/products/20/variations/21"))

    def test_push_error_is_logged(self):
        self._import()
        simple = self._listings().filtered(lambda r: r.external_id == "10")
        simple.push_price = True
        self._patch_http([FakeResponse(400, {"code": "x", "message": "bad price"})])
        run = self.account._schedule_task("woocommerce_push_prices")
        self.assertEqual(run.state, "done")
        self.assertIn("bad price", run.log_ids.message)
        self.assertEqual(simple.price, 12.5)
