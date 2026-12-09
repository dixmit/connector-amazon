# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import json
from unittest import mock

from odoo.tests import TransactionCase

CLIENT = "odoo.addons.connector_ecommerce_woocommerce.models.wc_client.WcClient"


class FakeResponse:
    def __init__(self, status_code=200, data=None, headers=None):
        self.status_code = status_code
        self._data = data
        self.headers = headers or {}
        self.content = json.dumps(data).encode() if data is not None else b""
        self.text = self.content.decode()

    def json(self):
        if self._data is None:
            raise ValueError("no json")
        return self._data


class WcCommon(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.account = cls.env["ecommerce.account"].create(
            {
                "name": "Test Shop",
                "channel": "woocommerce",
                "wc_url": "https://shop.test",
                "wc_consumer_key": "ck",
                "wc_consumer_secret": "cs",
            }
        )

    def _patch_http(self, responses):
        """Patch the HTTP layer returning the responses in order."""
        patcher = mock.patch(f"{CLIENT}._http", side_effect=list(responses))
        mocked = patcher.start()
        self.addCleanup(patcher.stop)
        return mocked
