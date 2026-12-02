Use the buttons of the account to launch each synchronization. Every run is
registered in *Amazon > Monitoring*, where errors can be reviewed and
retried.

- **Listings**: *Sync Listings*, then map the unmapped ones or create the
  products.
- **Orders**: *Sync Orders*. They are standard sale orders (Amazon fields in
  the form). Install `base_vat` if the VAT numbers must be validated. If the
  taxes or the total differ from Amazon's, a warning is logged and noted in
  the order. Delivery charges are separate lines using the *Shipping
  Product* of the account (give it the right taxes) and promotion discounts
  are line discounts. Orders are never invoiced from Odoo. Orders with unmapped SKUs stay as errors in *Received Data* and
  are processed again once the SKU is mapped.
- **Settlements**: *Sync Settlements*, classify, *Post Entry* and reconcile the
  bank deposit against the bridge account.

Known limitations: searchOrders can be called about once every 3 minutes;
orders are not cancelled in Amazon.

## Invoices issued by Amazon

When Amazon issues the invoices in the name of the seller (VAT Calculation
Service), check *Amazon Issues the Invoices* in the account and select the
*Invoice Journal* (a sales journal apart from the ones of Odoo). The daily
synchronization requests the *Amazon VAT Calculation Report*
(`SC_VAT_TAX_REPORT`) and records every invoice and credit note with the
**number of Amazon**, linked to its sale order and posted. The amounts are the
ones of Amazon and the taxes the ones of the sale order; a difference is
reported in the log and in the chatter of the invoice. Orders that are not
imported yet make the report wait until they are.
