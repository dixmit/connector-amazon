# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo.tests import new_test_user

from .common import AmazonCommon, FakeResponse

TOKEN = FakeResponse(200, {"access_token": "AT", "expires_in": 3600})


def money(amount):
    return {"amount": str(amount), "currencyCode": "EUR"}


def make_order(
    order_id="111-1",
    status="UNSHIPPED",
    sku="SKU1",
    qty=2,
    gross=None,
    item_tax=None,
    shipping=None,
    shipping_tax=0.0,
    discount=None,
    **extra,
):
    """Order as returned by Orders v2026-01-01.

    ``gross`` is the tax-included price per unit and ``shipping`` the
    tax-included delivery charges; ``discount`` is tax-exclusive.
    """
    item = {
        "orderItemId": "1",
        "quantityOrdered": qty,
        "product": {
            "sellerSku": sku,
            "title": "Widget",
            "price": {"unitPrice": money(gross or 9.99)},
        },
    }
    if gross is not None:
        # tax shown separately: ITEM and SHIPPING are tax-exclusive
        net = round(gross * qty - (item_tax or 0.0), 2)
        breakdowns = [{"type": "ITEM", "subtotal": money(net)}]
        details = []
        if item_tax is not None:
            details.append({"subtype": "ITEM", "value": money(item_tax)})
        if shipping:
            breakdowns.append(
                {"type": "SHIPPING", "subtotal": money(shipping - shipping_tax)}
            )
            details.append({"subtype": "SHIPPING", "value": money(shipping_tax)})
        if discount:
            breakdowns.append(
                {
                    "type": "DISCOUNT",
                    "subtotal": money(-discount),
                    "detailedBreakdowns": [],
                }
            )
        if details:
            breakdowns.append(
                {
                    "type": "TAX",
                    "subtotal": money(
                        sum(float(d["value"]["amount"]) for d in details)
                    ),
                    "detailedBreakdowns": details,
                }
            )
        item["proceeds"] = {"breakdowns": breakdowns}
    return {
        "orderId": order_id,
        "createdTime": "2026-11-20T10:00:00Z",
        "lastUpdatedTime": "2026-11-20T11:00:00Z",
        "salesChannel": {"marketplaceId": "A1RKKUPIHCS9HS"},
        "fulfillment": {"fulfillmentStatus": status, "fulfilledBy": "AMAZON"},
        "orderItems": [item],
        **extra,
    }


def buyer_data(name="Ana Lopez", vat=None, country="ES", zip_code="08001"):
    data = {
        "buyer": {"buyerName": name},
        "recipient": {
            "deliveryAddress": {
                "name": name,
                "addressLine1": "Calle Mayor 1",
                "city": "Barcelona",
                "postalCode": zip_code,
                "countryCode": country,
            }
        },
    }
    if vat:
        data["tax"] = {
            "taxRegistrations": [
                {
                    "entityType": "BUYER",
                    "taxRegistrationType": "VAT",
                    "taxRegistrationNumber": vat,
                }
            ]
        }
    return data


def page(*orders, next_token=None):
    body = {"orders": list(orders)}
    if next_token:
        body["pagination"] = {"nextToken": next_token}
    return FakeResponse(200, body)


