# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo.exceptions import UserError

from .common import AmazonCommon, FakeResponse

HEADER = (
    "settlement-id\tsettlement-start-date\tsettlement-end-date\tdeposit-date\t"
    "total-amount\tcurrency\ttransaction-type\torder-id\tadjustment-id\t"
    "marketplace-name\tamount-type\tamount-description\tamount\t"
    "posted-date-time\tsku"
)


def row(**values):
    keys = HEADER.split("\t")
    return "\t".join(values.get(k.replace("-", "_"), "") for k in keys)


REPORT = "\n".join(
    [
        HEADER,
        row(
            settlement_id="S1",
            settlement_start_date="2026-11-01T00:00:00+00:00",
            settlement_end_date="2026-11-15T00:00:00+00:00",
            deposit_date="2026-11-17T00:00:00+00:00",
            total_amount="82,50",
            currency="EUR",
        ),
        row(
            settlement_id="S1",
            transaction_type="Order",
            order_id="111-1",
            amount_type="ItemPrice",
            amount_description="Principal",
            amount="100,00",
            sku="SKU1",
        ),
        row(
            settlement_id="S1",
            transaction_type="Order",
            order_id="111-1",
            amount_type="ItemFees",
            amount_description="Commission",
            amount="-15,00",
            sku="SKU1",
        ),
        row(
            settlement_id="S1",
            transaction_type="Order",
            order_id="111-1",
            amount_type="ItemFees",
            amount_description="FBAPerUnitFulfillmentFee",
            amount="-2,50",
            sku="SKU1",
        ),
    ]
)


class TestSettlement(AmazonCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        eur = env.ref("base.EUR")
        eur.active = True
        company = cls.account.company_id
        if company.currency_id != eur:
            # The settlements are in EUR: the entries must not be converted, and
            # the currency of a company with journal items cannot be changed.
            company = env["res.company"].create(
                {"name": "Amazon EUR", "currency_id": eur.id}
            )
            cls.account.company_id = company
            env = env(context=dict(env.context, allowed_company_ids=company.ids))
            cls.env = env
        cls.company = company
        accounts = env["account.account"]

        def make(code, name, **vals):
            return accounts.create(
                {
                    "code": code,
                    "name": name,
                    "company_ids": [(6, 0, company.ids)],
                    **vals,
                }
            )

        cls.income = make("705999", "Amazon sales", account_type="income")
        cls.fees = make("626999", "Amazon fees", account_type="expense")
        cls.bridge = make(
            "430999", "Amazon receivable", account_type="asset_current", reconcile=True
        )
        cls.journal = env["account.journal"].create(
            {
                "name": "Amazon",
                "code": "AMZ",
                "type": "general",
                "company_id": company.id,
            }
        )
        cls.account.write(
            {
                "settlement_journal_id": cls.journal.id,
                "settlement_account_id": cls.bridge.id,
                "state": "connected",
            }
        )
        concept = env["amazon.settlement.concept"]
        concept.create(
            {"name": "Sales", "amount_type": "ItemPrice", "account_id": cls.income.id}
        )
        concept.create(
            {"name": "Fees", "amount_type": "ItemFees", "account_id": cls.fees.id}
        )
        cls.payload = env["amazon.payload"]._store_payload(
            cls.account, "settlement_report", REPORT
        )[0]

    def _import(self):
        self.payload.action_process()
        self.assertEqual(self.payload.state, "processed", self.payload.error_message)
        return self.env["amazon.settlement"].search([("settlement_id", "=", "S1")])

    def test_import_and_classify(self):
        settlement = self._import()
        self.assertEqual(len(settlement.line_ids), 3)
        self.assertEqual(settlement.total_amount, 82.5)
        self.assertEqual(settlement.difference, 0)
        self.assertEqual(settlement.unclassified_count, 0)
        self.assertEqual(settlement.currency_id.name, "EUR")

    def test_most_specific_concept_wins(self):
        self.env["amazon.settlement.concept"].create(
            {
                "name": "Commission",
                "amount_type": "ItemFees",
                "amount_description": "commission",
                "account_id": self.income.id,
            }
        )
        settlement = self._import()
        commission = settlement.line_ids.filtered(
            lambda r: r.amount_description == "Commission"
        )
        self.assertEqual(commission.concept_id.name, "Commission")

    def test_post_balanced_entry_and_reimport(self):
        settlement = self._import()
        settlement.action_post()
        self.assertEqual(settlement.state, "posted")
        move = settlement.move_id
        self.assertEqual(move.state, "posted")
        self.assertEqual(sum(move.line_ids.mapped("balance")), 0)
        self.assertEqual(settlement.bridge_line_id.debit, 82.5)
        # re-processing never rewrites an accounting entry
        self.payload.write({"state": "received"})
        self.payload.action_process()
        self.assertEqual(settlement.move_id, move)
        self.assertEqual(len(settlement.line_ids), 3)
        settlement.action_unpost()
        self.assertEqual(settlement.state, "imported")
        self.assertFalse(settlement.move_id)

    def test_unclassified_blocks_posting(self):
        self.env["amazon.settlement.concept"].search(
            [("amount_type", "=", "ItemFees")]
        ).unlink()
        settlement = self._import()
        self.assertEqual(settlement.unclassified_count, 2)
        with self.assertRaises(UserError):
            settlement.action_post()
        self.env["amazon.settlement.concept"].create(
            {"name": "Fees", "amount_type": "ItemFees", "account_id": self.fees.id}
        )
        settlement.action_classify()
        settlement.action_post()
        self.assertEqual(settlement.state, "posted")

    def test_total_mismatch_blocks_posting(self):
        settlement = self._import()
        settlement.total_amount = 90
        with self.assertRaises(UserError):
            settlement.action_post()

    def test_sync_downloads_reports(self):
        reports = {
            "reports": [
                {
                    "reportId": "R1",
                    "processingStatus": "DONE",
                    "reportDocumentId": "D1",
                },
                {"reportId": "R2", "processingStatus": "IN_PROGRESS"},
            ]
        }
        mocked = self._patch_http(
            [
                FakeResponse(200, {"access_token": "t", "expires_in": 3600}),
                FakeResponse(200, reports),
                FakeResponse(200, {"url": "https://s3/doc"}),
                FakeResponse(200, content=REPORT.encode()),
            ]
        )
        self.env["amazon.payload"].search([]).unlink()
        result = self.account._do_amazon_settlements()
        self.assertIn("1", result["message"])
        self.assertTrue(mocked.called)
        self.assertTrue(
            self.env["amazon.settlement"].search([("settlement_id", "=", "S1")])
        )
        self.assertTrue(self.account.last_settlement_sync)
