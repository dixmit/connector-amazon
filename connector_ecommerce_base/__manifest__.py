# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

{
    "name": "E-commerce Connector Base",
    "summary": "Base models shared by the marketplace and webshop connectors: "
    "accounts, listings and synchronization runs",
    "version": "19.0.1.0.0",
    "license": "AGPL-3",
    "author": "Dixmit",
    "website": "https://github.com/dixmit/connector-amazon",
    "depends": [
        "stock",
        "sale_stock",
        "stock_account",
    ],
    "data": [
        "security/security.xml",
        "security/ir.model.access.csv",
        "views/ecommerce_account_views.xml",
        "views/ecommerce_shop_views.xml",
        "views/ecommerce_listing_views.xml",
        "views/ecommerce_sync_run_views.xml",
        "views/ecommerce_sync_log_views.xml",
        "views/sale_order_views.xml",
        "views/menus.xml",
    ],
    "installable": True,
}
