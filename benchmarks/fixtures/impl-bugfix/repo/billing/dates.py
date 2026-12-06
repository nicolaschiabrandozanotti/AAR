from datetime import date, timedelta


def due_date(issued, terms_days):
    """Due date skipping weekends."""
    d = issued + timedelta(days=terms_days)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d
