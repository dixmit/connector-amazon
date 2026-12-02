# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import csv
import io

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from .amazon_client import AmazonError


def _to_float(value):
    value = (value or "").strip().replace(",", ".")
    try:
        return float(value)
    except ValueError:
        return 0.0


class AmazonListing(models.Model):
    """Product listing of an account in a marketplace, mapped to a product."""

    _name = "amazon.listing"
    _description = "Amazon Listing"
    _check_company_auto = True
    _order = "account_id, marketplace_id, seller_sku"

    account_id = fields.Many2one(
        "amazon.account", required=True, ondelete="cascade", index=True
    )
    marketplace_id = fields.Many2one(
        "amazon.marketplace", required=True, ondelete="restrict", index=True
    )
    company_id = fields.Many2one(related="account_id.company_id", store=True)
    active = fields.Boolean(default=True)
    seller_sku = fields.Char(string="SKU", required=True, index=True)
    asin = fields.Char(index=True)
    ean = fields.Char(index=True)
    name = fields.Char()
    price = fields.Float(help="Price reported by Amazon")
    currency_id = fields.Many2one(related="marketplace_id.currency_id")
    quantity = fields.Float()
    fulfillment_channel = fields.Char(help="DEFAULT for merchant, AMAZON_* for FBA")
    status = fields.Char()
    product_type = fields.Char(help="Amazon product type (needed to update prices)")
    product_id = fields.Many2one("product.product", check_company=True, index=True)
    state = fields.Selection(
        [("mapped", "Mapped"), ("unmapped", "Unmapped")],
        compute="_compute_state",
        store=True,
    )
    push_price = fields.Boolean(
        string="Update Price in Amazon",
        help="The price of the product (or of the marketplace pricelist) is sent "
        "to Amazon when it differs.",
    )
    last_sync = fields.Datetime(readonly=True)

    _listing_uniq = models.Constraint(
        "unique(account_id, marketplace_id, seller_sku)",
        "The SKU already exists for this account and marketplace.",
    )

    @api.depends("product_id")
    def _compute_state(self):
        for listing in self:
            listing.state = "mapped" if listing.product_id else "unmapped"

    # Mapping -------------------------------------------------------------
    def _find_product(self):
        """Match by internal reference = SKU, then by barcode = EAN."""
        self.ensure_one()
        product_model = self.env["product.product"].with_company(self.company_id)
        domains = [[("default_code", "=", self.seller_sku)]]
        if self.ean:
            domains.append([("barcode", "=", self.ean)])
        for domain in domains:
            products = product_model.search(domain)
            if len(products) == 1:
                return products
        return product_model

    def action_auto_map(self):
        for listing in self.filtered(lambda r: not r.product_id):
            listing.product_id = listing._find_product()

    def action_create_products(self):
        """Create a product for each unmapped listing."""
        if not self.env.user.has_group("connector_amazon.res_groups_group_manager"):
            raise AccessError(
                self.env._("Only Amazon administrators can create products.")
            )
        # sudo: stock users cannot create products, but the connector
        # administrators can create the ones missing in the catalog.
        product_model = self.env["product.product"].with_company(self.env.company)
        for listing in self.filtered(lambda r: not r.product_id):
            listing.product_id = product_model.sudo().create(
                {
                    "name": listing.name or listing.seller_sku,
                    "default_code": listing.seller_sku,
                    "barcode": listing.ean or False,
                    "list_price": listing.price,
                    "type": "consu",
                    "is_storable": True,
                    "company_id": listing.company_id.id,
                }
            )

    # Import --------------------------------------------------------------
    @api.model
    def _import_report(self, payload):
        """Create or update the listings from a GET_MERCHANT_LISTINGS_ALL_DATA
        report and archive the ones that disappeared from it."""
        account = payload.account_id
        marketplace = payload.marketplace_id
        now = fields.Datetime.now()
        existing = {
            listing.seller_sku: listing
            for listing in self.with_context(active_test=False).search(
                [
                    ("account_id", "=", account.id),
                    ("marketplace_id", "=", marketplace.id),
                ]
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
                "price": _to_float(row.get("price")),
                "quantity": _to_float(row.get("quantity")),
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
                        "account_id": account.id,
                        "marketplace_id": marketplace.id,
                        "seller_sku": sku,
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
        line = self.account_id.marketplace_ids.filtered(
            lambda m: m.marketplace_id == self.marketplace_id
        )
        pricelist = line.pricelist_id
        if pricelist:
            return pricelist._get_product_price(self.product_id, 1.0)
        return self.product_id.lst_price

    def _push_price(self, client):
        """Send the price of the product to Amazon (Listings Items API)."""
        self.ensure_one()
        account = self.account_id
        if not account.seller_id:
            raise UserError(self.env._("Fill the Seller ID of the account."))
        base = f"/listings/2021-08-01/items/{account.seller_id}/{self.seller_sku}"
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
            raise UserError(self.env._("Unknown product type for %s.", self.seller_sku))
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

    def _get_listings_to_push(self):
        return self.filtered(
            lambda r: (
                r.active
                and r.push_price
                and r.product_id
                and abs(r._get_target_price() - r.price) >= 0.005
            )
        )

    def action_push_prices(self):
        if not self.env.user.has_group("connector_amazon.res_groups_group_manager"):
            raise AccessError(
                self.env._("Only Amazon administrators can update the prices.")
            )
        self.mapped("account_id").ensure_one()
        client = self.account_id._get_client()
        done = 0
        for listing in self._get_listings_to_push():
            try:
                with self.env.cr.savepoint():
                    listing._push_price(client)
                done += 1
            except (AmazonError, UserError) as error:
                self.account_id._log("error", str(error), listing)
        return done
