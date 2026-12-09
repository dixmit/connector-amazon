# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import api, models
from odoo.exceptions import ValidationError


class ResPartner(models.Model):
    _inherit = "res.partner"

    @api.model
    def _ecommerce_address_values(self, data):
        """Partner values of an address of a channel.

        ``data`` has the keys ``street``, ``street2``, ``city``, ``zip``,
        ``state`` (name or code), ``country`` (ISO code) and ``phone``.
        """
        country = self.env["res.country"]
        if data.get("country"):
            country = country.search([("code", "=ilike", data["country"])], limit=1)
        state = self.env["res.country.state"]
        if country and data.get("state"):
            state = state.search(
                [
                    ("country_id", "=", country.id),
                    "|",
                    ("name", "=ilike", data["state"]),
                    ("code", "=ilike", data["state"]),
                ],
                limit=1,
            )
        return {
            "street": data.get("street") or False,
            "street2": data.get("street2") or False,
            "city": data.get("city") or False,
            "zip": data.get("zip") or False,
            "state_id": state.id or False,
            "country_id": country.id or False,
            "phone": data.get("phone") or False,
        }

    @api.model
    def _ecommerce_create_contact(self, account, values, vat, reference):
        """Create the customer; a VAT number that is not valid is not saved."""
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
                        order=reference,
                        error=error,
                    ),
                )
        return self.create(values)

    @api.model
    def _ecommerce_get_partners(
        self, shop, contact, delivery=None, vat=None, reference=None
    ):
        """Return ``(contact, delivery)`` partners of an order of ``shop``.

        ``contact`` and ``delivery`` are the data of the customer and of the
        delivery address (the keys of ``_ecommerce_address_values`` plus
        ``name``, ``email`` and ``is_company``). The customer is reused when it
        is found by VAT, email or name and address; otherwise it is created.
        The delivery address is a child of it, unless it is the same address.
        Without any customer data the generic customer of the shop is used, so
        the order is still imported.
        """
        contact_name = contact.get("name")
        if not contact_name and not contact.get("email"):
            generic = shop._get_generic_partner()
            return generic, generic
        company = shop.company_id
        # sudo: customers are created or reused by the connector, whatever the
        # contact rights of the user.
        partners = self.sudo().with_context(tracking_disable=True)
        values = {
            **partners._ecommerce_address_values(contact),
            "company_id": company.id,
            "customer_rank": 1,
        }
        domain = [("company_id", "in", (False, company.id)), ("type", "=", "contact")]
        found = partners.browse()
        if vat:
            found = partners.search([*domain, ("vat", "=", vat)], limit=1)
        if not found and contact.get("email"):
            found = partners.search(
                [*domain, ("email", "=ilike", contact["email"])], limit=1
            )
        if not found and contact_name:
            found = partners.search(
                [
                    *domain,
                    ("name", "=", contact_name),
                    ("zip", "=", values["zip"]),
                    ("country_id", "=", values["country_id"]),
                ],
                limit=1,
            )
        if not found:
            found = partners._ecommerce_create_contact(
                shop.account_id,
                {
                    "name": contact_name or contact["email"],
                    "company_type": "company"
                    if contact.get("is_company")
                    else "person",
                    "email": contact.get("email") or False,
                    **values,
                },
                vat,
                reference,
            )
        return found, partners._ecommerce_get_delivery(found, delivery or contact)

    @api.model
    def _ecommerce_get_delivery(self, contact, data):
        values = self._ecommerce_address_values(data)
        name = data.get("name") or contact.name
        same_address = not values["street"] or (
            name == contact.name
            and values["street"] == contact.street
            and values["zip"] == contact.zip
            and values["city"] == contact.city
            and values["country_id"] == contact.country_id.id
        )
        if same_address:
            return contact
        return self.search(
            [
                ("parent_id", "=", contact.id),
                ("type", "=", "delivery"),
                ("name", "=", name),
                ("street", "=", values["street"]),
                ("zip", "=", values["zip"]),
                ("city", "=", values["city"]),
                ("country_id", "=", values["country_id"]),
            ],
            limit=1,
        ) or self.create(
            {
                "name": name,
                "type": "delivery",
                "parent_id": contact.id,
                "company_id": contact.company_id.id,
                **values,
            }
        )
