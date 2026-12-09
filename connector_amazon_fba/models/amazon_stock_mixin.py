# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import logging

from odoo import fields, models
from odoo.exceptions import AccessError

_logger = logging.getLogger(__name__)


class AmazonStockMixin(models.AbstractModel):
    _name = "amazon.stock.mixin"
    _description = "Stock effect of an Amazon event"

    account_id = fields.Many2one(
        "ecommerce.account", required=True, ondelete="restrict", index=True
    )
    marketplace_id = fields.Many2one("amazon.marketplace")
    company_id = fields.Many2one(related="account_id.company_id", store=True)
    key = fields.Char(required=True, index=True, copy=False)
    sku = fields.Char(index=True)
    product_id = fields.Many2one("product.product")
    state = fields.Selection(
        [("pending", "Pending"), ("done", "Done")], default="pending", readonly=True
    )
    move_ids = fields.Many2many("stock.move", readonly=True, copy=False)

    def _find_product(self):
        self.ensure_one()
        listing = self.env["ecommerce.listing"].search(
            [
                ("account_id", "=", self.account_id.id),
                ("marketplace_id", "=", self.marketplace_id.id),
                ("sku", "=", self.sku),
            ],
            limit=1,
        )
        return listing.product_id

    def _stock_move(self, qty, source, destination):
        self.ensure_one()
        # sudo: technical stock move derived from the Amazon data; the user
        # does not need stock rights for it.
        move = (
            self.env["stock.move"]
            .sudo()
            .with_company(self.company_id)
            .create(
                {
                    "product_id": self.product_id.id,
                    "product_uom_qty": qty,
                    "product_uom": self.product_id.uom_id.id,
                    "quantity": qty,
                    "picked": True,
                    "location_id": source.id,
                    "location_dest_id": destination.id,
                    "company_id": self.company_id.id,
                    "origin": self._description,
                }
            )
        )
        move._action_confirm()
        move._action_done()
        self.move_ids |= move
        return move

    def action_apply(self):
        """Apply the pending records to the stock (button, managers only)."""
        if not self.env.user.has_group(
            "connector_ecommerce_base.res_groups_group_manager"
        ):
            raise AccessError(
                self.env._("Only Amazon administrators can apply them to the stock.")
            )
        self._apply_pending()

    def _apply_pending(self):
        for record in self.filtered(lambda r: r.state == "pending"):
            record.product_id = record.product_id or record._find_product()
            if not record.product_id:
                record.account_id._log(
                    "warning",
                    self.env._("SKU %s is not mapped to a product.", record.sku),
                    record,
                )
                continue
            record._apply_stock()
            record.state = "done"
