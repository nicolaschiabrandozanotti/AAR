from .allocation import allocate


def split_installments(total, count, currency):
    """Split ``total`` into ``count`` installments differing by one minor unit at most."""
    return allocate(total, [1] * count, currency)
