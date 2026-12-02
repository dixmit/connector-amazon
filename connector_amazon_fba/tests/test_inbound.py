# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo.exceptions import UserError

from odoo.addons.connector_amazon.tests.common import AmazonCommon, FakeResponse

TOKEN = FakeResponse(200, {"access_token": "AT", "expires_in": 3600})
OK_OP = FakeResponse(200, {"operationStatus": "SUCCESS", "operationProblems": []})
BUSY_OP = FakeResponse(200, {"operationStatus": "IN_PROGRESS", "operationProblems": []})


def op(operation_id="OP"):
    return FakeResponse(202, {"operationId": operation_id})


class TestInbound(AmazonCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.es = env.ref("connector_amazon.amazon_marketplace_es")
        cls.account.write({"state": "connected", "seller_id": "S"})
        env["amazon.account.marketplace"].create(
            {"account_id": cls.account.id, "marketplace_id": cls.es.id}
        )
        cls.account.action_create_fba_warehouse()
        company = cls.account.company_id
        company.partner_id.write(
            {
                "street": "Main 1",
                "city": "Madrid",
                "zip": "28001",
                "country_id": env.ref("base.es").id,
                "phone": "+34600000000",
            }
        )
        cls.transit = company.internal_transit_location_id
        cls.own_wh = env["stock.warehouse"].search(
            [
                ("company_id", "=", company.id),
                ("id", "!=", cls.account.fba_warehouse_id.id),
            ],
            limit=1,
        )
        cls.product = env["product.product"].create(
            {"name": "Widget", "default_code": "SKU1", "is_storable": True}
        )
        env["stock.quant"]._update_available_quantity(
            cls.product, cls.own_wh.lot_stock_id, 10
        )
        env["amazon.listing"].create(
            {
                "account_id": cls.account.id,
                "marketplace_id": cls.es.id,
                "seller_sku": "SKU1",
                "fulfillment_channel": "AMAZON_EU",
                "product_id": cls.product.id,
            }
        )
        picking = env["stock.picking"].create(
            {
                "picking_type_id": cls.own_wh.int_type_id.id,
                "location_id": cls.own_wh.lot_stock_id.id,
                "location_dest_id": cls.transit.id,
                "move_ids": [
                    (
                        0,
                        0,
                        {
                            "product_id": cls.product.id,
                            "product_uom_qty": 10,
                            "product_uom": cls.product.uom_id.id,
                            "location_id": cls.own_wh.lot_stock_id.id,
                            "location_dest_id": cls.transit.id,
                        },
                    )
                ],
            }
        )
        picking.action_confirm()
        picking.action_assign()
        picking.move_ids.quantity = 10
        picking.move_ids.picked = True
        picking._action_done()
        cls.picking = picking

    def _new_inbound(self):
        inbound = self.env["amazon.inbound.shipment"].create(
            {
                "picking_id": self.picking.id,
                "account_id": self.account.id,
                "marketplace_id": self.es.id,
                "box_length": 30,
                "box_width": 20,
                "box_height": 10,
                "box_weight": 5,
            }
        )
        inbound.action_load_lines()
        return inbound

    def _qty(self, location):
        return self.env["stock.quant"]._get_available_quantity(self.product, location)

    def test_lines_from_picking_and_validations(self):
        inbound = self._new_inbound()
        self.assertEqual(inbound.line_ids.qty_sent, 10)
        inbound.box_weight = 0
        with self.assertRaises(UserError):
            inbound.action_submit()

    def test_full_flow(self):
        inbound = self._new_inbound()
        responses = [
            TOKEN,
            # create plan
            FakeResponse(202, {"inboundPlanId": "PLAN", "operationId": "OP1"}),
            OK_OP,
            op("OP2"),  # generate packing
            OK_OP,
            FakeResponse(
                200,
                {
                    "packingOptions": [
                        {
                            "packingOptionId": "PO",
                            "status": "OFFERED",
                            "packingGroups": ["PG"],
                        }
                    ]
                },
            ),
            op("OP3"),  # confirm packing
            OK_OP,
            op("OP4"),  # packing info
            OK_OP,
            op("OP5"),  # generate placement
            OK_OP,
            FakeResponse(
                200,
                {
                    "placementOptions": [
                        {
                            "placementOptionId": "PL",
                            "status": "OFFERED",
                            "shipmentIds": ["SH1"],
                        }
                    ]
                },
            ),
            op("OP6"),  # confirm placement
            OK_OP,
            FakeResponse(200, {"shipmentConfirmationId": "FBA1", "status": "WORKING"}),
        ]
        http = self._patch_http(responses)
        inbound.action_submit()
        self.assertEqual(inbound.state, "confirmed", inbound.error_message)
        self.assertEqual(inbound.fba_shipment_ids.confirmation_id, "FBA1")
        calls = [c for c in http.call_args_list if c.args[0] == "POST"]
        plan_body = calls[1].kwargs["json"]
        self.assertEqual(plan_body["items"][0]["msku"], "SKU1")
        self.assertEqual(plan_body["destinationMarketplaces"], [self.es.amazon_id])
        packing_body = next(
            c.kwargs["json"] for c in calls if c.args[1].endswith("packingInformation")
        )
        self.assertEqual(
            packing_body["packageGroupings"][0]["boxes"][0]["weight"],
            {"unit": "KG", "value": 5},
        )

    def test_operation_in_progress_stops_and_resumes(self):
        inbound = self._new_inbound()
        self._patch_http(
            [
                TOKEN,
                FakeResponse(202, {"inboundPlanId": "PLAN", "operationId": "OP1"}),
                BUSY_OP,
            ]
        )
        inbound.action_submit()
        self.assertEqual(inbound.state, "processing")
        self.assertEqual(inbound.step, "packing_generate")
        self._patch_http([OK_OP, op("OP2"), BUSY_OP])
        inbound.action_advance()
        self.assertEqual(inbound.step, "packing_confirm")

    def test_failed_operation_goes_to_error(self):
        inbound = self._new_inbound()
        self._patch_http(
            [
                TOKEN,
                FakeResponse(202, {"inboundPlanId": "PLAN", "operationId": "OP1"}),
                FakeResponse(
                    200,
                    {
                        "operationStatus": "FAILED",
                        "operationProblems": [
                            {"code": "X", "message": "bad item", "severity": "ERROR"}
                        ],
                    },
                ),
            ]
        )
        inbound.action_submit()
        self.assertEqual(inbound.state, "error")
        self.assertIn("bad item", inbound.error_message)

    def test_tracking_receipt_and_differences(self):
        inbound = self._new_inbound()
        inbound.write({"state": "confirmed", "step": "done"})
        self.env["amazon.inbound.shipment.fba"].create(
            {
                "inbound_id": inbound.id,
                "amazon_shipment_id": "SH1",
                "confirmation_id": "FBA1",
            }
        )
        self.assertEqual(self._qty(self.transit), 10)
        # in transit: nothing moves yet
        self._patch_http(
            [
                TOKEN,
                FakeResponse(
                    200,
                    {"payload": {"ShipmentData": [{"ShipmentStatus": "IN_TRANSIT"}]}},
                ),
            ]
        )
        self.account._schedule_task("fba_inbound_track")
        self.assertEqual(inbound.state, "in_transit")
        self.assertEqual(self._qty(self.transit), 10)
        # closed with 2 units missing
        self._patch_http(
            [
                FakeResponse(
                    200, {"payload": {"ShipmentData": [{"ShipmentStatus": "CLOSED"}]}}
                ),
                FakeResponse(
                    200,
                    {
                        "payload": {
                            "ItemData": [
                                {
                                    "SellerSKU": "SKU1",
                                    "QuantityShipped": 10,
                                    "QuantityReceived": 8,
                                }
                            ]
                        }
                    },
                ),
            ]
        )
        self.account._schedule_task("fba_inbound_track")
        self.assertEqual(inbound.state, "closed")
        self.assertEqual(inbound.line_ids.qty_received, 8)
        self.assertEqual(inbound.line_ids.qty_diff, 2)
        self.assertTrue(inbound.receipt_picking_id)
        self.assertEqual(self._qty(self.account.fba_location_id), 8)
        self.assertEqual(self._qty(self.transit), 0)
        # registering again does not duplicate the moves
        inbound.action_register_receipt()
        self.assertEqual(self._qty(self.account.fba_location_id), 8)
