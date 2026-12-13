# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import api, fields, models


class EcommerceShop(models.Model):
    """Shop of an account: where the products are sold and the orders come from
    (an Amazon marketplace, a WooCommerce store...).

    The account holds the connection (credentials, state, synchronizations); the
    shop holds what is specific to where the sales happen.
    """

    _name = "ecommerce.shop"
    _inherit = "ecommerce.base"
    _description = "E-commerce Shop"
    _check_company_auto = True
    _order = "account_id, name, id"

    name = fields.Char(compute="_compute_name", store=True, readonly=False)
    account_id = fields.Many2one(
        "ecommerce.account", required=True, ondelete="cascade", index=True
    )
    channel = fields.Selection(related="account_id.channel", store=True, index=True)
    company_id = fields.Many2one(
        related="account_id.company_id", store=True, index=True
    )
    active = fields.Boolean(default=True)
    partner_id = fields.Many2one(
        "res.partner",
        check_company=True,
        help="Generic customer used when the channel returns no buyer data.",
    )
    warehouse_id = fields.Many2one(
        "stock.warehouse",
        check_company=True,
        help="Warehouse of the orders. By default Odoo applies the default one.",
    )
    pricelist_id = fields.Many2one(
        "product.pricelist",
        check_company=True,
        help="Prices sent to the channel for this shop. By default the sales "
        "price of the product is used.",
    )
    last_order_update = fields.Datetime(
        readonly=True, help="Orders updated up to this date have been imported."
    )
    listing_ids = fields.One2many("ecommerce.listing", "shop_id")
    listing_count = fields.Integer(compute="_compute_listing_count")

    @api.depends("account_id.name")
    def _compute_listing_count(self):
        counts = {
            record.id: count
            for record, count in self.env["ecommerce.listing"]._read_group(
                [("shop_id", "in", self.ids)], ["shop_id"], ["__count"]
            )
        }
        for shop in self:
            shop.listing_count = counts.get(shop.id, 0)

    def action_view_listings(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "connector_ecommerce_base.ecommerce_listing_action"
        )
        action["domain"] = [("shop_id", "=", self.id)]
        action["context"] = {"default_shop_id": self.id}
        return action

    def _compute_name(self):
        for shop in self:
            shop.name = shop.name or shop.account_id.name

    def _get_order_warehouse(self):
        """Warehouse of the imported orders (empty: the default one)."""
        self.ensure_one()
        return self.warehouse_id

    def _prepare_generic_partner_values(self):
        self.ensure_one()
        channels = dict(self._fields["channel"]._description_selection(self.env))
        return {
            "name": f"{channels.get(self.channel)} {self.name}",
            "company_id": self.company_id.id,
        }

    def _get_generic_partner(self):
        """Customer of the orders without buyer data."""
        self.ensure_one()
        if not self.partner_id:
            # sudo: technical customer of the shop, created on demand
            self.sudo().partner_id = (
                self.env["res.partner"]
                .sudo()
                .create(self._prepare_generic_partner_values())
            )
        return self.partner_id
