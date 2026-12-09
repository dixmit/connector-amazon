# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import logging
from datetime import datetime

import requests

_logger = logging.getLogger(__name__)

PAGE_SIZE = 100


class WcError(Exception):
    pass


class WcAuthError(WcError):
    pass


class WcAPIError(WcError):
    def __init__(self, message, status_code=None):
        super().__init__(message)
        self.status_code = status_code


def parse_wc_datetime(value):
    """Naive UTC datetime of a ``*_gmt`` date of WooCommerce."""
    if not value:
        return False
    return datetime.fromisoformat(value.replace("Z", "")).replace(tzinfo=None)


class WcClient:
    """Client of the WooCommerce REST API (``/wp-json/wc/v3``).

    The keys are sent with HTTP basic authentication, which WooCommerce only
    accepts over HTTPS.
    """

    def __init__(self, url, consumer_key, consumer_secret, verify_ssl=True):
        if not url:
            raise WcError("The URL of the store is empty.")
        self.base = f"{url.rstrip('/')}/wp-json/wc/v3"
        self.auth = (consumer_key or "", consumer_secret or "")
        self.verify_ssl = verify_ssl

    def _http(self, method, url, **kwargs):
        timeout = kwargs.pop("timeout", 60)
        return requests.request(method, url, timeout=timeout, **kwargs)

    @staticmethod
    def _json(response):
        try:
            return response.json()
        except ValueError:
            return None

    def _error_text(self, response):
        data = self._json(response)
        if isinstance(data, dict) and data.get("message"):
            return f"{data.get('code', '')}: {data['message']}"
        return (response.text or "")[:200]

    def _request(self, method, path, params=None, json=None):
        url = f"{self.base}/{path.lstrip('/')}"
        try:
            response = self._http(
                method,
                url,
                params=params,
                json=json,
                auth=self.auth,
                verify=self.verify_ssl,
            )
        except requests.RequestException as error:
            raise WcError(f"Cannot reach WooCommerce: {error}") from error
        status = response.status_code
        if status in (401, 403):
            raise WcAuthError(
                f"WooCommerce denied access ({status}). Check the API keys and "
                f"their permissions. {self._error_text(response)}"
            )
        if status >= 400:
            raise WcAPIError(
                f"WooCommerce API error {status}: {self._error_text(response)}",
                status_code=status,
            )
        return response

    def request(self, method, path, params=None, json=None):
        """Call an endpoint and return the decoded JSON body."""
        response = self._request(method, path, params=params, json=json)
        if response.status_code == 204 or not response.content:
            return {}
        data = self._json(response)
        if data is None:
            raise WcError("WooCommerce returned an invalid answer.")
        return data

    def iter_pages(self, path, params=None):
        """Yield every record of a list endpoint, page by page."""
        page = 1
        while True:
            response = self._request(
                "GET",
                path,
                params={**(params or {}), "per_page": PAGE_SIZE, "page": page},
            )
            records = self._json(response)
            if not isinstance(records, list):
                raise WcError("WooCommerce returned an invalid answer.")
            yield from records
            try:
                total_pages = int(response.headers.get("X-WP-TotalPages", 1))
            except ValueError:
                total_pages = 1
            if page >= total_pages or not records:
                return
            page += 1
