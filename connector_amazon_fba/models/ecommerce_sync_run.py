# Copyright 2026 Dixmit
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import fields, models


class AmazonSyncRun(models.Model):
    _inherit = "ecommerce.sync.run"

    task = fields.Selection(
        selection_add=[
            ("fba_inventory", "Sync inventory"),
            ("fba_returns", "Import returns"),
            ("fba_reimbursements", "Import reimbursements"),
            ("fba_inbound_advance", "Create FBA shipments"),
            ("fba_inbound_track", "Track FBA shipments"),
        ],
        ondelete={
            "fba_inventory": "cascade",
            "fba_returns": "cascade",
            "fba_reimbursements": "cascade",
            "fba_inbound_advance": "cascade",
            "fba_inbound_track": "cascade",
        },
    )
