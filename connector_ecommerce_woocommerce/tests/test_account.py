# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from .common import FakeResponse, WcCommon


class TestAccount(WcCommon):
    def test_connection_connects_and_creates_the_shop(self):
        self._patch_http([FakeResponse(200, []), FakeResponse(200, [])])
        self.account.action_test_connection()
        self.assertEqual(self.account.state, "connected")
        self.assertEqual(len(self.account.shop_ids), 1)
        self.account.action_test_connection()
        self.assertEqual(len(self.account.shop_ids), 1)

    def test_connection_with_wrong_keys(self):
        self._patch_http([FakeResponse(401, {"code": "e", "message": "invalid"})])
        action = self.account.action_test_connection()
        self.assertEqual(self.account.state, "auth_error")
        self.assertIn("invalid", self.account.auth_error_message)
        self.assertEqual(action["params"]["type"], "danger")

    def test_task_without_shop_fails_in_the_run(self):
        run = self.account._schedule_task("woocommerce_orders")
        self.assertEqual(run.state, "error")
        self.assertIn("no shop", run.message)

    def test_auth_error_in_a_run_flags_the_account(self):
        self.account._wc_ensure_shop()
        self._patch_http([FakeResponse(403, {"code": "e", "message": "denied"})])
        run = self.account._schedule_task("woocommerce_orders")
        self.assertEqual(run.state, "error")
        self.assertEqual(self.account.state, "auth_error")