class OrderCommon(AmazonCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.es = env.ref("connector_amazon.amazon_marketplace_es")
        cls.account.write({"state": "connected"})
        env["amazon.account.marketplace"].create(
            {"account_id": cls.account.id, "marketplace_id": cls.es.id}
        )
        company = cls.account.company_id
        company.country_id = env.ref("base.es")
        company.account_fiscal_country_id = env.ref("base.es")
        group = env["account.tax.group"].create(
            {"name": "VAT test", "company_id": company.id}
        )
        cls.tax21 = env["account.tax"].create(
            {
                "name": "IVA 21% test",
                "amount": 21,
                "amount_type": "percent",
                "type_tax_use": "sale",
                "tax_group_id": group.id,
                "company_id": company.id,
            }
        )
        cls.tax19 = env["account.tax"].create(
            {
                "name": "MwSt 19% test",
                "amount": 19,
                "amount_type": "percent",
                "type_tax_use": "sale",
                "tax_group_id": group.id,
                "company_id": company.id,
            }
        )
        cls.fp_de = env["account.fiscal.position"].create(
            {
                "name": "Germany test",
                "company_id": company.id,
                "auto_apply": True,
                "country_id": env.ref("base.de").id,
            }
        )
        # Odoo 19: the destination tax declares the taxes it replaces
        cls.tax19.write(
            {
                "original_tax_ids": [(6, 0, cls.tax21.ids)],
                "fiscal_position_ids": [(6, 0, cls.fp_de.ids)],
            }
        )
        cls.product = env["product.product"].create(
            {
                "name": "Widget",
                "default_code": "SKU1",
                "is_storable": True,
                "taxes_id": [(6, 0, cls.tax21.ids)],
            }
        )
        cls.listing = env["amazon.listing"].create(
            {
                "account_id": cls.account.id,
                "marketplace_id": cls.es.id,
                "seller_sku": "SKU1",
                "product_id": cls.product.id,
            }
        )

    def _import(self, *pages):
        has_token = bool(self.account.sudo().access_token)
        self.http = self._patch_http([*([] if has_token else [TOKEN]), *pages])
        return self.account._schedule_task("orders")

    def _sale(self, order_id="111-1"):
        return self.env["sale.order"].search([("amazon_order_id", "=", order_id)])


class TestOrder(OrderCommon):
    def test_import_creates_standard_sale_order(self):
        order = make_order(gross=12.10, item_tax=4.20, **buyer_data())
        self._import(page(order, next_token="T"), page(make_order("111-2")))
        run = self.account.run_ids[:1]
        self.assertEqual(run.state, "done", run.message)
        # pagination: second call carries the token and the filters
        second = self.http.call_args_list[-1].kwargs["params"]
        self.assertEqual(second["paginationToken"], "T")
        first = self.http.call_args_list[1].kwargs["params"]
        for data in ("BUYER", "RECIPIENT", "TAX", "PROCEEDS"):
            self.assertIn(data, first["includedData"])
        sale = self._sale()
        self.assertEqual(sale.state, "sale")
        self.assertEqual(sale.partner_id.name, "Ana Lopez")
        self.assertEqual(sale.partner_id.country_id.code, "ES")
        # taxes computed by Odoo and prices converted to the net base
        self.assertEqual(sale.order_line.tax_ids, self.tax21)
        self.assertEqual(sale.order_line.price_unit, 10.0)
        self.assertEqual(sale.amount_tax, 4.2)
        self.assertEqual(sale.amount_total, 24.2)
        self.assertFalse(sale.invoice_ids)
        self.assertFalse(self.account.run_ids.log_ids)

    def test_fiscal_position_of_the_destination_country(self):
        order = make_order(gross=11.90, item_tax=3.80, **buyer_data(country="DE"))
        self._import(page(order))
        sale = self._sale()
        self.assertEqual(sale.fiscal_position_id, self.fp_de)
        self.assertEqual(sale.order_line.tax_ids, self.tax19)
        self.assertEqual(sale.order_line.price_unit, 10.0)
        self.assertEqual(sale.amount_total, 23.8)

    def test_vat_number_reuses_partner_and_prefixes_country(self):
        first = make_order("111-1", **buyer_data("Acme SL", vat="B12345674"))
        second = make_order("111-2", **buyer_data("Other name", vat="ESB12345674"))
        self._import(page(first, second))
        partner = self._sale("111-1").partner_id
        self.assertEqual(partner, self._sale("111-2").partner_id)
        self.assertEqual(partner.vat, "ESB12345674")
        self.assertEqual(partner.company_type, "company")

    def test_invalid_vat_is_not_saved_but_order_is_imported(self):
        if "base_vat" not in self.env["ir.module.module"]._installed():
            self.skipTest("VAT numbers are only validated with base_vat")
        order = make_order(**buyer_data("Bad VAT SL", vat="ESX0000000"))
        self._import(page(order))
        sale = self._sale()
        self.assertTrue(sale)
        self.assertEqual(sale.partner_id.name, "Bad VAT SL")
        self.assertFalse(sale.partner_id.vat)

    def test_delivery_address_is_a_child_of_the_buyer(self):
        data = buyer_data("Ana Lopez")
        data["recipient"]["deliveryAddress"]["name"] = "Pedro Lopez"
        self._import(page(make_order(**data)))
        sale = self._sale()
        self.assertEqual(sale.partner_id.name, "Ana Lopez")
        self.assertEqual(sale.partner_shipping_id.name, "Pedro Lopez")
        self.assertEqual(sale.partner_shipping_id.parent_id, sale.partner_id)
        self.assertEqual(sale.partner_shipping_id.type, "delivery")
        # the same buyer and address are reused
        self._import(page(make_order("111-2", **data)))
        self.assertEqual(
            self._sale("111-2").partner_shipping_id, sale.partner_shipping_id
        )

    def test_shipping_and_discount_lines(self):
        order = make_order(
            gross=12.10,
            item_tax=4.20,
            shipping=6.05,
            shipping_tax=1.05,
            discount=2.0,
            **buyer_data(),
        )
        self.account.shipping_product_id = self.env["product.product"].create(
            {
                "name": "Delivery",
                "type": "service",
                "taxes_id": [(6, 0, self.tax21.ids)],
            }
        )
        self._import(page(order))
        sale = self._sale()
        item, shipping = sale.order_line
        self.assertEqual(shipping.product_id, self.account.shipping_product_id)
        self.assertEqual(shipping.product_id.type, "service")
        self.assertEqual(shipping.price_unit, 5.0)
        self.assertEqual(item.price_unit, 10.0)
        self.assertEqual(round(item.discount, 2), 10.0)  # 2.00 of 20.00
        self.assertEqual(sale.amount_untaxed, 18 + 5)
        self.assertEqual(sale.amount_tax, round(23 * 0.21, 2))

    def test_amazon_orders_are_never_to_invoice(self):
        self._import(page(make_order(**buyer_data())))
        sale = self._sale()
        self.assertEqual(sale.invoice_status, "no")
        self.product.invoice_policy = "order"
        sale.order_line._compute_invoice_status()
        self.assertEqual(sale.order_line.invoice_status, "no")
        self.assertEqual(sale.invoice_status, "no")

    def test_salesperson_and_team_of_the_account(self):
        team = self.env["crm.team"].create({"name": "Amazon test"})
        self.account.write({"user_id": self.env.user.id, "team_id": team.id})
        self._import(page(make_order()))
        sale = self._sale()
        self.assertEqual(sale.user_id, self.env.user)
        self.assertEqual(sale.team_id, team)

    def test_marketplace_without_tax_included_keeps_net_price(self):
        self.es.tax_included = False
        self._import(page(make_order(gross=10.0, **buyer_data())))
        sale = self._sale()
        self.assertEqual(sale.order_line.price_unit, 10.0)
        self.assertEqual(sale.amount_untaxed, 20.0)

    def test_without_buyer_data_the_generic_customer_is_used(self):
        self._import(page(make_order()))
        self.assertEqual(self._sale().partner_id.name, "Amazon Spain")

    def test_total_mismatch_is_reported(self):
        # Amazon charged 3.00 of tax but Odoo computes 4.20
        order = make_order(gross=12.10, item_tax=3.0, **buyer_data())
        self._import(page(order))
        sale = self._sale()
        self.assertEqual(sale.state, "sale")
        logs = self.account.run_ids.log_ids
        self.assertEqual(len(logs), 1)
        self.assertIn("does not match Amazon", logs.message)
        self.assertIn("does not match Amazon", sale.message_ids[:1].body)

    def test_reimport_does_not_duplicate_and_status_changes(self):
        self._import(page(make_order()))
        self._import(page(make_order()))  # identical
        self.assertEqual(len(self._sale()), 1)
        self.assertEqual(
            self.env["amazon.payload"].search_count([("external_id", "=", "111-1")]), 1
        )
        # shipped: the core does not move the stock, the fulfillment modules do
        self._import(page(make_order(status="SHIPPED")))
        sale = self._sale()
        self.assertEqual(len(sale), 1)
        self.assertEqual(sale.state, "sale")
        self.assertNotEqual(sale.picking_ids.state, "done")

    def test_pending_orders_wait_and_cancelled_are_cancelled(self):
        self._import(page(make_order(status="PENDING")))
        self.assertFalse(self._sale())
        self._import(page(make_order(status="UNSHIPPED")))
        sale = self._sale()
        self.assertEqual(sale.state, "sale")
        self._import(page(make_order(status="CANCELLED")))
        self.assertEqual(sale.state, "cancel")

    def test_unmapped_sku_fails_then_retries(self):
        self.listing.product_id = False
        self._import(page(make_order()))
        payload = self.env["amazon.payload"].search([("external_id", "=", "111-1")])
        self.assertEqual(payload.state, "error")
        self.listing.product_id = self.product
        payload.action_retry()
        self.assertEqual(payload.state, "processed")
        self.assertTrue(self._sale())

    def test_watermark_moves_when_complete(self):
        self._import(page())
        line = self.account.marketplace_ids
        self.assertTrue(line.last_order_update)

    def test_throttle_keeps_orders_and_watermark(self):
        self._patch_http(
            [TOKEN, page(make_order(), next_token="T")] + [FakeResponse(429, {})] * 6
        )
        run = self.account._schedule_task("orders")
        self.assertEqual(run.state, "done")
        self.assertFalse(self.account.marketplace_ids.last_order_update)
        self.assertTrue(self._sale())

    def test_operator_runs_the_import(self):
        operator = new_test_user(
            self.env,
            login="amazon_order_operator",
            groups="connector_amazon.res_groups_group_user",
        )
        order = make_order(
            gross=12.10,
            item_tax=4.20,
            shipping=6.05,
            shipping_tax=1.05,
            **buyer_data(),
        )
        self.http = self._patch_http([TOKEN, page(order)])
        account = self.account.with_user(operator)
        run = account._schedule_task("orders")
        self.assertEqual(run.state, "done", run.message)
        self.assertEqual(self._sale().state, "sale")
        self.assertTrue(account.marketplace_ids.last_order_update)
        self.assertIn("shipping", self._sale().order_line.mapped("amazon_line_type"))
        self.assertTrue(self.account.shipping_product_id)
