# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
"""Minimal Amazon Selling Partner API client (LWA authentication only).

SP-API no longer requires AWS IAM / Signature Version 4: every request carries
the LWA access token in the ``x-amz-access-token`` header. The client is a
plain Python class (not an Odoo model) so that it can be reused from any
execution layer (manual action, cron or, later, queued jobs).

All network access goes through ``_http`` so tests can patch a single point.
"""

import gzip
import logging
import time
from datetime import UTC, datetime, timedelta

import requests

_logger = logging.getLogger(__name__)

LWA_URL = "https://api.amazon.com/auth/o2/token"

ENDPOINTS = {
    "eu": "https://sellingpartnerapi-eu.amazon.com",
    "na": "https://sellingpartnerapi-na.amazon.com",
    "fe": "https://sellingpartnerapi-fe.amazon.com",
}

# Documented usage plans: operation -> (rate in requests/second, burst).
# Unknown operations fall back to DEFAULT_RATE. The x-amzn-RateLimit-Limit
# response header, when present, overrides the table.
RATE_LIMITS = {
    "orders.search": (0.0056, 20),
    "orders.get": (0.5, 30),
    "inbound.create_plan": (2, 2),
    "inbound.get_shipment": (5, 6),
    "inbound.v0": (2, 30),
    "inbound.operation_status": (5, 6),
    "listings": (5, 5),
    "catalog.search": (2, 2),
    "inventory.summaries": (2, 2),
}
DEFAULT_RATE = (1, 1)
RETRY_STATUSES = (429, 500, 502, 503, 504)
MAX_RETRIES = 5
MAX_SLEEP = 60
TOKEN_MARGIN = 60  # renew the token one minute before it expires


def parse_amazon_datetime(value):
    """ISO 8601 (with Z) -> naive UTC datetime as stored by Odoo."""
    if not value:
        return False
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed.astimezone(UTC).replace(tzinfo=None)


class AmazonError(Exception):
    """Base class of every error raised by the client."""


class AmazonAuthError(AmazonError):
    """Invalid credentials or access denied (roles, authorization)."""


class AmazonRevokedTokenError(AmazonAuthError):
    """The refresh token expired or was revoked: a new one must be generated."""


class AmazonThrottleError(AmazonError):
    """Request limit exceeded even after the retries."""


class AmazonAPIError(AmazonError):
    """Any other error answered by the API."""

    def __init__(self, message, status_code=None, errors=None):
        super().__init__(message)
        self.status_code = status_code
        self.errors = errors or []


