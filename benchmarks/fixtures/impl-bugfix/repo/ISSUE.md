# Invoices in JPY with a promo code cannot be posted to the ledger

**Reported by:** support (3 tickets this week)

Customers paying in Japanese yen who apply a percentage promo code get an
error when the invoice is posted:

    ValueError: amount 73.66 JPY has sub-minor-unit precision

Observed with a 3-line invoice (100 JPY each), 10% consumption tax and a
`PROMO` discount of 100 JPY: the checkout page shows line totals such as
`73.66` although JPY has no decimals. The same order without a promo code
posts fine, and USD/EUR orders with promo codes are fine.

We also saw a Kuwaiti dinar (KWD) invoice where the invoice discount and the
sum of the per-line discounts differ by 0.005 KWD.

Expected: invoices in every supported currency are consistent (line values
are whole minor units and the lines add up to the invoice totals) and can be
posted and split into installments.
