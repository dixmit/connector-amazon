# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user

from odoo.addons.connector_amazon.tests.common import AmazonCommon


class TestAccountFba(AmazonCommon):
    def test_create_warehouse(self):
        self.account.action_create_fba_warehouse()
        self.assertTrue(self.account.fba_warehouse_id)
        self.assertEqual(
            self.account.fba_location_id, self.account.fba_warehouse_id.lot_stock_id
        )
        with self.assertRaises(UserError):
            self.account.action_create_fba_warehouse()

    def test_only_managers_create_the_warehouse(self):
        operator = new_test_user(
            self.env,
            login="fba_wh_operator",
            groups="connector_ecommerce_base.res_groups_group_user",
        )
        warehouses = self.env["stock.warehouse"].search_count([])
        with self.assertRaises(AccessError):
            self.account.with_user(operator).action_create_fba_warehouse()
        self.assertEqual(self.env["stock.warehouse"].search_count([]), warehouses)
        self.assertFalse(self.account.fba_warehouse_id)

    def test_orders_need_the_warehouse(self):
        self.account.write({"state": "connected"})
        run = self.account._schedule_task("amazon_orders")
        self.assertEqual(run.state, "error")
        self.assertIn("FBA warehouse", run.message)

    def test_listing_is_fba(self):
        marketplace = self.env.ref("connector_amazon.amazon_marketplace_es")
        shop = self.env["ecommerce.shop"].create(
            {"account_id": self.account.id, "marketplace_id": marketplace.id}
        )
        listing = self.env["ecommerce.listing"].create(
            {
                "shop_id": shop.id,
                "sku": "S1",
                "fulfillment_channel": "AMAZON_EU",
            }
        )
        self.assertTrue(listing.is_fba)
        listing.fulfillment_channel = "DEFAULT"
        self.assertFalse(listing.is_fba)
