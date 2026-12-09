# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import api, models


class ResPartner(models.Model):
    _inherit = "res.partner"

    @staticmethod
    def _wc_full_name(address):
        return " ".join(
            p for p in (address.get("first_name"), address.get("last_name")) if p
        ).strip()

    @api.model
    def _wc_address(self, address):
        """Address of WooCommerce (billing or shipping) as channel data."""
        return {
            "street": address.get("address_1"),
            "street2": address.get("address_2"),
            "zip": address.get("postcode"),
            "city": address.get("city"),
            "state": address.get("state"),
            "country": address.get("country"),
            "phone": address.get("phone"),
        }

    @api.model
    def _wc_get_partner(self, shop, order):
        """Return ``(contact, delivery)`` partners of an order.

        The contact is the billing customer and the delivery address a child of
        it. Without any customer data the generic customer of the shop is used.
        """
        billing = order.get("billing") or {}
        shipping = order.get("shipping") or {}
        return self._ecommerce_get_partners(
            shop,
            {
                **self._wc_address(billing),
                "name": billing.get("company")
                or self._wc_full_name(billing)
                or self._wc_full_name(shipping),
                "email": (billing.get("email") or "").strip(),
                "is_company": bool(billing.get("company")),
            },
            {
                **self._wc_address(shipping),
                "name": self._wc_full_name(shipping) or shipping.get("company"),
            },
            reference=order.get("number") or order.get("id"),
        )
