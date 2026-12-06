from .currency import exponent


def format_money(amount, currency):
    return "{:,.{p}f} {c}".format(amount, p=exponent(currency), c=currency)
