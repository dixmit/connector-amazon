# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import api, fields, models
from odoo.exceptions import UserError


class EcommerceListing(models.Model):
    """Product published in a channel, mapped to an Odoo product.

    A channel adds its fields and has to implement ``_push_price_<channel>``
    (send the price of the product to the channel).
    """

    _name = "ecommerce.listing"
    _inherit = "ecommerce.base"
    _description = "E-commerce Listing"
    _check_company_auto = True
    _order = "shop_id, sku, id"

    shop_id = fields.Many2one(
        "ecommerce.shop", required=True, ondelete="cascade", index=True
    )
    account_id = fields.Many2one(related="shop_id.account_id", store=True, index=True)
    channel = fields.Selection(related="account_id.channel", store=True, index=True)
    company_id = fields.Many2one(related="account_id.company_id", store=True)
    currency_id = fields.Many2one("res.currency", compute="_compute_currency_id")
    active = fields.Boolean(default=True)
    sku = fields.Char(string="SKU", index=True)
    external_id = fields.Char(
        help="Identifier of the product in the channel", index=True
    )
    ean = fields.Char(index=True)
    name = fields.Char()
    price = fields.Float(help="Price reported by the channel")
    quantity = fields.Float()
    status = fields.Char()
    product_id = fields.Many2one("product.product", check_company=True, index=True)
    state = fields.Selection(
        [("mapped", "Mapped"), ("unmapped", "Unmapped")],
        compute="_compute_state",
        store=True,
    )
    push_price = fields.Boolean(
        string="Update Price in the Channel",
        help="The price of the product is sent to the channel when it differs.",
    )
    last_sync = fields.Datetime(readonly=True)

    _external_uniq = models.Constraint(
        "unique(shop_id, external_id)",
        "The product already exists for this shop.",
    )

    @api.depends("shop_id.company_id")
    def _compute_currency_id(self):
        for listing in self:
            listing.currency_id = listing.company_id.currency_id

    @api.depends("product_id")
    def _compute_state(self):
        for listing in self:
            listing.state = "mapped" if listing.product_id else "unmapped"

    # Mapping -------------------------------------------------------------
    def _find_product(self):
        """Match by internal reference = SKU, then by barcode = EAN."""
        self.ensure_one()
        product_model = self.env["product.product"].with_company(self.company_id)
        domains = []
        if self.sku:
            domains.append([("default_code", "=", self.sku)])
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

    def _prepare_product_values(self):
        self.ensure_one()
        return {
            "name": self.name or self.sku,
            "default_code": self.sku,
            "barcode": self.ean or False,
            "list_price": self.price,
            "type": "consu",
            "is_storable": True,
            "company_id": self.company_id.id,
        }

    def action_create_products(self):
        """Create a product for each unmapped listing."""
        self._check_manager(
            self.env._("Only e-commerce administrators can create products.")
        )
        # sudo: stock users cannot create products, but the connector
        # administrators can create the ones missing in the catalog.
        product_model = self.env["product.product"].with_company(self.env.company)
        for listing in self.filtered(lambda r: not r.product_id):
            listing.product_id = product_model.sudo().create(
                listing._prepare_product_values()
            )

    # Price push ----------------------------------------------------------
    def _get_target_price(self):
        self.ensure_one()
        return self.product_id.lst_price

    def _push_price(self, client):
        return self._channel_call("push_price", client)

    def _push_exceptions(self):
        """Exceptions of the API client registered in the log when the price
        of a listing cannot be sent."""
        return (UserError,)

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
        self._check_manager(
            self.env._("Only e-commerce administrators can update the prices.")
        )
        self.mapped("account_id").ensure_one()
        client = self.account_id._get_client()
        done = 0
        for listing in self._get_listings_to_push():
            try:
                with self.env.cr.savepoint():
                    listing._push_price(client)
                done += 1
            except self._push_exceptions() as error:
                self.account_id._log("error", str(error), listing)
        return done
