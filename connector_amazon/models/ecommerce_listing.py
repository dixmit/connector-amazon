# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import csv
import io

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from odoo.addons.connector_ecommerce_base.tools import to_float

from .amazon_client import AmazonError


class EcommerceListing(models.Model):
    """Amazon listing of an account in a marketplace."""

    _inherit = "ecommerce.listing"

    marketplace_id = fields.Many2one(
        related="shop_id.marketplace_id", store=True, index=True
    )
    asin = fields.Char(index=True)
    fulfillment_channel = fields.Char(help="DEFAULT for merchant, AMAZON_* for FBA")
    product_type = fields.Char(help="Amazon product type (needed to update prices)")

    _listing_amazon_uniq = models.Constraint(
        "unique(shop_id, sku)",
        "The SKU already exists for this shop.",
    )

    @api.constrains("channel", "sku")
    def _check_amazon_required(self):
        for listing in self.filtered(lambda r: r.channel == "amazon"):
            if not listing.sku:
                raise ValidationError(self.env._("Amazon listings need a SKU."))

    @api.depends("shop_id.marketplace_id.currency_id")
    def _compute_currency_id(self):
        res = super()._compute_currency_id()
        for listing in self.filtered("marketplace_id"):
            listing.currency_id = listing.marketplace_id.currency_id
        return res

    # Import --------------------------------------------------------------
    @api.model
    def _import_report(self, payload):
        """Create or update the listings from a GET_MERCHANT_LISTINGS_ALL_DATA
        report and archive the ones that disappeared from it."""
        account = payload.account_id
        marketplace = payload.marketplace_id
        shop = (
            self.env["ecommerce.shop"]
            .with_context(active_test=False)
            .search(
                [
                    ("account_id", "=", account.id),
                    ("marketplace_id", "=", marketplace.id),
                ],
                limit=1,
            )
        )
        if not shop:
            raise UserError(
                self.env._(
                    "The account has no shop for the marketplace %s. Synchronize "
                    "the marketplaces first.",
                    marketplace.name,
                )
            )
        now = fields.Datetime.now()
        existing = {
            listing.sku: listing
            for listing in self.with_context(active_test=False).search(
                [("shop_id", "=", shop.id)]
            )
        }
        reader = csv.DictReader(io.StringIO(payload._get_text()), delimiter="\t")
        seen = set()
        for row in reader:
            sku = (row.get("seller-sku") or "").strip()
            if not sku:
                continue
            seen.add(sku)
            values = {
                "name": row.get("item-name"),
                "asin": row.get("asin1") or row.get("product-id"),
                "price": to_float(row.get("price")),
                "quantity": to_float(row.get("quantity")),
                "fulfillment_channel": row.get("fulfillment-channel"),
                "status": row.get("status"),
                "active": True,
                "last_sync": now,
            }
            if row.get("product-id-type") == "4":  # EAN
                values["ean"] = row.get("product-id")
            listing = existing.get(sku)
            if listing:
                listing.write(values)
            else:
                listing = self.create(
                    {
                        **values,
                        "shop_id": shop.id,
                        "sku": sku,
                    }
                )
                existing[sku] = listing
            listing.action_auto_map()
        gone = self.browse(
            [
                listing.id
                for sku, listing in existing.items()
                if sku not in seen and listing.active
            ]
        )
        gone.active = False
        return {"listings": len(seen), "archived": len(gone)}

    # Price push ----------------------------------------------------------
    def _get_target_price(self):
        self.ensure_one()
        if self.channel != "amazon":
            return super()._get_target_price()
        pricelist = self.shop_id.pricelist_id
        if pricelist:
            return pricelist._get_product_price(self.product_id, 1.0)
        return super()._get_target_price()

    def _push_exceptions(self):
        return (AmazonError, *super()._push_exceptions())

    def _push_price_amazon(self, client):
        """Send the price of the product to Amazon (Listings Items API)."""
        self.ensure_one()
        account = self.account_id
        if not account.seller_id:
            raise UserError(self.env._("Fill the Seller ID of the account."))
        base = f"/listings/2021-08-01/items/{account.seller_id}/{self.sku}"
        marketplace_id = self.marketplace_id.amazon_id
        if not self.product_type:
            data = client.request(
                "GET",
                base,
                params={
                    "marketplaceIds": marketplace_id,
                    "includedData": "summaries",
                },
                operation="listings",
            )
            summaries = data.get("summaries") or [{}]
            self.product_type = summaries[0].get("productType")
        if not self.product_type:
            raise UserError(self.env._("Unknown product type for %s.", self.sku))
        price = self._get_target_price()
        client.request(
            "PATCH",
            base,
            params={"marketplaceIds": marketplace_id},
            json={
                "productType": self.product_type,
                "patches": [
                    {
                        "op": "replace",
                        "path": "/attributes/purchasable_offer",
                        "value": [
                            {
                                "marketplace_id": marketplace_id,
                                "currency": self.currency_id.name,
                                "our_price": [
                                    {"schedule": [{"value_with_tax": price}]}
                                ],
                            }
                        ],
                    }
                ],
            },
            operation="listings",
        )
        self.price = price
        return price
