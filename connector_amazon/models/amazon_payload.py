# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import base64
import hashlib
import json
import logging
import traceback

from odoo import api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

MANAGER_GROUP = "connector_ecommerce_base.res_groups_group_manager"


class AmazonPayload(models.Model):
    """Raw data received from Amazon, stored before being processed.

    Receiving and processing are two separate steps (the same pattern as an EDI
    exchange record): a failed processing can be retried without calling
    Amazon again, and processing can be run by a cron now and delegated to
    queued jobs later (override ``_dispatch_process``).

    A processing method ``_process_<payload_type>`` is added by each phase.
    """

    _name = "amazon.payload"
    _description = "Amazon Payload"
    _order = "id desc"

    account_id = fields.Many2one(
        "ecommerce.account", required=True, ondelete="cascade", index=True
    )
    company_id = fields.Many2one(
        related="account_id.company_id", store=True, index=True
    )
    marketplace_id = fields.Many2one("amazon.marketplace")
    payload_type = fields.Selection(
        [
            ("generic", "Generic"),
            ("listings_report", "Listings Report"),
            ("order", "Order"),
            ("settlement_report", "Settlement Report"),
            ("vat_report", "VAT Invoices Report"),
        ],
        required=True,
    )
    external_id = fields.Char(
        index=True, help="Amazon identifier (order, report, settlement...)"
    )
    # The content holds personal data of the buyers: only managers read it
    content = fields.Binary(attachment=True, readonly=True, groups=MANAGER_GROUP)
    filename = fields.Char()
    checksum = fields.Char(readonly=True, index=True)
    state = fields.Selection(
        [
            ("received", "Received"),
            ("processed", "Processed"),
            ("error", "Error"),
        ],
        default="received",
        readonly=True,
        index=True,
    )
    date_received = fields.Datetime(default=fields.Datetime.now, readonly=True)
    date_processed = fields.Datetime(readonly=True)
    error_message = fields.Text(readonly=True)
    log_ids = fields.One2many("ecommerce.sync.log", "payload_id")

    _payload_uniq = models.Constraint(
        "unique(account_id, payload_type, checksum)",
        "This payload has already been received.",
    )

    @api.depends("payload_type", "external_id")
    def _compute_display_name(self):
        labels = dict(self._fields["payload_type"]._description_selection(self.env))
        for payload in self:
            payload.display_name = (
                f"{labels.get(payload.payload_type, '')} {payload.external_id or ''}"
            ).strip()

    # Reception ---------------------------------------------------------
    @api.model
    def _store_payload(self, account, payload_type, data, external_id=None, **values):
        """Store ``data`` (bytes, str or JSON-serializable) as a payload.

        Returns ``(payload, created)``. An identical payload that was already
        received is not stored again, which avoids duplicates on re-imports.
        """
        if isinstance(data, str):
            data = data.encode()
        elif not isinstance(data, bytes):
            data = json.dumps(data, sort_keys=True, default=str).encode()
        checksum = hashlib.sha256(data).hexdigest()
        existing = self.search(
            [
                ("account_id", "=", account.id),
                ("payload_type", "=", payload_type),
                ("checksum", "=", checksum),
            ],
            limit=1,
        )
        if existing:
            return existing, False
        # sudo: users of the connector run the synchronizations but cannot
        # create or edit payloads themselves (a forged payload would create
        # sale orders and customers).
        payload = self.sudo().create(
            {
                "account_id": account.id,
                "payload_type": payload_type,
                "external_id": external_id,
                "content": base64.b64encode(data),
                "checksum": checksum,
                **values,
            }
        )
        return self.browse(payload.id), True

    def _get_data(self):
        self.ensure_one()
        # sudo: the content is restricted to managers, but processing a payload
        # is allowed to every user of the connector.
        return base64.b64decode(self.sudo().content or b"")

    def _get_text(self, encoding="utf-8"):
        return self._get_data().decode(encoding)

    def _get_json(self):
        return json.loads(self._get_data() or b"null")

    def _process_listings_report(self):
        self.ensure_one()
        self.env["ecommerce.listing"]._import_report(self)

    def _process_order(self):
        self.ensure_one()
        self.env["sale.order"]._amazon_process_payload(self)

    def _process_vat_report(self):
        self.ensure_one()
        self.env["account.move"]._amazon_import_invoices(self)

    def _process_settlement_report(self):
        self.ensure_one()
        self.env["amazon.settlement"]._import_report(self)

    # Processing --------------------------------------------------------
    def _dispatch_process(self):
        """Decide how and when payloads are processed (queue_job hook)."""
        self.action_process()

    def action_process(self):
        for payload in self.filtered(lambda p: p.state in ("received", "error")):
            payload._process()

    action_retry = action_process

    def _process(self):
        self.ensure_one()
        method = getattr(self, f"_process_{self.payload_type}", None)
        try:
            if method is None:
                raise UserError(
                    self.env._("No processor for payload type %s.", self.payload_type)
                )
            with self.env.cr.savepoint():
                method()
        except Exception as error:  # noqa: BLE001 pylint: disable=broad-except
            _logger.warning("Amazon payload %s failed: %s", self.id, error)
            # sudo: the state is only written by the processing itself
            self.sudo().write({"state": "error", "error_message": str(error)})
            self.env["ecommerce.sync.log"].sudo().create(
                {
                    "payload_id": self.id,
                    "level": "error",
                    "message": str(error),
                    "traceback": traceback.format_exc(),
                }
            )
        else:
            self.sudo().write(
                {
                    "state": "processed",
                    "date_processed": fields.Datetime.now(),
                    "error_message": False,
                }
            )

    @api.model
    def _cron_process_pending(self, limit=200):
        self.search([("state", "=", "received")], limit=limit)._dispatch_process()
