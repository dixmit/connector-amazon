# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

{
    "name": "WooCommerce Connector (E-commerce)",
    "summary": "Synchronize Odoo with WooCommerce: products, orders and prices",
    "version": "19.0.1.0.0",
    "license": "AGPL-3",
    "author": "Dixmit",
    "website": "https://github.com/dixmit/connector-amazon",
    "depends": ["connector_ecommerce_base"],
    "external_dependencies": {"python": ["requests"]},
    "data": [
        "data/ir_cron.xml",
        "views/ecommerce_account_views.xml",
        "views/ecommerce_listing_views.xml",
    ],
    "installable": True,
}
