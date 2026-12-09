Synchronizes Odoo with Amazon Seller Central using the Selling Partner API
(SP-API) with a private application authorized by the seller itself
(self-authorization, LWA only).

This is the core module, independent of the fulfillment channel. Install
`connector_amazon_fba` for Fulfillment by Amazon. Other channels (for example
FBM, Fulfillment by Merchant) can be added by their own modules extending the
hooks of this one.

Features:

- Seller accounts (multi-account, multi-marketplace and multi-company).
- Catalog: listings imported from Amazon, mapped to products by SKU or EAN,
  and a minimal push of prices to Amazon.
- Customer orders as standard sale orders. The customer (name, address and VAT
  number) comes from Amazon; the fiscal position and the taxes are computed by
  Odoo and compared with the ones of Amazon. No invoice is created.
- Settlements: one accounting entry per settlement and reconciliation of the
  deposit with the bank statement.
- Invoices issued by Amazon in the name of the seller.

It is a channel of `connector_ecommerce_base`: accounts, shops (one per marketplace),
listings, runs and logs are the shared `ecommerce.*` models, extended with the
Amazon fields (the account has `channel = amazon`). The business logic is separated from how and when it
runs: every task is a `_do_amazon_<task>` method of the account, launched
through a single dispatch hook (`ecommerce.sync.run._dispatch`, and
`amazon.payload._dispatch_process` for the received data), so another module
can delegate them to queue jobs. The module does not depend on `queue_job`,
the OCA connector or the EDI framework.

Extension points for the fulfillment modules:

- `ecommerce.account._get_order_search_params()`: extra filters of the orders
  search (for example `fulfilledBy`).
- `ecommerce.account._get_order_warehouse()`: warehouse of the imported orders.
- `sale.order._amazon_deliver()`: called when Amazon reports the order as
  shipped.
- `ecommerce.account._cron_run_tasks("amazon", tasks)`: tasks run by the crons.
- `amazon.payload._process_<payload_type>()` and
  `amazon.report.request._payload_type()`: processing of new reports.
