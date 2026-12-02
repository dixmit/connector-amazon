# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo.addons.connector_amazon.models.amazon_payload import AmazonPayload

from .common import AmazonCommon


class TestPayload(AmazonCommon):
    def test_store_payload_deduplicates(self):
        payload_model = self.env["amazon.payload"]
        first, created = payload_model._store_payload(
            self.account, "generic", {"a": 1}, external_id="1"
        )
        self.assertTrue(created)
        second, created = payload_model._store_payload(
            self.account, "generic", {"a": 1}, external_id="1"
        )
        self.assertFalse(created)
        self.assertEqual(first, second)
        third, created = payload_model._store_payload(
            self.account, "generic", {"a": 2}, external_id="1"
        )
        self.assertTrue(created)
        self.assertEqual(third._get_json(), {"a": 2})

    def test_process_and_retry(self):
        calls = []

        def process_generic(self):
            calls.append(self.id)
            if len(calls) == 1:
                raise ValueError("boom")

        AmazonPayload._process_generic = process_generic
        self.addCleanup(delattr, AmazonPayload, "_process_generic")
        payload, _created = self.env["amazon.payload"]._store_payload(
            self.account, "generic", "data"
        )
        payload.action_process()
        self.assertEqual(payload.state, "error")
        self.assertEqual(payload.log_ids.level, "error")
        payload.log_ids.action_retry()
        self.assertEqual(payload.state, "processed")
        self.assertEqual(len(calls), 2)

    def test_cron_processes_pending_only(self):
        AmazonPayload._process_generic = lambda self: None
        self.addCleanup(delattr, AmazonPayload, "_process_generic")
        payload, _created = self.env["amazon.payload"]._store_payload(
            self.account, "generic", "x"
        )
        self.env["amazon.payload"]._cron_process_pending()
        self.assertEqual(payload.state, "processed")

    def test_unknown_type_goes_to_error(self):
        payload, _created = self.env["amazon.payload"]._store_payload(
            self.account, "generic", "y"
        )
        payload.action_process()
        self.assertEqual(payload.state, "error")
