def chunks(seq, n):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def clamp(x, lo, hi):
    return max(lo, min(hi, x))


def fmt_money(cents, currency):
    return "%s %.2f" % (currency, cents / 100)
