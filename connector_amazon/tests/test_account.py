# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from .common import AmazonCommon, FakeResponse

TOKEN = FakeResponse(200, {"access_token": "AT", "expires_in": 3600})


class TestAccount(AmazonCommon):
    def test_test_connection_ok_and_error(self):
        self._patch_http([TOKEN])
        self.account.action_test_connection()
        self.assertEqual(self.account.state, "connected")

    def test_test_connection_revoked(self):
        self._patch_http([FakeResponse(400, {"error": "invalid_grant"})])
        action = self.account.action_test_connection()
        self.assertEqual(action["params"]["type"], "danger")
        self.assertEqual(self.account.state, "auth_error")
        self.assertIn("Refresh Token", self.account.auth_error_message)

    def test_sync_marketplaces(self):
        self._patch_http(
            [
                TOKEN,
                FakeResponse(
                    200,
                    {
                        "payload": [
                            {
                                "marketplace": {"id": "A1RKKUPIHCS9HS"},
                                "participation": {"isParticipating": True},
                            },
                            {
                                "marketplace": {"id": "A13V1IB3VIYZZH"},
                                "participation": {"isParticipating": False},
                            },
                        ]
                    },
                ),
            ]
        )
        run = self.account._schedule_task("amazon_marketplaces")
        self.assertEqual(run.state, "done", run.message)
        self.assertEqual(self.account.shop_ids.marketplace_id.code, "ES")

    def test_failed_run_is_logged_and_flags_auth_error(self):
        self._patch_http([FakeResponse(400, {"error": "invalid_grant"})])
        run = self.account._schedule_task("amazon_marketplaces")
        self.assertEqual(run.state, "error")
        self.assertEqual(run.log_ids.level, "error")
        self.assertEqual(self.account.state, "auth_error")

    def test_dispatch_hook_can_defer(self):
        # An extension module can override _dispatch to defer execution
        model = type(self.env["ecommerce.sync.run"])
        original = model._dispatch
        model._dispatch = lambda self: None
        try:
            run = self.account._schedule_task("amazon_marketplaces")
        finally:
            model._dispatch = original
        self.assertEqual(run.state, "pending")

    def test_credentials_hidden_for_users(self):
        user = self.env["res.users"].create(
            {
                "name": "Amazon user",
                "login": "amazon_user",
                "group_ids": [
                    (
                        6,
                        0,
                        [
                            self.env.ref(
                                "connector_ecommerce_base.res_groups_group_user"
                            ).id
                        ],
                    )
                ],
            }
        )
        account = self.account.with_user(user)
        self.assertNotIn("lwa_client_secret", account.fields_get())
        self.assertEqual(account.name, "Test Seller")
