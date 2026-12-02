# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo.exceptions import AccessError
from odoo.tests import new_test_user

from .common import AmazonCommon


class TestSecurity(AmazonCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.operator = new_test_user(
            cls.env,
            login="amazon_operator",
            groups="connector_amazon.res_groups_group_user",
        )
        cls.manager = new_test_user(
            cls.env,
            login="amazon_manager",
            groups="connector_amazon.res_groups_group_manager",
        )
        cls.system = new_test_user(
            cls.env,
            login="amazon_system",
            groups="base.group_system,connector_amazon.res_groups_group_manager",
        )
        cls.payload, _created = cls.env["amazon.payload"]._store_payload(
            cls.account, "generic", {"buyer": "John"}, external_id="1"
        )
        marketplace = cls.env.ref("connector_amazon.amazon_marketplace_es")
        cls.env["amazon.account.marketplace"].create(
            {"account_id": cls.account.id, "marketplace_id": marketplace.id}
        )
        cls.listing = cls.env["amazon.listing"].create(
            {
                "account_id": cls.account.id,
                "marketplace_id": marketplace.id,
                "seller_sku": "SEC-1",
                "name": "Security product",
            }
        )

    def test_operator_cannot_create_or_edit_payloads(self):
        payload = self.payload.with_user(self.operator)
        with self.assertRaises(AccessError):
            payload.write({"external_id": "2"})
        with self.assertRaises(AccessError):
            self.env["amazon.payload"].with_user(self.operator).create(
                {"account_id": self.account.id, "payload_type": "generic"}
            )

    def test_operator_cannot_read_payload_content(self):
        payload = self.payload.with_user(self.operator)
        payload.invalidate_recordset()
        with self.assertRaises(AccessError):
            payload.read(["content"])
        manager_payload = self.payload.with_user(self.manager)
        manager_payload.invalidate_recordset()
        self.assertTrue(manager_payload.content)

    def test_operator_processes_payloads_without_reading_them(self):
        payload = self.payload.with_user(self.operator)
        payload.invalidate_recordset()
        self.assertEqual(payload._get_json(), {"buyer": "John"})
        payload.action_process()
        self.assertEqual(self.payload.state, "error")  # no processor: logged

    def test_operator_cannot_read_credentials(self):
        account = self.account.with_user(self.operator)
        account.invalidate_recordset()
        with self.assertRaises(AccessError):
            account.read(["lwa_client_secret"])

    def test_only_managers_create_products(self):
        listing = self.listing.with_user(self.operator)
        with self.assertRaises(AccessError):
            listing.action_create_products()
        self.assertFalse(self.listing.product_id)
        self.listing.with_user(self.manager).action_create_products()
        self.assertTrue(self.listing.product_id)

    def test_task_scheduling_is_not_public(self):
        self.assertTrue(self.account._schedule_task.__name__.startswith("_"))

    def test_credentials_only_for_system_administrators(self):
        account = self.account.with_user(self.manager)
        account.invalidate_recordset()
        with self.assertRaises(AccessError):
            account.read(["lwa_client_secret"])
        account = self.account.with_user(self.system)
        account.invalidate_recordset()
        self.assertEqual(
            account.read(["lwa_client_secret"])[0]["lwa_client_secret"], "secret"
        )

    def test_only_managers_request_arbitrary_reports(self):
        marketplace = self.env.ref("connector_amazon.amazon_marketplace_es")
        values = {
            "account_id": self.account.id,
            "marketplace_id": marketplace.id,
            "report_type": "GET_ANY_REPORT",
        }
        with self.assertRaises(AccessError):
            self.env["amazon.report.request"].with_user(self.operator).create(values)
        self.env["amazon.report.request"].with_user(self.manager).create(values)

    def test_only_managers_push_prices(self):
        with self.assertRaises(AccessError):
            self.listing.with_user(self.operator).action_push_prices()
        with self.assertRaises(AccessError):
            self.account.with_user(self.operator).action_push_prices()

    def test_operators_only_read_runs_and_logs(self):
        run = self.account._schedule_task("poll_reports")
        run_operator = run.with_user(self.operator)
        run_operator.invalidate_recordset()
        self.assertTrue(run_operator.read(["state"]))
        with self.assertRaises(AccessError):
            run_operator.write({"state": "done"})
        with self.assertRaises(AccessError):
            self.env["amazon.sync.run"].with_user(self.operator).create(
                {"account_id": self.account.id, "task": "orders"}
            )
        with self.assertRaises(AccessError):
            self.env["amazon.sync.log"].with_user(self.operator).create(
                {"account_id": self.account.id, "level": "error", "message": "x"}
            )
