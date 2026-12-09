# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import api, fields, models

from odoo.addons.connector_ecommerce_base.tools import to_float

from .wc_client import WcError


class EcommerceListing(models.Model):
    """WooCommerce product (or variation of a variable product)."""

    _inherit = "ecommerce.listing"

    wc_type = fields.Char(string="WooCommerce Type", help="simple, variation...")
    wc_parent_id = fields.Char(
        string="Parent Product",
        help="Identifier of the variable product, for the variations.",
    )

    # Import --------------------------------------------------------------
    @api.model
    def _wc_listing_values(self, product, name=None, parent=None):
        sku = (product.get("sku") or "").strip()
        return {
            "name": name or product.get("name"),
            "sku": sku or False,
            "price": to_float(product.get("regular_price") or product.get("price")),
            "quantity": to_float(product.get("stock_quantity")),
            "status": product.get("stock_status"),
            "wc_type": "variation" if parent else product.get("type"),
            "wc_parent_id": str(parent["id"]) if parent else False,
            "active": True,
            "last_sync": fields.Datetime.now(),
        }

    @api.model
    def _wc_import(self, shop, client):
        """Create or update the listings of the store and archive the ones that
        disappeared from it."""
        existing = {
            listing.external_id: listing
            for listing in self.with_context(active_test=False).search(
                [("shop_id", "=", shop.id)]
            )
        }
        seen = set()

        def store(external_id, values):
            external_id = str(external_id)
            seen.add(external_id)
            listing = existing.get(external_id)
            if listing:
                listing.write(values)
            else:
                listing = self.create(
                    {**values, "shop_id": shop.id, "external_id": external_id}
                )
                existing[external_id] = listing
            listing.action_auto_map()

        for product in client.iter_pages("products"):
            if product.get("type") == "variable":
                for variation in client.iter_pages(
                    f"products/{product['id']}/variations"
                ):
                    options = ", ".join(
                        a.get("option") or "" for a in variation.get("attributes") or []
                    )
                    name = f"{product.get('name')} - {options}" if options else None
                    store(
                        variation["id"],
                        self._wc_listing_values(
                            variation, name=name or product.get("name"), parent=product
                        ),
                    )
            elif product.get("type") != "grouped":
                store(product["id"], self._wc_listing_values(product))
        gone = self.browse(
            [
                listing.id
                for external_id, listing in existing.items()
                if external_id not in seen and listing.active
            ]
        )
        gone.active = False
        return {"listings": len(seen), "archived": len(gone)}

    # Price push ----------------------------------------------------------
    def _push_exceptions(self):
        return (WcError, *super()._push_exceptions())

    def _push_price_woocommerce(self, client):
        """Send the price of the product to WooCommerce."""
        self.ensure_one()
        price = self._get_target_price()
        if self.wc_parent_id:
            path = f"products/{self.wc_parent_id}/variations/{self.external_id}"
        else:
            path = f"products/{self.external_id}"
        client.request("PUT", path, json={"regular_price": str(price)})
        self.price = price
        return price
