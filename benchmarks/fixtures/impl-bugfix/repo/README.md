# billing

Small invoicing library: line items, promo discounts, per-region taxes,
a double-entry style ledger and payment installments.

    python3 -m unittest discover -s tests -t .

Amounts are `decimal.Decimal`; currencies follow ISO 4217 minor units
(see `billing/currency.py`).
