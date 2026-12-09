Base of the e-commerce connectors (Amazon, WooCommerce...). It provides the
models, views, menus and security groups shared by all the channels, which
extend them: a channel adds its value to the `channel` of the account, its own
fields with `_inherit` and its own models. No channel knows about another.

It does not depend on `queue_job`, the OCA connector or the EDI framework.

Shared models:

- `ecommerce.account`: connection of a channel (credentials, company, state,
  salesperson, team, shipping product) and the execution layer: every task is
  a `_do_<task>` method of the account, launched with `_schedule_task`.
- `ecommerce.shop`: where the products are sold and the orders come from (an
  Amazon marketplace, a WooCommerce store). An account has one or more shops.
- `ecommerce.sync.run`: execution of a task. `_dispatch` decides how and when
  it runs, so a queue module only has to override it.
- `ecommerce.sync.log`: error, warning or information registered during a run.
- `ecommerce.listing`: product published in a shop, mapped to an Odoo
  product by SKU or EAN, with the push of prices.

Hooks a channel has to implement on the account: `_get_client_<channel>` and
`_test_connection_<channel>`; and on the listing: `_push_price_<channel>`.
Task names are prefixed with the channel (for example `amazon_orders`) because
they are shared by all of them.
