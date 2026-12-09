# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import logging

from odoo import fields, models

from .amazon_client import AmazonAPIError, AmazonError

_logger = logging.getLogger(__name__)

# processingStatus of the Reports API -> state
REPORT_STATES = {
    "IN_QUEUE": "processing",
    "IN_PROGRESS": "processing",
    "DONE": "done",
    "CANCELLED": "cancelled",
    "FATAL": "failed",
}


REPORT_PAYLOAD_TYPES = {
    "GET_MERCHANT_LISTINGS_ALL_DATA": "listings_report",
    "SC_VAT_TAX_REPORT": "vat_report",
}
# Reports with personal or tax data: their document needs a Restricted Data Token
RESTRICTED_REPORTS = ("SC_VAT_TAX_REPORT",)


def _iso(value):
    return value.strftime("%Y-%m-%dT%H:%M:%SZ") if value else None


class AmazonReportRequest(models.Model):
    """Report asked to Amazon. Reports are generated asynchronously, so the
    request is persisted and polled (never waited for in a blocking loop)."""

    _name = "amazon.report.request"
    _description = "Amazon Report Request"
    _order = "id desc"

    account_id = fields.Many2one(
        "ecommerce.account", required=True, ondelete="cascade", index=True
    )
    company_id = fields.Many2one(related="account_id.company_id", store=True)
    marketplace_id = fields.Many2one("amazon.marketplace", required=True)
    report_type = fields.Char(required=True)
    amazon_report_id = fields.Char(readonly=True, index=True)
    state = fields.Selection(
        [
            ("requested", "Requested"),
            ("processing", "Processing"),
            ("done", "Done"),
            ("cancelled", "Cancelled"),
            ("failed", "Failed"),
        ],
        default="requested",
        readonly=True,
    )
    date_start = fields.Datetime(help="Start of the data requested (optional)")
    date_end = fields.Datetime(help="End of the data requested (optional)")
    date_requested = fields.Datetime(default=fields.Datetime.now, readonly=True)
    payload_id = fields.Many2one("amazon.payload", readonly=True)
    error_message = fields.Text(readonly=True)

    def _payload_type(self):
        self.ensure_one()
        return REPORT_PAYLOAD_TYPES.get(self.report_type)

    def action_request(self):
        """Ask Amazon to create the report."""
        for request in self.filtered(lambda r: not r.amazon_report_id):
            data = request.account_id._get_client().create_report(
                request.report_type,
                [request.marketplace_id.amazon_id],
                start=_iso(request.date_start),
                end=_iso(request.date_end),
            )
            if not data.get("reportId"):
                raise AmazonAPIError("Amazon did not return a report ID.")
            # sudo: state of a request made by the connector
            request.sudo().write(
                {"amazon_report_id": data["reportId"], "state": "processing"}
            )

    def action_poll(self):
        """Check the report; when done, store it as a payload and process it."""
        for request in self.filtered(lambda r: r.state in ("requested", "processing")):
            client = request.account_id._get_client()
            try:
                report = client.get_report(request.amazon_report_id)
                status = REPORT_STATES.get(report.get("processingStatus"), "processing")
                if status == "done":
                    text = client.download_report_document(
                        report["reportDocumentId"],
                        restricted=request.report_type in RESTRICTED_REPORTS,
                    )
                    payload, _created = self.env["amazon.payload"]._store_payload(
                        request.account_id,
                        request._payload_type() or "generic",
                        text,
                        external_id=request.amazon_report_id,
                        marketplace_id=request.marketplace_id.id,
                    )
                    request.sudo().write({"state": "done", "payload_id": payload.id})
                    payload._dispatch_process()
                elif status in ("cancelled", "failed"):
                    request.sudo().write(
                        {
                            "state": status,
                            "error_message": report.get("processingStatus"),
                        }
                    )
            except AmazonError as error:
                _logger.warning("Report %s: %s", request.amazon_report_id, error)
                request.sudo().error_message = str(error)
