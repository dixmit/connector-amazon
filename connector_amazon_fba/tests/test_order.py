# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo.addons.connector_amazon.tests.test_order import (
    OrderCommon,
    make_order,
    page,
)


class TestOrderFba(OrderCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.account.action_create_fba_warehouse()
        cls.fba = cls.account.fba_location_id
        cls.env["stock.quant"]._update_available_quantity(cls.product, cls.fba, 10)

    def _qty(self):
        return self.env["stock.quant"]._get_available_quantity(self.product, self.fba)

    def test_only_amazon_fulfilled_orders_in_the_fba_warehouse(self):
        self._import(page(make_order()))
        params = self.http.call_args_list[-1].kwargs["params"]
        self.assertEqual(params["fulfilledBy"], "AMAZON")
        sale = self._sale()
        self.assertEqual(sale.warehouse_id, self.account.fba_warehouse_id)
        self.assertEqual(sale.picking_ids.location_id, self.fba)
        self.assertEqual(self._qty(), 8)  # reserved, not shipped yet

    def test_shipped_order_leaves_the_fba_location(self):
        self._import(page(make_order()))
        self._import(page(make_order(status="SHIPPED")))
        sale = self._sale()
        self.assertEqual(sale.picking_ids.state, "done")
        self.assertEqual(self._qty(), 8)

    def test_cancelled_order_keeps_the_stock(self):
        self._import(page(make_order(status="UNSHIPPED")))
        self._import(page(make_order(status="CANCELLED")))
        self.assertEqual(self._sale().state, "cancel")
        self.assertEqual(self._qty(), 10)
