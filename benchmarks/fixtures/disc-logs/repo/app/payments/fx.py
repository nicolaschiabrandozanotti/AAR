"""Static FX table. UnsupportedRegionError is only used by the (disabled) regional pricing path."""


class UnsupportedRegionError(ValueError):
    pass


RATES = {"USD": 1.0, "EUR": 1.08, "CLP": 0.0011, "JPY": 0.0067}


def to_usd(amount, currency, region=None):
    if region not in (None, "global"):
        raise UnsupportedRegionError("regional pricing disabled")
    return amount * RATES[currency]
