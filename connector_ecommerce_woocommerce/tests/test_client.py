# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from unittest import mock

import requests

from odoo.tests import TransactionCase

from ..models.wc_client import WcAPIError, WcAuthError, WcClient, WcError
from .common import CLIENT, FakeResponse


class TestClient(TransactionCase):
    def setUp(self):
        super().setUp()
        self.client = WcClient("https://shop.test/", "ck", "cs")

    def _patch(self, responses=None, **kwargs):
        patcher = mock.patch(
            f"{CLIENT}._http",
            **({"side_effect": responses} if responses else kwargs),
        )
        mocked = patcher.start()
        self.addCleanup(patcher.stop)
        return mocked

    def test_request_builds_url_and_auth(self):
        http = self._patch([FakeResponse(200, {"ok": 1})])
        self.assertEqual(self.client.request("GET", "/orders/1"), {"ok": 1})
        args, kwargs = http.call_args
        self.assertEqual(args, ("GET", "https://shop.test/wp-json/wc/v3/orders/1"))
        self.assertEqual(kwargs["auth"], ("ck", "cs"))

    def test_auth_error(self):
        self._patch([FakeResponse(401, {"code": "x", "message": "bad key"})])
        with self.assertRaisesRegex(WcAuthError, "bad key"):
            self.client.request("GET", "orders")

    def test_api_error(self):
        self._patch([FakeResponse(500, {"code": "boom", "message": "broken"})])
        with self.assertRaises(WcAPIError) as error:
            self.client.request("GET", "orders")
        self.assertEqual(error.exception.status_code, 500)

    def test_network_error(self):
        self._patch(side_effect=requests.ConnectionError("down"))
        with self.assertRaisesRegex(WcError, "Cannot reach"):
            self.client.request("GET", "orders")

    def test_pagination(self):
        http = self._patch(
            [
                FakeResponse(200, [{"id": 1}, {"id": 2}], {"X-WP-TotalPages": "2"}),
                FakeResponse(200, [{"id": 3}], {"X-WP-TotalPages": "2"}),
            ]
        )
        records = list(self.client.iter_pages("products", {"status": "any"}))
        self.assertEqual([r["id"] for r in records], [1, 2, 3])
        pages = [call.kwargs["params"]["page"] for call in http.call_args_list]
        self.assertEqual(pages, [1, 2])
