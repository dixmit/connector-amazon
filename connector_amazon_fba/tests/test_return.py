# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo.exceptions import AccessError
from odoo.tests import new_test_user

from odoo.addons.connector_amazon.tests.common import AmazonCommon, FakeResponse

TOKEN = FakeResponse(200, {"access_token": "AT", "expires_in": 3600})
RETURNS = (
    "return-date\torder-id\tsku\tasin\tquantity\tdetailed-disposition\treason\t"
    "status\tlicense-plate-number\n"
    "2026-11-25T10:00:00+00:00\t111-1\tSKU1\tB1\t2\tSELLABLE\tNOT_NEEDED\tUnit returned\tLPN1\n"  # noqa: E501
    "2026-11-25T11:00:00+00:00\t111-2\tSKU1\tB1\t1\tCUSTOMER_DAMAGED\tDEFECT\tUnit returned\tLPN2\n"  # noqa: E501
)
REIMB = (
    "approval-date\treimbursement-id\treason\tsku\tamazon-order-id\t"
    "amount-per-unit\tamount-total\tcurrency-unit\tquantity-reimbursed-cash\t"
    "quantity-reimbursed-inventory\tquantity-reimbursed-total\t"
    "original-reimbursement-id\n"
    "2026-11-26T10:00:00+00:00\tR1\tLost_Warehouse\tSKU1\t\t7,50\t15,00\tEUR\t2\t0\t2\t\n"
)


class TestReturn(AmazonCommon):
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
        cls.product = env["product.product"].create(
            {"name": "Widget", "default_code": "SKU1", "is_storable": True}
        )
        env["stock.quant"]._update_available_quantity(cls.product, cls.fba, 10)
        env["amazon.listing"].create(
            {
                "account_id": cls.account.id,
                "marketplace_id": cls.es.id,
                "seller_sku": "SKU1",
                "product_id": cls.product.id,
            }
        )

    def _report(self, report_type, text, task, account=None):
        self._patch_http(
            [
                *([] if self.account.sudo().access_token else [TOKEN]),
                FakeResponse(202, {"reportId": "R"}),
                FakeResponse(
                    200, {"processingStatus": "DONE", "reportDocumentId": "D"}
                ),
                FakeResponse(200, {"url": "https://s3/doc"}),
                FakeResponse(200, content=text.encode()),
            ]
        )
        account = account or self.account
        run = account._schedule_task(task)
        self.assertEqual(run.state, "done", run.message)
        account._schedule_task("poll_reports")

    def _qty(self, location):
        return self.env["stock.quant"]._get_available_quantity(self.product, location)

    def test_returns_sellable_and_damaged(self):
        request = self.env["amazon.report.request"]
        self._report(
            "GET_FBA_FULFILLMENT_CUSTOMER_RETURNS_DATA", RETURNS, "fba_returns"
        )
        self.assertEqual(
            request.search([]).report_type, "GET_FBA_FULFILLMENT_CUSTOMER_RETURNS_DATA"
        )
        returns = self.env["amazon.return"].search([])
        self.assertEqual(len(returns), 2)
        self.assertEqual(set(returns.mapped("state")), {"done"})
        self.assertEqual(self._qty(self.fba), 12)
        self.assertEqual(self._qty(self.account.fba_unfulfillable_location_id), 1)
        # reimporting the same data (another report) does not duplicate
        self.env["amazon.payload"].search([]).unlink()
        self._report(
            "GET_FBA_FULFILLMENT_CUSTOMER_RETURNS_DATA", RETURNS, "fba_returns"
        )
        self.assertEqual(self.env["amazon.return"].search_count([]), 2)
        self.assertEqual(self._qty(self.fba), 12)

    def test_reimbursement_writes_off_stock(self):
        self._report("GET_FBA_REIMBURSEMENTS_DATA", REIMB, "fba_reimbursements")
        reimbursement = self.env["amazon.reimbursement"].search([])
        self.assertEqual(reimbursement.amount_total, 15.0)
        self.assertEqual(reimbursement.state, "done")
        self.assertEqual(self._qty(self.fba), 8)

    def test_unmapped_return_stays_pending_until_mapped(self):
        self.env["amazon.listing"].search([]).product_id = False
        self._report(
            "GET_FBA_FULFILLMENT_CUSTOMER_RETURNS_DATA", RETURNS, "fba_returns"
        )
        returns = self.env["amazon.return"].search([])
        self.assertEqual(set(returns.mapped("state")), {"pending"})
        self.assertEqual(self._qty(self.fba), 10)
        self.env["amazon.listing"].search([]).product_id = self.product
        returns.action_apply()
        self.assertEqual(self._qty(self.fba), 12)

    def test_operator_imports_but_cannot_edit_or_apply(self):
        operator = new_test_user(
            self.env,
            login="fba_operator",
            groups="connector_amazon.res_groups_group_user",
        )
        manager = new_test_user(
            self.env,
            login="fba_manager",
            groups="connector_amazon.res_groups_group_manager",
        )
        self.env["amazon.listing"].search([]).product_id = False
        self._report(
            "GET_FBA_FULFILLMENT_CUSTOMER_RETURNS_DATA",
            RETURNS,
            "fba_returns",
            account=self.account.with_user(operator),
        )
        returns = self.env["amazon.return"].search([])
        self.assertEqual(set(returns.mapped("state")), {"pending"})
        operator_returns = returns.with_user(operator)
        with self.assertRaises(AccessError):
            operator_returns.write({"quantity": 99})
        with self.assertRaises(AccessError):
            operator_returns.action_apply()
        self.env["amazon.listing"].search([]).product_id = self.product
        returns.with_user(manager).action_apply()
        self.assertEqual(set(returns.mapped("state")), {"done"})
        self.assertEqual(self._qty(self.fba), 12)
