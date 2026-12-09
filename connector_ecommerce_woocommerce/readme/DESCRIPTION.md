Synchronizes Odoo with a WooCommerce store using its REST API (v3), as a
channel of `connector_ecommerce_base`. It does not depend on `queue_job`, the OCA
connector or the EDI framework.

Features:

- Accounts with the URL and the REST API keys of the store (HTTPS is needed).
  One shop is created for the store.
- Listings: the products (and the variations of the variable products) are
  imported as listings, mapped to Odoo products by SKU, and the price can be
  sent to WooCommerce.
- Orders: imported as standard sale orders, with the customer, the delivery
  address, the discounts and the shipping. The taxes are computed by Odoo and
  compared with the total of WooCommerce. Cancelled orders are cancelled in
  Odoo.

Every task is a `_do_woocommerce_<task>` method of the account, launched
through the dispatch hook of `ecommerce.sync.run`, so another module can
delegate them to queue jobs.
