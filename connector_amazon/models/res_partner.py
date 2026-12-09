# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import api, models


class ResPartner(models.Model):
    _inherit = "res.partner"

    @api.model
    def _amazon_buyer_vat(self, order, country_code):
        """VAT number of the buyer (``tax.taxRegistrations``), if any."""
        for registration in (order.get("tax") or {}).get("taxRegistrations", []):
            if registration.get("entityType") != "BUYER":
                continue
            number = (registration.get("taxRegistrationNumber") or "").replace(" ", "")
            if number:
                if not number[:2].isalpha() and country_code:
                    number = f"{country_code}{number}"
                return number.upper()
        return False

    @api.model
    def _amazon_get_partner(self, shop, order):
        """Return ``(contact, delivery)`` partners of an order.

        The contact is the buyer (with the VAT number when Amazon gives it)
        and the delivery address a child of it. When the app has no role to
        read the buyer data the generic customer of the marketplace is used,
        so the order is still imported.
        """
        address = (order.get("recipient") or {}).get("deliveryAddress") or {}
        buyer = order.get("buyer") or {}
        name = (
            buyer.get("buyerCompanyName")
            or address.get("companyName")
            or buyer.get("buyerName")
            or address.get("name")
        )
        vat = self._amazon_buyer_vat(order, address.get("countryCode"))
        data = {
            "street": address.get("addressLine1"),
            "street2": " ".join(
                p
                for p in (address.get("addressLine2"), address.get("addressLine3"))
                if p
            ),
            "city": address.get("city"),
            "zip": address.get("postalCode"),
            "state": address.get("stateOrRegion"),
            "country": address.get("countryCode"),
            "phone": address.get("phone"),
        }
        return self._ecommerce_get_partners(
            shop,
            {
                **data,
                "name": name,
                "email": buyer.get("buyerEmail"),
                "is_company": bool(
                    vat
                    or buyer.get("buyerCompanyName")
                    or address.get("companyName")
                    or address.get("addressType") == "COMMERCIAL"
                ),
            },
            {**data, "name": address.get("name") or name},
            vat=vat,
            reference=order.get("orderId"),
        )
