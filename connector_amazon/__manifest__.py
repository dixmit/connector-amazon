# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

{
    "name": "Amazon Connector",
    "summary": "Synchronize Odoo with Amazon Seller Central using the SP-API",
    "version": "19.0.1.0.0",
    "license": "AGPL-3",
    "author": "Dixmit",
    "website": "https://github.com/dixmit/connector-amazon",
    "depends": [
        "stock",
        "sale_stock",
        "stock_account",
    ],
    "external_dependencies": {"python": ["requests"]},
    "data": [
        "security/security.xml",
        "security/ir.model.access.csv",
        "data/amazon_marketplace_data.xml",
        "data/ir_cron.xml",
        "views/amazon_account_views.xml",
        "views/amazon_marketplace_views.xml",
        "views/amazon_payload_views.xml",
        "views/amazon_listing_views.xml",
        "views/amazon_report_request_views.xml",
        "views/amazon_order_views.xml",
        "views/amazon_settlement_views.xml",
        "views/amazon_sync_run_views.xml",
        "views/amazon_sync_log_views.xml",
        "views/menus.xml",
    ],
    "installable": True,
}
