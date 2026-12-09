# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo.addons.connector_amazon.models.amazon_client import SPAPIClient

from .common import FakeResponse
from .test_order import TOKEN, OrderCommon, buyer_data, make_order, page

HEADER = (
    "Order ID,SKU,Quantity,Currency,Shipment Date,Transaction Type,"
    "VAT Invoice Number,Original VAT Invoice Number,Is Amazon Invoiced,"
    "OUR_PRICE Tax Exclusive Selling Price,OUR_PRICE Tax Amount"
)


def vat_report(*rows):
    return "\n".join([HEADER, *(",".join(map(str, row)) for row in rows)])


class TestInvoice(OrderCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.journal = cls.env["account.journal"].create(
            {
                "name": "Amazon invoices",
                "code": "AMZI",
                "type": "sale",
                "company_id": cls.account.company_id.id,
            }
        )
        company = cls.account.company_id
        income = cls.env["account.account"].create(
            {
                "code": "700000",
                "name": "Sales",
                "account_type": "income",
                "company_ids": [(6, 0, company.ids)],
            }
        )
        cls.product.with_company(company).property_account_income_id = income
        shipping = cls.env["product.product"].create(
            {"name": "Delivery", "type": "service"}
        )
        shipping.with_company(company).property_account_income_id = income
        cls.account.shipping_product_id = shipping
        cls.receivable = cls.env["account.account"].create(
            {
                "code": "430000",
                "name": "Customers",
                "account_type": "asset_receivable",
                "reconcile": True,
                "company_ids": [(6, 0, company.ids)],
            }
        )
        cls.account.write(
            {"amazon_invoices": True, "invoice_journal_id": cls.journal.id}
        )

    def _order(self, order_id="111-1"):
        order = make_order(order_id, gross=12.10, item_tax=4.20, **buyer_data())
        self._import(page(order))
        sale = self._sale(order_id)
        sale.partner_invoice_id.with_company(
            self.account.company_id
        ).property_account_receivable_id = self.receivable
        return sale

    def _process(self, text, external_id="r1"):
        payload, _created = self.env["amazon.payload"]._store_payload(
            self.account, "vat_report", text, external_id=external_id
        )
        payload._process()
        return payload

    def _invoice_row(self, number="ES-1", order_id="111-1", kind="SHIPMENT", **extra):
        return (
            order_id,
            "SKU1",
            2,
            "EUR",
            "2026-11-20",
            kind,
            number,
            extra.get("original", ""),
            "TRUE",
            20.0,
            4.2,
        )

    def test_amazon_invoice_is_recorded_with_its_number(self):
        sale = self._order()
        payload = self._process(vat_report(self._invoice_row()))
        self.assertEqual(payload.state, "processed", payload.error_message)
        invoice = self.env["account.move"].search([("name", "=", "ES-1")])
        self.assertEqual(invoice.move_type, "out_invoice")
        self.assertEqual(invoice.state, "posted")
        self.assertEqual(invoice.journal_id, self.journal)
        self.assertEqual(invoice.partner_id, sale.partner_invoice_id)
        self.assertEqual(invoice.amount_untaxed, 20.0)
        self.assertEqual(invoice.amount_tax, 4.2)
        self.assertEqual(invoice.invoice_line_ids.tax_ids, self.tax21)
        self.assertEqual(sale.invoice_ids, invoice)
        self.assertEqual(sale.invoice_status, "no")

    def test_report_is_idempotent(self):
        self._order()
        self._process(vat_report(self._invoice_row()))
        self._process(
            vat_report(self._invoice_row(), self._invoice_row("ES-2", "x")), "r2"
        )
        self.assertEqual(
            self.env["account.move"].search_count([("name", "=", "ES-1")]), 1
        )

    def test_credit_note_reverses_the_invoice(self):
        self._order()
        self._process(vat_report(self._invoice_row()))
        payload = self._process(
            vat_report(self._invoice_row("ES-R1", kind="REFUND", original="ES-1")), "r2"
        )
        self.assertEqual(payload.state, "processed", payload.error_message)
        credit = self.env["account.move"].search([("name", "=", "ES-R1")])
        self.assertEqual(credit.move_type, "out_refund")
        self.assertEqual(credit.reversed_entry_id.name, "ES-1")

    def test_missing_order_waits_for_the_order(self):
        payload = self._process(vat_report(self._invoice_row(order_id="999-9")))
        self.assertEqual(payload.state, "error")
        self.assertIn("999-9", payload.error_message)
        self.assertFalse(self.env["account.move"].search([("name", "=", "ES-1")]))

    def test_tax_difference_is_reported(self):
        self._order()
        row = list(self._invoice_row())
        row[-1] = 3.0
        self._process(vat_report(row))
        invoice = self.env["account.move"].search([("name", "=", "ES-1")])
        self.assertTrue(invoice)
        self.assertTrue(self.account.run_ids.log_ids or invoice.message_ids)

    def test_invoices_not_issued_by_amazon_are_ignored(self):
        self._order()
        row = list(self._invoice_row())
        row[8] = "FALSE"
        self._process(vat_report(row))
        self.assertFalse(self.env["account.move"].search([("name", "=", "ES-1")]))

    def test_tax_report_needs_a_restricted_data_token(self):
        self._patch_http(
            [
                TOKEN,
                FakeResponse(200, {"restrictedDataToken": "RDT"}),
                FakeResponse(200, {"url": "https://doc"}),
                FakeResponse(200, content=b"a,b\n1,2"),
            ]
        )
        client = self.account._get_client()
        self.assertIsInstance(client, SPAPIClient)
        text = client.download_report_document("D1", restricted=True)
        self.assertEqual(text, "a,b\n1,2")
        calls = client._http.call_args_list
        self.assertTrue(
            calls[1].args[1].endswith("/tokens/2021-03-01/restrictedDataToken")
        )
        self.assertEqual(calls[2].kwargs["headers"]["x-amz-access-token"], "RDT")

    def test_task_without_amazon_invoices_does_nothing(self):
        self.account.amazon_invoices = False
        run = self.account._schedule_task("amazon_invoices")
        self.assertEqual(run.state, "done")
