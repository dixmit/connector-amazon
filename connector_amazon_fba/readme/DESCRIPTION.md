Fulfillment by Amazon (FBA) for `connector_amazon`.

Features:

- One FBA warehouse per Amazon account. Only the orders fulfilled by Amazon are
  imported, and the stock leaves the FBA location when Amazon ships them.
- Inbound shipments to FBA (Fulfillment Inbound v2024-03-20), from an Odoo
  internal transfer, with the received quantities and differences.
- Returns and reimbursements with their stock effect.
- FBA stock compared with Odoo, with a controlled adjustment.

Sellers that fulfill the orders themselves (FBM) do not need this module: they
use the base module and a module that handles the delivery of the orders.
