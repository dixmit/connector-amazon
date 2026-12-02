# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import logging

from odoo import api, models
from odoo.exceptions import ValidationError

_logger = logging.getLogger(__name__)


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
    def _amazon_get_partner(self, account, marketplace, order):
        """Return ``(contact, delivery)`` partners of an order.

        The contact is the buyer (with the VAT number when Amazon gives it)
        and the delivery address a child of it. When the app has no role to
        read the buyer data the generic customer of the marketplace is used,
        so the order is still imported.
        """
        company = account.company_id
        address = (order.get("recipient") or {}).get("deliveryAddress") or {}
        buyer = order.get("buyer") or {}
        contact_name = (
            buyer.get("buyerCompanyName")
            or address.get("companyName")
            or buyer.get("buyerName")
            or address.get("name")
        )
        if not contact_name:
            generic = self._amazon_generic_partner(account, marketplace)
            return generic, generic
        country = self.env["res.country"].search(
            [("code", "=", address.get("countryCode"))], limit=1
        )
        vat = self._amazon_buyer_vat(order, address.get("countryCode"))
        is_company = bool(
            vat
            or buyer.get("buyerCompanyName")
            or address.get("companyName")
            or address.get("addressType") == "COMMERCIAL"
        )
        state = self.env["res.country.state"]
        if country and address.get("stateOrRegion"):
            state = state.search(
                [
                    ("country_id", "=", country.id),
                    "|",
                    ("name", "=ilike", address["stateOrRegion"]),
                    ("code", "=ilike", address["stateOrRegion"]),
                ],
                limit=1,
            )
        partner_values = {
            "street": address.get("addressLine1"),
            "street2": " ".join(
                p
                for p in (address.get("addressLine2"), address.get("addressLine3"))
                if p
            )
            or False,
            "city": address.get("city"),
            "zip": address.get("postalCode"),
            "state_id": state.id or False,
            "country_id": country.id or False,
            "phone": address.get("phone"),
            "company_id": company.id,
            "customer_rank": 1,
        }
        # sudo: customers are created or reused by the connector, whatever the
        # contact rights of the user.
        partners = self.sudo().with_context(tracking_disable=True)
        domain = [("company_id", "in", (False, company.id)), ("type", "=", "contact")]
        contact = partners.browse()
        if vat:
            contact = partners.search([*domain, ("vat", "=", vat)], limit=1)
        if not contact:
            contact = partners.search(
                [
                    *domain,
                    ("name", "=", contact_name),
                    ("zip", "=", partner_values["zip"]),
                    ("country_id", "=", partner_values["country_id"]),
                ],
                limit=1,
            )
        if not contact:
            values = {
                "name": contact_name,
                "company_type": "company" if is_company else "person",
                "email": buyer.get("buyerEmail"),
                **partner_values,
            }
            contact = partners._amazon_create_contact(account, order, values, vat)
        delivery_name = address.get("name") or contact_name
        same_address = (
            delivery_name == contact.name
            and partner_values["street"] == contact.street
            and partner_values["zip"] == contact.zip
            and partner_values["city"] == contact.city
            and partner_values["country_id"] == contact.country_id.id
        )
        if same_address:
            return contact, contact
        delivery = partners.search(
            [
                ("parent_id", "=", contact.id),
                ("type", "=", "delivery"),
                ("name", "=", delivery_name),
                ("street", "=", partner_values["street"]),
                ("zip", "=", partner_values["zip"]),
                ("city", "=", partner_values["city"]),
                ("country_id", "=", partner_values["country_id"]),
            ],
            limit=1,
        ) or partners.create(
            {
                "name": delivery_name,
                "type": "delivery",
                "parent_id": contact.id,
                **partner_values,
            }
        )
        return contact, delivery

    @api.model
    def _amazon_create_contact(self, account, order, values, vat):
        if vat:
            try:
                with self.env.cr.savepoint():
                    return self.create({**values, "vat": vat})
            except ValidationError as error:
                account._log(
                    "warning",
                    self.env._(
                        "The VAT number %(vat)s of order %(order)s was not valid and "
                        "was not saved: %(error)s",
                        vat=vat,
                        order=order.get("orderId"),
                        error=error,
                    ),
                )
        return self.create(values)

    @api.model
    def _amazon_generic_partner(self, account, marketplace):
        line = account.marketplace_ids.with_context(active_test=False).filtered(
            lambda m: m.marketplace_id == marketplace
        )
        if not line.partner_id:
            # sudo: technical customer of the marketplace, created on demand
            line.sudo().partner_id = self.sudo().create(
                {
                    "name": f"Amazon {marketplace.name}",
                    "company_id": account.company_id.id,
                    "is_company": True,
                    "country_id": marketplace.country_id.id,
                }
            )
        return line.partner_id
