# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import json
from unittest import mock

from odoo.tests import TransactionCase


class FakeResponse:
    def __init__(self, status_code=200, data=None, headers=None, content=None):
        self.status_code = status_code
        self._data = data
        self.headers = headers or {}
        if content is None:
            content = json.dumps(data).encode() if data is not None else b""
        self.content = content
        self.text = content.decode(errors="ignore")

    def json(self):
        if self._data is None:
            raise ValueError("no json")
        return self._data


class AmazonCommon(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.account = cls.env["ecommerce.account"].create(
            {
                "name": "Test Seller",
                "channel": "amazon",
                "region": "eu",
                "lwa_client_id": "client",
                "lwa_client_secret": "secret",
                "lwa_refresh_token": "refresh",
            }
        )

    def _patch_http(self, responses):
        """Patch the HTTP layer returning the responses in order."""
        patcher = mock.patch(
            "odoo.addons.connector_amazon.models.amazon_client.SPAPIClient._http",
            side_effect=list(responses),
        )
        sleeper = mock.patch(
            "odoo.addons.connector_amazon.models.amazon_client.SPAPIClient._sleep"
        )
        mocked = patcher.start()
        self.sleep = sleeper.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(sleeper.stop)
        return mocked
