# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_compare

from odoo.addons.connector_amazon.models.amazon_client import parse_amazon_datetime


class AmazonInventoryLine(models.Model):
    """Stock reported by Amazon for a SKU, compared with the Odoo stock.

    Amazon quantities (FBA Inventory API, ``details=true``):

    - sellable on hand = ``fulfillable`` + ``reserved``: compared with the
      quantity on hand in the FBA location (reserved units are still there).
    - ``unfulfillable``: compared with the unfulfillable location.
    - inbound and researching quantities are informational.
    """

    _name = "amazon.inventory.line"
    _description = "Amazon FBA Inventory"
    _check_company_auto = True
    _order = "state desc, sku, id"

    account_id = fields.Many2one(
        "ecommerce.account", required=True, ondelete="cascade", index=True
    )
    marketplace_id = fields.Many2one("amazon.marketplace", required=True)
    company_id = fields.Many2one(related="account_id.company_id", store=True)
    sku = fields.Char(required=True, index=True)
    asin = fields.Char()
    fnsku = fields.Char()
    product_id = fields.Many2one("product.product", check_company=True, index=True)
    last_updated = fields.Datetime(string="Updated by Amazon")
    last_sync = fields.Datetime(readonly=True)
    fulfillable = fields.Float()
    reserved = fields.Float()
    unfulfillable = fields.Float()
    researching = fields.Float()
    inbound_working = fields.Float()
    inbound_shipped = fields.Float()
    inbound_receiving = fields.Float()
    amazon_qty = fields.Float(
        compute="_compute_amazon_qty",
        store=True,
        string="Amazon (on hand)",
        help="Fulfillable plus reserved.",
    )
    odoo_qty = fields.Float(string="Odoo (FBA)", readonly=True)
    odoo_unfulfillable = fields.Float(string="Odoo (unfulfillable)", readonly=True)
    diff = fields.Float(
        compute="_compute_diff", store=True, string="Difference (Amazon - Odoo)"
    )
    diff_unfulfillable = fields.Float(
        compute="_compute_diff", store=True, string="Difference unfulfillable"
    )
    state = fields.Selection(
        [("ok", "OK"), ("discrepancy", "Discrepancy"), ("unmapped", "Unmapped")],
        compute="_compute_diff",
        store=True,
    )
    last_adjustment = fields.Datetime(readonly=True)

    _line_uniq = models.Constraint(
        "unique(account_id, marketplace_id, sku)",
        "The SKU already exists for this account and marketplace.",
    )

    @api.depends("fulfillable", "reserved")
    def _compute_amazon_qty(self):
        for line in self:
            line.amazon_qty = line.fulfillable + line.reserved

    @api.depends(
        "amazon_qty", "odoo_qty", "unfulfillable", "odoo_unfulfillable", "product_id"
    )
    def _compute_diff(self):
        for line in self:
            line.diff = line.amazon_qty - line.odoo_qty
            line.diff_unfulfillable = line.unfulfillable - line.odoo_unfulfillable
            if not line.product_id:
                line.state = "unmapped"
            elif line.diff or line.diff_unfulfillable:
                line.state = "discrepancy"
            else:
                line.state = "ok"

    # Odoo side ---------------------------------------------------------------
    def _odoo_quantities(self, account):
        """Quantity on hand per product in the FBA and unfulfillable locations."""
        result = {}
        locations = (
            ("fba", account.fba_location_id),
            ("unf", account.fba_unfulfillable_location_id),
        )
        for key, location in locations:
            if not location:
                continue
            groups = self.env["stock.quant"]._read_group(
                [("location_id", "child_of", location.id)],
                ["product_id"],
                ["quantity:sum"],
            )
            for product, quantity in groups:
                result.setdefault(product.id, {})[key] = quantity
        return result

    def action_refresh_odoo(self):
        """Recompute the Odoo quantities with the current stock."""
        for account in self.mapped("account_id"):
            quantities = self._odoo_quantities(account)
            for line in self.filtered(lambda r, a=account: r.account_id == a):
                found = quantities.get(line.product_id.id, {})
                # sudo: computed data of the line; operators cannot edit lines
                line.sudo().write(
                    {
                        "odoo_qty": found.get("fba", 0.0),
                        "odoo_unfulfillable": found.get("unf", 0.0),
                    }
                )

    # Import ------------------------------------------------------------------
    @api.model
    def _import_summaries(self, account, marketplace, summaries):
        """Create or update the lines from ``inventorySummaries`` items.

        The SKUs that Amazon no longer reports are set to zero and the products
        with stock in Odoo that Amazon does not report get a line too, so
        every discrepancy is visible.
        """
        # sudo: the lines are written by the connector from the Amazon data;
        # operators run the synchronization but cannot edit the lines.
        records = self.sudo()
        now = fields.Datetime.now()
        existing = {
            line.sku: line
            for line in records.search(
                [
                    ("account_id", "=", account.id),
                    ("marketplace_id", "=", marketplace.id),
                ]
            )
        }
        listings = {
            listing.sku: listing.product_id
            for listing in self.env["ecommerce.listing"].search(
                [
                    ("account_id", "=", account.id),
                    ("marketplace_id", "=", marketplace.id),
                ]
            )
        }
        seen = set()
        for item in summaries:
            sku = item.get("sellerSku")
            if not sku:
                continue
            seen.add(sku)
            details = item.get("inventoryDetails") or {}
            values = {
                "asin": item.get("asin"),
                "fnsku": item.get("fnSku"),
                "last_updated": parse_amazon_datetime(item.get("lastUpdatedTime")),
                "last_sync": now,
                "fulfillable": details.get("fulfillableQuantity", 0),
                "reserved": (details.get("reservedQuantity") or {}).get(
                    "totalReservedQuantity", 0
                ),
                "unfulfillable": (details.get("unfulfillableQuantity") or {}).get(
                    "totalUnfulfillableQuantity", 0
                ),
                "researching": (details.get("researchingQuantity") or {}).get(
                    "totalResearchingQuantity", 0
                ),
                "inbound_working": details.get("inboundWorkingQuantity", 0),
                "inbound_shipped": details.get("inboundShippedQuantity", 0),
                "inbound_receiving": details.get("inboundReceivingQuantity", 0),
            }
            line = existing.get(sku)
            if line:
                line.write(values)
            else:
                existing[sku] = records.create(
                    {
                        **values,
                        "account_id": account.id,
                        "marketplace_id": marketplace.id,
                        "sku": sku,
                        "product_id": listings.get(sku, self.env["product.product"]).id,
                    }
                )
        zero = dict.fromkeys(
            (
                "fulfillable",
                "reserved",
                "unfulfillable",
                "researching",
                "inbound_working",
                "inbound_shipped",
                "inbound_receiving",
            ),
            0,
        )
        for sku, line in existing.items():
            if sku not in seen:
                line.write({**zero, "last_sync": now})
            if not line.product_id and listings.get(sku):
                line.product_id = listings[sku]
        # Stock in Odoo that Amazon does not report
        lines = records.browse([line.id for line in existing.values()])
        quantities = self._odoo_quantities(account)
        covered = set(lines.product_id.ids)
        products = self.env["product.product"].browse(
            [
                product_id
                for product_id, found in quantities.items()
                if product_id not in covered and any(found.values())
            ]
        )
        by_product = {product: sku for sku, product in listings.items() if product}
        for product in products:
            sku = by_product.get(product) or product.default_code
            if not sku or sku in existing:
                continue
            lines |= records.create(
                {
                    "account_id": account.id,
                    "marketplace_id": marketplace.id,
                    "sku": sku,
                    "product_id": product.id,
                    "last_sync": now,
                }
            )
        lines.action_refresh_odoo()
        return lines

    # Adjustment --------------------------------------------------------------
    def _adjust(self, fba=True, unfulfillable=True):
        """Move the Odoo stock to the Amazon quantities (via stock moves)."""
        for line in self:
            if not line.product_id:
                raise UserError(
                    self.env._("SKU %s is not mapped to a product.", line.sku)
                )
            line.action_refresh_odoo()
            account = line.account_id
            loss = line.product_id.with_company(
                line.company_id
            ).property_stock_inventory
            targets = []
            if fba:
                targets.append((account.fba_location_id, line.diff))
            if unfulfillable and (
                line.diff_unfulfillable or account.fba_unfulfillable_location_id
            ):
                targets.append(
                    (account._get_fba_unfulfillable_location(), line.diff_unfulfillable)
                )
            for location, delta in targets:
                if float_compare(delta, 0, precision_digits=4) == 0:
                    continue
                source, destination = (
                    (loss, location) if delta > 0 else (location, loss)
                )
                # sudo: technical stock move to align Odoo with FBA (the wizard is
                # restricted to managers).
                move = (
                    self.env["stock.move"]
                    .sudo()
                    .with_company(line.company_id)
                    .create(
                        {
                            "product_id": line.product_id.id,
                            "product_uom_qty": abs(delta),
                            "product_uom": line.product_id.uom_id.id,
                            "quantity": abs(delta),
                            "picked": True,
                            "location_id": source.id,
                            "location_dest_id": destination.id,
                            "company_id": line.company_id.id,
                            "origin": self.env._("Amazon FBA inventory adjustment"),
                        }
                    )
                )
                move._action_confirm()
                move._action_done()
            line.last_adjustment = fields.Datetime.now()
            line.action_refresh_odoo()

    def action_open_adjust_wizard(self):
        return {
            "type": "ir.actions.act_window",
            "res_model": "amazon.inventory.adjust.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"active_ids": self.ids, "active_model": self._name},
        }
