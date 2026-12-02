# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo.addons.connector_amazon.models.amazon_client import (
    AmazonAPIError,
    AmazonAuthError,
    AmazonRevokedTokenError,
    AmazonThrottleError,
)

from .common import AmazonCommon, FakeResponse

TOKEN = FakeResponse(200, {"access_token": "AT", "expires_in": 3600})


class TestClient(AmazonCommon):
    def test_token_is_requested_once_and_cached(self):
        http = self._patch_http(
            [TOKEN, FakeResponse(200, {"ok": 1}), FakeResponse(200, {"ok": 2})]
        )
        client = self.account._get_client()
        self.assertEqual(client.request("GET", "/x"), {"ok": 1})
        self.assertEqual(client.request("GET", "/x"), {"ok": 2})
        self.assertEqual(http.call_count, 3)  # 1 token + 2 calls
        self.assertEqual(self.account.sudo().access_token, "AT")
        # the endpoint matches the region
        self.assertTrue(
            http.call_args_list[1]
            .args[1]
            .startswith("https://sellingpartnerapi-eu.amazon.com")
        )

    def test_revoked_refresh_token(self):
        self._patch_http(
            [FakeResponse(400, {"error": "invalid_grant", "error_description": "x"})]
        )
        with self.assertRaises(AmazonRevokedTokenError):
            self.account._get_client().get_access_token()

    def test_invalid_client(self):
        self._patch_http([FakeResponse(401, {"error": "invalid_client"})])
        with self.assertRaises(AmazonAuthError):
            self.account._get_client().get_access_token()

    def test_throttling_is_retried(self):
        http = self._patch_http(
            [
                TOKEN,
                FakeResponse(429, {"errors": []}, headers={"Retry-After": "2"}),
                FakeResponse(200, {"ok": 1}),
            ]
        )
        self.assertEqual(self.account._get_client().request("GET", "/x"), {"ok": 1})
        self.assertEqual(http.call_count, 3)
        self.sleep.assert_any_call(2.0)

    def test_throttling_gives_up(self):
        self._patch_http([TOKEN] + [FakeResponse(429, {})] * 6)
        with self.assertRaises(AmazonThrottleError):
            self.account._get_client().request("GET", "/x")

    def test_forbidden_refreshes_token_once_then_fails(self):
        self._patch_http(
            [
                TOKEN,
                FakeResponse(
                    403, {"errors": [{"code": "Unauthorized", "message": "m"}]}
                ),
                TOKEN,
                FakeResponse(
                    403, {"errors": [{"code": "Unauthorized", "message": "m"}]}
                ),
            ]
        )
        with self.assertRaises(AmazonAuthError):
            self.account._get_client().request("GET", "/x")

    def test_api_error(self):
        self._patch_http(
            [
                TOKEN,
                FakeResponse(
                    400, {"errors": [{"code": "InvalidInput", "message": "bad"}]}
                ),
            ]
        )
        with self.assertRaises(AmazonAPIError) as error:
            self.account._get_client().request("GET", "/x")
        self.assertIn("bad", str(error.exception))

    def test_pagination(self):
        self._patch_http(
            [
                TOKEN,
                FakeResponse(200, {"items": [1, 2], "next": "T"}),
                FakeResponse(200, {"items": [3]}),
            ]
        )
        items = list(
            self.account._get_client().iter_pages(
                "/x", {}, lambda d: d["items"], lambda d: d.get("next"), "nextToken"
            )
        )
        self.assertEqual(items, [1, 2, 3])
