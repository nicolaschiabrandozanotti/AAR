class BillingError(Exception):
    """Base class for billing errors."""


class UnknownCurrency(BillingError):
    pass


class InvalidDiscount(BillingError):
    pass
