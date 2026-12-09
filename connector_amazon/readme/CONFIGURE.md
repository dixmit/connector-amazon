1. In Seller Central, register a private SP-API application with the roles
   *Amazon Fulfillment*, *Product Listing*, *Inventory and Order Tracking* and
   *Finance and Accounting*, and self-authorize it to get the Refresh Token.
   To receive the buyer name, address and VAT number the application also
   needs the PII roles that apply to your case (*Tax Invoicing*, *Tax
   Remittance* or *Direct-to-Consumer Shipping*). Orders API v2026-01-01 does
   not need a Restricted Data Token. Without these roles the orders are
   imported with the generic customer of the marketplace or not
2. Go to *Amazon > Accounts* (connector administrators only), create an
   account and choose the company and the region. The Client ID, Client
   Secret and Refresh Token are only visible and editable for the system
   administrators (*Credentials* tab).
3. Press *Test Connection* and *Sync Marketplaces*.
4. Activate the marketplaces of the account in *Account Marketplaces* and set
   the generic customer and the pricelist of each one.
5. For the settlements, choose the miscellaneous journal and the reconcilable
   bridge account ("Amazon receivable") in the account, and create the
   concepts in *Configuration > Settlement Concepts*.
6. Activate the crons *Amazon: ...* when the automatic synchronization is
   wanted (they are installed inactive).

The VAT Calculation Report is a restricted report: the application needs the
*Tax Invoicing* role. The connector asks for the Restricted Data Token itself.