class SPAPIClient:
    def __init__(
        self,
        region,
        client_id,
        client_secret,
        refresh_token,
        access_token=None,
        token_expiry=None,
        on_token=None,
    ):
        if region not in ENDPOINTS:
            raise AmazonError(f"Unknown SP-API region: {region}")
        self.region = region
        self.endpoint = ENDPOINTS[region]
        self.client_id = client_id
        self.client_secret = client_secret
        self.refresh_token = refresh_token
        self.access_token = access_token
        self.token_expiry = token_expiry
        # callback(access_token, expiry) to persist the renewed token
        self.on_token = on_token
        self._last_call = {}
        self._rates = {}

    # ------------------------------------------------------------------
    # Low level helpers (the only ones touching the network or the clock)
    # ------------------------------------------------------------------
    def _http(self, method, url, **kwargs):
        timeout = kwargs.pop("timeout", 60)
        return requests.request(method, url, timeout=timeout, **kwargs)

    def _sleep(self, seconds):
        time.sleep(min(seconds, MAX_SLEEP))

    def _now(self):
        return datetime.now(UTC).replace(tzinfo=None)

    # ------------------------------------------------------------------
    # Authentication
    # ------------------------------------------------------------------
    def _token_valid(self):
        return bool(
            self.access_token
            and self.token_expiry
            and self.token_expiry > self._now() + timedelta(seconds=TOKEN_MARGIN)
        )

    def get_access_token(self, force=False):
        if not force and self._token_valid():
            return self.access_token
        if not (self.client_id and self.client_secret and self.refresh_token):
            raise AmazonAuthError(
                "Client ID, Client Secret and Refresh Token are required."
            )
        response = self._http(
            "POST",
            LWA_URL,
            data={
                "grant_type": "refresh_token",
                "refresh_token": self.refresh_token,
                "client_id": self.client_id,
                "client_secret": self.client_secret,
            },
        )
        data = self._json(response)
        if response.status_code != 200 or "access_token" not in data:
            error = data.get("error", "")
            description = data.get("error_description", "")
            if error == "invalid_grant":
                raise AmazonRevokedTokenError(
                    "The Refresh Token has expired or was revoked. Authorize the "
                    "application again in Seller Central and paste the new token. "
                    f"({description})"
                )
            if error in ("invalid_client", "unauthorized_client"):
                raise AmazonAuthError(
                    "Invalid Client ID or Client Secret for the Login with "
                    f"Amazon application. ({description})"
                )
            raise AmazonAuthError(
                f"Amazon authentication failed ({response.status_code}): "
                f"{error} {description}"
            )
        self.access_token = data["access_token"]
        self.token_expiry = self._now() + timedelta(
            seconds=int(data.get("expires_in", 3600))
        )
        if self.on_token:
            self.on_token(self.access_token, self.token_expiry)
        return self.access_token

    # ------------------------------------------------------------------
    # Requests
    # ------------------------------------------------------------------
    @staticmethod
    def _json(response):
        try:
            data = response.json()
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {"payload": data}

    def _throttle(self, operation):
        rate, _burst = self._rates.get(operation) or RATE_LIMITS.get(
            operation, DEFAULT_RATE
        )
        last = self._last_call.get(operation)
        if last is not None and rate:
            wait = (1.0 / rate) - (time.monotonic() - last)
            if wait > 0:
                self._sleep(wait)
        self._last_call[operation] = time.monotonic()

    def request(
        self,
        method,
        path,
        params=None,
        json=None,
        operation=None,
        restricted_token=None,
    ):
        """Call an SP-API endpoint and return the decoded JSON body (dict).

        ``operation`` selects the rate limit entry. ``restricted_token`` is a
        Restricted Data Token used instead of the LWA token.
        """
        operation = operation or path
        url = f"{self.endpoint}{path}"
        refreshed = False
        attempt = 0
        while True:
            token = restricted_token or self.get_access_token()
            self._throttle(operation)
            response = self._http(
                method,
                url,
                params=params,
                json=json,
                headers={
                    "x-amz-access-token": token,
                    "Content-Type": "application/json",
                },
            )
            limit = response.headers.get("x-amzn-RateLimit-Limit")
            if limit:
                try:
                    rate = float(limit)
                    self._rates[operation] = (rate, 1)
                except ValueError:
                    _logger.debug("Invalid rate limit header: %s", limit)
            status = response.status_code
            if status in RETRY_STATUSES:
                attempt += 1
                if attempt > MAX_RETRIES:
                    if status == 429:
                        raise AmazonThrottleError(
                            f"Amazon request limit exceeded for {operation}."
                        )
                    raise self._api_error(response)
                try:
                    delay = float(response.headers.get("Retry-After", ""))
                except ValueError:
                    delay = min(2**attempt, MAX_SLEEP)
                _logger.info(
                    "SP-API %s answered %s, retry %s in %ss",
                    operation,
                    status,
                    attempt,
                    delay,
                )
                self._sleep(delay)
                continue
            if status in (401, 403):
                if not refreshed and not restricted_token:
                    # The cached token may have expired or been revoked.
                    refreshed = True
                    self.get_access_token(force=True)
                    continue
                raise AmazonAuthError(
                    f"Amazon denied access ({status}). Check that the application "
                    "has the roles required by this operation and that the "
                    f"authorization has not been revoked. {self._error_text(response)}"
                )
            if status >= 400:
                raise self._api_error(response)
            if status == 204 or not response.content:
                return {}
            return self._json(response)

    def _error_text(self, response):
        errors = self._json(response).get("errors") or []
        return "; ".join(
            f"{err.get('code', '')}: {err.get('message', '')}" for err in errors
        )

    def _api_error(self, response):
        return AmazonAPIError(
            f"Amazon API error {response.status_code}: "
            f"{self._error_text(response) or response.text[:200]}",
            status_code=response.status_code,
            errors=self._json(response).get("errors"),
        )

    def iter_pages(
        self,
        path,
        params,
        items_getter,
        token_getter,
        token_param,
        keep_params=False,
        operation=None,
    ):
        """Yield the items of every page of a paginated operation."""
        params = dict(params or {})
        while True:
            data = self.request("GET", path, params=params, operation=operation)
            yield from items_getter(data)
            token = token_getter(data)
            if not token:
                return
            # By default the next page is requested with the token only
            params = (
                {**params, token_param: token} if keep_params else {token_param: token}
            )

    # ------------------------------------------------------------------
    # Reports API
    # ------------------------------------------------------------------
    def create_report(self, report_type, marketplace_ids, start=None, end=None):
        body = {"reportType": report_type, "marketplaceIds": list(marketplace_ids)}
        if start:
            body["dataStartTime"] = start
        if end:
            body["dataEndTime"] = end
        return self.request(
            "POST", "/reports/2021-06-30/reports", json=body, operation="reports"
        )

    def get_report(self, report_id):
        return self.request(
            "GET", f"/reports/2021-06-30/reports/{report_id}", operation="reports"
        )

    def list_reports(
        self, report_types, marketplace_ids=None, created_since=None, page_size=100
    ):
        params = {
            "reportTypes": ",".join(report_types),
            "pageSize": page_size,
        }
        if marketplace_ids:
            params["marketplaceIds"] = ",".join(marketplace_ids)
        if created_since:
            params["createdSince"] = created_since
        return self.iter_pages(
            "/reports/2021-06-30/reports",
            params,
            lambda data: data.get("reports", []),
            lambda data: data.get("nextToken"),
            "nextToken",
        )

    def create_restricted_token(self, resources):
        """Restricted Data Token for ``[{"method": "GET", "path": "..."}]``."""
        data = self.request(
            "POST",
            "/tokens/2021-03-01/restrictedDataToken",
            json={"restrictedResources": resources},
            operation="tokens",
        )
        return data["restrictedDataToken"]

    def download_report_document(self, report_document_id, restricted=False):
        """Return the decoded text of a report document.

        Restricted reports (tax data) need a Restricted Data Token.
        """
        path = f"/reports/2021-06-30/documents/{report_document_id}"
        token = (
            self.create_restricted_token([{"method": "GET", "path": path}])
            if restricted
            else None
        )
        doc = self.request("GET", path, operation="reports", restricted_token=token)
        response = self._http("GET", doc["url"])
        if response.status_code != 200:
            raise AmazonAPIError(
                f"Could not download the report document ({response.status_code})",
                status_code=response.status_code,
            )
        content = response.content
        if doc.get("compressionAlgorithm") == "GZIP":
            content = gzip.decompress(content)
        # Flat files are usually cp1252 or UTF-8 (with BOM) depending on the
        # marketplace; fall back to latin-1 which never fails.
        for encoding in ("utf-8-sig", "cp1252"):
            try:
                return content.decode(encoding)
            except UnicodeDecodeError:
                continue
        return content.decode("latin-1")
