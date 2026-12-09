# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import logging
from datetime import timedelta

from odoo import fields, models
from odoo.exceptions import UserError

from .amazon_client import AmazonError, AmazonThrottleError, SPAPIClient
from .amazon_marketplace import REGIONS
from .amazon_settlement import SETTLEMENT_REPORT_TYPE

_logger = logging.getLogger(__name__)

CREDENTIALS_GROUP = "base.group_system"


class EcommerceAccount(models.Model):
    """Amazon seller account.

    Business logic lives in ``_do_amazon_<task>`` methods (the *what*), run
    through ``_schedule_task`` and ``ecommerce.sync.run._dispatch`` (the
    *how/when*).
    """

    _inherit = "ecommerce.account"

    channel = fields.Selection(
        selection_add=[("amazon", "Amazon")], ondelete={"amazon": "cascade"}
    )
    region = fields.Selection(REGIONS)
    # Credentials: only visible and editable for the connector managers
    lwa_client_id = fields.Char(string="Client ID", groups=CREDENTIALS_GROUP)
    lwa_client_secret = fields.Char(string="Client Secret", groups=CREDENTIALS_GROUP)
    lwa_refresh_token = fields.Char(string="Refresh Token", groups=CREDENTIALS_GROUP)
    access_token = fields.Char(groups=CREDENTIALS_GROUP, copy=False)
    token_expiry = fields.Datetime(groups=CREDENTIALS_GROUP, copy=False)
    seller_id = fields.Char(
        help="Merchant Token of the seller (Seller Central > Settings > Account "
        "Info). Needed by the Listings Items API."
    )
    orders_start_date = fields.Datetime(
        help="First import of orders: orders updated after this date. By default "
        "the last 7 days.",
    )
    settlement_journal_id = fields.Many2one(
        "account.journal",
        check_company=True,
        domain="[('type', '=', 'general')]",
        help="Miscellaneous journal where the settlement entries are posted.",
    )
    settlement_account_id = fields.Many2one(
        "account.account",
        string="Amazon Receivable Account",
        check_company=True,
        domain="[('reconcile', '=', True)]",
        help="Bridge account: each settlement debits its net amount here and "
        "the bank reconciliation of the deposit clears it.",
    )
    last_settlement_sync = fields.Datetime(readonly=True)
    invoice_journal_id = fields.Many2one(
        "account.journal",
        check_company=True,
        domain="[('type', '=', 'sale')]",
        help="Sales journal of the invoices issued by Amazon. Use a journal "
        "apart from the ones of Odoo: the invoices keep the number of Amazon.",
    )
    last_invoices_sync = fields.Datetime(readonly=True)
    amazon_invoices = fields.Boolean(
        string="Amazon Issues the Invoices",
        help="Check it when Amazon issues the sales invoices in the name of "
        "the seller (VAT Calculation Service). The invoices are the ones of "
        "the seller: they must be recorded in the accounting, but Odoo must "
        "not issue a second invoice for the same sale. Orders are never "
        "invoiced from Odoo.",
    )

    # ------------------------------------------------------------------
    # Client
    # ------------------------------------------------------------------
    def _get_client_amazon(self):
        self.ensure_one()
        # sudo: the credentials are restricted to managers, but every user of
        # the connector can run the synchronizations.
        account = self.sudo()

        def on_token(access_token, expiry):
            account.write({"access_token": access_token, "token_expiry": expiry})

        return SPAPIClient(
            account.region,
            account.lwa_client_id,
            account.lwa_client_secret,
            account.lwa_refresh_token,
            access_token=account.access_token,
            token_expiry=account.token_expiry,
            on_token=on_token,
        )

    def _set_auth_error(self, message):
        res = super()._set_auth_error(message)
        if self.channel == "amazon":
            # sudo: write the state; users cannot write the account
            self.sudo().access_token = False
        return res

    def _test_connection_amazon(self):
        self.ensure_one()
        try:
            self._get_client().get_access_token(force=True)
        except AmazonError as error:
            # Not raised: raising would roll back the error state we store
            self._set_auth_error(str(error))
            return self._notify(str(error), "danger")
        self._set_connected()
        return self._notify(self.env._("Connection successful."), "success")

    # ------------------------------------------------------------------
    # Marketplaces
    # ------------------------------------------------------------------
    def action_sync_marketplaces(self):
        return self._action_run_task("amazon_marketplaces")

    def _do_amazon_marketplaces(self):
        """Activate the marketplaces in which the seller participates."""
        self.ensure_one()
        data = self._get_client().request(
            "GET", "/sellers/v1/marketplaceParticipations", operation="sellers"
        )
        participating = {
            item["marketplace"]["id"]
            for item in data.get("payload", [])
            if item.get("participation", {}).get("isParticipating")
        }
        marketplaces = self.env["amazon.marketplace"].search(
            [("amazon_id", "in", list(participating))]
        )
        existing = self.shop_ids.with_context(active_test=False)
        created = 0
        for marketplace in marketplaces:
            line = existing.filtered(
                lambda line, marketplace=marketplace: line.marketplace_id == marketplace
            )
            if line:
                line.active = True
            else:
                self.env["ecommerce.shop"].create(
                    {"account_id": self.id, "marketplace_id": marketplace.id}
                )
                created += 1
        unknown = participating - set(marketplaces.mapped("amazon_id"))
        return {
            "message": self.env._(
                "%(created)s marketplaces added, %(unknown)s unknown.",
                created=created,
                unknown=len(unknown),
            )
        }

    # ------------------------------------------------------------------
    # Reports and catalog
    # ------------------------------------------------------------------
    def _request_report(self, report_type):
        """Request a report for every active marketplace of the account."""
        self.ensure_one()
        requests = self.env["amazon.report.request"]
        for line in self.shop_ids.filtered("active"):
            # sudo: the report types are fixed by the code. Operators run the
            # synchronizations but cannot request arbitrary reports.
            request = requests.sudo().create(
                {
                    "account_id": self.id,
                    "marketplace_id": line.marketplace_id.id,
                    "report_type": report_type,
                }
            )
            request.action_request()
            requests |= request
        return requests

    def action_import_listings(self):
        return self._action_run_task("amazon_listings")

    def action_poll_reports(self):
        return self._action_run_task("amazon_poll_reports")

    def action_push_prices(self):
        self._check_manager(
            self.env._("Only Amazon administrators can update the prices.")
        )
        return self._action_run_task("amazon_push_prices")

    def _do_amazon_listings(self):
        self.ensure_one()
        requests = self._request_report("GET_MERCHANT_LISTINGS_ALL_DATA")
        if not requests:
            raise UserError(self.env._("The account has no active marketplaces."))
        return {
            "message": self.env._(
                "%s reports requested. Check them later with 'Check Reports'.",
                len(requests),
            )
        }

    def _do_amazon_poll_reports(self):
        self.ensure_one()
        pending = self.env["amazon.report.request"].search(
            [
                ("account_id", "=", self.id),
                ("state", "in", ("requested", "processing")),
            ]
        )
        pending.action_poll()
        done = pending.filtered(lambda r: r.state == "done")
        return {
            "message": self.env._(
                "%(done)s of %(total)s reports downloaded.",
                done=len(done),
                total=len(pending),
            )
        }

    def _do_amazon_push_prices(self):
        self.ensure_one()
        listings = self.env["ecommerce.listing"].search(
            [("account_id", "=", self.id), ("push_price", "=", True)]
        )
        done = listings.action_push_prices() if listings else 0
        return {"message": self.env._("%s prices updated.", done)}

    def action_import_orders(self):
        return self._action_run_task("amazon_orders")

    def _get_order_search_params(self):
        """Extra parameters of the orders search (hook for the fulfillment modules)."""
        self.ensure_one()
        return {}

    def _get_order_warehouse(self):
        """Warehouse of the orders of the account (hook for the fulfillment modules)."""
        self.ensure_one()
        return self.env["stock.warehouse"]

    def _do_amazon_orders(self):
        """Store every new or changed order as a payload and process it.

        Extra filters (for example the fulfillment channel) are added by
        ``_get_order_search_params``. The buyer, recipient and tax data are
        included (Orders v2026-01-01 needs no Restricted Data Token, only the
        roles of the application).
        """
        self.ensure_one()
        client = self._get_client()
        now = fields.Datetime.now()
        until = now - timedelta(minutes=3)  # Amazon requires >= 2 minutes
        new_payloads = self.env["amazon.payload"]
        for line in self.shop_ids.filtered("active"):
            since = (
                line.last_order_update
                or self.orders_start_date
                or (now - timedelta(days=7))
            )
            params = {
                "marketplaceIds": line.marketplace_id.amazon_id,
                **self._get_order_search_params(),
                "lastUpdatedAfter": since.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "lastUpdatedBefore": until.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "includedData": "FULFILLMENT,PROCEEDS,TAX,BUYER,RECIPIENT",
                "maxResultsPerPage": 100,
            }
            complete = True
            try:
                for order in client.iter_pages(
                    "/orders/2026-01-01/orders",
                    params,
                    lambda data: data.get("orders", []),
                    lambda data: (data.get("pagination") or {}).get("nextToken"),
                    "paginationToken",
                    keep_params=True,
                    operation="orders.search",
                ):
                    payload, created = self.env["amazon.payload"]._store_payload(
                        self,
                        "order",
                        order,
                        external_id=order.get("orderId"),
                        marketplace_id=line.marketplace_id.id,
                    )
                    if created:
                        new_payloads |= payload
            except AmazonThrottleError:
                # The orders stored so far are kept; the watermark does not move
                complete = False
                self._log(
                    "warning",
                    self.env._(
                        "Amazon request limit reached importing orders: resumes later."
                    ),
                )
            if complete:
                # sudo: technical watermark; operators run the synchronizations
                # but cannot edit the accounts.
                line.sudo().last_order_update = until
        new_payloads.sorted("id")._dispatch_process()
        errors = new_payloads.filtered(lambda p: p.state == "error")
        return {
            "message": self.env._(
                "%(new)s orders received, %(errors)s with errors.",
                new=len(new_payloads),
                errors=len(errors),
            )
        }

    def _request_report_since(self, report_type, since):
        self.ensure_one()
        requests = self.env["amazon.report.request"]
        for line in self.shop_ids.filtered("active"):
            # sudo: the report types are fixed by the code. Operators run the
            # synchronizations but cannot request arbitrary reports.
            request = requests.sudo().create(
                {
                    "account_id": self.id,
                    "marketplace_id": line.marketplace_id.id,
                    "report_type": report_type,
                    "date_start": since,
                    "date_end": fields.Datetime.now() - timedelta(minutes=3),
                }
            )
            request.action_request()
            requests |= request
        return requests

    # ------------------------------------------------------------------
    # Settlements
    # ------------------------------------------------------------------
    def action_sync_settlements(self):
        return self._action_run_task("amazon_settlements")

    def _do_amazon_settlements(self):
        """Download the new settlement reports.

        Settlement reports are generated by Amazon (they cannot be requested),
        so they are listed and downloaded directly.
        """
        self.ensure_one()
        client = self._get_client()
        since = self.last_settlement_sync or fields.Datetime.now() - timedelta(days=90)
        started = fields.Datetime.now()
        count = 0
        for report in list(
            client.list_reports(
                [SETTLEMENT_REPORT_TYPE],
                created_since=since.strftime("%Y-%m-%dT%H:%M:%SZ"),
            )
        ):
            if report.get("processingStatus") != "DONE":
                continue
            text = client.download_report_document(report["reportDocumentId"])
            payload, created = self.env["amazon.payload"]._store_payload(
                self, "settlement_report", text, external_id=report.get("reportId")
            )
            if created:
                count += 1
                payload._dispatch_process()
        # sudo: technical watermark (operators cannot edit the account)
        self.sudo().last_settlement_sync = started - timedelta(hours=1)
        self.env["amazon.settlement"].search(
            [("account_id", "=", self.id), ("state", "=", "posted")]
        )._refresh_reconciliation()
        return {"message": self.env._("%s settlement reports downloaded.", count)}

    # ------------------------------------------------------------------
    # Invoices issued by Amazon in the name of the seller
    # ------------------------------------------------------------------
    def action_sync_invoices(self):
        return self._action_run_task("amazon_invoices")

    def _do_amazon_invoices(self):
        self.ensure_one()
        if not self.amazon_invoices:
            return {"message": self.env._("Amazon does not issue the invoices.")}
        if not self.invoice_journal_id:
            raise UserError(self.env._("Select the invoice journal of the account."))
        since = self.last_invoices_sync or fields.Datetime.now() - timedelta(days=30)
        requests = self._request_report_since("SC_VAT_TAX_REPORT", since)
        # sudo: technical watermark (operators cannot edit the account)
        self.sudo().last_invoices_sync = fields.Datetime.now() - timedelta(minutes=3)
        return {"message": self.env._("%s reports requested.", len(requests))}
