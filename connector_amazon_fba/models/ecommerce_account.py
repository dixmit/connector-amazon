# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from datetime import timedelta

from odoo import fields, models
from odoo.exceptions import AccessError, UserError

from odoo.addons.connector_amazon.models.amazon_client import AmazonError


class AmazonAccount(models.Model):
    _inherit = "ecommerce.account"

    fba_warehouse_id = fields.Many2one(
        "stock.warehouse",
        string="FBA Warehouse",
        check_company=True,
        help="Warehouse that represents the stock held by Amazon for this "
        "account. One warehouse per account: with Pan-European FBA Amazon "
        "moves the stock between countries, so a split by marketplace in "
        "Odoo would only create false discrepancies.",
    )
    fba_location_id = fields.Many2one(
        related="fba_warehouse_id.lot_stock_id", string="FBA Location"
    )
    fba_transit_location_id = fields.Many2one(
        "stock.location",
        string="FBA Transit Location",
        check_company=True,
        domain="[('usage', '=', 'transit')]",
        help="Transit location of the shipments to Amazon. The stock stays here "
        "from the transfer that sends it until Amazon receives it.",
    )
    fba_last_returns_sync = fields.Datetime(readonly=True)
    fba_last_reimbursements_sync = fields.Datetime(readonly=True)
    fba_inventory_marketplace_id = fields.Many2one(
        "amazon.marketplace",
        help="Marketplace used to read the FBA stock. With Pan-European FBA the "
        "same stock is visible from several marketplaces: reading all of them "
        "would count it twice. By default the first active marketplace.",
    )
    fba_unfulfillable_location_id = fields.Many2one(
        "stock.location",
        check_company=True,
        help="Location of the stock Amazon cannot sell (damaged, defective...).",
    )

    _fba_warehouse_uniq = models.Constraint(
        "unique(fba_warehouse_id)", "A warehouse can only belong to one Amazon account."
    )
    _fba_transit_uniq = models.Constraint(
        "unique(fba_transit_location_id)",
        "A transit location can only belong to one Amazon account.",
    )

    # ------------------------------------------------------------------
    # Orders: only the ones fulfilled by Amazon, with the FBA warehouse
    # ------------------------------------------------------------------
    def _get_order_search_params(self):
        return {**super()._get_order_search_params(), "fulfilledBy": "AMAZON"}

    def _get_order_warehouse(self):
        return self.fba_warehouse_id or super()._get_order_warehouse()

    def _do_amazon_orders(self):
        self.ensure_one()
        if not self.fba_warehouse_id:
            raise UserError(
                self.env._("Create the FBA warehouse of the account first.")
            )
        return super()._do_amazon_orders()

    # ------------------------------------------------------------------
    # Warehouse
    # ------------------------------------------------------------------
    def _default_fba_warehouse_code(self):
        # sudo: look at every warehouse code, whatever the access of the user
        warehouses = (
            self.env["stock.warehouse"]
            .sudo()
            .with_context(active_test=False)
            .search([("company_id", "=", self.company_id.id)])
        )
        used = set(warehouses.mapped("code"))
        for index in range(1, 100):
            code = "FBA" if index == 1 else f"FB{index}"
            if code not in used:
                return code
        raise UserError(self.env._("No warehouse code is available."))

    def action_create_fba_warehouse(self):
        self.ensure_one()
        if not self.env.user.has_group(
            "connector_ecommerce_base.res_groups_group_manager"
        ):
            raise AccessError(
                self.env._("Only Amazon administrators can create the FBA warehouse.")
            )
        if self.fba_warehouse_id:
            raise UserError(self.env._("The account already has a warehouse."))
        # sudo: creating a warehouse needs more rights than stock users have;
        # linking it to the account is only allowed to the managers.
        warehouse = (
            self.env["stock.warehouse"]
            .sudo()
            .with_company(self.company_id)
            .create(
                {
                    "name": self.env._("Amazon FBA - %s", self.name),
                    "code": self._default_fba_warehouse_code(),
                    "company_id": self.company_id.id,
                    "reception_steps": "one_step",
                    "delivery_steps": "ship_only",
                }
            )
        )
        self.fba_warehouse_id = warehouse
        self._get_fba_transit_location()

    def _get_fba_transit_location(self):
        self.ensure_one()
        if not self.fba_transit_location_id:
            # sudo: technical location of the account, created on demand
            self.sudo().fba_transit_location_id = (
                self.env["stock.location"]
                .sudo()
                .create(
                    {
                        "name": self.env._("Transit to Amazon FBA - %s", self.name),
                        "usage": "transit",
                        "company_id": self.company_id.id,
                    }
                )
            )
        return self.fba_transit_location_id

    def _get_fba_unfulfillable_location(self):
        self.ensure_one()
        if not self.fba_unfulfillable_location_id:
            # sudo: technical location of the account, created on demand
            self.sudo().fba_unfulfillable_location_id = (
                self.env["stock.location"]
                .sudo()
                .create(
                    {
                        "name": self.env._("Unfulfillable"),
                        "usage": "internal",
                        "location_id": self.fba_warehouse_id.view_location_id.id,
                        "company_id": self.company_id.id,
                    }
                )
            )
        return self.fba_unfulfillable_location_id

    # ------------------------------------------------------------------
    # Inbound shipments
    # ------------------------------------------------------------------
    def action_track_fba_inbound(self):
        return self._action_run_task("fba_inbound_track")

    def _do_fba_inbound_advance(self, inbound_ids=None):
        self.ensure_one()
        domain = [("account_id", "=", self.id), ("state", "=", "processing")]
        if inbound_ids:
            domain.append(("id", "in", inbound_ids))
        inbounds = self.env["amazon.inbound.shipment"].search(domain)
        for inbound in inbounds:
            inbound._advance()
        failed = inbounds.filtered(lambda r: r.state == "error")
        return {
            "message": self.env._(
                "%(total)s shipments processed, %(failed)s with errors.",
                total=len(inbounds),
                failed=len(failed),
            )
        }

    def _do_fba_inbound_track(self):
        self.ensure_one()
        inbounds = (
            self.env["amazon.inbound.shipment"]
            ._tracked()
            .filtered(lambda r: r.account_id == self)
        )
        for inbound in inbounds:
            try:
                with self.env.cr.savepoint():
                    inbound._track()
            except (AmazonError, UserError) as error:
                self._log("error", str(error), inbound)
        return {"message": self.env._("%s shipments checked.", len(inbounds))}

    # ------------------------------------------------------------------
    # Returns and reimbursements
    # ------------------------------------------------------------------
    def action_import_fba_returns(self):
        return self._action_run_task("fba_returns")

    def action_import_fba_reimbursements(self):
        return self._action_run_task("fba_reimbursements")

    def _do_fba_returns(self):
        self.ensure_one()
        since = self.fba_last_returns_sync or fields.Datetime.now() - timedelta(days=30)
        requests = self._request_report_since(
            "GET_FBA_FULFILLMENT_CUSTOMER_RETURNS_DATA", since
        )
        # sudo: technical watermark (operators cannot edit the account)
        self.sudo().fba_last_returns_sync = fields.Datetime.now() - timedelta(minutes=3)
        return {"message": self.env._("%s reports requested.", len(requests))}

    def _do_fba_reimbursements(self):
        self.ensure_one()
        since = self.fba_last_reimbursements_sync or fields.Datetime.now() - timedelta(
            days=60
        )
        requests = self._request_report_since("GET_FBA_REIMBURSEMENTS_DATA", since)
        # sudo: technical watermark (operators cannot edit the account)
        self.sudo().fba_last_reimbursements_sync = fields.Datetime.now() - timedelta(
            minutes=3
        )
        return {"message": self.env._("%s reports requested.", len(requests))}

    # ------------------------------------------------------------------
    # FBA inventory
    # ------------------------------------------------------------------
    def action_sync_fba_inventory(self):
        return self._action_run_task("fba_inventory")

    def _do_fba_inventory(self):
        self.ensure_one()
        if not self.fba_warehouse_id:
            raise UserError(
                self.env._("Create the FBA warehouse of the account first.")
            )
        marketplace = (
            self.fba_inventory_marketplace_id
            or self.shop_ids.filtered("active")[:1].marketplace_id
        )
        if not marketplace:
            raise UserError(self.env._("The account has no active marketplaces."))
        items = list(
            self._get_client().iter_pages(
                "/fba/inventory/v1/summaries",
                {
                    "granularityType": "Marketplace",
                    "granularityId": marketplace.amazon_id,
                    "marketplaceIds": marketplace.amazon_id,
                    "details": "true",
                },
                lambda data: (data.get("payload") or {}).get("inventorySummaries", []),
                lambda data: (data.get("pagination") or {}).get("nextToken"),
                "nextToken",
                keep_params=True,
                operation="inventory.summaries",
            )
        )
        lines = self.env["amazon.inventory.line"]._import_summaries(
            self, marketplace, items
        )
        discrepancies = lines.filtered(lambda r: r.state == "discrepancy")
        return {
            "message": self.env._(
                "%(total)s SKUs read, %(diff)s with discrepancies.",
                total=len(items),
                diff=len(discrepancies),
            )
        }
