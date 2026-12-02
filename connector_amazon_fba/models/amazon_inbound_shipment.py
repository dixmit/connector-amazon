# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import logging

from odoo import api, fields, models
from odoo.exceptions import UserError

from odoo.addons.connector_amazon.models.amazon_client import (
    AmazonAPIError,
    AmazonError,
)

_logger = logging.getLogger(__name__)

BASE = "/inbound/fba/2024-03-20"
# Steps of the (asynchronous) creation of the shipment in Amazon. Each step
# starts one operation; the next step runs once Amazon reports it finished.
STEPS = [
    ("plan", "Create plan"),
    ("packing_generate", "Generate packing options"),
    ("packing_confirm", "Confirm packing option"),
    ("packing_info", "Set packing information"),
    ("placement_generate", "Generate placement options"),
    ("placement_confirm", "Confirm placement option"),
    ("finalize", "Read shipments"),
    ("done", "Done"),
]
# v0 ShipmentStatus -> state of the inbound
TRACKING_STATES = {
    "WORKING": "confirmed",
    "SHIPPED": "in_transit",
    "IN_TRANSIT": "in_transit",
    "DELIVERED": "in_transit",
    "CHECKED_IN": "receiving",
    "RECEIVING": "receiving",
    "CLOSED": "closed",
    "CANCELLED": "cancelled",
    "DELETED": "cancelled",
    "ERROR": "error",
}


