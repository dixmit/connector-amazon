# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

{
    "name": "Amazon FBA Connector",
    "summary": "Fulfillment by Amazon (FBA): warehouse, inbound shipments, "
    "inventory, returns and reimbursements",
    "version": "19.0.1.0.0",
    "license": "AGPL-3",
    "author": "Dixmit",
    "website": "https://github.com/dixmit/connector-amazon",
    "depends": ["connector_amazon"],
    "data": [
        "security/security.xml",
        "security/ir.model.access.csv",
        "data/ir_cron.xml",
        "views/ecommerce_account_views.xml",
        "views/ecommerce_listing_views.xml",
        "views/amazon_inbound_shipment_views.xml",
        "views/amazon_inventory_views.xml",
        "views/amazon_return_views.xml",
        "views/stock_picking_views.xml",
        "views/menus.xml",
    ],
    "installable": True,
}
