# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo.tests import new_test_user

from .common import AmazonCommon, FakeResponse

TOKEN = FakeResponse(200, {"access_token": "AT", "expires_in": 3600})

REPORT = (
    "item-name\tseller-sku\tprice\tquantity\tproduct-id\tproduct-id-type\t"
    "asin1\tfulfillment-channel\tstatus\n"
    "Widget\tSKU1\t10,50\t\t8400000000017\t4\tB000000001\tAMAZON_EU\tActive\n"
    "Gadget\tSKU2\t5.00\t3\t\t\tB000000002\tDEFAULT\tActive\n"
    "Other\tSKU3\t1.00\t1\t8400000000024\t4\tB000000003\tAMAZON_EU\tActive\n"
)


class TestListing(AmazonCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.es = cls.env.ref("connector_amazon.amazon_marketplace_es")
        cls.env["amazon.account.marketplace"].create(
            {"account_id": cls.account.id, "marketplace_id": cls.es.id}
        )
        cls.account.write({"state": "connected", "seller_id": "SELLER"})
        cls.product = cls.env["product.product"].create(
            {"name": "Widget", "default_code": "SKU1", "list_price": 12.0}
        )
        cls.by_ean = cls.env["product.product"].create(
            {"name": "Other", "default_code": "X", "barcode": "8400000000024"}
        )

    def _import(self, report=REPORT, account=None):
        self._patch_http(
            [
                *([] if self.account.sudo().access_token else [TOKEN]),
                FakeResponse(202, {"reportId": "R1"}),
                FakeResponse(
                    200,
                    {"processingStatus": "DONE", "reportDocumentId": "D1"},
                ),
                FakeResponse(200, {"url": "https://s3/doc"}),
                FakeResponse(200, content=report.encode()),
            ]
        )
        account = account or self.account
        account._schedule_task("listings")
        return account._schedule_task("poll_reports")

    def test_import_and_mapping(self):
        run = self._import()
        self.assertEqual(run.state, "done", run.message)
        listings = self.account.listing_ids
        self.assertEqual(len(listings), 3)
        sku1 = listings.filtered(lambda r: r.seller_sku == "SKU1")
        self.assertEqual(sku1.product_id, self.product)
        self.assertEqual(sku1.price, 10.5)
        self.assertEqual(sku1.ean, "8400000000017")
        sku3 = listings.filtered(lambda r: r.seller_sku == "SKU3")
        self.assertEqual(sku3.product_id, self.by_ean)
        sku2 = listings.filtered(lambda r: r.seller_sku == "SKU2")
        self.assertEqual(sku2.state, "unmapped")

    def test_operator_imports_listings(self):
        operator = new_test_user(
            self.env,
            login="amazon_listing_operator",
            groups="connector_amazon.res_groups_group_user",
        )
        run = self._import(account=self.account.with_user(operator))
        self.assertEqual(run.state, "done", run.message)
        self.assertEqual(len(self.account.listing_ids), 3)

    def test_reimport_is_idempotent_and_archives(self):
        self._import()
        self.env["amazon.payload"].search([]).unlink()
        self._import(REPORT.replace("Gadget\tSKU2", "Gadget\tSKU9"))
        listings = (
            self.env["amazon.listing"]
            .with_context(active_test=False)
            .search([("account_id", "=", self.account.id)])
        )
        self.assertEqual(len(listings), 4)
        self.assertFalse(listings.filtered(lambda r: r.seller_sku == "SKU2").active)

    def test_create_products_for_unmapped(self):
        self._import()
        unmapped = self.account.listing_ids.filtered(lambda r: r.state == "unmapped")
        unmapped.action_create_products()
        self.assertEqual(unmapped.product_id.default_code, "SKU2")
        self.assertEqual(unmapped.state, "mapped")

    def test_cancelled_report(self):
        self._patch_http(
            [
                TOKEN,
                FakeResponse(202, {"reportId": "R1"}),
                FakeResponse(200, {"processingStatus": "CANCELLED"}),
            ]
        )
        self.account._schedule_task("listings")
        self.account._schedule_task("poll_reports")
        request = self.env["amazon.report.request"].search([])
        self.assertEqual(request.state, "cancelled")

    def test_push_price(self):
        listing = self.env["amazon.listing"].create(
            {
                "account_id": self.account.id,
                "marketplace_id": self.es.id,
                "seller_sku": "SKU1",
                "price": 10.0,
                "product_id": self.product.id,
                "push_price": True,
            }
        )
        http = self._patch_http(
            [
                TOKEN,
                FakeResponse(200, {"summaries": [{"productType": "LUGGAGE"}]}),
                FakeResponse(200, {"status": "ACCEPTED"}),
            ]
        )
        run = self.account._schedule_task("push_prices")
        self.assertEqual(run.state, "done", run.message)
        self.assertEqual(listing.price, 12.0)
        body = http.call_args_list[-1].kwargs["json"]
        self.assertEqual(body["productType"], "LUGGAGE")
        self.assertEqual(
            body["patches"][0]["value"][0]["our_price"][0]["schedule"][0][
                "value_with_tax"
            ],
            12.0,
        )
        # nothing to push the second time
        self._patch_http([])
        self.assertEqual(listing._get_listings_to_push(), self.env["amazon.listing"])