class AmazonInboundShipment(models.Model):
    """Shipment to FBA created from an internal transfer.

    The transfer moves the stock from the own warehouse to a *transit*
    location. The stock stays there until Amazon closes the receipt: then the
    received quantity goes to the FBA location and the difference is written
    off, so differences between sent and received stay registered.
    """

    _name = "amazon.inbound.shipment"
    _description = "Amazon FBA Inbound Shipment"
    _inherit = "mail.thread"
    _check_company_auto = True
    _order = "id desc"

    picking_id = fields.Many2one(
        "stock.picking",
        string="Transfer",
        required=True,
        ondelete="restrict",
        check_company=True,
        copy=False,
        tracking=True,
    )
    account_id = fields.Many2one(
        "amazon.account", required=True, ondelete="restrict", tracking=True
    )
    company_id = fields.Many2one(
        related="picking_id.company_id", store=True, index=True
    )
    marketplace_id = fields.Many2one(
        "amazon.marketplace",
        required=True,
        help="Destination marketplace of the shipment.",
    )
    state = fields.Selection(
        [
            ("draft", "Draft"),
            ("processing", "Creating in Amazon"),
            ("confirmed", "Confirmed"),
            ("in_transit", "In transit"),
            ("receiving", "Receiving"),
            ("closed", "Closed"),
            ("cancelled", "Cancelled"),
            ("error", "Error"),
        ],
        default="draft",
        readonly=True,
        copy=False,
        tracking=True,
    )
    step = fields.Selection(STEPS, readonly=True, copy=False)
    operation_id = fields.Char(readonly=True, copy=False)
    inbound_plan_id = fields.Char(readonly=True, copy=False, index=True)
    packing_option_id = fields.Char(readonly=True, copy=False)
    packing_group_ids = fields.Char(readonly=True, copy=False)
    placement_option_id = fields.Char(readonly=True, copy=False)
    shipment_refs = fields.Char(readonly=True, copy=False)
    error_message = fields.Text(readonly=True, copy=False)
    label_owner = fields.Selection(
        [("SELLER", "Seller"), ("AMAZON", "Amazon")],
        default="SELLER",
        required=True,
    )
    prep_owner = fields.Selection(
        [("NONE", "None"), ("SELLER", "Seller"), ("AMAZON", "Amazon")],
        default="NONE",
        required=True,
    )
    content_source = fields.Selection(
        [
            ("MANUAL_PROCESS", "Provided later (Seller Central)"),
            ("BARCODE_2D", "2D barcode"),
            ("BOX_CONTENT_PROVIDED", "Contents provided (single box)"),
        ],
        default="MANUAL_PROCESS",
        required=True,
    )
    box_count = fields.Integer(default=1)
    box_length = fields.Float()
    box_width = fields.Float()
    box_height = fields.Float()
    box_weight = fields.Float(string="Box weight (kg)")
    line_ids = fields.One2many("amazon.inbound.shipment.line", "inbound_id")
    fba_shipment_ids = fields.One2many("amazon.inbound.shipment.fba", "inbound_id")
    receipt_picking_id = fields.Many2one("stock.picking", readonly=True, copy=False)

    @api.depends("picking_id", "inbound_plan_id")
    def _compute_display_name(self):
        for inbound in self:
            inbound.display_name = (
                f"{inbound.picking_id.name or ''} {inbound.inbound_plan_id or ''}"
            ).strip()

    # Lines -----------------------------------------------------------------
    def action_load_lines(self):
        """Create the lines from the transfer (one per product, quantity sent)."""
        for inbound in self:
            inbound._check_draft()
            inbound.line_ids.unlink()
            quantities = {}
            for move in inbound.picking_id.move_ids.filtered(
                lambda m: m.state != "cancel"
            ):
                quantities[move.product_id] = (
                    quantities.get(move.product_id, 0.0) + move.product_uom_qty
                )
            listings = self.env["amazon.listing"].search(
                [
                    ("account_id", "=", inbound.account_id.id),
                    ("marketplace_id", "=", inbound.marketplace_id.id),
                    ("product_id", "in", [p.id for p in quantities]),
                ]
            )
            lines = []
            for product, qty in quantities.items():
                # Prefer the FBA listing of the product
                candidates = listings.filtered(lambda r, p=product: r.product_id == p)
                listing = candidates.filtered("is_fba")[:1] or candidates[:1]
                if not listing:
                    raise UserError(
                        self.env._(
                            "Product %(product)s has no listing in %(marketplace)s.",
                            product=product.display_name,
                            marketplace=inbound.marketplace_id.name,
                        )
                    )
                lines.append(
                    (
                        0,
                        0,
                        {
                            "product_id": product.id,
                            "listing_id": listing.id,
                            "qty_sent": qty,
                        },
                    )
                )
            inbound.line_ids = lines

    def _check_draft(self):
        self.ensure_one()
        if self.state not in ("draft", "error"):
            raise UserError(self.env._("Only draft shipments can be changed."))

    # Creation in Amazon ---------------------------------------------------------
    def _check_ready(self):
        self.ensure_one()
        if not self.line_ids:
            raise UserError(self.env._("The shipment has no lines."))
        if self.picking_id.location_dest_id != self.account_id.fba_transit_location_id:
            raise UserError(
                self.env._(
                    "The destination of the transfer must be the transit location "
                    "of the Amazon account, so that the stock stays in transit "
                    "until Amazon receives it."
                )
            )
        if self.picking_id.state != "done":
            raise UserError(
                self.env._("Validate the transfer before creating the shipment.")
            )
        if self.content_source == "BOX_CONTENT_PROVIDED" and self.box_count != 1:
            raise UserError(
                self.env._(
                    "Contents can only be provided automatically for a single box."
                )
            )
        if not (self.box_length and self.box_width and self.box_height):
            raise UserError(self.env._("Fill the dimensions of the box."))
        if not self.box_weight:
            raise UserError(self.env._("Fill the weight of the box."))
        self._get_source_address()

    def _get_source_address(self):
        self.ensure_one()
        partner = (
            self.picking_id.picking_type_id.warehouse_id.partner_id
            or self.company_id.partner_id
        )
        address = {
            "name": partner.name,
            "addressLine1": partner.street,
            "city": partner.city,
            "countryCode": partner.country_id.code,
            "postalCode": partner.zip,
            "phoneNumber": partner.phone or self.company_id.phone,
        }
        missing = [key for key, value in address.items() if not value]
        if missing:
            raise UserError(
                self.env._(
                    "The address of %(partner)s is incomplete: %(missing)s.",
                    partner=partner.display_name,
                    missing=", ".join(missing),
                )
            )
        if partner.street2:
            address["addressLine2"] = partner.street2
        if partner.state_id:
            address["stateOrProvinceCode"] = partner.state_id.code
        return address

    def action_submit(self):
        """Start the creation of the shipment in Amazon."""
        for inbound in self:
            inbound._check_draft()
            inbound._check_ready()
            inbound.write(
                {
                    "state": "processing",
                    "step": "plan",
                    "error_message": False,
                    "operation_id": False,
                }
            )
        return self.account_id._schedule_task(
            "fba_inbound_advance", inbound_ids=self.ids
        )._action_open()

    def action_advance(self):
        self.mapped("account_id").ensure_one()
        return self.account_id._schedule_task(
            "fba_inbound_advance", inbound_ids=self.ids
        )._action_open()

    def action_cancel(self):
        for inbound in self:
            if inbound.state not in ("draft", "error"):
                raise UserError(
                    self.env._(
                        "Cancel the shipment in Seller Central. It cannot be "
                        "cancelled from here once it exists in Amazon."
                    )
                )
            inbound.state = "cancelled"

    def action_reset(self):
        self.filtered(lambda r: r.state in ("error", "cancelled")).write(
            {
                "state": "draft",
                "step": False,
                "operation_id": False,
                "inbound_plan_id": False,
                "error_message": False,
            }
        )

    def _advance(self, max_steps=10):
        """Run the steps until Amazon reports an operation still in progress."""
        self.ensure_one()
        client = self.account_id._get_client()
        for _index in range(max_steps):
            if self.state != "processing":
                return
            try:
                if self.operation_id and not self._operation_finished(client):
                    return
                getattr(self, f"_step_{self.step}")(client)
            except AmazonError as error:
                self._set_error(str(error))
                return

    def _set_error(self, message):
        self.write({"state": "error", "error_message": message})
        self.account_id._log("error", message, self)

    def _operation_finished(self, client):
        data = client.request(
            "GET",
            f"{BASE}/operations/{self.operation_id}",
            operation="inbound.operation_status",
        )
        status = data.get("operationStatus")
        if status == "IN_PROGRESS":
            return False
        if status == "FAILED":
            problems = "; ".join(
                f"{p.get('code')}: {p.get('message')}"
                for p in data.get("operationProblems", [])
            )
            raise AmazonAPIError(
                self.env._(
                    "Amazon failed the step %(step)s: %(problems)s",
                    step=self.step,
                    problems=problems,
                )
            )
        self.operation_id = False
        return True

    def _start(self, client, method, path, body=None, next_step=None):
        data = client.request(
            method, f"{BASE}{path}", json=body or {}, operation="inbound.create_plan"
        )
        self.write({"operation_id": data.get("operationId"), "step": next_step})
        return data

    def _item_inputs(self):
        return [
            {
                "msku": line.listing_id.seller_sku,
                "quantity": int(line.qty_sent),
                "labelOwner": self.label_owner,
                "prepOwner": self.prep_owner,
            }
            for line in self.line_ids
        ]

    def _step_plan(self, client):
        data = self._start(
            client,
            "POST",
            "/inboundPlans",
            {
                "name": (self.picking_id.name or "")[:40],
                "destinationMarketplaces": [self.marketplace_id.amazon_id],
                "sourceAddress": self._get_source_address(),
                "items": self._item_inputs(),
            },
            next_step="packing_generate",
        )
        self.inbound_plan_id = data.get("inboundPlanId")

    def _step_packing_generate(self, client):
        self._start(
            client,
            "POST",
            f"/inboundPlans/{self.inbound_plan_id}/packingOptions",
            next_step="packing_confirm",
        )

    def _step_packing_confirm(self, client):
        data = client.request(
            "GET",
            f"{BASE}/inboundPlans/{self.inbound_plan_id}/packingOptions",
            params={"pageSize": 20},
            operation="inbound.get_shipment",
        )
        options = data.get("packingOptions") or []
        offered = [o for o in options if o.get("status") in ("OFFERED", "ACCEPTED")]
        if not offered:
            raise AmazonAPIError(self.env._("Amazon offered no packing options."))
        option = offered[0]
        self.write(
            {
                "packing_option_id": option["packingOptionId"],
                "packing_group_ids": ",".join(option.get("packingGroups", [])),
            }
        )
        self._start(
            client,
            "POST",
            f"/inboundPlans/{self.inbound_plan_id}/packingOptions/"
            f"{option['packingOptionId']}/confirmation",
            next_step="packing_info",
        )

    def _box_input(self):
        box = {
            "contentInformationSource": self.content_source,
            "dimensions": {
                "length": self.box_length,
                "width": self.box_width,
                "height": self.box_height,
                "unitOfMeasurement": "CM",
            },
            "weight": {"unit": "KG", "value": self.box_weight},
            "quantity": self.box_count,
        }
        if self.content_source == "BOX_CONTENT_PROVIDED":
            box["items"] = self._item_inputs()
        return box

    def _step_packing_info(self, client):
        groups = [g for g in (self.packing_group_ids or "").split(",") if g]
        if len(groups) != 1:
            raise AmazonAPIError(
                self.env._(
                    "Amazon split the products in %s packing groups. Complete the "
                    "packing in Seller Central: only one group is supported.",
                    len(groups),
                )
            )
        self._start(
            client,
            "POST",
            f"/inboundPlans/{self.inbound_plan_id}/packingInformation",
            {
                "packageGroupings": [
                    {"packingGroupId": groups[0], "boxes": [self._box_input()]}
                ]
            },
            next_step="placement_generate",
        )

    def _step_placement_generate(self, client):
        self._start(
            client,
            "POST",
            f"/inboundPlans/{self.inbound_plan_id}/placementOptions",
            next_step="placement_confirm",
        )

    def _step_placement_confirm(self, client):
        data = client.request(
            "GET",
            f"{BASE}/inboundPlans/{self.inbound_plan_id}/placementOptions",
            params={"pageSize": 20},
            operation="inbound.get_shipment",
        )
        offered = [
            o
            for o in data.get("placementOptions", [])
            if o.get("status") in ("OFFERED", "ACCEPTED")
        ]
        if not offered:
            raise AmazonAPIError(self.env._("Amazon offered no placement options."))
        option = offered[0]
        self.write(
            {
                "placement_option_id": option["placementOptionId"],
                "shipment_refs": ",".join(option.get("shipmentIds", [])),
            }
        )
        self._start(
            client,
            "POST",
            f"/inboundPlans/{self.inbound_plan_id}/placementOptions/"
            f"{option['placementOptionId']}/confirmation",
            next_step="finalize",
        )

    def _step_finalize(self, client):
        fba_model = self.env["amazon.inbound.shipment.fba"]
        for shipment_id in (self.shipment_refs or "").split(","):
            if not shipment_id:
                continue
            data = client.request(
                "GET",
                f"{BASE}/inboundPlans/{self.inbound_plan_id}/shipments/{shipment_id}",
                operation="inbound.get_shipment",
            )
            values = {
                "inbound_id": self.id,
                "amazon_shipment_id": shipment_id,
                "confirmation_id": data.get("shipmentConfirmationId"),
                "status": data.get("status"),
            }
            existing = self.fba_shipment_ids.filtered(
                lambda r, sid=shipment_id: r.amazon_shipment_id == sid
            )
            if existing:
                existing.write(values)
            else:
                fba_model.create(values)
        self.write({"state": "confirmed", "step": "done"})

    # Tracking and receipt --------------------------------------------------------
    @api.model
    def _tracked(self):
        return self.search([("state", "in", ("confirmed", "in_transit", "receiving"))])

    def _track(self):
        """Read the status and quantities of the Amazon shipments."""
        self.ensure_one()
        client = self.account_id._get_client()
        statuses = []
        shipped, received = {}, {}
        for fba in self.fba_shipment_ids:
            ref = fba.confirmation_id or fba.amazon_shipment_id
            data = client.request(
                "GET",
                "/fba/inbound/v0/shipments",
                params={
                    "QueryType": "SHIPMENT",
                    "ShipmentIdList": ref,
                    "MarketplaceId": self.marketplace_id.amazon_id,
                },
                operation="inbound.v0",
            )
            info = (data.get("payload", {}).get("ShipmentData") or [{}])[0]
            fba.status = info.get("ShipmentStatus") or fba.status
            statuses.append(fba.status)
            if fba.status in ("CHECKED_IN", "RECEIVING", "CLOSED", "DELIVERED"):
                items = client.request(
                    "GET",
                    f"/fba/inbound/v0/shipments/{ref}/items",
                    operation="inbound.v0",
                )
                for item in items.get("payload", {}).get("ItemData", []):
                    sku = item.get("SellerSKU")
                    shipped[sku] = shipped.get(sku, 0) + item.get("QuantityShipped", 0)
                    received[sku] = received.get(sku, 0) + item.get(
                        "QuantityReceived", 0
                    )
        for line in self.line_ids:
            sku = line.listing_id.seller_sku
            if sku in received:
                line.write(
                    {"qty_shipped": shipped.get(sku, 0), "qty_received": received[sku]}
                )
        self._update_state(statuses)

    def _update_state(self, statuses):
        states = {TRACKING_STATES.get(s, "confirmed") for s in statuses if s}
        if not states:
            return
        if states == {"cancelled"}:
            self.state = "cancelled"
        elif states <= {"closed", "cancelled"}:
            self.state = "closed"
            self.action_register_receipt()
        elif "receiving" in states or "closed" in states:
            self.state = "receiving"
        elif "in_transit" in states:
            self.state = "in_transit"

    def action_register_receipt(self):
        """Move the received stock to FBA and write off the difference."""
        for inbound in self:
            if inbound.receipt_picking_id:
                continue
            inbound._create_receipt()

    def _create_receipt(self):
        self.ensure_one()
        transit = self.picking_id.location_dest_id
        fba_location = self.account_id.fba_location_id
        if not fba_location:
            raise UserError(self.env._("The account has no FBA warehouse."))
        moves = []
        for line in self.line_ids:
            received = min(line.qty_received, line.qty_sent)
            lost = line.qty_sent - received
            for qty, destination in (
                (received, fba_location),
                (
                    lost,
                    line.product_id.with_company(
                        self.company_id
                    ).property_stock_inventory,
                ),
            ):
                if qty > 0:
                    moves.append(
                        (
                            0,
                            0,
                            {
                                "product_id": line.product_id.id,
                                "product_uom_qty": qty,
                                "product_uom": line.product_id.uom_id.id,
                                "location_id": transit.id,
                                "location_dest_id": destination.id,
                                "company_id": self.company_id.id,
                            },
                        )
                    )
        if not moves:
            return
        picking = self.env["stock.picking"].create(
            {
                "picking_type_id": self.account_id.fba_warehouse_id.int_type_id.id,
                "location_id": transit.id,
                "location_dest_id": fba_location.id,
                "origin": self.picking_id.name,
                "company_id": self.company_id.id,
                "move_ids": moves,
            }
        )
        picking.action_confirm()
        picking.action_assign()
        for move in picking.move_ids:
            move.quantity = move.product_uom_qty
            move.picked = True
        picking.with_context(skip_backorder=True, skip_sms=True)._action_done()
        self.receipt_picking_id = picking
