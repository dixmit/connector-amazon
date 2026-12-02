# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo.addons.connector_amazon.tests.common import AmazonCommon, FakeResponse

TOKEN = FakeResponse(200, {"access_token": "AT", "expires_in": 3600})


def summary(sku, fulfillable, reserved=0, unfulfillable=0):
    return {
        "sellerSku": sku,
        "asin": "B1",
        "fnSku": "X1",
        "lastUpdatedTime": "2026-11-28T10:00:00Z",
        "inventoryDetails": {
            "fulfillableQuantity": fulfillable,
            "inboundWorkingQuantity": 1,
            "reservedQuantity": {"totalReservedQuantity": reserved},
            "unfulfillableQuantity": {"totalUnfulfillableQuantity": unfulfillable},
        },
    }


def page(*items, next_token=None):
    body = {"payload": {"inventorySummaries": list(items)}}
    if next_token:
        body["pagination"] = {"nextToken": next_token}
    return FakeResponse(200, body)


class TestInventory(AmazonCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.es = env.ref("connector_amazon.amazon_marketplace_es")
        cls.account.write({"state": "connected"})
        env["amazon.account.marketplace"].create(
            {"account_id": cls.account.id, "marketplace_id": cls.es.id}
        )
        cls.account.action_create_fba_warehouse()
        cls.fba = cls.account.fba_location_id
        make = env["product.product"].create
        cls.p1 = make({"name": "P1", "default_code": "S1", "is_storable": True})
        cls.p2 = make({"name": "P2", "default_code": "S2", "is_storable": True})
        cls.p3 = make({"name": "P3", "default_code": "S3", "is_storable": True})
        for product in (cls.p1, cls.p2):
            env["amazon.listing"].create(
                {
                    "account_id": cls.account.id,
                    "marketplace_id": cls.es.id,
                    "seller_sku": product.default_code,
                    "product_id": product.id,
                }
            )
        quant = env["stock.quant"]
        quant._update_available_quantity(cls.p1, cls.fba, 10)
        quant._update_available_quantity(cls.p3, cls.fba, 4)  # not in Amazon

    def _sync(self, *pages):
        has_token = bool(self.account.sudo().access_token)
        self.http = self._patch_http([*([] if has_token else [TOKEN]), *pages])
        run = self.account._schedule_task("fba_inventory")
        self.assertEqual(run.state, "done", run.message)
        return run

    def _line(self, sku):
        return self.env["amazon.inventory.line"].search([("sku", "=", sku)])

    def _qty(self, product, location):
        return self.env["stock.quant"]._get_available_quantity(product, location)

    def test_sync_detects_discrepancies(self):
        self._sync(
            page(summary("S1", 7, reserved=1), next_token="T"),
            page(summary("S2", 5, unfulfillable=2), summary("UNKNOWN", 3)),
        )
        # pagination token at top level, filters kept
        params = self.http.call_args_list[-1].kwargs["params"]
        self.assertEqual(params["nextToken"], "T")
        self.assertEqual(params["details"], "true")
        self.assertEqual(params["granularityId"], self.es.amazon_id)
        s1 = self._line("S1")
        self.assertEqual((s1.amazon_qty, s1.odoo_qty, s1.diff), (8, 10, -2))
        self.assertEqual(s1.state, "discrepancy")
        s2 = self._line("S2")
        self.assertEqual((s2.diff, s2.diff_unfulfillable), (5, 2))
        self.assertEqual(self._line("UNKNOWN").state, "unmapped")
        # product with stock in Odoo that Amazon does not report
        s3 = self._line("S3")
        self.assertEqual((s3.amazon_qty, s3.odoo_qty, s3.state), (0, 4, "discrepancy"))

    def test_stale_lines_are_zeroed(self):
        self._sync(page(summary("S1", 10)))
        self.assertEqual(self._line("S1").state, "ok")
        self._sync(page())
        s1 = self._line("S1")
        self.assertEqual(s1.amazon_qty, 0)
        self.assertEqual(s1.state, "discrepancy")

    def test_controlled_adjustment(self):
        self._sync(
            page(summary("S1", 7, reserved=1), summary("S2", 5, unfulfillable=2))
        )
        lines = self.env["amazon.inventory.line"].search(
            [("state", "=", "discrepancy")]
        )
        wizard = (
            self.env["amazon.inventory.adjust.wizard"]
            .with_context(active_ids=lines.ids, active_model="amazon.inventory.line")
            .create({})
        )
        self.assertEqual(len(wizard.line_ids), len(lines))
        # the user excludes the product that is not in Amazon
        wizard.line_ids.filtered(lambda r: r.inventory_id.sku == "S3").apply = False
        wizard.action_apply()
        self.assertEqual(self._qty(self.p1, self.fba), 8)
        self.assertEqual(self._qty(self.p2, self.fba), 5)
        self.assertEqual(
            self._qty(self.p2, self.account.fba_unfulfillable_location_id), 2
        )
        self.assertEqual(self._qty(self.p3, self.fba), 4)  # untouched
        self.assertEqual(self._line("S1").state, "ok")
        self.assertEqual(self._line("S2").state, "ok")
        self.assertTrue(self._line("S1").last_adjustment)

    def test_refresh_after_stock_change(self):
        self._sync(page(summary("S1", 10)))
        self.assertEqual(self._line("S1").state, "ok")
        self.env["stock.quant"]._update_available_quantity(self.p1, self.fba, 1)
        self._line("S1").action_refresh_odoo()
        self.assertEqual(self._line("S1").diff, -1)
